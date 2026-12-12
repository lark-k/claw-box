const codes = ['settings/rejected', 'settings/conflict', 'gateway/bad-request', 'gateway/internal',
  'gateway/cancelled', 'gateway/transport', 'gateway/forbidden', 'gateway/unauthorized', 'gateway/timeout']
const reasons = ['PROVIDER_NOT_CONFIGURABLE', 'SETTINGS_REJECTED', 'SETTINGS_CALL_FAILED']

/** Project RPC errors to fixed, credential-free attributes before crossing IPC. */
export function providerRegistrationFailure(error: unknown, callFailed: boolean) {
  const details = typeof error === 'object' && error !== null ? error as { code?: unknown; message?: unknown } : undefined
  const code = typeof details?.code === 'string' && codes.includes(details.code) ? details.code : 'UNKNOWN'
  if (callFailed) return { code, reason: 'SETTINGS_CALL_FAILED' }
  const missingProvider = details?.message === 'Plugin entry "llm-pi-ai" is no longer configurable'
    || details?.message === 'No configurable plugin entry "llm-pi-ai"'
  return { code, reason: code === 'settings/rejected' && missingProvider ? 'PROVIDER_NOT_CONFIGURABLE' : 'SETTINGS_REJECTED' }
}

/** Validate the renderer's report again at the process boundary. */
export function providerRegistrationAttributes(code: unknown, reason: unknown) {
  if (typeof code !== 'string' || (code !== 'UNKNOWN' && !codes.includes(code))
    || typeof reason !== 'string' || !reasons.includes(reason)) return undefined
  return { operation: 'register-provider', outcome: 'failed', code, reason }
}
