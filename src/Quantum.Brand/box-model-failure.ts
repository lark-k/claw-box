const boxProvider = 'quantum-box-device'

/** Route presentation by the failed request, including older missing-route records. */
export function boxModelFailure(code: unknown, message?: string, provider?: string) {
  const legacyBoxAdapter = (code === undefined || code === 'UNKNOWN' || code === 'NO_ADAPTER')
    && message === 'no adapter registered for provider "quantum-box-device"'
  if (legacyBoxAdapter && (provider === undefined || provider === boxProvider)) return 'boxFailure.unavailable'
  if (provider !== boxProvider) return undefined

  switch (code) {
    case 'TRANSPORT': return 'boxFailure.transport'
    case 'TIMEOUT': return 'boxFailure.timeout'
    case 'STREAM_CLOSED': return 'boxFailure.streamClosed'
    case 'NO_ADAPTER':
    case 'UNKNOWN_MODEL':
    case 'SERVER':
      return 'boxFailure.unavailable'
    default: return undefined
  }
}
