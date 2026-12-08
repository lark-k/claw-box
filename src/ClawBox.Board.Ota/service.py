"""Paired, loopback-only control surface for application updates."""

from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import sys
from threading import Thread
import time

from cryptography.exceptions import InvalidSignature

from release import decode, parse_json, version
from updater import Updater


PROOF = b"clawbox-ota-request-v1\0"


class Authority:
    def __init__(self, owners, load_key):
        self.owners = owners
        self.load_key = load_key
        self.challenges = OrderedDict()

    def issue(self):
        now = time.monotonic()
        while self.challenges and (next(iter(self.challenges.values())) <= now or len(self.challenges) >= 256):
            self.challenges.popitem(last=False)
        nonce = secrets.token_hex(32)
        self.challenges[nonce] = now + 20
        return nonce

    def check(self, body, operation, target):
        nonce = body["nonce"]
        expiry = self.challenges.pop(nonce, 0)
        if expiry <= time.monotonic() or body["key"] not in self.owners():
            raise PermissionError("Unknown challenge or pairing")
        message = PROOF + f"{nonce}\0{operation}\0{target}".encode("ascii")
        self.load_key(body["key"]).verify(decode(body["proof"], 64), message)


class Control(HTTPServer):
    def __init__(self, updater, authority, address=("127.0.0.1", 18793)):
        if address[0] != "127.0.0.1":
            raise ValueError("OTA control must bind to loopback")
        self.updater = updater
        self.authority = authority
        self.job = None
        super().__init__(address, Handler)

    def run_update(self, target):
        try:
            self.updater.update(target)
        except Exception as error:
            print(f"OTA job {target} ended with {type(error).__name__}", flush=True)

    def request_update(self, target):
        if self.job and self.job.is_alive():
            status = self.updater.status()
            return (202, status) if status["target"] == target else (409, status)
        if self.updater.status()["phase"] == "rollback_failed":
            return 409, {"error": "operator_recovery_required"}
        if version(target) <= version(self.updater.installed()):
            return 409, {"error": "target_is_not_newer"}
        self.updater.record("queued", target)
        self.job = Thread(target=self.run_update, args=(target,), daemon=True)
        self.job.start()
        return 202, self.updater.status()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def log_message(self, *_args):
        pass

    def respond(self, status, value):
        data = json.dumps(value, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/challenge" and not self.headers.get("Origin"):
            self.respond(200, {"nonce": self.server.authority.issue()})
        else:
            self.respond(404, {"error": "unsupported_endpoint"})

    def request_body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or self.headers.get("Transfer-Encoding") or self.headers.get("Origin"):
            raise ValueError("Unexpected HTTP framing")
        length = int(lengths[0])
        if not 0 < length <= 2048 or self.headers.get_content_type() != "application/json":
            raise ValueError("Unexpected request size or content")
        body = parse_json(self.rfile.read(length))
        if not isinstance(body, dict) or body.keys() != {"nonce", "key", "proof", "target"}:
            raise ValueError("Invalid request fields")
        if not all(isinstance(value, str) for value in body.values()):
            raise ValueError("Invalid request value")
        return body

    def do_POST(self):
        operation = self.path.removeprefix("/")
        if operation not in {"release", "status", "start"}:
            self.respond(404, {"error": "unsupported_endpoint"})
            return
        try:
            body = self.request_body()
            target = body["target"]
            if operation == "start":
                version(target)
            elif target:
                raise ValueError("Unexpected target")
            self.server.authority.check(body, operation, target)
        except (PermissionError, InvalidSignature):
            self.respond(403, {"error": "pairing_proof_required"})
            return
        except (ValueError, OSError, KeyError):
            self.respond(400, {"error": "invalid_request"})
            return
        if operation == "release":
            status = self.server.updater.status()
            self.respond(200, {"release": self.server.updater.installed(),
                               "channel": self.server.updater.configuration["channel"],
                               "phase": status["phase"]})
        elif operation == "status":
            self.respond(200, self.server.updater.status())
        else:
            self.respond(*self.server.request_update(target))


def main():
    updater = Updater()
    if sys.argv[1:] == ["--restore-before-boot"]:
        status = updater.status()
        if status["phase"] in {"activating", "checking_health", "rolling_back", "rollback_failed"}:
            updater.switch(status["previous"])
        return
    if sys.argv[1:]:
        raise SystemExit("Unsupported updater argument")
    sys.path.insert(0, "/opt/clawbox-network")
    from clawbox_network.protocol import Owners, owner_key

    updater.recover()
    with Control(updater, Authority(Owners().keys, owner_key)) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
