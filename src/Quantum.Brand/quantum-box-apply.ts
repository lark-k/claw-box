/** Quantum composition uses the existing settings service without an account dependency. */
import { createSnapshotStore } from '@deepseek-ai/dsh-client-store'
import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-client-ui-settings/client'
import type {} from '@deepseek-ai/dsh-client-locale/client'
import type {} from '@deepseek-ai/dsh-client-ui-renderer/client'
import type {} from '@deepseek-ai/dsh-client-ui-layout/client'
import type {} from '@deepseek-ai/dsh-api-remotes/client'
import type { BoxSettings } from '../box-settings.ts'
import { validBoxHost } from '../box-settings.ts'
import { en, zh, type BoxKey } from './box-locales.ts'
import { QuantumBoxMenu, QuantumBoxSection, QuantumBoxToast, type BoxInjected } from './QuantumBox.tsx'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap { 'settings.box': BoxKey }
}

type NativeBridge = { call: (value: unknown) => Promise<unknown> }
type BoxConnection = {
  connected: true
  localPort: number
  token: string
  contextWindow?: number
  connectionMode?: string
}
const getBridge = () => (globalThis as { quantumBox?: NativeBridge }).quantumBox

function isConnected(value: unknown): value is { connected: true } {
  return typeof value === 'object' && value !== null && 'connected' in value && value.connected === true
}

/** Register only device UI, with no account watch, sign-in or onboarding effects. */
export function applyQuantumBox(ctx: Context): void {
  ctx.effect(() => ctx.locale.register('settings.box', { en, zh, ja: en, es: en, fr: en, de: en, ru: en, pt: en }), 'quantum: box copy')
  const t = ctx.locale.bind('settings.box')
  const form = ctx.configForms.get<BoxSettings>('ui-settings-account')
  const notice = createSnapshotStore(0)
  let noticeSequence = 0
  let active: BoxConnection | undefined
  let modelReady = false
  let foreground = false
  let revision = 0
  let maintenance: Promise<void> | undefined
  let lastModels = ''
  let lastRefresh = 0

  const status = () => ({ connected: active !== undefined, modelReady, connectionMode: active?.connectionMode })
  const removeModel = async () => {
    const removed = await ctx.remote.settings.mutate('llm-pi-ai', [
      { op: 'unset', path: ['providers', 'quantum-box-device'] },
    ], undefined)
    if (!removed.ok) throw new Error(t('removeModelFailed'))
    const credential = await ctx.remote.credentials.unset('QUANTUM_BOX_DEVICE_API_KEY')
    if (!credential.ok) throw new Error(t('removeCredentialFailed'))
    active = undefined
    modelReady = false
    lastModels = ''
  }
  const rememberConnection = (value: { connected: true }) => {
    const connection = value as BoxConnection
    if (typeof connection.token !== 'string' || !Number.isInteger(connection.localPort))
      throw new Error(t('invalidModelInfo'))
    active = connection
    modelReady = false
    lastModels = ''
  }
  const configureModels = async (bridge: NativeBridge, connection: BoxConnection, select: boolean) => {
    const value = await bridge.call({ op: 'models' })
    if (!Array.isArray(value) || value.some(id => typeof id !== 'string' || id.length === 0 || id.length > 290))
      throw new Error(t('invalidModelList'))
    const ids = [...new Set(value as string[])]
    const firstModel = ids[0]
    if (select && firstModel === undefined) throw new Error(t('noModels'))
    const signature = JSON.stringify([connection.localPort, connection.contextWindow, ids])
    if (select) {
      const credential = await ctx.remote.credentials.set('QUANTUM_BOX_DEVICE_API_KEY', connection.token)
      if (!credential.ok) throw new Error(t('saveModelCredentialFailed'))
    }
    if (signature !== lastModels) {
      const provider = await ctx.remote.settings.mutate('llm-pi-ai', [{ op: 'set', path: ['providers', 'quantum-box-device'], value: {
        displayName: 'Quantum Box', apiKeyEnv: 'QUANTUM_BOX_DEVICE_API_KEY', api: 'openai-completions',
        baseURL: `http://127.0.0.1:${connection.localPort}/v1`,
        compat: { supportsDeveloperRole: false, maxTokensField: 'max_tokens', thinkingFormat: 'chat-template', chatTemplateKwargs: { enable_thinking: { $var: 'thinking.enabled' } } },
        models: ids.map(id => ({ id, input: ['text', 'image'], reasoningEfforts: { off: null, medium: 'medium' }, ...(connection.contextWindow ? { contextWindow: connection.contextWindow } : {}) })),
      } }], undefined)
      if (!provider.ok) throw new Error(t('configureModelFailed'))
      lastModels = signature
    }
    if (select && firstModel !== undefined) {
      const selection = await ctx.remote.settings.mutate('agent-default-model', [
        { op: 'set', path: ['provider'], value: 'quantum-box-device' }, { op: 'set', path: ['model'], value: firstModel },
        { op: 'unset', path: ['reasoningEffort'] },
      ], undefined)
      if (!selection.ok) throw new Error(t('selectModelFailed'))
      modelReady = true
    }
    lastRefresh = Date.now()
  }
  const readStatus = async (bridge: NativeBridge) => {
    if (foreground || maintenance !== undefined) return status()
    const readRevision = revision
    const value = await bridge.call({ op: 'status' })
    if (foreground || maintenance !== undefined || readRevision !== revision) return status()
    const connection = active
    if (connection === undefined) return status()
    if (!isConnected(value)) {
      maintenance = removeModel()
    } else if (modelReady && Date.now() - lastRefresh >= 30000) {
      maintenance = configureModels(bridge, connection, false)
    }
    if (maintenance !== undefined) {
      try { await maintenance } finally { maintenance = undefined }
    }
    return status()
  }
  const call = async (request: Record<string, unknown>): Promise<unknown> => {
    const bridge = getBridge()
    if (bridge === undefined) throw new Error(t('desktopOnly'))
    if (request.op === 'status') return readStatus(bridge)
    if (request.op === 'discover' || request.op === 'current-wifi') return bridge.call(request)
    if (foreground) throw new Error(t('connectionBusy'))
    foreground = true
    revision++
    try {
      await maintenance?.catch(() => {})
      if (request.op === 'prepare-models') {
        if (active === undefined || !isConnected(await bridge.call({ op: 'status' }))) {
          if (active !== undefined) await removeModel()
          return status()
        }
        await configureModels(bridge, active, true)
        return status()
      }
      const value = await bridge.call(request)
      if (request.op === 'disconnect') {
        await removeModel()
        return status()
      }
      if (!isConnected(value)) return value
      rememberConnection(value)
      if (request.op === 'reconnect' && active !== undefined) await configureModels(bridge, active, true)
      return status()
    } finally {
      foreground = false
    }
  }
  const injected = (): BoxInjected => ({
    hooks: { box: form },
    ...(getBridge() === undefined ? {} : { call }),
    announceConnected: () => { notice.set(++noticeSequence) },
    save: (host, port, revision) => {
      if (!validBoxHost(host) || !Number.isInteger(port) || port < 1 || port > 65535) return Promise.resolve(false)
      return form.mutate([{ op: 'set', path: ['boxHost'], value: host }, { op: 'set', path: ['boxSshPort'], value: port }], revision)
    },
  })
  ctx.effect(() => {
    if (getBridge() === undefined) return () => {}
    void call({ op: 'reconnect' }).catch(() => {})
    const timer = setInterval(() => { void call({ op: 'status' }).catch(() => {}) }, 5000)
    return () => { clearInterval(timer) }
  }, 'quantum: reconnect box')
  ctx.slots.inject('shell.overlay', () => ctx.slots.register({
    name: 'shell.overlay', id: 'quantum-box.connected', locale: 'settings.box',
    inject: () => ({ hooks: { notice }, dismiss: (shown: number) => { if (shown === notice.getSnapshot()) notice.set(0) } }),
  }, QuantumBoxToast))
  ctx.slots.inject('settings.launcher', () => ctx.slots.register({
    name: 'settings.launcher', locale: 'settings.box', inject: injected,
  }, QuantumBoxMenu))
  ctx.slots.inject('settings.section', () => ctx.slots.register({
    name: 'settings.section', id: 'quantum-box', order: -10, label: () => t('title'), locale: 'settings.box', inject: injected,
  }, QuantumBoxSection))
}
