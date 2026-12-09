# Box setup TODOs

## High severity

- **SSH authorization lost.** A reachable box can reject the saved desktop SSH key. Reconnect currently falls back to Bluetooth only after a network failure. Route SSH authentication rejection through Bluetooth repair for the saved box.
- **Corrupt desktop pairing state.** An invalid profile can prevent the companion from opening, and a partial key pair blocks setup. Let the user recover from the connection screen, preserve damaged files for diagnosis, and rebuild the public key when the private key is usable.
- **Model credential capacity, lower frequency.** Issuing the 1,001st per-desktop credential can cause the gateway to reject the entire list. Enforce capacity before writing, preserve working credentials, and provide a way to reclaim stale entries.

## Medium severity

- **Stale model token.** SSH can succeed while the gateway rejects the stored credential. Refresh it through the verified pairing session and retry model setup.
- **Windows Wi-Fi access blocks Bluetooth discovery.** An Ethernet-only desktop or denied location access can stop discovery before the Bluetooth scan. Scan first, reuse a reachable network, and request Wi-Fi details only when the box needs them.
- **Model readiness blocks setup completion.** When the box is connected but inference is unavailable or an update is required, show connectivity separately and let the user retry model setup without pairing again.
