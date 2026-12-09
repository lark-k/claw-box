import { app, safeStorage } from 'electron'
import { randomUUID } from 'node:crypto'
import { get } from 'node:http'
import { createServer } from 'node:net'
import { join } from 'node:path'
import { DesktopDiagnosticsSession } from './quantum-diagnostics-session.ts'

function requestCredential(port: number, token: string, release?: string): Promise<unknown> {
  const prefix = release && /^(0|[1-9]\d{0,7})(\.(0|[1-9]\d{0,7})){2}$/.test(release) ? '/app/' + release : ''
  return new Promise((resolve, reject) => {
    const request = get({
      hostname: '127.0.0.1', port, path: prefix + '/v1/diagnostics/credentials',
      headers: { Authorization: 'Bearer ' + token }, signal: AbortSignal.timeout(5000),
    }, response => {
      if (response.statusCode !== 200) {
        response.destroy()
        reject(new Error('Box log credentials are unavailable'))
        return
      }
      let bytes = 0
      const chunks: Buffer[] = []
      response.on('data', (chunk: Buffer) => {
        bytes += chunk.length
        if (bytes > 4096) {
          response.destroy()
          reject(new Error('Box log credential response is too large'))
        } else chunks.push(chunk)
      })
      response.on('end', () => {
        try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8'))) }
        catch { reject(new Error('Invalid box log credential response')) }
      })
      response.on('error', reject)
    })
    request.on('error', reject)
  })
}

export function startDesktopDiagnostics(otaRelease?: string) {
  const root = join(app.getPath('userData'), 'diagnostics')
  const session = new DesktopDiagnosticsSession(root, app.getVersion(), {
    encrypt: value => safeStorage.encryptString(value).toString('base64'),
    decrypt: value => safeStorage.decryptString(Buffer.from(value, 'base64')),
  }, connection => requestCredential(connection.port, connection.gatewayToken, otaRelease))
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
        const pairing = session.pairing()
        if (!pairing || pairing.port !== port) return
        session.current()?.record(names[kind as keyof typeof names], kind === 'failure' ? 'error' : kind === 'fallback' ? 'warning' : 'info',
          {}, { operationId, ...(pairing.id ? { pairingId: pairing.id } : {}) })
      } catch { /* Ignore malformed records. */ }
    })
  })
  if (server && pipe) {
    server.maxConnections = 16
    server.on('error', () => {})
    server.listen(pipe)
    server.unref()
  }
  session.refresh()
  const timer = setInterval(() => session.refresh(), 5000)
  timer.unref()
  return {
    pipe,
    connection: (value: unknown) => session.connected(value),
    companion: (value: unknown) => {
      const pairing = session.pairing()
      if (pairing?.id && typeof value === 'object' && value && 'pairingId' in value
        && typeof value.pairingId === 'string' && value.pairingId !== pairing.id) return
      session.current()?.companion(value)
    },
    updateFailed: () => session.current()?.record('desktop.update.failed', 'warning'),
    close: () => { clearInterval(timer); session.close(); if (server && server.listening) server.close() },
  }
}
