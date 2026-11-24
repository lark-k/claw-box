// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { GlobalStandardProps } from '@deepseek-ai/dsh-client-ui-slots'
import { createClientTest, webApp } from '@deepseek-ai/dsh-client-test-runtime/src/assembly/index.ts'
import { BoxEditor, QuantumBoxMenu, QuantumBoxSection, type BoxInjected } from '../src/client/QuantumBox.tsx'
import type { ConfigFormSnapshot } from '@deepseek-ai/dsh-client-ui-settings/client'
import { BoxSettingsFields, validBoxHost, type BoxSettings } from '../src/box-settings.ts'
import { en, zh, type BoxKey } from '../src/client/box-locales.ts'

afterEach(() => { cleanup(); vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
const globals = {} as GlobalStandardProps
const ready: ConfigFormSnapshot<BoxSettings> = { status: 'ready', value: {}, base: {}, user: {}, revision: 7, writable: true }

function editor(copy: typeof en | typeof zh = zh, state = ready, save = vi.fn(async () => true)) {
  const props = { ...globals, useBox: <T,>(selector: (value: ConfigFormSnapshot<BoxSettings>) => T) => selector(state),
    save, t: (key: BoxKey) => copy[key] }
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
    save: vi.fn(async () => true), call, t: (key: BoxKey) => zh[key], announceConnected: vi.fn(),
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

it('keeps the chat dialog open until the model is ready, then announces success once', async () => {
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
  expect(call).toHaveBeenCalledWith({ op: 'pair-wired', host: '192.168.137.2', port: 22, password: 'test-password' })
  expect(screen.getByRole('dialog', { name: zh.title })).toBeTruthy()
  expect(props.announceConnected).not.toHaveBeenCalled()
  await act(async () => { finish({ connected: true, modelReady: true }) })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(screen.getByText('Current conversation')).toBe(conversation)
  expect(props.announceConnected).toHaveBeenCalledTimes(1)
})

it('automatically searches for wireless boxes and closes Settings when ready', async () => {
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'current-wifi') return { name: 'Office Wi-Fi' }
    if (request.op === 'discover') return [{ address: '42', name: 'Quantum Box' }]
    return { connected: request.op !== 'status', modelReady: request.op === 'prepare-models' }
  })
  const props = desktopProps(call)
  const close = vi.fn()
  render(<QuantumBoxSection {...props} close={close} />)
  fireEvent.click(screen.getByRole('button', { name: zh.wireless }))
  await screen.findByRole('option', { name: 'Quantum Box' })
  expect((screen.getByLabelText(zh.wifiSsid) as HTMLInputElement).value).toBe('Office Wi-Fi')
  expect(screen.queryByLabelText(zh.pairingCode)).toBeNull()
  fireEvent.change(screen.getByLabelText(zh.selectBox), { target: { value: '42' } })
  fireEvent.change(screen.getByLabelText(zh.wifiPassword), { target: { value: 'test-password' } })
  fireEvent.click(screen.getByRole('button', { name: zh.connect }))
  await waitFor(() => expect(close).toHaveBeenCalledTimes(1))
  expect(call).toHaveBeenCalledWith({ op: 'pair-wireless', address: '42', port: 22, wifi: { password: 'test-password' } })
  expect(props.announceConnected).toHaveBeenCalledTimes(1)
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
  expect(props.announceConnected).not.toHaveBeenCalled()
})

it('retries model preparation without repeating pairing', async () => {
  let attempts = 0
  const call = vi.fn(async (request: Record<string, unknown>) => {
    if (request.op === 'prepare-models' && ++attempts === 1) throw new Error(zh.noModels)
    return { connected: request.op !== 'status', modelReady: request.op === 'prepare-models' }
  })
  const props = desktopProps(call)
  render(<BoxEditor {...props} />)
  expect(props.announceConnected).not.toHaveBeenCalled()
  pairWired()
  expect((await screen.findByRole('alert')).textContent).toBe(zh.noModels)
  fireEvent.click(screen.getByRole('button', { name: zh.retry }))
  await waitFor(() => expect(props.announceConnected).toHaveBeenCalledTimes(1))
  expect(call.mock.calls.filter(([request]) => request.op === 'pair-wired')).toHaveLength(1)
  expect(attempts).toBe(2)
})

it('does not announce a background connection or a result after manual close', async () => {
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
  expect(props.announceConnected).not.toHaveBeenCalled()
  pairWired()
  await screen.findByText(zh.preparingModel)
  fireEvent.click(screen.getByRole('button', { name: zh.close }))
  await act(async () => { finish({ connected: true, modelReady: true }) })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(props.announceConnected).not.toHaveBeenCalled()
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
  expect(c.ctx.slots.entries('settings.section').some(entry => entry.options.id === 'account')).toBe(false)
  expect(c.ctx.slots.entries('settings.onboarding').some(entry => entry.options.id === 'deepseek-official')).toBe(false)
  expect(c.ctx.slots.entries('shell.overlay').some(entry => entry.options.id === 'desktop-onboarding')).toBe(false)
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
    if (request.op === 'pair-wired') connected = true
    return connected ? paired : { connected: false }
  })
  vi.stubGlobal('quantumBox', { call: nativeCall })
  mock.unary('credentials/set', { ok: true, value: undefined })
  let selections = 0
  mock.unary('settings/mutate', (namespace: string) => namespace === 'agent-default-model' && ++selections === 1
    ? { ok: false, error: { code: 'settings/rejected', message: 'test rejection', details: {} } }
    : { ok: true, value: undefined })

  const client = await start()
  await waitFor(() => expect(nativeCall).toHaveBeenCalledWith({ op: 'reconnect' }))
  const entry = client.ctx.slots.entries('settings.launcher')[0]!
  const call = (entry.inject!() as BoxInjected).call!
  await expect(call({ op: 'pair-wired' })).resolves.toMatchObject({ connected: true, modelReady: false })
  await expect(call({ op: 'prepare-models' })).rejects.toThrow(/no available models|暂无可用模型/u)
  expect(mock.log.calls('settings/mutate')).toHaveLength(0)
  modelIds = ['box-model']
  await expect(call({ op: 'prepare-models' })).rejects.toThrow(/default box model|默认模型/u)
  await expect(call({ op: 'prepare-models' })).resolves.toMatchObject({ connected: true, modelReady: true })
  expect(selections).toBe(2)
  expect(mock.log.calls('settings/mutate').map(entry => entry.args[0])).toEqual([
    'llm-pi-ai', 'agent-default-model', 'agent-default-model',
  ])
  expect(nativeCall.mock.calls.filter(([request]) => request.op === 'pair-wired')).toHaveLength(1)
}, 60_000)
