# 0040. Give Quantum Harness a separate Windows data home

Quantum and official DeepSeek Harness previously both opened the desktop profile under the same Harness home. An incompatible custom provider in that profile could prevent Quantum's model adapter from starting, even with a working box connection.

Packaged Quantum Desktop and its bundled Windows CLI use `%LOCALAPPDATA%/QuantumHarnessNext/installed-harness` as their Harness home and its `agents` subdirectory for user agent configuration. The desktop profile is `profiles/desktop` inside that home. The launchers set both roots for their own processes and children. The development preview uses `preview-harness` beside the installed home. Earlier previews used the sibling directory `harness`, which may still contain preview data. Quantum's Windows CLI is named `quantum-harness` and has its own PATH ownership record.

The first launch initializes a fresh profile. Existing shared chats, settings, credentials, and plugins stay in the previous home. The existing Quantum box pairing and Electron state keep their current locations. The installer and updater retain their existing product identity.
