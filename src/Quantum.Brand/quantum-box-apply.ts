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
const pollInterval = 5000
const automaticModel = 'quantum-auto'

/** Compatibility ordering for boxes that still return individual upstream models. */
function preferredBoxModel(ids: readonly string[]): string | undefined {
  if (ids.includes(automaticModel)) return automaticModel
  const ranked = ids.map(id => {
    const name = id.slice(id.indexOf('::') >= 0 ? id.indexOf('::') + 2 : 0)
    const size = Number(/(?:^|[^a-z0-9])(\d+(?:\.\d+)?)b(?:$|[^a-z0-9])/iu.exec(name)?.[1] ?? 0)
    const version = /\bqwen[- ]?(\d+)(?:\.(\d+))?/iu.exec(name)
    return { id, size, major: Number(version?.[1] ?? 0), minor: Number(version?.[2] ?? 0) }
  })
  ranked.sort((a, b) => Number(b.size === 122) - Number(a.size === 122)
    || b.major - a.major || b.minor - a.minor || b.size - a.size)
  return ranked[0]?.id
}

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
  let providerMayExist = true
  let reconnectEnabled = true
  let retryDelay = pollInterval
  let nextRetry = 0
  let pending = 0
  let queue = Promise.resolve()
  let lastModels = ''
  let lastSelected: string | undefined
  let lastRefresh = 0

  const status = () => ({ connected: active !== undefined, modelReady, connectionMode: active?.connectionMode })
  // Keep companion operations and their provider changes in the same order.
  const serialize = <T,>(operation: () => Promise<T>): Promise<T> => {
    pending++
    const result = queue.then(operation).finally(() => { pending-- })
    queue = result.then(() => {}, () => {})
    return result
  }
  const removeModel = async () => {
    active = undefined
    modelReady = false
    lastModels = ''
    if (!providerMayExist) return
    const removed = await ctx.remote.settings.mutate('llm-pi-ai', [
      { op: 'unset', path: ['providers', 'quantum-box-device'] },
    ], undefined)
    if (!removed.ok) throw new Error(t('removeModelFailed'))
    const credential = await ctx.remote.credentials.unset('QUANTUM_BOX_DEVICE_API_KEY')
    if (!credential.ok) throw new Error(t('removeCredentialFailed'))
    providerMayExist = false
  }
  const configureModels = async (bridge: NativeBridge, connection: BoxConnection, requireModel: boolean) => {
    lastRefresh = Date.now()
    const value = await bridge.call({ op: 'models' })
    if (!Array.isArray(value) || value.some(id => typeof id !== 'string' || id.length === 0 || id.length > 290))
      throw new Error(t('invalidModelList'))
    const ids = [...new Set(value as string[])].sort()
    const preferred = preferredBoxModel(ids)
    if (requireModel && preferred === undefined) throw new Error(t('noModels'))
    const signature = JSON.stringify([connection.localPort, connection.contextWindow, ids])
    if (lastModels === '') {
      providerMayExist = true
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
    if (preferred !== undefined && preferred !== lastSelected) {
      const selection = await ctx.remote.settings.mutate('agent-default-model', [
        { op: 'set', path: ['provider'], value: 'quantum-box-device' }, { op: 'set', path: ['model'], value: preferred },
        { op: 'unset', path: ['reasoningEffort'] },
      ], undefined)
      if (!selection.ok) throw new Error(t('selectModelFailed'))
      lastSelected = preferred
    }
    return preferred !== undefined
  }
  const connect = async (bridge: NativeBridge, request: Record<string, unknown>) => {
    const value = await bridge.call(request)
    if (!isConnected(value)) {
      await removeModel()
      if (typeof value !== 'object' || value === null || !('connected' in value) || value.connected !== false ||
          ('host' in value && typeof value.host === 'string')) throw new Error(t('connectionLost'))
      if (request.op === 'reconnect') reconnectEnabled = false
      return status()
    }
    if (active !== undefined) await removeModel()
    const connection = value as BoxConnection
    if (typeof connection.token !== 'string' || !Number.isInteger(connection.localPort) ||
        connection.localPort < 1 || connection.localPort > 65535) throw new Error(t('invalidModelInfo'))
    if (request.op === 'reconnect') {
      modelReady = await configureModels(bridge, connection, false)
    }
    active = connection
    reconnectEnabled = true
    retryDelay = pollInterval
    nextRetry = 0
    return status()
  }
  const call = async (request: Record<string, unknown>): Promise<unknown> => {
    const bridge = getBridge()
    if (bridge === undefined) throw new Error(t('desktopOnly'))
    if (request.op === 'status') return status()
    if (request.op === 'discover' || request.op === 'current-wifi') return bridge.call(request)
    return serialize(async () => {
      if (request.op === 'prepare-models') {
        if (active === undefined || !isConnected(await bridge.call({ op: 'status' }))) {
          if (active !== undefined) await removeModel()
          return status()
        }
        modelReady = await configureModels(bridge, active, true)
        return status()
      }
      if (request.op === 'disconnect') {
        reconnectEnabled = false
        try { await bridge.call(request) } finally { await removeModel() }
        return status()
      }
      if (request.op === 'pair-wired' || request.op === 'pair-wireless' || request.op === 'reconnect')
        return connect(bridge, request)
      return bridge.call(request)
    })
  }
  const maintainConnection = async (bridge: NativeBridge) => {
    if (active !== undefined) {
      const live = await bridge.call({ op: 'status' }).catch(() => undefined)
      if (isConnected(live) && 'localPort' in live && live.localPort === active.localPort) {
        if (lastModels !== '' && Date.now() - lastRefresh >= 30000)
          modelReady = await configureModels(bridge, active, false)
        return
      }
      await removeModel()
    }
    if (Date.now() < nextRetry) return
    try {
      await connect(bridge, { op: 'reconnect' })
    } catch {
      nextRetry = Date.now() + retryDelay
      retryDelay = Math.min(retryDelay * 2, 60000)
      await removeModel()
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
    const bridge = getBridge()
    if (bridge === undefined) return () => {}
    const check = () => {
      if (pending === 0 && reconnectEnabled) void serialize(() => maintainConnection(bridge)).catch(() => {})
    }
    check()
    const timer = setInterval(check, pollInterval)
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
