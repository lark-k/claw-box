import { execFile } from 'node:child_process'
import { createHash, createPublicKey, verify, X509Certificate } from 'node:crypto'
import { createReadStream } from 'node:fs'
import { readFile, rename, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { promisify } from 'node:util'
import { app, dialog, type BrowserWindow } from 'electron'
import updaterModule from 'electron-updater'
import { load } from 'js-yaml'
import type { QuantumCompanion } from './quantum-companion.ts'

const versionPattern = /^(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})$/u
type Artifact = { url: string; sha256: string; size: number }
type Manifest = {
  release: string
  sequence: number
  artifacts: Record<'installer' | 'blockmap' | 'windows_metadata' | 'box_bundle', Artifact>
}
type Configuration = { url: string; channel: 'pilot' | 'stable'; publicKey: string }
type FeedConfiguration = { pilot: string; stable: string; publicKey: string }
type Offer = { desktop: string; box: string; target: string; updateDesktop: boolean; updateBox: boolean; ahead: boolean }
type BoxRelease = { release: string; channel: 'pilot' | 'stable'; identity: string; healthy: boolean; phase: string }
const activeBoxPhases = new Set(['queued', 'verifying', 'downloading', 'activating', 'checking_health', 'rolling_back'])
const blockedBoxPhases = new Set([...activeBoxPhases, 'rollback_failed'])

// The upstream verifier can skip checks when PowerShell cannot run. Use a fixed
// command and require a valid Windows trust result before comparing the publisher.
export async function verifyWindowsPublisher(publishers: string[], installer: string): Promise<string | null> {
  const windows = process.env.SystemRoot ?? process.env.WINDIR
  if (!windows) throw new Error('Windows signature verification is unavailable')
  const powershell = join(windows, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
  const script = [
    "$ErrorActionPreference = 'Stop'",
    '$signature = Get-AuthenticodeSignature -LiteralPath $env:QUANTUM_VERIFY_INSTALLER',
    "if ($signature.Status -ne 'Valid' -or $null -eq $signature.SignerCertificate) { exit 1 }",
    '[Convert]::ToBase64String($signature.SignerCertificate.RawData)',
  ].join('\r\n')
  const { stdout } = await promisify(execFile)(powershell, [
    '-NoProfile', '-NonInteractive', '-EncodedCommand', Buffer.from(script, 'utf16le').toString('base64'),
  ], {
    env: { ...process.env, QUANTUM_VERIFY_INSTALLER: installer, PSModulePath: '' },
    windowsHide: true, timeout: 20_000, maxBuffer: 64 * 1024,
  })
  const subject = new X509Certificate(Buffer.from(stdout.trim(), 'base64')).toLegacyObject().subject
  const publisher = ['CN', 'O', 'C'].map(key => {
    const value = subject[key]
    if (typeof value !== 'string' || value.trim() === '') throw new Error('Invalid installer publisher')
    const escaped = value.replace(/[\\",;+\x00-\x20]/gu, character =>
      '\\' + character.charCodeAt(0).toString(16).padStart(2, '0'))
    return `${key}=${escaped}`
  }).join(',')
  return publishers.includes(publisher) ? null : 'Windows installer publisher does not match'
}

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

export class QuantumOta {
  private status = { phase: 'idle', progress: 0 }
  private running: Promise<void> | undefined
  private manifestQueue = Promise.resolve()
  private readonly configPath = join(process.resourcesPath, 'quantum-ota.json')
  private readonly updater = new updaterModule.NsisUpdater()

  constructor(
    private readonly box: QuantumCompanion,
    private readonly window: () => BrowserWindow | undefined,
    private readonly prepareRestart: (version: string) => Promise<boolean>,
    private readonly restoreWorkspaceAfterFailedHandoff: (message: string) => void,
  ) {
    this.updater.autoDownload = false
    this.updater.autoInstallOnAppQuit = false
    this.updater.disableWebInstaller = true
    this.updater.verifyUpdateCodeSignature = verifyWindowsPublisher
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

  private async manifest(config: Configuration): Promise<Manifest> {
    const pending = this.manifestQueue.then(() => this.readManifest(config))
    this.manifestQueue = pending.then(() => {}, () => {})
    return pending
  }

  private async readManifest(config: Configuration): Promise<Manifest> {
    const data = await smallDownload(config.url, 64 * 1024)
    const envelope = record(JSON.parse(data.toString('utf8')))
    if (typeof envelope.payload !== 'string' || typeof envelope.signature !== 'string') throw new Error('Invalid OTA envelope')
    const payload = Buffer.from(envelope.payload, 'base64')
    const signed = Buffer.concat([Buffer.from('clawbox-ota-manifest-v1\0'), payload])
    if (!verify(null, signed, config.publicKey, Buffer.from(envelope.signature, 'base64'))) throw new Error('Release signature is invalid')
    const body = record(JSON.parse(payload.toString('utf8')))
    const target = releaseId(body.release)
    if (body.format !== 1 || body.channel !== config.channel || body.hardware !== 'rk3568' || body.state_schema !== 1
      || typeof body.sequence !== 'number' || !Number.isSafeInteger(body.sequence) || body.sequence <= 0
      || typeof body.expires !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/u.test(body.expires)
      || !(Date.parse(body.expires) > Date.now())) throw new Error('Invalid or expired release manifest')
    const raw = record(body.artifacts)
    const artifacts = {} as Manifest['artifacts']
    for (const name of ['installer', 'blockmap', 'windows_metadata', 'box_bundle'] as const) {
      const artifact = record(raw[name])
      if (typeof artifact.url !== 'string' || !https(artifact.url).pathname.includes(`/v${target}/`)
        || typeof artifact.sha256 !== 'string' || !/^[a-f0-9]{64}$/u.test(artifact.sha256)
        || typeof artifact.size !== 'number' || !Number.isSafeInteger(artifact.size)
        || artifact.size <= 0 || artifact.size > 2 ** 32) throw new Error('Invalid release artifact')
      artifacts[name] = { url: artifact.url, sha256: artifact.sha256, size: artifact.size }
    }
    const checkpoint = join(app.getPath('userData'), `clawbox-ota-${config.channel}.json`)
    const digest = createHash('sha256').update(data).digest('hex')
    try {
      const previous = JSON.parse(await readFile(checkpoint, 'utf8')) as { sequence: number; digest: string }
      if (body.sequence < previous.sequence || (body.sequence === previous.sequence && digest !== previous.digest))
        throw new Error('Release metadata is stale')
      if (body.sequence === previous.sequence) return { release: target, sequence: body.sequence, artifacts }
    } catch (error) { if ((error as NodeJS.ErrnoException).code !== 'ENOENT') throw error }
    await writeFile(checkpoint + '.new', JSON.stringify({ sequence: body.sequence, digest }))
    await rename(checkpoint + '.new', checkpoint)
    return { release: target, sequence: body.sequence, artifacts }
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
    const manifest = await this.manifest({ url: config[box.channel], channel: box.channel, publicKey: config.publicKey })
    return planRelease(app.getVersion(), box.release, manifest.release)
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
    const manifest = await this.manifest({ url: config[box.channel], channel: box.channel, publicKey: config.publicKey })
    const offer = planRelease(app.getVersion(), box.release, manifest.release)
    if (target !== offer.target || offer.ahead || !(offer.updateBox || offer.updateDesktop)) throw new Error('Check for updates again')
    const parent = this.window()
    if (parent === undefined) throw new Error('Update confirmation is unavailable')
    const confirmation = await dialog.showMessageBox(parent, {
      type: 'warning', buttons: ['Install update', 'Cancel'], defaultId: 1, cancelId: 1,
      message: `Install release ${target} on ${offer.updateBox ? (offer.updateDesktop ? 'the box and Windows' : 'the box') : 'Windows'}?`,
      ...offer.updateBox ? { detail: 'Other paired PCs may temporarily lose access until they update.' } : {},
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
        this.status = { phase: 'installing_windows', progress: 100 }
        this.updater.quitAndInstall(true, true)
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
    const updaterConfig = record(load(await readFile(join(process.resourcesPath, 'app-update.yml'), 'utf8')))
    const publishers = typeof updaterConfig.publisherName === 'string' ? [updaterConfig.publisherName] : updaterConfig.publisherName
    if (!Array.isArray(publishers) || publishers.length === 0 || !publishers.every(name => typeof name === 'string' && name.trim().length > 0))
      throw new Error('This build is missing its Windows update publisher')
    const { windows_metadata: meta, installer } = manifest.artifacts
    // The signed release job writes JSON, a subset of YAML, with absolute artifact URLs.
    const metadata = await smallDownload(meta.url, Math.min(meta.size, 64 * 1024))
    if (metadata.length !== meta.size || createHash('sha256').update(metadata).digest('hex') !== meta.sha256)
      throw new Error('Windows metadata failed the release integrity check')
    const update = record(JSON.parse(metadata.toString('utf8')))
    if (update.version !== manifest.release || !Array.isArray(update.files) || update.files.length !== 1
      || record(update.files[0]).url !== installer.url || update.path !== installer.url)
      throw new Error('Windows metadata does not match the release')
    const server = createServer((request, response) => {
      if (request.method !== 'GET' || request.url?.split('?')[0] !== '/latest.yml') { response.writeHead(404).end(); return }
      response.writeHead(200, { 'Content-Type': 'application/yaml', 'Content-Length': metadata.length }).end(metadata)
    })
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
      const files = await this.updater.downloadUpdate()
      this.status = { phase: 'verifying_windows', progress: 100 }
      if (files.length !== 1) throw new Error('Windows updater returned an unexpected package')
      await verifyInstallerFile(files[0]!, installer)
      if (await this.updater.verifyUpdateCodeSignature(publishers, files[0]!) !== null)
        throw new Error('Windows installer publisher verification failed')
      return files[0]!
    } finally { server.close() }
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
