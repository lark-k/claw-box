import { expect, it, vi } from 'vitest'
import { createHash, generateKeyPairSync, sign } from 'node:crypto'
import { mkdir, mkdtemp, rm, rmdir, unlink, writeFile } from 'node:fs/promises'
import { createServer, request, type IncomingMessage, type RequestOptions, type Server } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { gzipSync } from 'node:zlib'
import { ElectronHttpExecutor } from 'electron-updater/out/electronHttpExecutor.js'
import { createWindowsUpdateRelay, planRelease, readReleaseManifest, selectWindowsArtifacts, shouldRecordRelease, VerifiedBlockmapUpdater, verifyInstallerFile } from '../src/quantum-ota.ts'
import { loadDesktopPackageEnvironment } from '../scripts/desktop-package-environment.mjs'
import { resolveWindowsPackageSettings } from '../scripts/windows-package-settings.mjs'
import { QuantumBoxRouter } from '../../../packages/llm/llm-pi-ai/src/box-routing.ts'
import { boxAutomaticRoute } from '../../../packages/llm/llm-pi-ai/src/box-routing-policy.ts'

vi.mock('electron', () => ({ app: {}, dialog: {} }))

it('verifies a format 3 manifest without channel, sequence, or expiry', () => {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519')
  const publicPem = publicKey.export({ type: 'spki', format: 'pem' }).toString()
  const body = {
    format: 3, release: '1.2.0', hardware: 'rk3568', state_schema: 1,
    artifacts: ['installer', 'blockmap', 'update_metadata'].map(role => ({
      target: 'windows-x64', role, url: `https://example.test/v1.2.0/${role}`, sha256: 'a'.repeat(64), size: 1,
    })),
  }
  const encode = (value: unknown) => {
    const payload = Buffer.from(JSON.stringify(value))
    const signature = sign(null, Buffer.concat([Buffer.from('clawbox-ota-manifest-v1\0'), payload]), privateKey)
    return Buffer.from(JSON.stringify({ payload: payload.toString('base64'), signature: signature.toString('base64') }))
  }
  const manifest = encode(body)
  expect(readReleaseManifest(manifest, publicPem).release).toBe('1.2.0')
  expect(() => readReleaseManifest(encode({ ...body, expires: '2099-01-01T00:00:00Z' }), publicPem)).toThrow('Invalid release manifest')
  expect(() => readReleaseManifest(encode({ ...body, format: 2 }), publicPem)).toThrow('Invalid release manifest')
  const envelope = JSON.parse(manifest.toString('utf8'))
  envelope.payload = Buffer.from(JSON.stringify({ ...body, release: '1.3.0' })).toString('base64')
  expect(() => readReleaseManifest(Buffer.from(JSON.stringify(envelope)), publicPem)).toThrow('Release signature is invalid')
})

it('uses installed releases and the highest accepted release as the update floor', () => {
  expect(shouldRecordRelease('1.2.0', 'digest', '1.3.0', '1.1.0')).toBe(false)
  expect(shouldRecordRelease('1.2.0', 'digest', '1.1.0', '1.3.0')).toBe(false)
  expect(shouldRecordRelease('1.2.0', 'digest', '1.1.0', '1.1.0')).toBe(true)
  const previous = { release: '1.2.0', digest: 'digest' }
  expect(shouldRecordRelease('1.2.0', 'digest', '1.1.0', '1.1.0', previous)).toBe(false)
  expect(() => shouldRecordRelease('1.2.0', 'changed', '1.1.0', '1.1.0', previous)).toThrow('stale')
  expect(() => shouldRecordRelease('1.2.0', 'digest', '1.1.0', '1.1.0', { ...previous, release: '1.10.0' })).toThrow('stale')
  expect(shouldRecordRelease('1.10.0', 'new', '1.1.0', '1.1.0', previous)).toBe(true)
})

it('honors unsigned Windows compression overrides without a release preset', () => {
  const settings = (env: NodeJS.ProcessEnv) => resolveWindowsPackageSettings(
    loadDesktopPackageEnvironment('win32', env, undefined, { unsigned: true }),
  )
  expect(settings({}).compressionLevel).toBe(3)
  expect(settings({ PACKAGE_WINDOWS_COMPRESSION_LEVEL: '7' }).compressionLevel).toBe(7)
  expect(() => settings({ PACKAGE_WINDOWS_COMPRESSION_LEVEL: '9' })).toThrow('PACKAGE_WINDOWS_COMPRESSION_LEVEL')
})

async function localUrl(server: Server): Promise<string> {
  await new Promise<void>((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (address === null || typeof address === 'string') throw new Error('Expected a local TCP port')
  return `http://127.0.0.1:${address.port}`
}

it.skipIf(process.platform !== 'win32').each(['verified', 'corrupt', 'missing', 'malformed'] as const)(
  'uses the signed blockmap and handles a %s download with the pinned NSIS updater', async (mode) => {
    const directory = await mkdtemp(join(tmpdir(), 'clawbox-blockmap-test-'))
    const installer = Buffer.from('sameGOOD')
    const map = (second: string) => gzipSync(JSON.stringify({
      version: '2', files: [{ name: 'file', offset: 0, sizes: [4, 4], checksums: ['same', second] }],
    }))
    const newMap = mode === 'malformed' ? Buffer.from('not gzip') : map('GOOD')
    const signedMapUrl = 'https://signed.example/releases/v1.2.1/custom-map'
    const requests: Array<{ url: string | undefined; range: string | undefined }> = []
    const origin = createServer((incoming, response) => {
      requests.push({ url: incoming.url, range: incoming.headers.range })
      if (incoming.url !== '/v1.2.1/app.exe') { response.writeHead(404).end(); return }
      if (incoming.headers.range === 'bytes=4-7') {
        response.writeHead(206, { 'Content-Range': 'bytes 4-7/8', 'Content-Length': 4 }).end(installer.subarray(4))
      } else {
        response.writeHead(200, { 'Content-Length': installer.length }).end(installer)
      }
    })
    let relay: Server | undefined
    const fetchStub = vi.spyOn(globalThis, 'fetch').mockImplementation(async url => {
      expect(url.toString()).toBe(signedMapUrl)
      if (mode === 'missing') return new Response(null, { status: 404 })
      const bytes = mode === 'corrupt' ? Buffer.alloc(newMap.length) : newMap
      return new Response(Uint8Array.from(bytes))
    })
    try {
      const installerUrl = `${await localUrl(origin)}/v1.2.1/app.exe`
      const sha512 = createHash('sha512').update(installer).digest('base64')
      const metadata = Buffer.from(JSON.stringify({
        version: '1.2.1', path: installerUrl, sha512,
        files: [{ url: installerUrl, sha512, size: installer.length }],
      }))
      relay = createWindowsUpdateRelay(metadata, {
        url: signedMapUrl, size: newMap.length, sha256: createHash('sha256').update(newMap).digest('hex'),
      })
      const feed = await localUrl(relay)
      const appUpdateConfigPath = join(directory, 'app-update.yml')
      await writeFile(appUpdateConfigPath, 'updaterCacheDirName: update-cache\n')
      const cache = join(directory, 'update-cache')
      await mkdir(cache)
      await writeFile(join(cache, 'installer.exe'), 'sameOLD!')
      await writeFile(join(cache, 'current.blockmap'), map('OLD!'))
      const updater = new VerifiedBlockmapUpdater(undefined, {
        name: 'Fixture', version: '1.2.0', isPackaged: true, appUpdateConfigPath,
        userDataPath: directory, baseCachePath: directory,
        whenReady: async () => {}, relaunch() {}, quit() {}, onQuit() {},
      })
      const executor = new ElectronHttpExecutor()
      Reflect.set(executor, 'createRequest', (options: RequestOptions, callback: (response: IncomingMessage) => void) => request(options, callback))
      Reflect.set(updater, 'httpExecutor', executor)
      updater.autoDownload = false
      updater.autoInstallOnAppQuit = false
      updater.logger = null
      updater.setFeedURL({ provider: 'generic', url: feed, channel: 'latest', useMultipleRangeRequest: false })
      updater.blockmapUrl = new URL('/blockmap', feed)
      expect((await updater.checkForUpdates())?.isUpdateAvailable).toBe(true)
      const [file] = await updater.downloadUpdate()
      await expect(verifyInstallerFile(file!, {
        size: installer.length, sha256: createHash('sha256').update(installer).digest('hex'),
      })).resolves.toBeUndefined()
      expect(fetchStub).toHaveBeenCalledOnce()
      expect(requests).toEqual([{ url: '/v1.2.1/app.exe', range: mode === 'verified' ? 'bytes=4-7' : undefined }])
    } finally {
      fetchStub.mockRestore()
      relay?.close()
      origin.close()
      await rm(directory, { recursive: true, force: true })
    }
  },
)

it.each([
  ['1.4.0', '1.5.0', '1.5.0', true, false, false],
  ['1.5.0', '1.4.0', '1.5.0', false, true, false],
  ['1.4.0', '1.5.0', '1.6.0', true, true, false],
  ['1.5.0', '1.5.0', '1.6.0', true, true, false],
  ['1.6.0', '1.5.0', '1.6.0', false, true, false],
  ['1.6.0', '1.6.0', '1.6.0', false, false, false],
  ['1.6.0', '1.4.0', '1.5.0', false, false, true],
  ['1.4.0', '1.10.0', '1.9.0', false, false, true],
])('plans desktop %s and box %s against target %s', (desktop, box, target, updateDesktop, updateBox, ahead) => {
  expect(planRelease(desktop, box, target)).toEqual({ desktop, box, target, updateDesktop, updateBox, ahead })
})

it('rejects a non-release or ambiguous version', () => {
  expect(() => planRelease('1.2.3-beta', '1.2.3', '1.2.3')).toThrow()
  expect(() => planRelease('1.2.3\n', '1.2.3', '1.2.3')).toThrow()
})

it('selects the Windows artifacts and rejects missing, duplicate or malformed entries', () => {
  const windows = ['installer', 'blockmap', 'update_metadata'].map(role => ({
    target: 'windows-x64', role, url: `https://example.test/releases/v1.2.3/${role}`, size: 10, sha256: 'a'.repeat(64),
  }))
  const mac = { ...windows[0], target: 'macos-arm64', url: 'https://example.test/releases/v1.2.3/mac' }
  const selected = selectWindowsArtifacts([mac, ...windows], '1.2.3')
  expect(selected.installer.url).toBe(windows[0]!.url)
  expect(() => selectWindowsArtifacts([mac, ...windows.slice(1)], '1.2.3')).toThrow('Missing Windows release artifact')
  expect(() => selectWindowsArtifacts([...windows, mac, mac], '1.2.3')).toThrow('Duplicate release artifact')
  expect(() => selectWindowsArtifacts([...windows, { ...mac, sha256: 'invalid' }], '1.2.3')).toThrow('Invalid release artifact')
  expect(() => selectWindowsArtifacts({ installer: windows[0] }, '1.2.3')).toThrow('Expected a release artifact list')
})

it('routes model discovery and chat through the versioned loopback gateway', async () => {
  const base = 'http://127.0.0.1:12345/app/1.2.3/v1'
  const destinations: string[] = []
  const send: typeof fetch = async (input, init) => {
    const request = new Request(input, init)
    destinations.push(request.url)
    if (request.url === `${base}/models`) return Response.json({ data: [{ id: 'server1::model' }] })
    return new Response('response')
  }
  const router = new QuantumBoxRouter(base, send)
  const result = await router.forTurn(undefined).fetch(`${base}/chat/completions`, {
    method: 'POST', body: JSON.stringify({ model: boxAutomaticRoute }),
  })
  expect(result.ok).toBe(true)
  expect(destinations).toEqual([`${base}/models`, `${base}/chat/completions`])
  expect(() => new QuantumBoxRouter('http://example.test:12345/app/1.2.3/v1')).toThrow()
})

it('rejects a cached installer that changes between download and handoff', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'clawbox-ota-test-'))
  const path = join(directory, 'installer.exe')
  try {
    await writeFile(path, 'verified')
    const expected = { size: 8, sha256: createHash('sha256').update('verified').digest('hex') }
    await expect(verifyInstallerFile(path, expected)).resolves.toBeUndefined()
    await writeFile(path, 'modified')
    await expect(verifyInstallerFile(path, expected)).rejects.toThrow('Windows installer failed the release integrity check')
  } finally {
    await unlink(path).catch(() => {})
    await rmdir(directory)
  }
})
