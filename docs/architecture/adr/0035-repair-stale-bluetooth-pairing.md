# ADR 0035 · Repair stale Bluetooth pairing

Quantum Harness resumes the stored Bluetooth pairing first. If the resume handshake returns `not_owner` for the saved box, the desktop opens one fresh session in the existing `open` mode. It verifies the box's signed handshake against the saved fingerprint before sending its enrollment proof. A failed resume response does not grant trust in a new fingerprint.

Manual setup and Bluetooth reconnect use the same recovery. The box appends the current desktop key under its existing open enrollment policy. The desktop saves the refreshed connection profile after the connection succeeds. Recovery does not replay a Wi-Fi configuration operation that may already have reached the box.

If the box's own identity changed, the user can select it again in **连接盒子**.
