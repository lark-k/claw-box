import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { test } from 'node:test'
import { modelDiagnosticAttributes, QuantumDiagnostics } from '../../src/Quantum.Brand/quantum-diagnostics.ts'
import { boxModelFailure } from '../../src/Quantum.Brand/box-model-failure.ts'
import { DesktopDiagnosticsSession } from '../../src/Quantum.Brand/quantum-diagnostics-session.ts'
import { QuantumBoxRouter } from '../../src/Quantum.Brand/box-routing.ts'
import { boxAutomaticRoute } from '../../src/Quantum.Brand/box-routing-policy.ts'

async function until(predicate) {
  for (let check = 0; check < 250; ++check) {
    if (await predicate()) return
    await delay(20)
  }
  throw new Error('Timed out waiting for diagnostics')
}

const diagnosticEndpoint = 'https://diagnostics.example/api/v1/diagnostics/logs'

test('box failures keep distinct categories and diagnostics retain only expected values', () => {
  const provider = 'quantum-box-device'
  assert.equal(boxModelFailure('STREAM_CLOSED', undefined, provider), 'boxFailure.streamClosed')
  assert.equal(boxModelFailure('TIMEOUT', undefined, provider), 'boxFailure.timeout')
  assert.equal(boxModelFailure('TRANSPORT', undefined, provider), 'boxFailure.transport')
  assert.deepEqual(modelDiagnosticAttributes('HTTP_STATUS', 502, 'response_headers'),
    { code: 'HTTP_STATUS', httpStatus: 502, phase: 'response_headers' })
  assert.deepEqual(modelDiagnosticAttributes('raw exception detail', 1, 'raw request detail'), {})
})

const protectFixture = {
  encrypt: text => Buffer.from(text).toString('base64'),
  decrypt: text => Buffer.from(text, 'base64').toString(),
}
const pairedBox = (id, port = 12345) => ({
  connected: true, boxIdentity: 'SHA256:' + id, localPort: port,
  token: 'paired-gateway-fixture-' + id,
})
const boxCredential = id => ({
  serialNumber: 'BOX-' + id, endpoint: diagnosticEndpoint, token: 'box-upload-fixture-' + id,
})
const warningPolicy = () => Response.json({
  policy: { minimumSeverity: 'warning', validForSeconds: 900, pollAfterSeconds: 300 },
})

test('offline diagnostics preserve a connection, its drop, and a normal desktop shutdown', async t => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-lifecycle-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  const session = new DesktopDiagnosticsSession(path, '1.4.0', protectFixture, async () => {
    throw new Error('Offline')
  })
  const pairingId = randomUUID()
  const paired = { ...pairedBox('A'), pairingId }
  session.connected(paired)
  session.connected(paired)
  session.current().companion({ operation: 'ssh-tunnel', outcome: 'failed', pairingId,
    code: 'CONNECTION_DROPPED', reason: 'SOCKET_RESET' })
  session.connected({ connected: false })
  session.connected({ ...paired, localPort: paired.localPort + 1 })
  session.shutdown()
  const spool = join(path, 'spool')
  const events = []
  for (const key of await readdir(spool)) {
    const directory = join(spool, key)
    for (const segment of (await readdir(directory)).filter(name => name.endsWith('.jsonl'))) {
      events.push(...(await readFile(join(directory, segment), 'utf8')).trim().split('\n').map(line => JSON.parse(line)))
    }
  }
  assert.deepEqual(events.map(event => event.eventName), [
    'desktop.tunnel.connected', 'desktop.tunnel.dropped', 'desktop.tunnel.connected', 'desktop.shutdown',
  ])
  assert.ok(events.every(event => event.pairingId === pairingId))
  assert.deepEqual(events[1].attributes, { code: 'CONNECTION_DROPPED', reason: 'SOCKET_RESET' })
  assert.deepEqual(events[3].attributes, { reason: 'APP_QUIT', activeTunnel: 1 })
})

test('pairing adopts the initial queue and the cached box credential works after an offline restart', async t => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-pairing-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  const requests = []
  const httpEndpoint = 'http://diagnostics.example:9003/api/v1/diagnostics/logs'
  const sender = async (url, options) => {
    assert.equal(url, httpEndpoint)
    requests.push({ ...JSON.parse(options.body), token: options.headers.Authorization })
    return warningPolicy()
  }
  let session = new DesktopDiagnosticsSession(path, '1.4.0', protectFixture,
    async () => ({ ...boxCredential('A'), endpoint: httpEndpoint }), sender)
  try {
    session.refresh()
    session.current().record('desktop.update.failed', 'error')
    await until(async () => (await readdir(join(path, 'spool', 'unassigned'))).some(name => name.endsWith('.jsonl')))
    assert.deepEqual(requests, [])
    session.connected(pairedBox('A'))
    await until(() => requests.some(request => request.events.length))
    await until(async () => !(await readdir(join(path, 'spool', 'unassigned'))).some(name => name.endsWith('.jsonl')))
    const [first] = requests.filter(request => request.events.length)
    const desktopId = await readFile(join(path, 'source-id'), 'ascii')
    assert.equal(first.desktopInstallationId, desktopId)
    assert.equal(first.serialNumber, 'BOX-A')
    assert.equal(first.token, 'Bearer box-upload-fixture-A')

    session.close()
    session = new DesktopDiagnosticsSession(path, '1.4.0', protectFixture,
      async () => assert.fail('offline desktop asked the box for credentials'), sender)
    session.refresh()
    await until(() => requests.some(request => !request.events.length))
    assert.equal(requests.find(request => !request.events.length).serialNumber, 'BOX-A')
    session.current().record('desktop.model.stream_failed', 'error')
    await until(() => requests.some(request => request.events.some(event => event.eventName === 'desktop.model.stream_failed')))
  } finally {
    session.close()
  }
})

test('a late credential reply cannot cross box queues and a rejected token is fetched again on reconnect', async t => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-switch-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  let lateA
  let fetchesA = 0
  let fetchesB = 0
  const requests = []
  const session = new DesktopDiagnosticsSession(path, '1.4.0', protectFixture, async connection => {
    if (connection.gatewayToken.endsWith('-A')) {
      if (++fetchesA === 1) return new Promise(resolve => { lateA = resolve })
      return boxCredential('A')
    }
    ++fetchesB
    return { ...boxCredential('B'), token: 'box-upload-fixture-B-' + fetchesB }
  }, async (_url, options) => {
    requests.push({ ...JSON.parse(options.body), token: options.headers.Authorization })
    return options.headers.Authorization === 'Bearer box-upload-fixture-B-1'
      ? new Response(null, { status: 401 }) : warningPolicy()
  })
  try {
    session.refresh()
    session.connected(pairedBox('A'))
    session.current().record('desktop.update.failed', 'error')
    session.connected(pairedBox('B', 12346))
    session.current().record('desktop.model.stream_failed', 'error')
    lateA(boxCredential('A'))
    await until(() => requests.some(request => request.serialNumber === 'BOX-B' && request.events.length))
    assert.equal(fetchesA, 1)
    assert.ok(!requests.some(request => request.serialNumber === 'BOX-A'))
    await until(async () => (await readdir(join(path, 'box-credentials'))).length === 0)
    session.connected({ connected: false })
    session.connected(pairedBox('B', 12347))
    await until(() => requests.some(request => request.token === 'Bearer box-upload-fixture-B-2' && request.events.length))
    const [firstB, secondB] = requests.filter(request => request.serialNumber === 'BOX-B' && request.events.length)
    const streamFailure = request => request.events.find(event => event.eventName === 'desktop.model.stream_failed')
    assert.ok(streamFailure(firstB))
    assert.equal(streamFailure(firstB).eventId, streamFailure(secondB)?.eventId)

    session.connected(pairedBox('A'))
    await until(() => requests.some(request => request.serialNumber === 'BOX-A' && request.events.length))
    const a = requests.find(request => request.serialNumber === 'BOX-A' && request.events.length)
    assert.ok(a.events.some(event => event.eventName === 'desktop.update.failed'))
  } finally {
    session.close()
  }
})

test('a box without the credential endpoint leaves its queue intact until a later connection can provision it', async t => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-older-box-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  let available = false
  let attempts = 0
  const sent = []
  const session = new DesktopDiagnosticsSession(path, '1.4.0', protectFixture, async () => {
    ++attempts
    if (!available) throw new Error('404')
    return boxCredential('A')
  }, async (_url, options) => {
    sent.push(JSON.parse(options.body))
    return warningPolicy()
  })
  try {
    session.connected(pairedBox('A'))
    session.current().record('desktop.update.failed', 'error')
    await until(async () => (await readdir(join(path, 'spool', 'unassigned'))).some(name => name.endsWith('.jsonl')))
    session.refresh()
    assert.equal(attempts, 1)
    assert.deepEqual(sent, [])
    available = true
    session.connected(pairedBox('A', 12346))
    await until(() => sent.some(request => request.events.length))
    assert.equal(sent.find(request => request.events.length).serialNumber, 'BOX-A')
  } finally {
    session.close()
  }
})

test('an upgraded desktop drains its legacy queue without attributing new events to the legacy token', async t => {
  const path = await mkdtemp(join(tmpdir(), 'quantum-desktop-legacy-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  const spool = join(path, 'spool')
  const legacy = new QuantumDiagnostics(spool, '1.3.0')
  legacy.record('desktop.update.failed', 'error')
  await until(async () => (await readdir(spool)).some(name => name.endsWith('.jsonl')))
  legacy.close()
  const sourceId = randomUUID()
  await writeFile(join(path, 'configuration.json'), JSON.stringify({
    sourceId, endpoint: diagnosticEndpoint, token: protectFixture.encrypt('legacy-desktop-fixture-token'),
  }))
  const sent = []
  const session = new DesktopDiagnosticsSession(path, '1.4.0', protectFixture, async () => boxCredential('A'),
    async (_url, options) => {
      sent.push({ token: options.headers.Authorization, body: JSON.parse(options.body) })
      return warningPolicy()
    })
  try {
    session.refresh()
    session.current().record('desktop.model.stream_failed', 'error')
    await until(() => sent.some(request => request.body.events.length))
    const original = sent.find(request => request.body.events.length)
    assert.deepEqual(Object.keys(original.body), ['events'])
    assert.equal(original.token, 'Bearer legacy-desktop-fixture-token')
    assert.deepEqual(original.body.events.map(event => event.eventName), ['desktop.update.failed'])
    session.connected(pairedBox('A'))
    await until(() => sent.some(request => request.body.serialNumber && request.body.events.length))
    const delegated = sent.find(request => request.body.serialNumber && request.body.events.length)
    assert.equal(delegated.body.desktopInstallationId, sourceId)
    assert.equal(delegated.body.serialNumber, 'BOX-A')
    assert.deepEqual(delegated.body.events.map(event => event.eventName), ['desktop.model.stream_failed', 'desktop.tunnel.connected'])
  } finally {
    session.close()
  }
})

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
