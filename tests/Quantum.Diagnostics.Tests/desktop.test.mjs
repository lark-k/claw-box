import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { test } from 'node:test'
import { QuantumDiagnostics } from '../../src/Quantum.Brand/quantum-diagnostics.ts'
import { QuantumBoxRouter } from '../../src/Quantum.Brand/box-routing.ts'
import { boxAutomaticRoute } from '../../src/Quantum.Brand/box-routing-policy.ts'

async function until(predicate) {
  for (let check = 0; check < 250; ++check) {
    if (await predicate()) return
    await delay(20)
  }
  throw new Error('Timed out waiting for diagnostics')
}

test('desktop replays stable IDs after a lost response and acknowledges the spool', async () => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-test-'))
  const batches = []
  const stored = new Map()
  const endpoint = 'https://diagnostics.example/api/v1/diagnostics/logs'
  const receiver = createServer(async (request, response) => {
    if (request.url !== '/api/v1/diagnostics/logs' || request.headers.authorization !== 'Bearer diagnostics-fixture') {
      response.writeHead(401).end()
      return
    }
    const chunks = []
    for await (const chunk of request) chunks.push(chunk)
    const { events } = JSON.parse(Buffer.concat(chunks))
    if (events.length) {
      batches.push(events)
      for (const event of events) stored.set(event.eventId, event)
      if (batches.length === 1) {
        response.destroy()
        return
      }
    }
    response.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({
      policy: { minimumSeverity: 'warning', validForSeconds: 900, pollAfterSeconds: 300 },
    }))
  })
  await new Promise(resolve => receiver.listen(0, '127.0.0.1', resolve))
  const address = receiver.address()
  const post = async (url, options) => {
    assert.equal(url, endpoint)
    return fetch(`http://127.0.0.1:${address.port}/api/v1/diagnostics/logs`, options)
  }
  let uploader
  try {
    uploader = new QuantumDiagnostics(path, '1.4.0', endpoint, 'diagnostics-fixture', post)
    uploader.record('desktop.model.stream_failed', 'error')
    await until(async () => {
      try { return JSON.parse(await readFile(join(path, 'status.json'), 'utf8')).failure === 'network' }
      catch { return false }
    })
    uploader.close()
    uploader = new QuantumDiagnostics(path, '1.4.0', endpoint, 'diagnostics-fixture', post)
    uploader.record('desktop.model.stream_failed', 'error')
    await until(() => batches.length >= 2)
    uploader.record('desktop.model.stream_failed', 'error')
    await until(() => stored.size === 4)
    assert.equal(batches[0][0].eventId, batches[1][0].eventId)
    assert.equal(batches.flat().filter(event => event.eventName === 'diagnostics.upload_recovered').length, 1)
    await until(async () => !(await readdir(path)).some(name => name.endsWith('.jsonl')))
  } finally {
    uploader?.close()
    receiver.closeAllConnections()
    await new Promise(resolve => receiver.close(resolve))
    await rm(path, { recursive: true, force: true })
  }
})

test('an oversized desktop event is discarded at capture and cannot block an older spool', async () => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-oversized-'))
  const name = String(Date.now() - 100).padStart(16, '0') + '-' + randomUUID() + '.jsonl'
  const requests = []
  const post = async (_url, options) => {
    requests.push(...JSON.parse(options.body).events)
    return Response.json({})
  }
  let worker
  try {
    worker = new QuantumDiagnostics(path, '1.4.0', 'https://example.test', 'fixture-token', post)
    const oversized = 'x'.repeat(256 * 1024)
    worker.record('desktop.model.stream_failed', 'error', { oversized })
    assert.equal((await readdir(path)).filter(file => file.endsWith('.jsonl')).length, 0)
    worker.close()

    await writeFile(join(path, name), JSON.stringify({ oversized }) + '\n' + '{"eventName":"desktop.started"}\n')
    worker = new QuantumDiagnostics(path, '1.4.0', 'https://example.test', 'fixture-token', post)
    await until(() => requests.length === 1)
    assert.equal(requests[0].eventName, 'desktop.started')
    const status = JSON.parse(await readFile(join(path, 'status.json'), 'utf8'))
    assert.equal(status.dropped, 2)
  } finally {
    worker?.close()
    await rm(path, { recursive: true, force: true })
  }
})

test('desktop startup is evaluated once against the first valid policy', async t => {
  await Promise.all(['info', 'warning', 'off'].map(level => t.test(level, async () => {
    const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-startup-'))
    let polls = 0
    const worker = new QuantumDiagnostics(path, '1.4.0', 'https://example.test', 'fixture-token', async () => {
      ++polls
      return Response.json({ policy: { minimumSeverity: level, validForSeconds: 60, pollAfterSeconds: 30 } })
    })
    try {
      worker.captureStartup()
      await until(() => polls > 0)
      const queued = async () => (await readdir(path)).filter(file => file.endsWith('.jsonl'))
      if (level === 'info') {
        await until(async () => (await queued()).length > 0)
        const [file] = await queued()
        const events = (await readFile(join(path, file), 'utf8')).trim().split('\n').map(JSON.parse)
        assert.deepEqual(events.map(event => event.eventName), ['desktop.started'])
      } else {
        await delay(30)
        assert.deepEqual(await queued(), [])
      }
    } finally {
      worker.close()
      await rm(path, { recursive: true, force: true })
    }
  })))
})

test('observing explicit models preserves subsequent fetches and the original request options', async () => {
  const requests = []
  const origin = 'http://127.0.0.1:18792/v1'
  const router = new QuantumBoxRouter(origin, async (input, init) => {
    requests.push({ input, init })
    return new Response('upstream', { status: 201 })
  })
  const signal = new AbortController().signal
  const observation = router.forTurn(signal, false)
  const url = origin + '/chat/completions'
  const init = { method: 'POST', body: '{}', redirect: 'manual', signal }
  assert.equal((await observation.fetch(url, init)).status, 201)
  observation.fail('STREAM_CLOSED')
  assert.equal((await observation.fetch(url, init)).status, 201)
  await observation.fetch(origin + '/models')
  assert.equal(requests.length, 3)
  assert.equal(requests[0].init.signal, signal)
  assert.equal(requests[0].init.redirect, 'manual')
  assert.notEqual(requests[0].init.headers.get('X-Quantum-Operation-Id'), requests[1].init.headers.get('X-Quantum-Operation-Id'))
  assert.equal(requests[2].init, undefined)
})

test('an info policy arriving after the startup deadline does not restore the event', async t => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-late-policy-'))
  const realNow = performance.now.bind(performance)
  let late = false
  t.mock.method(performance, 'now', () => realNow() + (late ? 15_001 : 0))
  const worker = new QuantumDiagnostics(path, '1.4.0', 'https://example.test', 'fixture-token', async () => {
    late = true
    return Response.json({ policy: { minimumSeverity: 'info', validForSeconds: 60, pollAfterSeconds: 30 } })
  })
  try {
    worker.captureStartup()
    await until(() => late)
    await delay(30)
    assert.deepEqual((await readdir(path)).filter(file => file.endsWith('.jsonl')), [])
  } finally {
    worker.close()
    await rm(path, { recursive: true, force: true })
  }
})

test('explicit stream failures do not prevent automatic fallback or its turn stop', async () => {
  const origin = 'http://127.0.0.1:18792/v1'
  const url = origin + '/chat/completions'
  const primary = 'server1::primary'
  const backup = 'server2::backup'
  const models = []
  const router = new QuantumBoxRouter(origin, async (input, init) => {
    if (input === origin + '/models') return Response.json({ data: [{ id: primary }, { id: backup }] })
    const { model } = JSON.parse(init.body)
    models.push(model)
    return new Response(null, { status: model === primary && models.length > 1 ? 429 : 200 })
  })
  const signal = new AbortController().signal
  const request = model => ({ method: 'POST', body: JSON.stringify({ model }), signal })
  const explicit = router.forTurn(signal, false)
  assert.equal((await explicit.fetch(url, request(primary))).status, 200)
  explicit.fail('STREAM_CLOSED')
  const automatic = router.forTurn(signal)
  assert.equal((await automatic.fetch(url, request(boxAutomaticRoute))).status, 200)
  assert.deepEqual(models, [primary, primary, backup])
  automatic.fail('STREAM_CLOSED')
  assert.equal((await automatic.fetch(url, request(boxAutomaticRoute))).status, 503)
  assert.deepEqual(models, [primary, primary, backup])
})
