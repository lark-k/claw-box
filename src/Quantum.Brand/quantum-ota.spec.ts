import { expect, it, vi } from 'vitest'
import { createHash, X509Certificate } from 'node:crypto'
import { mkdtemp, rmdir, unlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { rootCertificates } from 'node:tls'
import { planRelease, verifyInstallerFile, verifyWindowsPublisher } from '../src/quantum-ota.ts'
import { QuantumBoxRouter } from '../../../packages/llm/llm-pi-ai/src/box-routing.ts'
import { boxAutomaticRoute } from '../../../packages/llm/llm-pi-ai/src/box-routing-policy.ts'

vi.mock('electron', () => ({ app: {}, dialog: {} }))
vi.mock('electron-updater', () => ({ default: {} }))
const { runPowerShell } = vi.hoisted(() => ({ runPowerShell: vi.fn() }))
vi.mock('node:child_process', () => ({ execFile: runPowerShell }))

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

it('requires the trust check to run and pins the returned certificate publisher', async () => {
  const certificate = rootCertificates.map(pem => new X509Certificate(pem)).find(cert =>
    ['CN', 'O', 'C'].every(key => typeof cert.toLegacyObject().subject[key] === 'string'))
  if (certificate === undefined) throw new Error('Node trust store has no certificate with publisher attributes')
  const subject = certificate.toLegacyObject().subject
  const publisher = ['CN', 'O', 'C'].map(key =>
    `${key}=${(subject[key] as string).replace(/[\\",;+\x00-\x20]/gu, char => '\\' + char.charCodeAt(0).toString(16).padStart(2, '0'))}`).join(',')
  vi.stubEnv('SystemRoot', 'C:/Windows')
  try {
    runPowerShell.mockImplementationOnce((_path, _args, _options, callback) => callback(new Error('trust engine unavailable')))
    await expect(verifyWindowsPublisher([publisher], 'installer.exe')).rejects.toThrow('trust engine unavailable')
    runPowerShell.mockImplementation((_path, _args, _options, callback) => callback(null, { stdout: certificate.raw.toString('base64') }))
    await expect(verifyWindowsPublisher(['CN=Different'], 'installer.exe')).resolves.toBe('Windows installer publisher does not match')
    await expect(verifyWindowsPublisher([publisher], 'installer.exe')).resolves.toBeNull()
  } finally {
    runPowerShell.mockReset()
    vi.unstubAllEnvs()
  }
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
