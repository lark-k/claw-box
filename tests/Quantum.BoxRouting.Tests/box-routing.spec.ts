import { afterEach, expect, it, vi } from 'vitest'
import LlmRuntime, { createUserMessage } from '@deepseek-ai/dsh-llm'
import { Context } from '@deepseek-ai/cordis'
import { QuantumBoxRouter } from '../src/box-routing.ts'
import { boxAutomaticRoute } from '../src/box-routing-policy.ts'
import { PiAiAdapter } from '../src/adapter.ts'
import { resolveProfiles } from '../src/config.ts'
import { closeMockServers, mockServer, textEvents } from './mock-server.ts'
import { memoryAuth } from './auth-double.ts'
import { assemble } from './assemble.ts'

afterEach(closeMockServers)

const base = 'http://127.0.0.1:12345/v1'
const primary = 'server1::GLM-5.3-Flash'
const backup = 'server2::Qwen3.5-35B-A3B-256K'
const last = 'server3::Qwen3.8-27B'
const normal = { messages: [{ role: 'user', content: 'user input' }] }

function fixture(ids = [last, backup, primary]) {
  let list = ids
  let time = 0
  const queue: Array<(body: Record<string, unknown>) => Response> = []
  const requests: Array<Record<string, unknown>> = []
  const send: typeof fetch = vi.fn(async (input, init) => {
    const request = new Request(input, init)
    expect(request.headers.get('authorization')).toBe('Bearer paired')
    if (request.url === `${base}/models`) return Response.json({ data: list.map(id => ({ id })) })
    expect(request.url).toBe(`${base}/chat/completions`)
    const body = await request.json() as Record<string, unknown>
    requests.push(body)
    const handler = queue.shift()
    return handler?.(body) ?? new Response('response', { status: 200 })
  })
  const router = new QuantumBoxRouter(base, send, () => time)
  const submit = (signal = new AbortController().signal, payload: object = normal) => router.forTurn(signal).fetch(`${base}/chat/completions`, {
    method: 'POST', headers: { Authorization: 'Bearer paired' }, body: JSON.stringify({ model: boxAutomaticRoute, stream: true, ...payload }),
  })
  const models = () => requests.map(request => request.model)
  const respond = (status = 200) => queue.push(() => new Response(null, { status }))
  const advance = (ms: number) => { time += ms }
  const catalog = (models: string[]) => { list = models }
  const ready = () => queue.push(() => Response.json({ choices: [{ message: { content: 'ready' } }] }))
  return { router, send, submit, requests, models, respond, advance, catalog, queue, ready }
}

it('prefers the 5090 over models with higher ranking names and pins successful turns', async () => {
  const { submit, models, catalog } = fixture()
  const turn = new AbortController().signal
  await submit(turn)
  catalog([backup, last, 'server1::new-model'])
  await submit(turn)
  await submit()
  expect(models()).toEqual([primary, primary, 'server1::new-model'])
})

it('attempts each server once after explicit rejections before the turn starts', async () => {
  const { submit, models, respond } = fixture()
  respond(429)
  respond(503)
  respond()
  expect((await submit()).status).toBe(200)
  expect(models()).toEqual([primary, backup, last])
})

it('refreshes a stale model ID before sending the first request to P40', async () => {
  const { submit, models, queue, catalog, ready } = fixture()
  queue.push(() => {
    catalog([backup, last, 'server1::replacement'])
    return new Response(null, { status: 404 })
  })
  ready()
  expect((await submit()).status).toBe(200)
  expect(models()).toEqual([primary, 'server1::replacement', 'server1::replacement'])
})

it('ends ambiguous requests and uses a backup until a fresh probe confirms recovery', async () => {
  const { submit, models, respond, advance, ready } = fixture()
  const turn = new AbortController().signal
  respond(502)
  expect((await submit(turn)).status).toBe(502)
  expect((await submit(turn)).status).toBe(503)
  expect(models()).toEqual([primary])
  await submit()
  advance(30_001)
  ready()
  await submit()
  expect(models()).toEqual([primary, backup, primary, primary])
})

it('failed continuation and failed stream never send the same turn to a backup', async () => {
  const { router, submit, models, respond } = fixture()
  const turn = new AbortController().signal
  await submit(turn)
  respond(503)
  expect((await submit(turn)).status).toBe(503)
  expect(models()).toEqual([primary, primary])
  const next = new AbortController().signal
  await submit(next)
  router.forTurn(next).fail('STREAM_CLOSED')
  expect((await submit(next)).status).toBe(503)
  await submit()
  expect(models()).toEqual([primary, primary, backup, last])
})

it('qualifies P40 with a synthetic image and tool before forwarding user data', async () => {
  const { submit, models, respond, requests, queue } = fixture()
  respond(503)
  queue.push(() => Response.json({ choices: [{ message: { content: 'red' } }] }))
  queue.push(() => Response.json({ choices: [{ message: { tool_calls: [{ function: { name: 'quantum_route_check', arguments: '{"value":"red"}' } }] } }] }))
  const payload = {
    messages: [{ role: 'user', content: [{ type: 'text', text: 'private user input' }, { type: 'image_url', image_url: { url: 'data:image/png;base64,private' } }] }],
    tools: [{ type: 'function', function: { name: 'private_tool' } }],
  }
  expect((await submit(undefined, payload)).status).toBe(200)
  expect(models()).toEqual([primary, backup, last, last])
  for (const probe of requests.slice(1, 3)) {
    expect(JSON.stringify(probe)).not.toContain('private')
    expect(JSON.stringify(probe)).toContain('quantum_route_check')
  }
  expect(requests[3]?.messages).toEqual(payload.messages)
})

it('keeps non-retryable client errors on their original route', async () => {
  const { submit, models, respond } = fixture()
  respond(400)
  expect((await submit()).status).toBe(400)
  expect(models()).toEqual([primary])
})

it('rejects cross-origin exchanges and does not send to an empty catalog', async () => {
  const { router, submit, models } = fixture([])
  await expect(router.forTurn(undefined).fetch('http://127.0.0.1:12346/v1/chat/completions', { method: 'POST' })).rejects.toThrow('destination')
  expect((await submit()).status).toBe(503)
  expect(models()).toEqual([])
})

it('dispatches the hidden desktop model through the real streaming adapter', async () => {
  const server = await mockServer([
    { body: JSON.stringify({ data: [backup, primary].map(id => ({ id })) }) },
    { status: 429, body: '{"error":{"message":"model_service_error"}}' },
    { events: textEvents },
    { events: textEvents },
  ])
  const context = new Context()
  await context.plugin(LlmRuntime)
  const provider = 'quantum-box-device'
  context.llm.registerAdapter([provider], new PiAiAdapter({
    profiles: () => resolveProfiles({ [provider]: {
      api: 'openai-completions', baseURL: `${server.url}/v1`, models: [{ id: boxAutomaticRoute }],
    } }),
    resolveApiKey: async () => 'paired',
    auth: memoryAuth(),
  }))
  const signal = new AbortController().signal
  const request = { provider, model: boxAutomaticRoute, signal, messages: [createUserMessage({
    content: [{ type: 'text', text: 'hello' }], source: { kind: 'user' },
  })] }
  expect((await assemble(context, request)).finish.kind).toBe('stop')
  expect((await assemble(context, request)).finish.kind).toBe('stop')
  expect(server.paths).toEqual(['/v1/models', '/v1/chat/completions', '/v1/chat/completions', '/v1/chat/completions'])
  expect(server.requests.slice(1)).toEqual([primary, backup, backup].map(model => expect.objectContaining({ model })))
  expect(server.headers.map(headers => headers.authorization)).toEqual(Array(4).fill('Bearer paired'))
})
