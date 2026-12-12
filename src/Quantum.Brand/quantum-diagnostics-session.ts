import { createHash, randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { desktopQueueAge, desktopQueueBytes, QuantumDiagnostics, type BoxUploadCredential } from './quantum-diagnostics.ts'
import { providerRegistrationAttributes } from './quantum-provider-registration.ts'

const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const boxKey = /^[a-f0-9]{64}$/
const tokenFormat = /^[A-Za-z0-9._~+/-]{16,512}={0,2}$/
type Connection = { port: number; key: string; gatewayToken: string; id: string | undefined }
type Selection = { first?: string; last?: string }
type StoredDestination = { endpoint: string; token: string; serialNumber?: string }
type Secrets = { encrypt: (token: string) => string; decrypt: (token: string) => string }

function read(path: string) {
  try { return JSON.parse(readFileSync(path, 'utf8')) } catch { return undefined }
}

function save(path: string, value: unknown) {
  writeFileSync(path + '.tmp', JSON.stringify(value), { mode: 0o600, flush: true })
  renameSync(path + '.tmp', path)
}

function uploadEndpoint(value: unknown) {
  if (typeof value !== 'string' || /[\s?#]/.test(value)) return undefined
  try {
    const url = new URL(value)
    if ((url.protocol === 'http:' || url.protocol === 'https:') && !url.username && !url.password && url.port !== '0'
      && url.pathname === '/api/v1/diagnostics/logs') return url.href
  } catch { /* A box may be waiting for provisioning. */ }
  return undefined
}

function credential(value: unknown): BoxUploadCredential | undefined {
  if (typeof value !== 'object' || value === null) return undefined
  const { endpoint, serialNumber, token } = value as Record<string, unknown>
  const url = uploadEndpoint(endpoint)
  if (!url || typeof serialNumber !== 'string' || !serialNumber || serialNumber !== serialNumber.trim()
    || Buffer.byteLength(serialNumber) > 128 || /[\p{C}\p{Z}]/u.test(serialNumber.replaceAll(' ', ''))
    || typeof token !== 'string' || !tokenFormat.test(token)) return undefined
  return { endpoint: url, serialNumber, token }
}

export class DesktopDiagnosticsSession {
  private readonly workers = new Map<string, QuantumDiagnostics>()
  private readonly usable = new Set<string>()
  private readonly spool: string
  private readonly cache: string
  private selection: Selection = {}
  private connection: Connection | undefined
  // The renderer serializes provider writes. Keep the attempt's destination even if the tunnel closes.
  private providerAttempt?: { operationId: string; key: string; pairingId: string | undefined } | undefined
  private request: Connection | undefined
  private retryAt = 0
  private failures = 0
  private installationId?: string
  private startupScheduled = false
  private closed = false
  private legacyConfig = ''

  constructor(private readonly root: string, private readonly version: string, private readonly secrets: Secrets,
    private readonly fetchCredential: (connection: Connection) => Promise<unknown>,
    private readonly send: typeof fetch = fetch) {
    this.spool = join(root, 'spool')
    this.cache = join(root, 'box-credentials')
    const saved = read(join(root, 'box-selection.json'))
    if (typeof saved?.first === 'string' && boxKey.test(saved.first)
      && typeof saved.last === 'string' && boxKey.test(saved.last)) this.selection = saved as Selection
  }

  private directory(key: string) {
    return key === 'legacy' ? this.spool : join(this.spool, key === this.selection.first ? 'unassigned' : key)
  }

  private prune = () => {
    const files = [...new Set(this.workers.values())].flatMap(
      worker => worker.segments().map(segment => ({ worker, ...segment })),
    ).sort((left, right) => left.file.localeCompare(right.file))
    let total = files.reduce((size, item) => size + item.size, 0)
    for (const { worker, file, size } of files) {
      if (total <= desktopQueueBytes && Date.now() - Number(file.slice(0, 16)) <= desktopQueueAge) break
      worker.discardSegment(file)
      total -= size
    }
  }

  private backoff() {
    this.retryAt = performance.now() + Math.min(300_000, 5000 * 2 ** Math.min(this.failures++, 6))
  }

  private worker(key: string) {
    const existing = this.workers.get(key)
    if (existing) return existing
    // The initial queue keeps its live worker when the first box adopts it.
    const owner = (): string => this.selection.first && this.workers.get(this.selection.first) === worker
      ? this.selection.first : key
    const worker: QuantumDiagnostics = new QuantumDiagnostics(this.directory(key), this.version, undefined, undefined, this.send, () => {
      const box = owner()
      this.usable.delete(box)
      try { rmSync(join(this.cache, box + '.json'), { force: true }) } catch { /* Retry even if disk is unavailable. */ }
      if (this.connection?.key === box) this.backoff()
    }, this.prune, () => {
      if (this.connection?.key === owner()) this.retryAt = this.failures = 0
    })
    this.workers.set(key, worker)
    if (boxKey.test(key)) {
      try {
        const stored = read(join(this.cache, key + '.json')) as StoredDestination | undefined
        const cached = stored && credential({ ...stored, token: this.secrets.decrypt(stored.token) })
        if (cached && this.installationId) {
          worker.useBoxCredential(cached, this.installationId)
          this.usable.add(key)
        }
      } catch { /* The cache can be fetched again on reconnect. */ }
    }
    return worker
  }

  private installId() {
    if (this.installationId) return
    const path = join(this.root, 'source-id')
    if (!existsSync(path)) {
      const legacy = read(join(this.root, 'configuration.json'))?.sourceId
      writeFileSync(path, typeof legacy === 'string' && uuid.test(legacy) ? legacy : randomUUID(),
        { mode: 0o600, flag: 'wx', flush: true })
    }
    const id = readFileSync(path, 'ascii').trim()
    if (!uuid.test(id)) throw new Error('Invalid desktop log identity')
    this.installationId = id.toLowerCase()
  }

  private drainLegacy() {
    const queued = readdirSync(this.spool).some(name => /^\d{16}-[0-9a-f-]{36}\.jsonl$/.test(name))
    if (queued) this.worker('legacy')
    else {
      this.workers.get('legacy')?.close()
      this.workers.delete('legacy')
      this.legacyConfig = ''
    }
    const configPath = join(this.root, 'configuration.json')
    const provisionPath = join(this.root, 'provision.json')
    const staged = read(provisionPath)
    const stagedEndpoint = uploadEndpoint(staged?.endpoint)
    if (stagedEndpoint && typeof staged?.token === 'string' && tokenFormat.test(staged.token)
      && typeof staged.sourceId === 'string' && uuid.test(staged.sourceId)) {
      save(configPath, { sourceId: staged.sourceId, endpoint: stagedEndpoint, token: this.secrets.encrypt(staged.token) })
      rmSync(provisionPath, { force: true })
    }
    if (!queued) return
    const config = read(configPath)
    const endpoint = uploadEndpoint(config?.endpoint)
    const fingerprint = JSON.stringify(config)
    if (!endpoint || typeof config?.token !== 'string' || fingerprint === this.legacyConfig) return
    const token = this.secrets.decrypt(config.token)
    if (!tokenFormat.test(token)) return
    this.workers.get('legacy')?.close()
    this.workers.set('legacy', new QuantumDiagnostics(this.spool, this.version, endpoint, token, this.send,
      undefined, this.prune))
    this.legacyConfig = fingerprint
  }

  private retrieve(connection: Connection) {
    if (this.request === connection || this.usable.has(connection.key) || performance.now() < this.retryAt) return
    this.request = connection
    void this.fetchCredential(connection).then(value => {
      if (this.connection !== connection || this.closed || !this.installationId || this.disabled()) return
      const received = credential(value)
      if (!received) throw new Error('Invalid box log credential')
      const token = this.secrets.encrypt(received.token)
      mkdirSync(this.cache, { recursive: true, mode: 0o700 })
      save(join(this.cache, connection.key + '.json'), { ...received, token })
      this.worker(connection.key).useBoxCredential(received, this.installationId)
      this.usable.add(connection.key)
      this.retryAt = 0
    }).catch(() => {
      if (this.connection === connection) this.backoff()
    }).finally(() => {
      if (this.request === connection) this.request = undefined
    })
  }

  private disabled() { return read(join(this.root, 'admin.json'))?.enabled === false }

  refresh() {
    if (this.closed) return
    try {
      if (this.disabled()) {
        this.stopWorkers()
        rmSync(this.spool, { recursive: true, force: true })
        return
      }
      mkdirSync(this.spool, { recursive: true, mode: 0o700 })
      this.installId()
      const connection = this.connection
      if (connection && connection.key !== this.selection.last) {
        const selection = { first: this.selection.first ?? connection.key, last: connection.key }
        save(join(this.root, 'box-selection.json'), selection)
        if (!this.selection.first) {
          const waiting = this.workers.get('unassigned')
          if (waiting) this.workers.set(connection.key, waiting)
          this.workers.delete('unassigned')
        }
        this.selection = selection
      }
      const active = this.selection.last ?? 'unassigned'
      const worker = this.worker(active)
      if (!this.startupScheduled) {
        worker.captureStartup()
        this.startupScheduled = true
      }
      if (this.selection.first && this.selection.first !== active && this.queued(this.selection.first))
        this.worker(this.selection.first)
      for (const dir of readdirSync(this.spool, { withFileTypes: true })) {
        if (dir.isDirectory() && boxKey.test(dir.name) && dir.name !== active && this.queued(dir.name))
          this.worker(dir.name)
      }
      try { this.drainLegacy() } catch { /* A legacy credential failure is independent of box uploads. */ }
      this.prune()
      for (const [key, queued] of this.workers) {
        if (key === active || queued.hasQueuedWrites()) continue
        queued.close()
        this.workers.delete(key)
        this.usable.delete(key)
      }
      if (connection) this.retrieve(connection)
    } catch { /* Diagnostics never block model access or pairing. */ }
  }

  connected(value: unknown) {
    if (typeof value !== 'object' || value === null || !('connected' in value)) return
    const result = value as Record<string, unknown>
    const { boxIdentity, localPort, token, pairingId } = result
    let next: Connection | undefined
    if (result.connected === true && typeof boxIdentity === 'string' && boxIdentity.length > 0 && boxIdentity.length <= 128
      && typeof localPort === 'number' && Number.isInteger(localPort) && localPort > 0 && localPort <= 65535
      && typeof token === 'string' && tokenFormat.test(token)) {
      next = { key: createHash('sha256').update(boxIdentity).digest('hex'), port: localPort, gatewayToken: token,
        id: typeof pairingId === 'string' ? pairingId : undefined }
    }
    const previous = this.connection
    const newTunnel = next !== undefined && (previous?.key !== next.key || previous?.port !== next.port)
    if (newTunnel && previous) this.current()?.recordLifecycle('desktop.tunnel.closed',
      { reason: 'REPLACED' }, { pairingId: previous.id })
    if (this.connection?.key !== next?.key || this.connection?.port !== next?.port
      || this.connection?.gatewayToken !== next?.gatewayToken || this.connection?.id !== next?.id) {
      this.connection = next
      this.retryAt = this.failures = 0
    }
    this.refresh()
    if (newTunnel && next) this.current()?.recordLifecycle('desktop.tunnel.connected', {}, { pairingId: next.id })
  }

  current() { return this.workers.get(this.selection.last ?? 'unassigned') }
  pairing() { return this.connection }

  providerRegistration(value: unknown) {
    if (this.closed || typeof value !== 'object' || value === null) return
    const { phase, code, reason, operationId, pairingId, port } = value as Record<string, unknown>
    if (typeof operationId !== 'string' || !uuid.test(operationId)) return
    if (phase === 'started') {
      const connection = this.connection
      if (connection && port === connection.port && pairingId === connection.id && this.workers.has(connection.key)) {
        this.providerAttempt = { operationId, key: connection.key, pairingId: connection.id }
      }
      return
    }
    const attempt = this.providerAttempt
    if (phase !== 'finished' || attempt?.operationId !== operationId) return
    this.providerAttempt = undefined
    const attributes = providerRegistrationAttributes(code, reason)
    if (!attributes || this.disabled()) return
    this.worker(attempt.key).record('desktop.model.registration_failed', 'warning', attributes,
      { operationId, pairingId: attempt.pairingId })
  }

  private queued(key: string) {
    const path = this.directory(key)
    return existsSync(path) && readdirSync(path).some(name => name.endsWith('.jsonl'))
  }

  private stopWorkers() {
    this.providerAttempt = undefined
    for (const worker of this.workers.values()) worker.close()
    this.workers.clear()
    this.usable.clear()
    this.legacyConfig = ''
  }

  close() {
    this.closed = true
    this.stopWorkers()
  }

  shutdown() {
    this.current()?.recordLifecycle('desktop.shutdown', {
      reason: 'APP_QUIT', activeTunnel: this.connection ? 1 : 0,
    }, { pairingId: this.connection?.id })
    this.close()
  }
}
