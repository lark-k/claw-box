import { randomUUID } from 'node:crypto'
import { appendFileSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, truncateSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const levels = ['trace', 'debug', 'info', 'warning', 'error', 'critical', 'off']
const maxBody = 256 * 1024
const legacyPrefix = '{"events":['
const envelopeBytes = Buffer.byteLength(legacyPrefix) + 2
const maxRecordBytes = maxBody - envelopeBytes
const segmentSize = 5 * 1024 * 1024
export const desktopQueueBytes = 4 * segmentSize
export const desktopQueueAge = 7 * 86400_000
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
const operations = new Set(['discover', 'pair-wired', 'pair-wireless', 'reconnect', 'disconnect', 'ota-start', 'ota-status',
  'models', 'verify-model', 'ssh-tunnel'])
const failureCodes = new Set(['TIMEOUT', 'TRANSPORT', 'CONNECTION_DROPPED', 'CONNECTION_REFUSED', 'STREAM_CLOSED',
  'SERVER', 'EMPTY_RESPONSE', 'HTTP_STATUS', 'INVALID_RESPONSE', 'EMPTY_CATALOG', 'AUTHENTICATION', 'HOST_KEY',
  'NO_ELIGIBLE_MODEL'])
const modelPhases = new Set(['catalog', 'response_headers', 'stream', 'route'])
const tunnelReasons = new Set(['TIMEOUT', 'CONNECTION_REFUSED', 'SOCKET_RESET', 'NETWORK_UNREACHABLE', 'SSH_PEER_CLOSED',
  'SSH_PROTOCOL_ERROR', 'SSH_SESSION_ERROR', 'SSH_ERROR', 'FORWARD_STOPPED', 'SSH_STATE_LOST', 'USER_DISCONNECT'])

export function modelDiagnosticAttributes(code: unknown, httpStatus: unknown, phase?: unknown) {
  const attributes: Record<string, string | number> = {}
  if (typeof code === 'string' && failureCodes.has(code)) attributes.code = code
  if (typeof httpStatus === 'number' && Number.isInteger(httpStatus) && httpStatus >= 100 && httpStatus <= 599)
    attributes.httpStatus = httpStatus
  if (typeof phase === 'string' && modelPhases.has(phase)) attributes.phase = phase
  return attributes
}
type Metadata = { pairingId?: string | undefined; operationId?: string | undefined }
type Status = { lastSuccess?: number; failure?: string; outage?: number; outageDrops?: number; dropped: number; pending?: number }
type RecordLine = { line: string; end: number }
export type BoxUploadCredential = { endpoint: string; token: string; serialNumber: string }

function read<T>(path: string): T | undefined {
  try { return JSON.parse(readFileSync(path, 'utf8')) as T } catch { return undefined }
}

function save(path: string, value: unknown) {
  writeFileSync(path + '.tmp', JSON.stringify(value), { mode: 0o600, flush: true })
  renameSync(path + '.tmp', path)
}

export class QuantumDiagnostics {
  private timer?: ReturnType<typeof setTimeout>
  private startupTimer?: ReturnType<typeof setTimeout>
  private startupAt: string | undefined
  private startupDeadline = 0
  private deadline = Infinity
  private busy = false
  private stopped = false
  private blocked = false
  private retryAt = 0
  private failures = 0
  private nextPoll = 0
  private policy = { level: 3, expiry: 0 }
  private status: Status
  private checkpoint: { file: string; offset: number } | undefined
  private active: string | undefined
  private pendingWrites = 0
  private queuedSinceSend = 0
  private bytesSinceSend = 0
  private lastStatusWrite = 0
  private readonly cancellation = new AbortController()
  private prefix = legacyPrefix

  constructor(private readonly dir: string, private readonly version: string, private endpoint?: string,
    private token?: string, private readonly send: typeof fetch = fetch,
    private readonly onRejected?: () => void, private readonly pruneAll?: () => void,
    private readonly onAccepted?: () => void) {
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    this.status = read<Status>(join(dir, 'status.json')) ?? { dropped: 0 }
    this.checkpoint = read(join(dir, 'checkpoint.json'))
    for (const file of this.files()) {
      const data = readFileSync(join(dir, file))
      if (data.length && data[data.length - 1] !== 10) truncateSync(join(dir, file), data.lastIndexOf(10) + 1)
    }
    this.schedule(1000 + Math.random() * 2000)
  }

  useBoxCredential(credential: BoxUploadCredential, desktopInstallationId: string) {
    this.prefix = JSON.stringify({ serialNumber: credential.serialNumber, desktopInstallationId }).slice(0, -1) + ',"events":['
    this.endpoint = credential.endpoint
    this.token = credential.token
    this.blocked = false
    this.retryAt = this.failures = this.nextPoll = 0
    this.schedule(0)
  }

  private files() {
    return readdirSync(this.dir).filter(name => /^\d{16}-[0-9a-f-]{36}\.jsonl$/.test(name)).sort()
  }

  private threshold() { return performance.now() < this.policy.expiry ? this.policy.level : 3 }

  captureStartup() {
    this.startupAt = new Date().toISOString()
    this.startupDeadline = performance.now() + 15_000
    this.startupTimer = setTimeout(() => { this.startupAt = undefined }, 15_000)
    this.startupTimer.unref()
  }

  record(event: string, severity: string, attributes: Record<string, string | number> = {}, ids: Metadata = {}) {
    if (this.stopped || this.threshold() > levels.indexOf(severity)) return
    this.enqueue(event, severity, attributes, ids, new Date().toISOString())
  }

  recordLifecycle(event: string, attributes: Record<string, string | number>, ids: Metadata, severity: 'info' | 'warning' = 'info') {
    // Capture lifecycle records before the first policy arrives. A current receiver policy still applies.
    if (this.stopped || (performance.now() < this.policy.expiry && this.policy.level > levels.indexOf(severity))) return
    this.enqueue(event, severity, attributes, ids, new Date().toISOString(), true)
  }

  private enqueue(event: string, severity: string, attributes: Record<string, string | number>, ids: Metadata, occurredAt: string,
    immediate = false) {
    if (!immediate && this.pendingWrites >= 512) {
      this.drop(1)
      return
    }
    const line = JSON.stringify({
      eventId: randomUUID(), occurredAt, version: this.version,
      severity, component: 'desktop.diagnostics', eventName: event, attributes,
      pairingId: uuid.test(ids.pairingId ?? '') ? ids.pairingId : undefined,
      operationId: uuid.test(ids.operationId ?? '') ? ids.operationId : undefined,
    }) + '\n'
    const bytes = Buffer.byteLength(line)
    if (bytes - 1 > maxRecordBytes) {
      this.drop(1)
      return
    }
    const persist = () => {
      if (this.stopped) return
      try {
        if (!this.active || statSync(join(this.dir, this.active)).size + bytes > segmentSize) {
          this.active = String(Date.now()).padStart(16, '0') + '-' + randomUUID() + '.jsonl'
        }
        appendFileSync(join(this.dir, this.active), line, { mode: 0o600, flush: immediate })
        ++this.queuedSinceSend
        this.bytesSinceSend += bytes
        this.prune()
        this.schedule(severity === 'error' || severity === 'critical'
          || this.queuedSinceSend >= 100 || this.bytesSinceSend >= maxBody - 1024 ? 0 : 30_000)
      } catch { this.fail('local_storage') }
    }
    if (immediate) persist()
    else {
      ++this.pendingWrites
      setImmediate(() => { --this.pendingWrites; persist() })
    }
  }

  companion(value: unknown) {
    if (typeof value !== 'object' || !value) return
    const { operation, outcome, pairingId, operationId, code, httpStatus, reason } = value as Record<string, unknown>
    if (typeof operation !== 'string' || !operations.has(operation) || !['ok', 'failed', 'timeout'].includes(String(outcome))) return
    const ids = { pairingId: typeof pairingId === 'string' ? pairingId : undefined,
      operationId: typeof operationId === 'string' ? operationId : undefined }
    const attrs = modelDiagnosticAttributes(code, httpStatus)
    if (operation === 'ssh-tunnel') {
      if (typeof reason === 'string' && tunnelReasons.has(reason)) attrs.reason = reason
      if (outcome === 'failed') this.recordLifecycle('desktop.tunnel.dropped', attrs, ids, 'warning')
      else if (outcome === 'ok' && reason === 'USER_DISCONNECT')
        this.recordLifecycle('desktop.tunnel.closed', attrs, ids)
      return
    }
    this.record(code === 'EMPTY_CATALOG' && operation === 'models' ? 'desktop.model.unavailable' : 'desktop.companion.operation',
      outcome === 'ok' ? 'info' : 'warning', { operation, outcome: String(outcome), ...attrs }, ids)
  }

  close() {
    this.stopped = true
    clearTimeout(this.timer)
    clearTimeout(this.startupTimer)
    this.cancellation.abort()
  }

  private prune() {
    if (this.pruneAll) {
      this.pruneAll()
      return
    }
    const files = this.segments()
    let total = files.reduce((sum, entry) => sum + entry.size, 0)
    for (const { file, size } of files) {
      if (total <= desktopQueueBytes && Date.now() - Number(file.slice(0, 16)) <= desktopQueueAge) break
      this.discardSegment(file)
      total -= size
    }
  }

  segments() {
    return this.files().map(file => ({ file, size: statSync(join(this.dir, file)).size }))
  }

  hasQueuedWrites() {
    return this.pendingWrites > 0 || this.files().length > 0
  }

  discardSegment(file: string) {
    const offset = this.checkpoint?.file === file ? this.checkpoint.offset : 0
    const path = join(this.dir, file)
    const dropped = readFileSync(path).subarray(offset).toString().split('\n').length - 1
    rmSync(path)
    if (this.active === file) this.active = undefined
    this.drop(dropped)
  }

  private batch() {
    const file = this.files()[0]
    const rows: RecordLine[] = []
    if (file) {
      const data = readFileSync(join(this.dir, file))
      let start = this.checkpoint?.file === file ? this.checkpoint.offset : 0
      const envelopeSize = Buffer.byteLength(this.prefix) + 2
      let size = envelopeSize
      for (let end = data.indexOf(10, start); end !== -1; end = data.indexOf(10, start)) {
        const length = end - start
        if (!rows.length && length + envelopeSize > maxBody) {
          start = end + 1
          this.ack(file, start)
          this.drop(1)
          continue
        }
        const addition = length + (rows.length ? 1 : 0)
        if (rows.length === 100 || size + addition > maxBody) break
        size += addition
        rows.push({ line: data.toString('utf8', start, end), end: end + 1 })
        start = end + 1
      }
      if (!rows.length && start >= data.length) this.ack(file, start)
    }
    return { file, rows }
  }

  private ack(file: string, offset: number) {
    if (!this.files().includes(file)) return
    const path = join(this.dir, file)
    const checkpoint = { file, offset }
    save(join(this.dir, 'checkpoint.json'), checkpoint)
    this.checkpoint = checkpoint
    if (offset >= statSync(path).size) {
      rmSync(path)
      if (this.active === file) this.active = undefined
    }
  }

  private drop(count: number) {
    this.status.dropped += count
    if (this.status.outage !== undefined) this.status.outageDrops = (this.status.outageDrops ?? 0) + count
    this.persistStatus()
  }

  private persistStatus(force = false) {
    if (!force && Date.now() - this.lastStatusWrite < 5000) return
    try {
      this.status.pending = this.files().reduce((sum, file) => {
        const offset = this.checkpoint?.file === file ? this.checkpoint.offset : 0
        return sum + readFileSync(join(this.dir, file)).subarray(offset).toString().split('\n').length - 1
      }, 0)
      save(join(this.dir, 'status.json'), this.status)
      this.lastStatusWrite = Date.now()
    } catch { /* Upload and capture stay optional if storage is unavailable. */ }
  }

  private fail(code: string, retryAfter = 0) {
    const first = this.status.outage === undefined
    this.status.outage ??= Date.now()
    this.status.failure = code
    this.persistStatus(first)
    const delay = Math.min(300_000, 1000 * 2 ** Math.min(++this.failures, 9))
    this.retryAt = performance.now() + Math.max(retryAfter, delay * (0.5 + Math.random() * 0.5))
  }

  private schedule(delay: number) {
    if (this.stopped || this.blocked || this.busy || !this.endpoint || !this.token) return
    const deadline = Math.max(performance.now() + delay, this.retryAt)
    if (deadline >= this.deadline) return
    clearTimeout(this.timer)
    this.deadline = deadline
    this.timer = setTimeout(() => { this.deadline = Infinity; void this.run() }, Math.max(0, deadline - performance.now()))
    this.timer.unref()
  }

  private async run() {
    this.busy = true
    this.queuedSinceSend = this.bytesSinceSend = 0
    let delay = 0
    try {
      this.prune()
      const { file, rows } = this.batch()
      if (this.threshold() !== 6 && file && rows.length) await this.deliver(file, rows)
      else if (performance.now() >= this.nextPoll) await this.deliver(undefined, [])
      if (!this.files().length || this.threshold() === 6) {
        const now = performance.now()
        delay = Math.max(0, Math.min(this.nextPoll, this.policy.expiry > now ? this.policy.expiry : Infinity) - now)
      }
    } catch { if (!this.stopped) this.fail('local_storage') }
    finally { this.busy = false; this.schedule(delay) }
  }

  private async deliver(file: string | undefined, rows: RecordLine[]): Promise<boolean> {
    if (this.stopped || this.blocked || !this.endpoint || !this.token || (rows.length && this.threshold() === 6)) return false
    let response: Response
    try {
      response = await this.send(this.endpoint, {
        method: 'POST', redirect: 'error', signal: AbortSignal.any([this.cancellation.signal, AbortSignal.timeout(15_000)]),
        headers: { Authorization: 'Bearer ' + this.token, 'Content-Type': 'application/json' },
        body: this.prefix + rows.map(row => row.line).join(',') + ']}',
      })
    } catch { if (!this.stopped) this.fail('network'); return false }
    let body: any
    if ((response.status === 200 || response.status === 400) && response.body) {
      const reader = response.body.getReader()
      let text = ''
      try {
        for (;;) {
          const { value, done } = await reader.read()
          if (done) break
          text += Buffer.from(value).toString('utf8')
          if (text.length > 4096) { await reader.cancel(); break }
        }
        body = JSON.parse(text)
      } catch { /* Status governs acknowledgement. */ }
    } else { void response.body?.cancel().catch(() => {}) }
    if (this.stopped) return false
    const status = response.status
    const last = rows.at(-1)
    if (status === 200) {
      this.onAccepted?.()
      const policy = body?.policy
      const level = levels.indexOf(policy?.minimumSeverity)
      const now = performance.now()
      this.nextPoll = now + 300_000
      if (level >= 0 && Number.isInteger(policy.validForSeconds) && Number.isInteger(policy.pollAfterSeconds)
        && policy.pollAfterSeconds > 0 && policy.validForSeconds >= policy.pollAfterSeconds && policy.validForSeconds <= 86400) {
        this.policy = { level, expiry: now + policy.validForSeconds * 1000 }
        this.nextPoll = now + policy.pollAfterSeconds * 1000
        if (this.startupAt !== undefined) {
          const occurredAt = this.startupAt
          this.startupAt = undefined
          clearTimeout(this.startupTimer)
          if (now < this.startupDeadline && level <= levels.indexOf('info')) {
            this.enqueue('desktop.started', 'info', {}, {}, occurredAt)
          }
        }
      }
      this.failures = this.retryAt = 0
      if (file && last) {
        this.ack(file, last.end)
        this.status.lastSuccess = Date.now()
        if (this.status.outage !== undefined) {
          this.record('diagnostics.upload_recovered', 'warning', {
            outageDurationMs: Math.max(0, Date.now() - this.status.outage), droppedEventCount: this.status.outageDrops ?? 0,
          })
          delete this.status.outage
          delete this.status.outageDrops
          delete this.status.failure
          this.persistStatus(true)
        } else this.persistStatus()
      }
      return true
    }
    if (file && last && (status === 400 || status === 413)) {
      const index = body?.eventIndex
      if (status === 400 && Number.isInteger(index) && index >= 0 && index < rows.length) {
        if (index > 0 && !await this.deliver(file, rows.slice(0, index))) return false
        this.ack(file, rows[index]!.end)
        this.drop(1)
        return index === rows.length - 1 || this.deliver(file, rows.slice(index + 1))
      }
      if (status === 413 && rows.length > 1) {
        const middle = Math.floor(rows.length / 2)
        return await this.deliver(file, rows.slice(0, middle)) && await this.deliver(file, rows.slice(middle))
      }
      this.ack(file, last.end)
      this.drop(rows.length)
      this.fail('http_' + status)
      return true
    }
    if (status === 401 || status === 403) {
      this.blocked = true
      this.onRejected?.()
    }
    const after = response.headers.get('retry-after')
    const wait = after && /^\d+$/.test(after) ? Number(after) * 1000 : Math.max(0, Date.parse(after ?? '') - Date.now()) || 0
    this.fail('http_' + status, Math.min(wait, 2147483647))
    return false
  }
}
