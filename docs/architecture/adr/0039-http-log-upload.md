# ADR 0039 · HTTP and HTTPS log upload endpoints

The box and Windows desktop use the scheme in the configured log receiver URL. Both accept HTTP and HTTPS on `/api/v1/diagnostics/logs`. HTTPS continues to validate the server certificate. HTTP sends the box token and events without transport encryption.

The box returns the configured URL to paired desktops through the existing authenticated connection. An existing desktop cache keeps its stored endpoint until refreshed. OTA manifests and packages continue to use their existing transport requirements.
