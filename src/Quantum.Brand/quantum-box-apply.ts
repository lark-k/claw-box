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
import { boxAutomaticRoute, orderedBoxModels } from './box-routing-policy.ts'
import { providerRegistrationFailure } from './quantum-provider-registration.ts'
import { QuantumBoxMenu, QuantumBoxSection, QuantumUpdateRequired, type BoxInjected } from './QuantumBox.tsx'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap { 'settings.box': BoxKey }
}

type NativeBridge = {
  call: (value: unknown) => Promise<unknown>
  providerRegistration?: (report: unknown) => Promise<unknown>
  ota?: true
}
type BoxConnection = {
  connected: true
  localPort: number
  token: string
  pairingId?: string
  contextWindow?: number
  connectionMode?: string
}
const getBridge = () => (globalThis as { quantumBox?: NativeBridge }).quantumBox
const pollInterval = 5000
const automaticModel = 'quantum-auto'
const boxProvider = 'quantum-box-device'
const registrationDelays = [0, 250, 500, 1000, 2000, 3000]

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
  const updateRequired = createSnapshotStore(false)
  let active: BoxConnection | undefined
  let modelReady = false
  let setupVerificationPending = false
  let providerMayExist = true
  let reconnectEnabled = true
  let retryDelay = pollInterval
  let nextRetry = 0
  let pending = 0
  let queue = Promise.resolve()
  let lastModels = ''
  let lastRefresh = 0

  const status = () => ({ connected: active !== undefined, modelReady, connectionMode: active?.connectionMode })
  // Keep companion operations and their provider changes in the same order.
  const serialize = <T,>(operation: () => Promise<T>): Promise<T> => {
    pending++
    const result = queue.then(operation).finally(() => { pending-- })
    queue = result.then(() => {}, () => {})
    return result
  }
  const clearConnection = () => {
    active = undefined
    modelReady = false
    lastModels = ''
  }
  const readHostCatalog = async () => {
    const reply = await ctx.remote.session.modelCatalog()
    return reply.ok ? reply.value : undefined
  }
  const removeModel = async () => {
    clearConnection()
    if (!providerMayExist) return
    const catalog = await readHostCatalog()
    if (catalog === undefined) throw new Error(t('removeModelFailed'))
    if (catalog.default.provider === boxProvider) {
      const selection = await ctx.remote.settings.mutate('agent-default-model', [
        { op: 'unset', path: ['provider'] }, { op: 'unset', path: ['model'] }, { op: 'unset', path: ['reasoningEffort'] },
      ], undefined)
      if (!selection.ok) throw new Error(t('removeModelFailed'))
    }
    const removed = await ctx.remote.settings.mutate('llm-pi-ai', [
      { op: 'unset', path: ['providers', boxProvider] },
    ], undefined)
    if (!removed.ok) throw new Error(t('removeModelFailed'))
    const credential = await ctx.remote.credentials.unset('QUANTUM_BOX_DEVICE_API_KEY')
    if (!credential.ok) throw new Error(t('removeCredentialFailed'))
    providerMayExist = false
  }
  const waitForHostModel = async (id: string, selected = false) => {
    for (const delay of registrationDelays) {
      if (delay > 0) await new Promise(resolve => { setTimeout(resolve, delay) })
      const catalog = await readHostCatalog().catch(() => undefined)
      if (catalog?.groups.some(group => group.id === boxProvider && group.models.some(model => model.id === id)) &&
          (!selected || catalog.default.provider === boxProvider && catalog.default.model === id)) return catalog
    }
    throw new Error(t(selected ? 'selectModelFailed' : 'boxModelRegistrationFailed'))
  }
  const liveTunnel = async (bridge: NativeBridge, connection: BoxConnection) => {
    const live = await bridge.call({ op: 'status' })
    return isConnected(live) && 'localPort' in live && live.localPort === connection.localPort
  }
  const applyModels = async (bridge: NativeBridge, connection: BoxConnection, verifyInference: boolean,
    onRegistrationFailure: (error: unknown, callFailed: boolean) => void) => {
    lastRefresh = Date.now()
    const update = bridge.ota === true ? await bridge.call({ op: 'update-state' }).catch(() => undefined) : undefined
    const mismatch = typeof update === 'object' && update !== null && 'mismatch' in update && update.mismatch === true
    updateRequired.set(mismatch)
    if (typeof update === 'object' && update !== null && 'enabled' in update && update.enabled === true
        && (mismatch || ('offline' in update && update.offline === true))) {
      if (providerMayExist) {
        try { await removeModel() } finally { active = connection }
      }
      return false
    }
    let value = await bridge.call({ op: 'models' })
    if (verifyInference) {
      // A recently joined box can return its cached empty catalog while its upstreams start.
      for (const delay of [1000, 3000, 6000, 10000]) {
        if (!Array.isArray(value) || value.length > 0) break
        await new Promise(resolve => { setTimeout(resolve, delay) })
        value = await bridge.call({ op: 'models' })
      }
    }
    if (!Array.isArray(value) || value.some(id => typeof id !== 'string' || id.length === 0 || id.length > 290))
      throw new Error(t('invalidModelList'))
    const ids = [...new Set(value as string[])].sort()
    const ordered = orderedBoxModels(ids)
    const routed = ordered.length > 0
    const preferred = routed ? boxAutomaticRoute : preferredBoxModel(ids)
    if (preferred === undefined) {
      if (verifyInference) throw new Error(t('noModels'))
      return false
    }
    const configuredIds = routed ? [boxAutomaticRoute] : ids
    const signature = JSON.stringify([connection.localPort, connection.contextWindow, configuredIds])
    if (lastModels === '') {
      providerMayExist = true
      const credential = await ctx.remote.credentials.set('QUANTUM_BOX_DEVICE_API_KEY', connection.token)
      if (!credential.ok) throw new Error(t('saveModelCredentialFailed'))
    }
    if (signature !== lastModels) {
      const provider = await Promise.resolve().then(() => ctx.remote.settings.mutate('llm-pi-ai', [{ op: 'set', path: ['providers', boxProvider], value: {
        displayName: 'Quantum Box', apiKeyEnv: 'QUANTUM_BOX_DEVICE_API_KEY', api: 'openai-completions',
        baseURL: `http://127.0.0.1:${connection.localPort}${typeof update === 'object' && update !== null
          && 'enabled' in update && update.enabled === true && 'desktop' in update && typeof update.desktop === 'string'
          ? `/app/${update.desktop}` : ''}/v1`,
        compat: { supportsDeveloperRole: false, maxTokensField: 'max_tokens', thinkingFormat: 'chat-template', chatTemplateKwargs: { enable_thinking: { $var: 'thinking.enabled' } } },
        ...(routed ? { retryPolicy: { mode: 'normal', maxRetries: 0 } } : {}),
        models: configuredIds.map(id => ({ id, input: ['text', 'image'], reasoningEfforts: { off: null, medium: 'medium' }, ...(connection.contextWindow ? { contextWindow: connection.contextWindow } : {}) })),
      } }], undefined)).catch((error: unknown) => {
        onRegistrationFailure(error, true)
        throw error
      })
      if (!provider.ok) {
        onRegistrationFailure(provider.error, false)
        throw new Error(t('configureModelFailed'))
      }
      lastModels = signature
    }
    const catalog = await waitForHostModel(preferred)
    if (verifyInference) {
      let verified = false
      for (const model of routed ? ordered : [preferred]) {
        if (await bridge.call({ op: 'verify-model', model }).catch(() => false) === true) {
          verified = true
          break
        }
      }
      if (!verified) throw new Error(t('prepareModelFailed'))
    }
    if (catalog.default.provider !== boxProvider || catalog.default.model !== preferred) {
      const selection = await ctx.remote.settings.mutate('agent-default-model', [
        { op: 'set', path: ['provider'], value: boxProvider }, { op: 'set', path: ['model'], value: preferred },
        { op: 'unset', path: ['reasoningEffort'] },
      ], undefined)
      if (!selection.ok) throw new Error(t('selectModelFailed'))
    }
    await waitForHostModel(preferred, true)
    if (verifyInference && !await liveTunnel(bridge, connection)) throw new Error(t('connectionLost'))
    return true
  }

  const configureModels = async (bridge: NativeBridge, connection: BoxConnection, verifyInference: boolean) => {
    // Bind the box before catalog or credential requests can outlive its tunnel.
    let operationId: string | undefined
    try {
      if (bridge.providerRegistration) {
        operationId = globalThis.crypto.randomUUID()
        await bridge.providerRegistration({ phase: 'started', operationId,
          pairingId: connection.pairingId, port: connection.localPort })
      }
    } catch { operationId = undefined }

    let failure: ReturnType<typeof providerRegistrationFailure> | undefined
    try {
      return await applyModels(bridge, connection, verifyInference, (error, callFailed) => {
        failure = providerRegistrationFailure(error, callFailed)
      })
    } finally {
      if (operationId) void Promise.resolve().then(() => bridge.providerRegistration?.({
        phase: 'finished', operationId, ...failure,
      })).catch(() => undefined)
    }
  }

  const connect = async (bridge: NativeBridge, request: Record<string, unknown>) => {
    const value = await bridge.call(request)
    if (!isConnected(value)) {
      clearConnection()
      if (typeof value !== 'object' || value === null || !('connected' in value) || value.connected !== false ||
          ('host' in value && typeof value.host === 'string')) throw new Error(t('connectionLost'))
      if (request.op === 'reconnect') {
        await removeModel()
        reconnectEnabled = false
      }
      return status()
    }
    if (active !== undefined) await removeModel()
    const connection = value as BoxConnection
    if (typeof connection.token !== 'string' || !Number.isInteger(connection.localPort) ||
        connection.localPort < 1 || connection.localPort > 65535) throw new Error(t('invalidModelInfo'))
    active = connection
    if (request.op !== 'reconnect') setupVerificationPending = true
    reconnectEnabled = true
    retryDelay = pollInterval
    nextRetry = 0
    return status()
  }
  const call = async (request: Record<string, unknown>): Promise<unknown> => {
    const bridge = getBridge()
    if (bridge === undefined) throw new Error(t('desktopOnly'))
    if (request.op === 'status') return status()
    if (request.op === 'update-state' || request.op === 'update-check' || request.op === 'update-install') return bridge.call(request)
    if (request.op === 'discover' || request.op === 'current-wifi') return bridge.call(request)
    return serialize(async () => {
      if (request.op === 'prepare-models') {
        if (active === undefined || !await liveTunnel(bridge, active).catch(() => false)) {
          clearConnection()
          await connect(bridge, { op: 'reconnect' })
          if (active === undefined) return status()
        }
        setupVerificationPending = true
        modelReady = false
        modelReady = await configureModels(bridge, active, true)
        setupVerificationPending = false
        return status()
      }
      if (request.op === 'disconnect') {
        reconnectEnabled = false
        setupVerificationPending = false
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
      if (await liveTunnel(bridge, active).catch(() => false)) {
        if (!setupVerificationPending && Date.now() - lastRefresh >= (modelReady ? 30000 : pollInterval)) {
          modelReady = await configureModels(bridge, active, false).catch(() => false)
        }
        return
      }
      clearConnection()
    }
    if (Date.now() < nextRetry) return
    try {
      await connect(bridge, { op: 'reconnect' })
      if (active !== undefined && !setupVerificationPending)
        modelReady = await configureModels(bridge, active, false).catch(() => false)
    } catch {
      nextRetry = Date.now() + retryDelay
      retryDelay = Math.min(retryDelay * 2, 60000)
      clearConnection()
    }
  }
  const injected = (): BoxInjected => ({
    hooks: { box: form },
    ...(getBridge() === undefined ? {} : { call }),
    ...(getBridge()?.ota === true ? { ota: true } : {}),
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
    name: 'shell.overlay', id: 'quantum-box.update-required', locale: 'settings.box',
    inject: () => ({ hooks: { updateRequired }, call }),
  }, QuantumUpdateRequired))
  ctx.slots.inject('settings.launcher', () => ctx.slots.register({
    name: 'settings.launcher', locale: 'settings.box', inject: injected,
  }, QuantumBoxMenu))
  ctx.slots.inject('settings.section', () => ctx.slots.register({
    name: 'settings.section', id: 'quantum-box', order: -10, label: () => t('title'), locale: 'settings.box', inject: injected,
  }, QuantumBoxSection))
}
