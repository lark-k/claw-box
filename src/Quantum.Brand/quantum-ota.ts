import { createHash, createPublicKey, verify } from 'node:crypto'
import { createReadStream } from 'node:fs'
import { readFile, rename, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { app, dialog, type BrowserWindow } from 'electron'
import updaterModule from 'electron-updater'
import type { NsisUpdater } from 'electron-updater'
import type { QuantumCompanion } from './quantum-companion.ts'

const versionPattern = /^(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})$/u
type Artifact = { url: string; sha256: string; size: number }
const windowsRoles = ['installer', 'blockmap', 'update_metadata'] as const
type WindowsRole = typeof windowsRoles[number]
type Manifest = {
  release: string
  artifacts: Record<WindowsRole, Artifact>
}
type Configuration = { url: string; channel: 'pilot' | 'stable'; publicKey: string }
type FeedConfiguration = { pilot: string; stable: string; publicKey: string }
type Offer = { desktop: string; box: string; target: string; updateDesktop: boolean; updateBox: boolean; ahead: boolean }
type BoxRelease = { release: string; channel: 'pilot' | 'stable'; identity: string; healthy: boolean; phase: string }
const activeBoxPhases = new Set(['queued', 'verifying', 'downloading', 'activating', 'checking_health', 'rolling_back'])
const blockedBoxPhases = new Set([...activeBoxPhases, 'rollback_failed'])
const maxBlockmapBytes = 16 * 1024 * 1024

function record(value: unknown): Record<string, unknown> {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid OTA document')
  return value as Record<string, unknown>
}

export async function verifyInstallerFile(path: string, expected: Pick<Artifact, 'size' | 'sha256'>): Promise<void> {
  const hash = createHash('sha256')
  let size = 0
  for await (const chunk of createReadStream(path)) {
    size += chunk.length
    if (size > expected.size) throw new Error('Windows installer exceeds the signed size')
    hash.update(chunk)
  }
  if (size !== expected.size || hash.digest('hex') !== expected.sha256)
    throw new Error('Windows installer failed the release integrity check')
}

function releaseId(value: unknown): string {
  if (typeof value !== 'string' || versionPattern.exec(value)?.[0] !== value) throw new Error('Invalid release ID')
  return value
}

export function planRelease(desktop: string, box: string, target: string): Offer {
  const desktopOrder = compare(desktop, target)
  const boxOrder = compare(box, target)
  const ahead = desktopOrder > 0 || boxOrder > 0
  return { desktop, box, target, ahead, updateDesktop: !ahead && desktopOrder < 0, updateBox: !ahead && boxOrder < 0 }
}

function compare(left: string, right: string): number {
  const a = releaseId(left).split('.').map(Number)
  const b = releaseId(right).split('.').map(Number)
  return (a[0]! - b[0]!) || (a[1]! - b[1]!) || (a[2]! - b[2]!)
}

function https(value: unknown): URL {
  if (typeof value !== 'string' || /[\x00-\x20\\]/u.test(value)) throw new Error('Invalid OTA URL')
  const url = new URL(value)
  if (url.protocol !== 'https:' || url.username || url.password || url.hash) throw new Error('Invalid OTA URL')
  return url
}

export function selectWindowsArtifacts(value: unknown, release: string): Manifest['artifacts'] {
  if (!Array.isArray(value)) throw new Error('Expected a release artifact list')
  const entries = new Map<string, Artifact>()
  const token = /^[a-z0-9]+(?:[-_][a-z0-9]+)*$/u
  for (const entry of value) {
    const artifact = record(entry)
    const { target, role, url, sha256, size } = artifact
    if (Object.keys(artifact).length !== 5
      || typeof target !== 'string' || token.exec(target)?.[0] !== target
      || typeof role !== 'string' || token.exec(role)?.[0] !== role
      || typeof url !== 'string' || !https(url).pathname.includes(`/v${release}/`)
      || typeof sha256 !== 'string' || /^[a-f0-9]{64}$/u.exec(sha256)?.[0] !== sha256
      || typeof size !== 'number' || !Number.isSafeInteger(size) || size <= 0 || size > 2 ** 32)
      throw new Error('Invalid release artifact')
    const key = `${target}/${role}`
    if (entries.has(key)) throw new Error('Duplicate release artifact')
    entries.set(key, { url, sha256, size })
  }
  const artifacts = {} as Manifest['artifacts']
  for (const role of windowsRoles) {
    const entry = entries.get(`windows-x64/${role}`)
    if (entry === undefined) throw new Error(`Missing Windows release artifact: ${role}`)
    artifacts[role] = entry
  }
  return artifacts
}

export function readReleaseManifest(data: Buffer, publicKey: string): Manifest {
  const envelope = record(JSON.parse(data.toString('utf8')))
  if (Object.keys(envelope).length !== 2 || typeof envelope.payload !== 'string' || typeof envelope.signature !== 'string')
    throw new Error('Invalid OTA envelope')
  const payload = Buffer.from(envelope.payload, 'base64')
  const signed = Buffer.concat([Buffer.from('clawbox-ota-manifest-v1\0'), payload])
  if (!verify(null, signed, publicKey, Buffer.from(envelope.signature, 'base64'))) throw new Error('Release signature is invalid')
  const body = record(JSON.parse(payload.toString('utf8')))
  const release = releaseId(body.release)
  if (Object.keys(body).length !== 5 || body.format !== 3 || body.hardware !== 'rk3568' || body.state_schema !== 1)
    throw new Error('Invalid release manifest')
  return { release, artifacts: selectWindowsArtifacts(body.artifacts, release) }
}

export function shouldRecordRelease(target: string, digest: string, desktop: string, box: string, previous?: unknown): boolean {
  let newer = true
  if (previous !== undefined) {
    const checkpoint = record(previous)
    const order = compare(target, releaseId(checkpoint.release))
    if (order < 0 || (order === 0 && digest !== checkpoint.digest)) throw new Error('Release metadata is stale')
    newer = order > 0
  }
  return newer && !planRelease(desktop, box, target).ahead
}

async function smallDownload(value: string, limit: number): Promise<Buffer> {
  const signal = AbortSignal.timeout(30_000)
  let url = https(value)
  for (let redirects = 0; redirects < 6; redirects++) {
    const response = await fetch(url, { redirect: 'manual', cache: 'no-store', signal })
    if ([301, 302, 303, 307, 308].includes(response.status)) {
      await response.body?.cancel()
      const location = response.headers.get('location')
      if (location === null) break
      url = https(new URL(location, url).href)
      continue
    }
    if (!response.ok || response.body === null) break
    const chunks: Uint8Array[] = []
    let size = 0
    const reader = response.body.getReader()
    try {
      while (true) {
        const chunk = await reader.read()
        if (chunk.done) return Buffer.concat(chunks)
        size += chunk.value.length
        if (size > limit) throw new Error('OTA response exceeds its size limit')
        chunks.push(chunk.value)
      }
    } finally {
      await reader.cancel().catch(() => {})
    }
  }
  throw new Error('Could not download OTA metadata')
}

export function createWindowsUpdateRelay(metadata: Buffer, blockmap: Artifact) {
  let verifiedBlockmap: Promise<Buffer> | undefined
  return createServer((request, response) => {
    if (request.method !== 'GET') { response.writeHead(404).end(); return }
    const path = request.url?.split('?')[0]
    if (path === '/latest.yml') {
      response.writeHead(200, { 'Content-Type': 'application/yaml', 'Content-Length': metadata.length }).end(metadata)
    } else if (path === '/blockmap') {
      verifiedBlockmap ??= (async () => {
        if (blockmap.size > maxBlockmapBytes) throw new Error('Blockmap exceeds the download limit')
        const data = await smallDownload(blockmap.url, blockmap.size)
        if (data.length !== blockmap.size || createHash('sha256').update(data).digest('hex') !== blockmap.sha256)
          throw new Error('Blockmap failed the signed integrity check')
        return data
      })()
      void verifiedBlockmap.then(data => {
        response.writeHead(200, { 'Content-Type': 'application/octet-stream', 'Content-Length': data.length }).end(data)
      }, () => { response.writeHead(502).end() })
    } else {
      response.writeHead(404).end()
    }
  })
}

export class VerifiedBlockmapUpdater extends updaterModule.NsisUpdater {
  blockmapUrl: URL | undefined

  protected override async differentialDownloadInstaller(
    ...[file, options, path, provider, oldFile]: Parameters<NsisUpdater['differentialDownloadInstaller']>
  ): Promise<boolean> {
    const blockmapUrl = this.blockmapUrl
    if (blockmapUrl === undefined) return true
    // The pinned updater reads the provider from options inside its differential hook.
    const verifiedProvider = Object.create(provider) as typeof provider
    verifiedProvider.getBlockMapFiles = async (...args) => {
      const [oldBlockmapUrl] = await provider.getBlockMapFiles(...args)
      return [oldBlockmapUrl!, blockmapUrl]
    }
    const verifiedOptions = { ...options, updateInfoAndProvider: { ...options.updateInfoAndProvider, provider: verifiedProvider } }
    return super.differentialDownloadInstaller(file, verifiedOptions, path, verifiedProvider, oldFile)
  }
}

export class QuantumOta {
  private status = { phase: 'idle', progress: 0 }
  private running: Promise<void> | undefined
  private manifestQueue = Promise.resolve()
  private readonly configPath = join(process.resourcesPath, 'quantum-ota.json')
  private readonly updater = new VerifiedBlockmapUpdater()

  constructor(
    private readonly box: QuantumCompanion,
    private readonly window: () => BrowserWindow | undefined,
    private readonly prepareRestart: (version: string) => Promise<boolean>,
    private readonly restoreWorkspaceAfterFailedHandoff: (message: string) => void,
  ) {
    this.updater.autoDownload = false
    this.updater.autoInstallOnAppQuit = false
    this.updater.disableWebInstaller = true
    this.updater.on('error', error => {
      if (this.status.phase === 'installing_windows') {
        this.status = { phase: 'failed', progress: 0 }
        this.restoreWorkspaceAfterFailedHandoff(error.message)
      }
    })
    this.updater.on('download-progress', progress => { this.status = { phase: 'downloading_windows', progress: progress.percent } })
  }

  private async configuration(): Promise<FeedConfiguration | undefined> {
    let data: Buffer
    try { data = await readFile(this.configPath) }
    catch (error) { if ((error as NodeJS.ErrnoException).code === 'ENOENT') return undefined; throw error }
    const config = record(JSON.parse(data.toString('utf8')))
    if (typeof config.pilot !== 'string' || typeof config.stable !== 'string' || typeof config.publicKey !== 'string'
      || createPublicKey(config.publicKey).asymmetricKeyType !== 'ed25519')
      throw new Error('Invalid packaged OTA configuration')
    https(config.pilot)
    https(config.stable)
    return { pilot: config.pilot, stable: config.stable, publicKey: config.publicKey }
  }

  private async manifest(config: Configuration, desktop: string, box: string): Promise<Manifest> {
    const pending = this.manifestQueue.then(() => this.readManifest(config, desktop, box))
    this.manifestQueue = pending.then(() => {}, () => {})
    return pending
  }

  private async readManifest(config: Configuration, desktop: string, box: string): Promise<Manifest> {
    const data = await smallDownload(config.url, 64 * 1024)
    const manifest = readReleaseManifest(data, config.publicKey)
    const checkpoint = join(app.getPath('userData'), `clawbox-ota-v3-${config.channel}.json`)
    const digest = createHash('sha256').update(data).digest('hex')
    let previous: unknown
    try {
      previous = JSON.parse(await readFile(checkpoint, 'utf8')) as unknown
    } catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error }
    if (shouldRecordRelease(manifest.release, digest, desktop, box, previous)) {
      await writeFile(checkpoint + '.new', JSON.stringify({ release: manifest.release, digest }))
      await rename(checkpoint + '.new', checkpoint)
    }
    return manifest
  }

  private async boxRelease(): Promise<BoxRelease> {
    const response = record(await this.box.call({ op: 'ota-release' }))
    const channel = response.channel
    if ((channel !== 'pilot' && channel !== 'stable') || typeof response.boxIdentity !== 'string' || typeof response.phase !== 'string')
      throw new Error('Invalid box release response')
    return { release: releaseId(response.release), channel, identity: response.boxIdentity, healthy: response.healthy === true, phase: response.phase }
  }

  async state() {
    if (await this.configuration() === undefined) return { enabled: false }
    const desktop = releaseId(app.getVersion())
    try {
      const { release: box, phase } = await this.boxRelease()
      const progress = this.running === undefined && activeBoxPhases.has(phase)
        ? { phase: `box_${phase}`, progress: 0 } : this.status
      return { enabled: true, desktop, box, mismatch: desktop !== box, ...progress }
    } catch {
      return { enabled: true, desktop, offline: true, ...this.status }
    }
  }

  async check(): Promise<Offer | undefined> {
    const config = await this.configuration()
    if (config === undefined) return undefined
    const box = await this.boxRelease()
    const desktop = app.getVersion()
    const manifest = await this.manifest({ url: config[box.channel], channel: box.channel, publicKey: config.publicKey }, desktop, box.release)
    return planRelease(desktop, box.release, manifest.release)
  }

  async start(expected: unknown) {
    const target = releaseId(expected)
    if (this.running !== undefined) throw new Error('An update is already in progress')
    this.running = this.install(target).catch((error: unknown) => {
      this.status = { phase: 'failed', progress: 0 }
      throw error
    }).finally(() => { this.running = undefined })
    await this.running
  }

  private async install(target: string) {
    const config = await this.configuration()
    if (config === undefined) throw new Error('OTA is unavailable in this build')
    const box = await this.boxRelease()
    const desktop = app.getVersion()
    const manifest = await this.manifest({ url: config[box.channel], channel: box.channel, publicKey: config.publicKey }, desktop, box.release)
    const offer = planRelease(desktop, box.release, manifest.release)
    if (target !== offer.target || offer.ahead || !(offer.updateBox || offer.updateDesktop)) throw new Error('Check for updates again')
    const parent = this.window()
    if (parent === undefined) throw new Error('Update confirmation is unavailable')
    const chinese = app.getLocale().toLowerCase().startsWith('zh')
    const destination = offer.updateBox ? (offer.updateDesktop ? '盒子和 Windows' : '盒子') : 'Windows'
    const detail = [
      offer.updateDesktop && (chinese
        ? '更新准备好后，应用会关闭，由 Windows 安装器显示进度。安装完成后可从完成页面重新打开应用。'
        : 'Quantum Harness will close when the update is ready. The Windows installer will show progress and let you reopen the app when it finishes.'),
      offer.updateBox && (chinese
        ? '其他已配对的电脑可能暂时无法访问盒子，直到它们也完成更新。'
        : 'Other paired PCs may temporarily lose access until they update.'),
    ].filter(Boolean).join('\n\n')
    const confirmation = await dialog.showMessageBox(parent, {
      type: 'warning', buttons: chinese ? ['安装更新', '取消'] : ['Install update', 'Cancel'], defaultId: 1, cancelId: 1,
      message: chinese ? `将${destination}更新到 ${target}？`
        : `Install release ${target} on ${offer.updateBox ? (offer.updateDesktop ? 'the box and Windows' : 'the box') : 'Windows'}?`,
      detail,
    })
    if (confirmation.response !== 0) return
    const installerPath = offer.updateDesktop ? await this.downloadWindows(manifest) : undefined
    const current = await this.boxRelease()
    if (current.identity !== box.identity || current.release !== box.release || current.channel !== box.channel)
      throw new Error('The selected box changed. Check for updates again.')
    if (!offer.updateBox && activeBoxPhases.has(current.phase)) await this.waitForBox(target, box.identity)
    if (offer.updateBox) await this.updateBox(target, box.identity)
    const verifyBox = async () => {
      const installed = await this.boxRelease()
      if (installed.identity !== box.identity || installed.release !== target || !installed.healthy || blockedBoxPhases.has(installed.phase))
        throw new Error('The selected box is not healthy on the target release')
    }
    await verifyBox()
    if (installerPath !== undefined) {
      try {
        if (!await this.prepareRestart(target)) {
          this.status = { phase: 'deferred', progress: 0 }
          return
        }
        await verifyInstallerFile(installerPath, manifest.artifacts.installer)
        await verifyBox()
        this.status = { phase: 'installing_windows', progress: 0 }
        this.updater.quitAndInstall(false)
      } catch (error) {
        this.restoreWorkspaceAfterFailedHandoff(error instanceof Error ? error.message : 'Windows installation failed.')
        throw error
      }
    } else {
      this.status = { phase: 'succeeded', progress: 100 }
    }
  }

  private async downloadWindows(manifest: Manifest) {
    this.status = { phase: 'downloading_windows', progress: 0 }
    const { update_metadata: meta, installer, blockmap } = manifest.artifacts
    // The signed release job writes JSON, a subset of YAML, with absolute artifact URLs.
    const metadata = await smallDownload(meta.url, Math.min(meta.size, 64 * 1024))
    if (metadata.length !== meta.size || createHash('sha256').update(metadata).digest('hex') !== meta.sha256)
      throw new Error('Windows metadata failed the release integrity check')
    const update = record(JSON.parse(metadata.toString('utf8')))
    if (update.version !== manifest.release || !Array.isArray(update.files) || update.files.length !== 1
      || record(update.files[0]).url !== installer.url || update.path !== installer.url)
      throw new Error('Windows metadata does not match the release')
    const server = createWindowsUpdateRelay(metadata, blockmap)
    await new Promise<void>((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve) })
    try {
      const address = server.address()
      if (address === null || typeof address === 'string') throw new Error('Windows metadata relay failed')
      this.updater.setFeedURL({ provider: 'generic', url: `http://127.0.0.1:${address.port}`, channel: 'latest', useMultipleRangeRequest: false })
      this.updater.channel = 'latest'
      this.updater.allowDowngrade = false
      const selected = await this.updater.checkForUpdates()
      if (!selected?.isUpdateAvailable || selected.updateInfo.version !== manifest.release)
        throw new Error('Windows updater rejected the selected release')
      this.updater.blockmapUrl = new URL(`http://127.0.0.1:${address.port}/blockmap`)
      const files = await this.updater.downloadUpdate()
      this.status = { phase: 'verifying_windows', progress: 100 }
      if (files.length !== 1) throw new Error('Windows updater returned an unexpected package')
      await verifyInstallerFile(files[0]!, installer)
      return files[0]!
    } finally {
      this.updater.blockmapUrl = undefined
      server.close()
    }
  }

  private async updateBox(target: string, boxIdentity: string) {
    this.status = { phase: 'starting_box', progress: 0 }
    let response: unknown
    try {
      response = await this.box.call({ op: 'ota-start', target, boxIdentity })
    } catch (error) {
      // A dropped connection can lose the reply after the box accepts the request.
      // Poll its retained status instead of resending a start request.
      const connected = await this.boxRelease().catch(() => undefined)
      if (connected !== undefined && connected.identity !== boxIdentity) throw error
      const current = await this.box.call({ op: 'ota-status', boxIdentity }).catch(() => undefined)
      if (current !== undefined && record(current).target !== target) throw error
    }
    if (response !== undefined) {
      const started = record(response)
      if (started.target !== target || typeof started.error === 'string') throw new Error('The box rejected this update')
    }
    await this.waitForBox(target, boxIdentity)
  }

  private async waitForBox(target: string, boxIdentity: string) {
    const deadline = Date.now() + 20 * 60_000
    while (Date.now() < deadline) {
      await delay(2000)
      const value = await this.box.call({ op: 'ota-status', boxIdentity }).catch(() => undefined)
      if (value === undefined) {
        this.status = { phase: 'reconnecting', progress: 0 }
        await this.box.call({ op: 'reconnect' }).catch(() => undefined)
        const connected = await this.boxRelease().catch(() => undefined)
        if (connected !== undefined && connected.identity !== boxIdentity) throw new Error('The selected box changed')
        continue
      }
      const current = record(value)
      if (current.target !== target || typeof current.phase !== 'string') throw new Error('The box update status changed')
      if (current.phase === 'succeeded') return
      if (['failed', 'rolled_back', 'rollback_failed', 'interrupted'].includes(current.phase))
        throw new Error(`Box update ended in state: ${current.phase}`)
      this.status = { phase: `box_${current.phase}`, progress: 0 }
    }
    throw new Error('The box has not confirmed the update. Reconnect to see its status.')
  }
}
