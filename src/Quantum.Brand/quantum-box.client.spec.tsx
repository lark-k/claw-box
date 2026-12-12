// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { GlobalStandardProps } from '@deepseek-ai/dsh-client-ui-slots'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { createClientTest, webApp } from '@deepseek-ai/dsh-client-test-runtime/src/assembly/index.ts'
import { BoxEditor, QuantumBoxMenu, QuantumBoxSection, type BoxInjected } from '../src/client/QuantumBox.tsx'
import type { ConfigFormSnapshot } from '@deepseek-ai/dsh-client-ui-settings/client'
import { BoxSettingsFields, validBoxHost, type BoxSettings } from '../src/box-settings.ts'
import { en, zh } from '../src/client/box-locales.ts'
import { applyQuantumBox } from '../src/client/quantum-box-apply.ts'

afterEach(() => { cleanup(); vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
const globals = {} as GlobalStandardProps
const ready: ConfigFormSnapshot<BoxSettings> = { status: 'ready', value: {}, base: {}, user: {}, revision: 7, writable: true }

function connection(bridge: (request: Record<string, unknown>) => Promise<unknown>) {
  const call = vi.fn(bridge)
  const providerRegistration = vi.fn(async (_report: unknown) => {})
  vi.stubGlobal('quantumBox', { call, providerRegistration })
  const effect = vi.fn()
  let models: { id: string }[] = []
  let selection = { provider: '', model: '' }
  const mutate = vi.fn(async (section: string, operations: unknown): Promise<{ ok: boolean; error?: { code: string; message: string } }> => {
    const ops = operations as { op: 'set' | 'unset'; path: string[]; value?: unknown }[]
    if (section === 'llm-pi-ai') {
      models = (ops[0]?.value as { models?: typeof models } | undefined)?.models ?? []
    } else if (section === 'agent-default-model') {
      selection = { provider: String(ops[0]?.value ?? ''), model: String(ops[1]?.value ?? '') }
    }
    return { ok: true }
  })
  const modelCatalog = vi.fn(async () => ({
    ok: true,
    value: { default: selection, groups: models.length === 0 ? [] : [{ id: 'quantum-box-device', models }] },
  }))
  const unsetCredential = vi.fn(async (_key: string) => ({ ok: true }))
  const ctx = {
    effect,
    locale: { bind: () => () => '' },
    configForms: { get: () => ({}) },
    remote: { session: { modelCatalog }, settings: { mutate }, credentials: {
      set: async () => ({ ok: true }), unset: unsetCredential,
    } },
    slots: { inject: vi.fn(), register: (entry: unknown) => entry },
  }
  applyQuantumBox(ctx as unknown as Parameters<typeof applyQuantumBox>[0])
  const inject = ctx.slots.inject.mock.calls.find(([name]) => name === 'settings.launcher')![1]
  const { call: request } = inject().inject() as Required<BoxInjected>
  const stop = effect.mock.calls[1]![0]()
  return { call, request, mutate, modelCatalog, unsetCredential, providerRegistration, stop }
}

it('reports each failed provider write once and continues after a successful retry', async () => {
  const pairingId = '34463c4b-3e75-4296-b12d-c6bd60f28da4'
  let dropDuringCatalog: (() => void) | undefined
  const { call, request, mutate, providerRegistration, stop } = connection(async ({ op }) => {
    if (op === 'models') {
      dropDuringCatalog?.()
      return ['box::model']
    }
    if (op === 'verify-model') return true
    return { connected: true, localPort: 12345, token: 'gateway-token', pairingId }
  })
  try {
    await request({ op: 'pair-wireless' })
    providerRegistration.mockClear()
    const boundAttempts = new Set<unknown>()
    let tunnelLive = true
    providerRegistration.mockImplementation(async (value) => {
      const report = value as { phase: string; operationId: string }
      if (report.phase === 'started' && tunnelLive) boundAttempts.add(report.operationId)
      if (report.phase === 'finished') expect(boundAttempts.delete(report.operationId)).toBe(true)
    })
    dropDuringCatalog = () => {
      expect(boundAttempts.size).toBe(1)
      tunnelLive = false
    }
    mutate.mockResolvedValueOnce({ ok: false, error: { code: 'settings/rejected',
      message: 'Plugin entry "llm-pi-ai" is no longer configurable' } })
    mutate.mockRejectedValueOnce(new Error('private settings payload'))
    await expect(request({ op: 'prepare-models' })).rejects.toThrow()
    dropDuringCatalog = undefined
    tunnelLive = true
    await expect(request({ op: 'prepare-models' })).rejects.toThrow()
    expect(call).not.toHaveBeenCalledWith(expect.objectContaining({ op: 'verify-model' }))
    await expect(request({ op: 'prepare-models' })).resolves.toMatchObject({ modelReady: true })
    const reports = providerRegistration.mock.calls.map(([report]) => report as { phase: string; operationId: string })
    const [first, second, third] = reports.filter(report => report.phase === 'started').map(report => report.operationId)
    expect(new Set([first, second, third]).size).toBe(3)
    expect(reports).toEqual([
      { phase: 'started', operationId: first, pairingId, port: 12345 },
      { phase: 'finished', operationId: first, code: 'settings/rejected', reason: 'PROVIDER_NOT_CONFIGURABLE' },
      { phase: 'started', operationId: second, pairingId, port: 12345 },
      { phase: 'finished', operationId: second, code: 'UNKNOWN', reason: 'SETTINGS_CALL_FAILED' },
      { phase: 'started', operationId: third, pairingId, port: 12345 },
      { phase: 'finished', operationId: third },
    ])
    expect(boundAttempts.size).toBe(0)
  } finally { stop() }
})

it.each(['error', 'dropped during activation'])('restores the tunnel without rewriting the same model after %s', async failure => {
  vi.useFakeTimers()
  let attempts = 0
  const { call, request, mutate, stop } = connection(async ({ op }) => {
    if (op === 'models') return ['box::model']
    if (op === 'status' || op === 'disconnect') return { connected: false }
    if (++attempts === 2) {
      if (failure === 'error') throw new Error('Network unavailable')
      return { connected: false, host: 'box.local' }
    }
    return { connected: true, localPort: attempts === 1 ? 1234 : 5678, token: 'test-token' }
  })
  try {
    await vi.advanceTimersByTimeAsync(0)
    expect(await request({ op: 'status' })).toMatchObject({ connected: true })
    await vi.advanceTimersByTimeAsync(5000)
    expect(await request({ op: 'status' })).toMatchObject({ connected: false })
    expect(attempts).toBe(2)
    await vi.advanceTimersByTimeAsync(4999)
    expect(attempts).toBe(2)
    await vi.advanceTimersByTimeAsync(1)
    expect(await request({ op: 'status' })).toMatchObject({ connected: true })
    expect(mutate).toHaveBeenCalledWith('llm-pi-ai', [expect.objectContaining({
      op: 'set', value: expect.objectContaining({ baseURL: 'http://127.0.0.1:5678/v1' }),
    })], undefined)
    expect(mutate.mock.calls.filter(([section]) => section === 'agent-default-model')).toHaveLength(1)
    await request({ op: 'disconnect' })
    await vi.advanceTimersByTimeAsync(120000)
    expect(attempts).toBe(3)
    expect(call.mock.calls.map(([value]) => value.op)).toEqual(['reconnect', 'models', 'status', 'reconnect', 'reconnect', 'models', 'disconnect'])
  } finally { stop(); vi.unstubAllGlobals(); vi.useRealTimers() }
})

it('prefers 122B on older boxes, refreshes unavailable models and uses the automatic route when offered', async () => {
  vi.useFakeTimers()
  const preferred = 'legacy1::Qwen3.5-122B-AWQ'
  const newer = 'legacy3::Qwen3.8-27B'
  const larger = 'legacy2::Qwen3.5-35B-A3B-256K'
  let ids = [larger, newer, preferred]
  const { mutate, stop } = connection(async ({ op }) => {
    if (op === 'models') return ids
    return { connected: true, localPort: 1234, token: 'test-token' }
  })
  const selected = () => mutate.mock.calls.filter(([section]) => section === 'agent-default-model')
    .map(([, operations]) => (operations as { value?: string }[])[1]?.value)
  try {
    await vi.advanceTimersByTimeAsync(0)
    expect(selected()).toEqual([preferred])
    ids = [larger, newer]
    await vi.advanceTimersByTimeAsync(30000)
    expect(selected()).toEqual([preferred, newer])
    ids = ['quantum-auto', larger, newer, preferred]
    await vi.advanceTimersByTimeAsync(30000)
    expect(selected()).toEqual([preferred, newer, 'quantum-auto'])
  } finally { stop(); vi.unstubAllGlobals(); vi.useRealTimers() }
})

it('keeps one hidden automatic model while the 5090 changes its model ID', async () => {
  vi.useFakeTimers()
  let ids = ['server1::Qwen3.5-122B-AWQ', 'server2::P40']
  const { mutate, stop } = connection(async ({ op }) => {
    if (op === 'models') return ids
    return { connected: true, localPort: 1234, token: 'test-token' }
  })
  try {
    await vi.advanceTimersByTimeAsync(0)
    expect(mutate).toHaveBeenCalledWith('llm-pi-ai', [expect.objectContaining({
      value: expect.objectContaining({
        retryPolicy: { mode: 'normal', maxRetries: 0 },
        models: [expect.objectContaining({ id: 'quantum-box-auto' })],
      }),
    })], undefined)
    expect(mutate.mock.calls.filter(([section]) => section === 'agent-default-model')[0]?.[1])
      .toContainEqual({ op: 'set', path: ['model'], value: 'quantum-box-auto' })
    ids = ['server2::P40', 'server1::GLM-5.3-Flash']
    await vi.advanceTimersByTimeAsync(30000)
    expect(mutate.mock.calls.filter(([section]) => section === 'llm-pi-ai')).toHaveLength(1)
    expect(mutate.mock.calls.filter(([section]) => section === 'agent-default-model')).toHaveLength(1)
  } finally { stop(); vi.unstubAllGlobals(); vi.useRealTimers() }
})

it('clears the previous endpoint and keeps the replacement paired when model preparation fails', async () => {
  vi.useFakeTimers()
  let replacing = false
  const { request, mutate, unsetCredential, stop } = connection(async ({ op }) => {
    if (op === 'models') {
      if (replacing) throw new Error('Model catalog unavailable')
      return ['box::model']
    }
    if (op === 'pair-wired') replacing = true
    return { connected: true, localPort: replacing ? 5678 : 1234, token: 'test-token' }
  })
  try {
    await vi.advanceTimersByTimeAsync(0)
    expect(await request({ op: 'status' })).toMatchObject({ connected: true })
    await expect(request({ op: 'pair-wired' })).resolves.toMatchObject({ connected: true, modelReady: false })
    await expect(request({ op: 'prepare-models' })).rejects.toThrow('Model catalog unavailable')
    expect(await request({ op: 'status' })).toMatchObject({ connected: true, modelReady: false })
    expect(mutate).toHaveBeenLastCalledWith('llm-pi-ai', [{ op: 'unset', path: ['providers', 'quantum-box-device'] }], undefined)
    expect(unsetCredential).toHaveBeenCalledExactlyOnceWith('QUANTUM_BOX_DEVICE_API_KEY')
  } finally { stop(); vi.unstubAllGlobals(); vi.useRealTimers() }
})

it('keeps a single startup reconnect pending and stops when there is no saved pairing', async () => {
  vi.useFakeTimers()
  let complete!: (status: unknown) => void
  const { call, stop } = connection(() => new Promise(resolve => { complete = resolve }))
  try {
    await vi.advanceTimersByTimeAsync(30000)
    expect(call).toHaveBeenCalledExactlyOnceWith({ op: 'reconnect' })
    complete({ connected: false })
    await vi.advanceTimersByTimeAsync(60000)
    expect(call).toHaveBeenCalledTimes(1)
  } finally { stop(); vi.unstubAllGlobals(); vi.useRealTimers() }
})

it('waits for the Host adapter and a verified model reply before reporting ready', async () => {
  vi.useFakeTimers()
  let finishProbe!: (value: boolean) => void
  const probe = new Promise<boolean>(resolve => { finishProbe = resolve })
  const tunnel = { connected: true, localPort: 1234, token: 'test-token' }
  const { call, request, modelCatalog, mutate, stop } = connection(async ({ op }) => {
    if (op === 'reconnect') return { connected: false }
    if (op === 'models') return ['quantum-auto']
    if (op === 'verify-model') return probe
    return tunnel
  })
  try {
    await vi.advanceTimersByTimeAsync(0)
    await request({ op: 'pair-wireless' })
    modelCatalog.mockResolvedValueOnce({ ok: true, value: { default: { provider: '', model: '' }, groups: [] } })
    const ready = request({ op: 'prepare-models' })
    await vi.advanceTimersByTimeAsync(0)
    expect(call).not.toHaveBeenCalledWith({ op: 'verify-model', model: 'quantum-auto' })
    expect(await request({ op: 'status' })).toMatchObject({ connected: true, modelReady: false })
    await vi.advanceTimersByTimeAsync(250)
    expect(call).toHaveBeenCalledWith({ op: 'verify-model', model: 'quantum-auto' })
    expect(await request({ op: 'status' })).toMatchObject({ connected: true, modelReady: false })
    expect(mutate.mock.calls.some(([section]) => section === 'agent-default-model')).toBe(false)
    finishProbe(true)
    await expect(ready).resolves.toMatchObject({ connected: true, modelReady: true })
  } finally { stop(); vi.useRealTimers() }
})

it('can retry model verification without submitting Wi-Fi credentials again', async () => {
  vi.useFakeTimers()
  let modelVerified = false
  const tunnel = { connected: true, localPort: 1234, token: 'test-token' }
  const { call, request, stop } = connection(async ({ op }) => {
    if (op === 'reconnect') return { connected: false }
    if (op === 'models') return ['quantum-auto']
    if (op === 'verify-model') return modelVerified
    return tunnel
  })
  try {
    await vi.advanceTimersByTimeAsync(0)
    await request({ op: 'pair-wireless' })
    await expect(request({ op: 'prepare-models' })).rejects.toThrow()
    await vi.advanceTimersByTimeAsync(30000)
    expect(await request({ op: 'status' })).toMatchObject({ connected: true, modelReady: false })
    modelVerified = true
    await expect(request({ op: 'prepare-models' })).resolves.toMatchObject({ connected: true, modelReady: true })
    expect(call.mock.calls.filter(([request]) => request.op === 'pair-wireless')).toHaveLength(1)
  } finally { stop(); vi.useRealTimers() }
})

function editor(copy: typeof en | typeof zh = zh, state = ready, save = vi.fn(async () => true)) {
  const props = { ...globals, useBox: <T,>(selector: (value: ConfigFormSnapshot<BoxSettings>) => T) => selector(state),
    save, t: makeTranslate(copy) }
  render(<BoxEditor {...props} />)
  return { props, save }
}

it.each(['192.168.137.2', '127.0.0.1', 'box', 'quantum-box.local', 'box.example.com'])('accepts device host %s in both validators', host => {
  expect(validBoxHost(host)).toBe(true)
  expect(BoxSettingsFields.boxHost(host)).toBe(host)
})
it.each(['', 'https://box.local', 'user@box', 'box:22', 'box/a', 'box;whoami', '-box', '256.1.1.1', '01.1.1.1', '1.1', 'x'.repeat(254)])('rejects invalid host %s in both validators', host => {
  expect(validBoxHost(host)).toBe(false)
  expect(() => BoxSettingsFields.boxHost(host)).toThrow()
})
it.each([0, 65536, 1.5])('rejects invalid SSH port %s on the Host', port => {
  expect(() => BoxSettingsFields.boxSshPort(port)).toThrow()
})
it.each([en, zh])('saves pending details and explicitly remains disconnected', async copy => {
  const { save } = editor(copy)
  fireEvent.change(screen.getByLabelText(copy.host), { target: { value: '  quantum-box.local  ' } })
  fireEvent.change(screen.getByLabelText(copy.port), { target: { value: '2222' } })
  fireEvent.click(screen.getByRole('button', { name: copy.save }))
  await screen.findByText(copy.saved)
  expect(save).toHaveBeenCalledWith('quantum-box.local', 2222, 7)
  expect(screen.getByText(copy.status)).toBeTruthy()
  expect(screen.queryByRole('link')).toBeNull()
})
it('keeps invalid input visible without saving', () => {
  const { save } = editor()
  fireEvent.change(screen.getByLabelText(zh.host), { target: { value: 'box;whoami' } })
  fireEvent.click(screen.getByRole('button', { name: zh.save }))
  expect(screen.getByRole('alert').textContent).toBe(zh.invalidHost)
  expect(save).not.toHaveBeenCalled()
  fireEvent.change(screen.getByLabelText(zh.host), { target: { value: 'box.local' } })
  fireEvent.change(screen.getByLabelText(zh.port), { target: { value: '22.5' } })
  fireEvent.click(screen.getByRole('button', { name: zh.save }))
  expect(screen.getByRole('alert').textContent).toBe(zh.invalidPort)
  expect(save).not.toHaveBeenCalled()
})
it.each([false, 'throw'])('reports failed save and preserves the draft (%s)', async outcome => {
  const { save } = editor(zh, ready, vi.fn(async () => { if (outcome === 'throw') throw new Error('offline'); return false }))
  fireEvent.change(screen.getByLabelText(zh.host), { target: { value: 'box.local' } })
  fireEvent.click(screen.getByRole('button', { name: zh.save }))
  await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(zh.failed))
  expect((screen.getByLabelText(zh.host) as HTMLInputElement).value).toBe('box.local')
  expect(save).toHaveBeenCalledTimes(1)
})
it('prevents saving before settings load or when writes are unavailable', () => {
  const { save } = editor(zh, { ...ready, status: 'unavailable', writable: false })
  expect((screen.getByRole('button', { name: zh.save }) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.getByText(zh.unavailable)).toBeTruthy()
  expect(save).not.toHaveBeenCalled()
})
function desktopProps(call: NonNullable<BoxInjected['call']>) {
  return {
    ...globals, useBox: <T,>(selector: (value: ConfigFormSnapshot<BoxSettings>) => T) => selector(ready),
    save: vi.fn(async () => true), call, t: makeTranslate(zh),
  }
}

async function openBoxDialog() {
  fireEvent.click(screen.getByRole('button', { name: zh.menu }))
  fireEvent.click(await screen.findByRole('menuitem', { name: zh.title }))
}

function pairWired() {
  fireEvent.click(screen.getByRole('button', { name: zh.wired }))
  fireEvent.change(screen.getByLabelText(zh.adminPassword), { target: { value: 'test-password' } })
  fireEvent.click(screen.getByRole('button', { name: zh.connect }))
}

it('shows setup completion in the chat dialog and waits for Done', async () => {
  let finish!: (value: unknown) => void
  const selected = new Promise(resolve => { finish = resolve })
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'prepare-models') return selected
    return { connected: request.op === 'pair-wired', modelReady: false }
  })
  const props = desktopProps(call)
  render(<>
    <main>Current conversation</main>
    <QuantumBoxMenu {...props} wide settingsOpen={false} openSettings={vi.fn()} openOnboarding={vi.fn()} />
  </>)
  const conversation = screen.getByText('Current conversation')
  await openBoxDialog()
  pairWired()
  await screen.findByText(zh.preparingModel)
  expect((screen.getByRole('progressbar', { name: zh.connectionProgress }) as HTMLProgressElement).value).toBe(2)
  expect(call).toHaveBeenCalledWith({ op: 'pair-wired', host: '192.168.137.2', port: 22, password: 'test-password' })
  expect(screen.getByRole('dialog', { name: zh.title })).toBeTruthy()
  expect(screen.queryByRole('button', { name: zh.finish })).toBeNull()
  await act(async () => { finish({ connected: true, modelReady: true }) })
  const dialog = screen.getByRole('dialog', { name: zh.title })
  const heading = within(dialog).getByRole('heading', { name: zh.setupComplete })
  expect(document.activeElement).toBe(heading)
  expect(within(dialog).getByText(zh.setupCompleteDescription)).toBeTruthy()
  expect(within(dialog).queryByText(zh.preparingModel)).toBeNull()
  fireEvent.click(within(dialog).getByRole('button', { name: zh.finish }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByText('Current conversation')).toBe(conversation)
})

it('keeps OTA checks available while waiting for pairing confirmation', async () => {
  const call = vi.fn(async ({ op }: Record<string, unknown>) => {
    if (op === 'update-state') return { enabled: true }
    if (op === 'update-check') return {
      desktop: '1.2.3', box: '1.2.3', target: '1.2.3',
      ahead: false, updateDesktop: false, updateBox: false,
    }
    return { connected: op === 'pair-wired' || op === 'prepare-models', modelReady: op === 'prepare-models' }
  })
  render(<QuantumBoxMenu {...desktopProps(call)} ota
    wide settingsOpen={false} openSettings={vi.fn()} openOnboarding={vi.fn()} />)
  await openBoxDialog()
  pairWired()
  const dialog = screen.getByRole('dialog', { name: zh.title })
  await within(dialog).findByRole('heading', { name: zh.setupComplete })
  fireEvent.click(within(dialog).getByRole('button', { name: zh.otaCheck }))
  await within(dialog).findByText(zh.otaCurrent)
  expect(call).toHaveBeenCalledWith({ op: 'update-check' })
  fireEvent.click(within(dialog).getByRole('button', { name: zh.finish }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('automatically searches for wireless boxes and closes Settings on Done', async () => {
  let finishSearch!: (devices: { address: string; name: string }[]) => void
  const discovery = new Promise<{ address: string; name: string }[]>(resolve => { finishSearch = resolve })
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'current-wifi') return { name: 'Office Wi-Fi' }
    if (request.op === 'discover') return discovery
    return { connected: request.op !== 'status', modelReady: request.op === 'prepare-models' }
  })
  const props = desktopProps(call)
  const close = vi.fn()
  render(<QuantumBoxSection {...props} close={close} />)
  fireEvent.click(screen.getByRole('button', { name: zh.wireless }))
  const search = await screen.findByRole('status')
  expect(search.textContent).toBe(zh.scanning)
  expect(search.parentElement?.querySelector('label')?.textContent).toBe(zh.selectBox)
  const password = screen.getByLabelText(zh.wifiPassword) as HTMLInputElement
  expect(password.readOnly).toBe(true)
  expect(document.getElementById(password.getAttribute('aria-describedby')!)?.textContent).toBe(zh.wifiScanPending)
  fireEvent.change(password, { target: { value: 'ignored-while-searching' } })
  expect(password.value).toBe('')
  await act(async () => { finishSearch([{ address: '42', name: 'Quantum Box' }]) })
  await screen.findByRole('option', { name: 'Quantum Box' })
  expect(screen.queryByText(zh.scanning)).toBeNull()
  expect(screen.queryByText(zh.wifiScanPending)).toBeNull()
  expect(password.readOnly).toBe(false)
  expect((screen.getByLabelText(zh.wifiSsid) as HTMLInputElement).value).toBe('Office Wi-Fi')
  expect(screen.queryByLabelText(zh.pairingCode)).toBeNull()
  expect((screen.getByLabelText(zh.selectBox) as HTMLSelectElement).value).toBe('42')
  fireEvent.change(screen.getByLabelText(zh.wifiPassword), { target: { value: 'test-password' } })
  fireEvent.click(screen.getByRole('button', { name: zh.connect }))
  const done = await screen.findByRole('button', { name: zh.finish })
  expect(close).not.toHaveBeenCalled()
  expect(call).toHaveBeenCalledWith({ op: 'pair-wireless', address: '42', port: 22, wifi: { password: 'test-password' } })
  fireEvent.click(done)
  expect(close).toHaveBeenCalledTimes(1)
})

it('defaults to the strongest box and preserves a manual choice while it is still discoverable', async () => {
  const strongest = { address: '1', name: 'Nearest box', signal: -35 }
  const other = { address: '2', name: 'Other box', signal: -65 }
  let nearby = [strongest, other]
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'current-wifi') return { name: 'Office Wi-Fi' }
    if (request.op === 'discover') return nearby
    return { connected: false }
  })
  render(<BoxEditor {...desktopProps(call)} />)
  fireEvent.click(screen.getByRole('button', { name: zh.wireless }))
  const box = screen.getByLabelText(zh.selectBox) as HTMLSelectElement
  await waitFor(() => expect(box.value).toBe('1'))
  fireEvent.change(box, { target: { value: '2' } })
  const searchAgain = screen.getByRole('button', { name: zh.scanAgain })
  fireEvent.click(searchAgain)
  await waitFor(() => expect(box.value).toBe('2'))
  nearby = [strongest]
  fireEvent.click(searchAgain)
  await waitFor(() => expect(box.value).toBe('1'))
})

it.each([
  { failedOp: 'current-wifi', code: 'WIFI_LOCATION_ACCESS_DENIED', title: zh.wifiLocationTitle,
    instructions: zh.wifiLocationInstructions, label: zh.openLocationSettings, settingsOp: 'open-location-settings' },
  { failedOp: 'discover', code: 'BLUETOOTH_OFF', title: zh.bluetoothOffTitle,
    instructions: zh.bluetoothInstructions, label: zh.openBluetoothSettings, settingsOp: 'open-bluetooth-settings' },
])('opens the right Windows settings for $code and retries within the box dialog', async scenario => {
  let readyToSearch = false
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === scenario.failedOp && !readyToSearch)
      throw new Error(`Error invoking remote method 'quantum-box:call': Error: ${scenario.code}`)
    if (request.op === 'current-wifi') return { name: 'Office Wi-Fi' }
    if (request.op === 'discover') return [{ address: '42', name: 'Quantum Box' }]
    return { connected: false }
  })
  render(<QuantumBoxMenu {...desktopProps(call)} wide settingsOpen={false} openSettings={vi.fn()} openOnboarding={vi.fn()} />)
  await openBoxDialog()
  fireEvent.click(screen.getByRole('button', { name: zh.wireless }))
  const prompt = await screen.findByRole('dialog', { name: scenario.title })
  expect(within(prompt).getByText(scenario.instructions)).toBeTruthy()
  if (scenario.failedOp === 'current-wifi') expect(call).not.toHaveBeenCalledWith({ op: 'discover' })
  fireEvent.click(within(prompt).getByRole('button', { name: scenario.label }))
  expect(call).toHaveBeenCalledWith({ op: scenario.settingsOp })
  readyToSearch = true
  fireEvent.click(within(prompt).getByRole('button', { name: zh.setupSettingsRetry }))
  await screen.findByRole('option', { name: 'Quantum Box' })
  expect(screen.queryByRole('dialog', { name: scenario.title })).toBeNull()
  expect(screen.getByRole('dialog', { name: zh.title })).toBeTruthy()
  expect((screen.getByLabelText(zh.wifiSsid) as HTMLInputElement).value).toBe('Office Wi-Fi')
  expect(screen.queryByRole('alert')).toBeNull()
})

it.each([
  { failedOp: 'current-wifi', message: '电脑当前没有连接 Wi-Fi，请先连接 Wi-Fi 再重试。' },
  { failedOp: 'discover', message: '蓝牙不可用，请在电脑设置中开启蓝牙，并将盒子放在附近。' },
  { failedOp: 'empty', message: zh.noBoxes },
])('shows $failedOp feedback directly below the search button until a successful rescan', async ({ failedOp, message }) => {
  let blocked = true
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === failedOp && blocked) throw new Error(message)
    if (request.op === 'current-wifi') return { name: 'Office Wi-Fi' }
    if (request.op === 'discover') return blocked && failedOp === 'empty' ? [] : [{ address: '42', name: 'Quantum Box' }]
    return { connected: false }
  })
  render(<BoxEditor {...desktopProps(call)} />)
  fireEvent.click(screen.getByRole('button', { name: zh.wireless }))
  const alert = await screen.findByRole('alert')
  expect(alert.textContent).toBe(message)
  expect(screen.queryByRole('dialog')).toBeNull()
  const searchAgain = screen.getByRole('button', { name: zh.scanAgain })
  expect(searchAgain.nextElementSibling).toBe(alert)
  if (failedOp === 'current-wifi') expect(call).not.toHaveBeenCalledWith({ op: 'discover' })
  blocked = false
  fireEvent.click(searchAgain)
  await screen.findByRole('option', { name: 'Quantum Box' })
  expect(screen.queryByRole('alert')).toBeNull()
})

it('keeps a pairing failure on the connection step and clears the password', async () => {
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'pair-wired') throw new Error('Connection failed')
    return { connected: false }
  })
  const props = desktopProps(call)
  render(<BoxEditor {...props} />)
  pairWired()
  expect((await screen.findByRole('alert')).textContent).toBe(zh.connectionFailed)
  expect((screen.getByLabelText(zh.adminPassword) as HTMLInputElement).value).toBe('')
  expect(screen.getByRole('button', { name: zh.retry })).toBeTruthy()
  expect(screen.queryByRole('button', { name: zh.finish })).toBeNull()
})

it('retries model preparation without repeating pairing', async () => {
  let attempts = 0
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'prepare-models' && ++attempts === 1) throw new Error(zh.noModels)
    return { connected: request.op !== 'status', modelReady: request.op === 'prepare-models' }
  })
  const props = desktopProps(call)
  render(<BoxEditor {...props} />)
  pairWired()
  expect((await screen.findByRole('alert')).textContent).toBe(zh.noModels)
  expect(screen.queryByRole('button', { name: zh.finish })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: zh.retry }))
  await screen.findByRole('heading', { name: zh.setupComplete })
  expect(call.mock.calls.filter(([request]) => request.op === 'pair-wired')).toHaveLength(1)
  expect(attempts).toBe(2)
})

it('shows completion only for an active setup', async () => {
  let finish!: (value: unknown) => void
  const selected = new Promise(resolve => { finish = resolve })
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'prepare-models') return selected
    return { connected: true, modelReady: request.op === 'status' }
  })
  const props = desktopProps(call)
  render(<QuantumBoxMenu {...props} wide settingsOpen={false} openSettings={vi.fn()} openOnboarding={vi.fn()} />)
  await openBoxDialog()
  await screen.findByText(zh.connected)
  expect(screen.queryByRole('heading', { name: zh.setupComplete })).toBeNull()
  pairWired()
  await screen.findByText(zh.preparingModel)
  fireEvent.click(screen.getByRole('button', { name: zh.close }))
  await act(async () => { finish({ connected: true, modelReady: true }) })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.queryByRole('heading', { name: zh.setupComplete })).toBeNull()
})

it('offers box configuration instead of login and closes the dialog', async () => {
  const { props } = editor()
  cleanup()
  render(<QuantumBoxMenu {...props} wide settingsOpen={false} openSettings={vi.fn()} openOnboarding={vi.fn()} />)
  fireEvent.click(screen.getByRole('button', { name: zh.menu }))
  fireEvent.click(await screen.findByRole('menuitem', { name: zh.title }))
  expect(screen.getByRole('dialog', { name: zh.title })).toBeTruthy()
  expect(screen.queryByText('登录')).toBeNull()
  expect(screen.queryByRole('link')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: zh.close }))
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
})

const integrated = createClientTest({ roster: webApp })
integrated('Quantum registers box UI without account streams, login or official onboarding', async ({ start }) => {
  vi.stubEnv('DSH_CLIENT_BUILD_PROFILE', 'quantum')
  const c = await start()
  expect(c.ctx.slots.entries('settings.section').some(entry => entry.options.id === 'quantum-box')).toBe(true)
  expect(c.ctx.slots.entries('conversation.input.model')).toHaveLength(0)
  expect(c.ctx.slots.entries('settings.section').some(entry => entry.options.id === 'account')).toBe(false)
  expect(c.ctx.slots.entries('settings.onboarding').some(entry => entry.options.id === 'deepseek-official')).toBe(false)
  expect(c.ctx.slots.entries('shell.overlay').some(entry => entry.options.id === 'desktop-onboarding')).toBe(false)
  expect(c.ctx.slots.entries('shell.overlay').some(entry => entry.options.id === 'quantum-box.connected')).toBe(false)
  expect(c.ctx.slots.entries('shell.overlay').some(entry => entry.options.id === 'quantum-box.update-required')).toBe(true)
  expect(c.mock.streams.end('account/watch')).toBe(0)
  const entry = c.ctx.slots.entries('settings.launcher')[0]!
  expect(entry.component).toBe(QuantumBoxMenu)
  const value: object = entry.inject!()
  const injected = value as BoxInjected
  expect(await injected.save('bad;command', 22, 1)).toBe(false)
  expect(await injected.save('box.local', 65536, 1)).toBe(false)
}, 60_000)

integrated('prepares a paired box only with an available model and retries failed selection', async ({ start, mock }) => {
  vi.stubEnv('DSH_CLIENT_BUILD_PROFILE', 'quantum')
  const paired = { connected: true, localPort: 18792, token: 'test-credential' }
  let modelIds: string[] = []
  let connected = false
  const nativeCall = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'models') return modelIds
    if (request.op === 'verify-model') return true
    if (request.op === 'pair-wired') connected = true
    return connected ? paired : { connected: false }
  })
  vi.stubGlobal('quantumBox', { call: nativeCall })
  mock.unary('credentials/set', { ok: true, value: undefined })
  mock.unary('credentials/unset', { ok: true, value: undefined })
  let selections = 0
  let registered = false
  let activeModel = false
  mock.unary('settings/mutate', (namespace: string, operations: { op: string }[]) => {
    if (namespace === 'llm-pi-ai') registered = operations[0]?.op === 'set'
    if (namespace === 'agent-default-model') {
      if (++selections === 1) return { ok: false, error: { code: 'settings/rejected', message: 'test rejection', details: {} } }
      activeModel = true
    }
    return { ok: true, value: undefined }
  })
  mock.unary('session/modelCatalog', () => ({ ok: true, value: {
    default: activeModel ? { provider: 'quantum-box-device', model: 'box-model' } : { provider: '', model: '' },
    groups: registered ? [{ id: 'quantum-box-device', name: 'Quantum Box', models: [{ id: 'box-model', name: 'Box model' }] }] : [],
    routableProviders: registered ? ['quantum-box-device'] : [], failures: [],
  } }))

  const client = await start()
  await waitFor(() => expect(nativeCall).toHaveBeenCalledWith({ op: 'reconnect' }))
  const entry = client.ctx.slots.entries('settings.launcher')[0]!
  const value: object = entry.inject!()
  const call = (value as BoxInjected).call!
  await expect(call({ op: 'pair-wired' })).resolves.toMatchObject({ connected: true, modelReady: false })
  const startupMutations = mock.log.calls('settings/mutate').length
  await expect(call({ op: 'prepare-models' })).rejects.toThrow(/no available models|暂无可用模型/u)
  expect(mock.log.calls('settings/mutate')).toHaveLength(startupMutations)
  modelIds = ['box-model']
  await expect(call({ op: 'prepare-models' })).rejects.toThrow(/default box model|默认模型/u)
  await expect(call({ op: 'prepare-models' })).resolves.toMatchObject({ connected: true, modelReady: true })
  expect(selections).toBe(2)
  expect(mock.log.calls('settings/mutate').slice(startupMutations).map(entry => entry.args[0])).toEqual([
    'llm-pi-ai', 'agent-default-model', 'agent-default-model',
  ])
  expect(nativeCall.mock.calls.filter(([request]) => request.op === 'pair-wired')).toHaveLength(1)
}, 60_000)
