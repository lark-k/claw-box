import { app, safeStorage } from 'electron'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, rmSync, writeFileSync, renameSync } from 'node:fs'
import { createServer } from 'node:net'
import { join } from 'node:path'
import { QuantumDiagnostics } from './quantum-diagnostics.ts'

function read(path: string) {
  try { return JSON.parse(readFileSync(path, 'utf8')) } catch { return undefined }
}

function endpoint(value: unknown) {
  if (typeof value !== 'string') return undefined
  try {
    const url = new URL(value)
    if (url.protocol === 'https:' && !url.username && !url.password && !url.hash && !url.search
      && url.pathname === '/api/v1/diagnostics/logs') return url.href
  } catch { /* Managed configuration may be incomplete. */ }
  return undefined
}

export function startDesktopDiagnostics() {
  const root = join(app.getPath('userData'), 'diagnostics')
  const spool = join(root, 'spool')
  const configuration = join(root, 'configuration.json')
  const provisioning = join(root, 'provision.json')
  let worker: QuantumDiagnostics | undefined
  let applied = ''
  let startupScheduled = false
  let pairing: { port: number; id: string } | undefined
  const pipe = process.platform === 'win32' ? '\\\\.\\pipe\\quantum-diagnostics-' + randomUUID() : undefined
  const server = pipe && createServer(socket => {
    let message = ''
    socket.setTimeout(1000, () => socket.destroy())
    socket.setEncoding('utf8')
    socket.on('error', () => {})
    socket.on('data', (chunk: string) => {
      message += chunk
      if (message.length > 512) socket.destroy()
    })
    socket.on('end', () => {
      try {
        const { kind, operationId, port } = JSON.parse(message)
        const names = { selected: 'desktop.model.selected', fallback: 'desktop.model.fallback', failure: 'desktop.model.stream_failed' }
        if (kind !== 'selected' && kind !== 'fallback' && kind !== 'failure') return
        if (!Number.isInteger(port) || port < 1 || port > 65535 || typeof operationId !== 'string') return
        worker?.record(names[kind as keyof typeof names], kind === 'failure' ? 'error' : kind === 'fallback' ? 'warning' : 'info',
          {}, { operationId, ...(pairing && pairing.port === port ? { pairingId: pairing.id } : {}) })
      } catch { /* Ignore malformed records. */ }
    })
  })
  if (server && pipe) {
    server.maxConnections = 16
    server.on('error', () => {})
    server.listen(pipe)
    server.unref()
  }
  const refresh = () => {
    try {
      const provision = read(provisioning)
      if (provision && safeStorage.isEncryptionAvailable()) {
        const url = endpoint(provision.endpoint)
        const validId = typeof provision.sourceId === 'string'
          && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(provision.sourceId)
        if (validId && url && typeof provision.token === 'string' && /^[A-Za-z0-9._~+/-]{16,512}={0,2}$/.test(provision.token)) {
          mkdirSync(root, { recursive: true, mode: 0o700 })
          writeFileSync(configuration + '.tmp', JSON.stringify({
            sourceId: provision.sourceId, endpoint: url, token: safeStorage.encryptString(provision.token).toString('base64'),
          }), { mode: 0o600, flush: true })
          renameSync(configuration + '.tmp', configuration)
          rmSync(provisioning)
        }
      }
      const config = read(configuration)
      const disabled = read(join(root, 'admin.json'))?.enabled === false
      const fingerprint = JSON.stringify([disabled, config])
      if (fingerprint === applied) return
      worker?.close()
      worker = undefined
      if (disabled) rmSync(spool, { recursive: true, force: true })
      else if (endpoint(config?.endpoint) && typeof config?.token === 'string' && safeStorage.isEncryptionAvailable()) {
        const token = safeStorage.decryptString(Buffer.from(config.token, 'base64'))
        worker = new QuantumDiagnostics(spool, app.getVersion(), config.endpoint, token)
        if (!startupScheduled) {
          worker.captureStartup()
          startupScheduled = true
        }
      }
      applied = fingerprint
    } catch { /* An unavailable diagnostics configuration never blocks startup. */ }
  }
  refresh()
  const timer = setInterval(refresh, 5000)
  timer.unref()
  return {
    pipe,
    connection: (value: unknown) => {
      if (typeof value !== 'object' || !value || !('connected' in value)) return
      const result = value as Record<string, unknown>
      pairing = result.connected === true && typeof result.localPort === 'number' && typeof result.pairingId === 'string'
        ? { port: result.localPort, id: result.pairingId } : undefined
    },
    companion: (value: unknown) => worker?.companion(value),
    updateFailed: () => worker?.record('desktop.update.failed', 'warning'),
    close: () => { clearInterval(timer); worker?.close(); if (server && server.listening) server.close() },
  }
}
