import { boxAutomaticRoute, boxServerOf, boxServers, orderedBoxModels, type BoxServer } from './box-routing-policy.ts'
import { randomUUID } from 'node:crypto'
import { createConnection } from 'node:net'

const rejected = new Set([404, 410, 429, 503])
const recoverableStreamFailures = new Set(['TIMEOUT', 'TRANSPORT', 'STREAM_CLOSED', 'SERVER', 'EMPTY_RESPONSE'])
const recoveryDelay = 30_000
const probeValidity = 300_000
const probeTool = 'quantum_route_check'
const probeImage = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAKElEQVR4nO3NsQ0AAAzCMP5/un0CNkuZ41wybXsHAAAAAAAAAAAAxR4yw/wuPL6QkAAAAABJRU5ErkJggg=='

function record(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' ? value as Record<string, unknown> : {}
}

async function readGatewayJson(response: Response): Promise<unknown> {
  const reader = response.body?.getReader()
  if (reader === undefined) return undefined
  const decoder = new TextDecoder()
  let text = ''
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) return JSON.parse(text + decoder.decode()) as unknown
      size += value.byteLength
      if (size > 1024 * 1024) throw new Error('Quantum Box response is too large')
      text += decoder.decode(value, { stream: true })
    }
  } catch (error) {
    void reader.cancel().catch(() => {})
    throw error
  } finally {
    reader.releaseLock()
  }
}

type Availability = { model?: string; retryAt: number }
type TurnRoute = { model?: string; stopped?: boolean; operationId?: string }

type DiagnosticDetails = { phase: 'catalog' | 'response_headers' | 'stream' | 'route'; code: string; httpStatus?: number | undefined }

function fetchFailure(error: unknown): string {
  const failure = record(error)
  const code = record(failure.cause).code ?? failure.code
  switch (code) {
    case 'ETIMEDOUT':
    case 'UND_ERR_CONNECT_TIMEOUT':
    case 'UND_ERR_HEADERS_TIMEOUT':
    case 'UND_ERR_BODY_TIMEOUT': return 'TIMEOUT'
    case 'ECONNREFUSED': return 'CONNECTION_REFUSED'
    case 'ECONNRESET':
    case 'EPIPE':
    case 'UND_ERR_SOCKET': return 'CONNECTION_DROPPED'
    default: return failure.name === 'TimeoutError' ? 'TIMEOUT' : 'TRANSPORT'
  }
}

function diagnostic(kind: 'selected' | 'fallback' | 'failure' | 'unavailable', operationId: string, port: number, details?: DiagnosticDetails) {
  const pipe = process.env.QUANTUM_DIAGNOSTICS_PIPE
  if (process.platform !== 'win32' || !pipe?.startsWith('\\\\.\\pipe\\quantum-diagnostics-')) return
  const client = createConnection(pipe, () => client.end(JSON.stringify({ kind, operationId, port, ...details })))
  client.setTimeout(1000, () => client.destroy())
  client.on('error', () => client.destroy())
  client.unref()
}

function unavailable(): Response {
  return Response.json({ error: { message: 'model_service_unavailable' } }, { status: 503 })
}

/** Routed requests share the turn's signal, so all tool continuations stay on the admitted model. */
export class QuantumBoxRouter {
  private readonly turns = new WeakMap<AbortSignal, TurnRoute>()
  private readonly unavailable = new Map<BoxServer, Availability>()
  private readonly verified = new Map<string, { model: string; expires: number }>()
  private readonly chatUrl: string
  private readonly port: number

  static supports(base: string): boolean {
    let url: URL
    try { url = new URL(base) } catch { return false }
    const versioned = /^\/app\/(0|[1-9][0-9]{0,7})(\.(0|[1-9][0-9]{0,7})){2}\/v1$/u.test(url.pathname)
    return url.protocol === 'http:' && url.hostname === '127.0.0.1' && url.port !== ''
      && (url.pathname === '/v1' || versioned) && !url.username && !url.password && !url.search && !url.hash
  }

  constructor(private readonly base: string, private readonly send: typeof fetch = fetch, private readonly now = Date.now) {
    if (!QuantumBoxRouter.supports(base)) throw new Error('Invalid Quantum Box tunnel')
    this.chatUrl = `${base}/chat/completions`
    this.port = Number(new URL(base).port)
  }

  private markUnavailable(model: string): void {
    const server = boxServerOf(model)
    if (server !== undefined) this.unavailable.set(server, { model, retryAt: this.now() + recoveryDelay })
  }

  private async catalog(headers: Headers, signal: AbortSignal): Promise<string[]> {
    const id = randomUUID()
    let response: Response | undefined
    let data: unknown
    try {
      response = await this.send(`${this.base}/models`, {
        headers: { Authorization: headers.get('authorization') ?? '', 'X-Quantum-Operation-Id': id },
        redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(8_000)]),
      })
      if (!response.ok) {
        void response.body?.cancel().catch(() => {})
        throw new Error(`Quantum Box model catalog unavailable (${response.status})`)
      }
      data = record(await readGatewayJson(response)).data
      if (!Array.isArray(data)) throw new SyntaxError('Invalid Quantum Box model catalog')
    } catch (error) {
      if (!signal.aborted) diagnostic('failure', id, this.port, {
        phase: 'catalog', code: response && !response.ok ? 'HTTP_STATUS' : error instanceof SyntaxError ? 'INVALID_RESPONSE' : fetchFailure(error),
        httpStatus: response && !response.ok ? response.status : undefined,
      })
      throw error
    }
    if (data.length === 0) diagnostic('unavailable', id, this.port, { phase: 'catalog', code: 'EMPTY_CATALOG' })
    const ids = data.map(item => record(item).id)
      .filter((id): id is string => typeof id === 'string' && id.length <= 290 && !/[\x00-\x1f\x7f]/u.test(id))
    const models = orderedBoxModels(ids)
    for (const server of boxServers) {
      if (!models.some(model => boxServerOf(model) === server) && !this.unavailable.has(server)) {
        this.unavailable.set(server, { retryAt: 0 })
      }
    }
    return models
  }

  private async probe(model: string, headers: Headers, signal: AbortSignal, image: boolean, tools: boolean): Promise<boolean> {
    const expected = image ? 'red' : 'ready'
    const question = tools ? 'Call quantum_route_check with the color of the image, or with ready when no image is attached.'
      : image ? 'Reply with just the color of the image in English.' : 'Reply with the word ready.'
    const content = image ? [{ type: 'text', text: question }, { type: 'image_url', image_url: { url: probeImage } }] : question
    try {
      const response = await this.send(this.chatUrl, {
        method: 'POST', redirect: 'error', signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]),
        headers: { Authorization: headers.get('authorization') ?? '', 'Content-Type': 'application/json' },
        body: JSON.stringify({
          model, messages: [{ role: 'user', content }], max_tokens: 96, temperature: 0,
          chat_template_kwargs: { enable_thinking: false, reasoning_effort: 'low' },
          ...(tools ? {
            tools: [{ type: 'function', function: {
              name: probeTool, description: 'Report the image color, or ready if no image is present.',
              parameters: { type: 'object', properties: { value: { type: 'string' } }, required: ['value'] },
            } }], tool_choice: { type: 'function', function: { name: probeTool } },
          } : {}),
        }),
      })
      if (!response.ok) {
        void response.body?.cancel().catch(() => {})
        return false
      }
      const choices = record(await readGatewayJson(response)).choices
      const message = record(record(Array.isArray(choices) ? choices[0] : undefined).message)
      if (!tools) return typeof message.content === 'string'
        && (image ? /\bred\b/i.test(message.content) : message.content.trim().length > 0)
      const calls = message.tool_calls
      if (!Array.isArray(calls)) return false
      return calls.some(call => {
        const action = record(record(call).function)
        if (action.name !== probeTool || typeof action.arguments !== 'string') return false
        const value = record(JSON.parse(action.arguments) as unknown).value
        return typeof value === 'string' && value.trim().toLowerCase() === expected
      })
    } catch {
      signal.throwIfAborted()
      return false
    }
  }

  private async usable(model: string, headers: Headers, signal: AbortSignal, image: boolean, tools: boolean): Promise<boolean> {
    const server = boxServerOf(model)!
    const failure = this.unavailable.get(server)
    if (failure?.model === model && failure.retryAt > this.now()) return false
    const capabilities = server !== 'server1' && (image || tools)
    const key = `${server}:${image}:${tools}`
    const prior = this.verified.get(key)
    const verify = capabilities && !(prior?.model === model && prior.expires > this.now())
    if (failure === undefined && !verify) return true
    if (!await this.probe(model, headers, signal, verify && image, verify && tools)) {
      if (failure !== undefined && this.unavailable.get(server) === failure) this.markUnavailable(model)
      return false
    }
    if (this.unavailable.get(server) !== failure) return false
    if (failure !== undefined) this.unavailable.delete(server)
    if (verify) this.verified.set(key, { model, expires: this.now() + probeValidity })
    return true
  }

  forTurn(signal: AbortSignal | undefined, automatic = true) {
    if (!automatic) return this.observeExplicit(signal)
    const turn = (signal === undefined ? undefined : this.turns.get(signal)) ?? {}
    if (signal !== undefined) this.turns.set(signal, turn)
    const fail = (code: string) => {
      if (turn.model !== undefined && !signal?.aborted && recoverableStreamFailures.has(code)) {
        if (!turn.stopped && turn.operationId) diagnostic('failure', turn.operationId, this.port, { phase: 'stream', code })
        this.markUnavailable(turn.model)
        turn.stopped = true
      }
    }
    const routedFetch: typeof fetch = async (input, init) => {
      const request = new Request(input, init)
      if (request.url !== this.chatUrl || request.method !== 'POST') throw new Error('Invalid Quantum Box request destination')
      if (turn.stopped) return unavailable()
      const body = record(await request.json() as unknown)
      if (body.model !== boxAutomaticRoute) throw new Error('Invalid Quantum Box automatic model')
      const headers = new Headers(request.headers)
      headers.delete('content-length')
      const image = Array.isArray(body.messages) && body.messages.some(message => {
        const parts = record(message).content
        return Array.isArray(parts) && parts.some(part => record(part).type === 'image_url')
      })
      const tools = Array.isArray(body.tools) && body.tools.length > 0 && body.tool_choice !== 'none'
      const send = async (model: string): Promise<Response> => {
        const operationId = randomUUID()
        turn.operationId = operationId
        headers.set('X-Quantum-Operation-Id', operationId)
        try {
          const response = await this.send(this.chatUrl, {
            method: 'POST', headers, signal: request.signal, redirect: 'error', body: JSON.stringify({ ...body, model }),
          })
          if (response.ok) {
            turn.model = model
            diagnostic('selected', operationId, this.port)
          } else {
            if (rejected.has(response.status) || response.status >= 500) this.markUnavailable(model)
            diagnostic(rejected.has(response.status) ? 'fallback' : 'failure', operationId, this.port,
              { phase: 'response_headers', code: 'HTTP_STATUS', httpStatus: response.status })
          }
          return response
        } catch (error) {
          if (!signal?.aborted) {
            this.markUnavailable(model)
            diagnostic('failure', operationId, this.port, { phase: 'response_headers', code: fetchFailure(error) })
          }
          turn.stopped = true
          throw error
        }
      }
      if (turn.model !== undefined) {
        const response = await send(turn.model)
        if (!response.ok) turn.stopped = true
        return response
      }

      let models = await this.catalog(headers, request.signal)
      let refreshed = false
      const attempted = new Set<BoxServer>()
      while (models.length > 0) {
        const model = models.shift()!
        const server = boxServerOf(model)!
        if (attempted.has(server) || !await this.usable(model, headers, request.signal, image, tools)) continue
        attempted.add(server)
        const response = await send(model)
        if (!rejected.has(response.status)) {
          if (!response.ok) turn.stopped = true
          return response
        }
        void response.body?.cancel().catch(() => {})
        if (!refreshed && (response.status === 404 || response.status === 410)) {
          refreshed = true
          models = await this.catalog(headers, request.signal)
          const replacement = models.find(id => boxServerOf(id) === server)
          if (replacement !== undefined && replacement !== model) attempted.delete(server)
        }
      }
      turn.stopped = true
      diagnostic('unavailable', turn.operationId ?? randomUUID(), this.port, { phase: 'route', code: 'NO_ELIGIBLE_MODEL' })
      return unavailable()
    }
    return { fetch: routedFetch, fail }
  }

  private observeExplicit(signal: AbortSignal | undefined) {
    let active: { id: string; signal: AbortSignal | null | undefined } | undefined
    const observedFetch: typeof fetch = async (input, init) => {
      const original = input instanceof Request ? input : undefined
      const url = original?.url ?? String(input)
      const method = init?.method ?? original?.method ?? 'GET'
      if (url !== this.chatUrl || method.toUpperCase() !== 'POST') return this.send(input, init)
      const operation = { id: randomUUID(), signal: init?.signal === undefined ? original?.signal ?? signal : init.signal }
      active = undefined
      const headers = new Headers(init?.headers ?? original?.headers)
      headers.set('X-Quantum-Operation-Id', operation.id)
      try {
        const response = await this.send(input, { ...init, headers })
        if (response.ok) active = operation
        diagnostic(response.ok ? 'selected' : 'failure', operation.id, this.port, response.ok ? undefined
          : { phase: 'response_headers', code: 'HTTP_STATUS', httpStatus: response.status })
        return response
      } catch (error) {
        if (!operation.signal?.aborted) diagnostic('failure', operation.id, this.port,
          { phase: 'response_headers', code: fetchFailure(error) })
        throw error
      }
    }
    return {
      fetch: observedFetch,
      fail: (code: string) => {
        if (!active || active.signal?.aborted || !recoverableStreamFailures.has(code)) return
        diagnostic('failure', active.id, this.port, { phase: 'stream', code })
        active = undefined
      },
    }
  }
}
