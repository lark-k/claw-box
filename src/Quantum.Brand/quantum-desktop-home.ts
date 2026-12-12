import { win32 } from 'node:path'

/** Roots assigned to the packaged Windows shell before its first profile or Host lookup. */
export function quantumDesktopHome(localAppData: string | undefined, preview: boolean) {
  if (!localAppData || !/^[a-z]:[\\/]/i.test(localAppData)) {
    throw new Error('Quantum Harness requires a local Windows application data directory.')
  }
  const home = win32.join(localAppData, 'QuantumHarnessNext', preview ? 'preview-harness' : 'installed-harness')
  return { DSH_HOME: home, DSH_AGENTS_HOME: win32.join(home, 'agents') }
}
