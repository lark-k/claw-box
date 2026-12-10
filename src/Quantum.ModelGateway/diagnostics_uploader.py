"""Durable box diagnostics with a single outbound upload worker."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import datetime
import email.utils
import http.client
import json
import os
from pathlib import Path
import random
import re
import socket
import time
import uuid

from diagnostic_events import (
    CONFIG_FILE, EVENTS, RELEASE_ID, SERIAL_FILE, SOCKET, TOKEN_FORMAT, VERSION,
    diagnostics_endpoint, gateway_attributes, identifier, serial_number,
)

LEVELS = ("trace", "debug", "info", "warning", "error", "critical", "off")
SEGMENT = 5 * 1024 * 1024
MAX_BODY = 256 * 1024
BATCH_END = b"]}"
WEEK = 7 * 86400
SEGMENT_NAME = re.compile(r"\d{16}-[0-9a-f-]{36}\.jsonl")


def read_json(path, fallback):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback


def save(path, data):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as output:
        json.dump(data, output)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)


def retry_after(value):
    if not value:
        return 0
    try:
        return max(0, int(value) if value.isascii() and value.isdecimal()
                   else email.utils.parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 0


class Uploader:
    def __init__(self, directory, version, post, executor=None, *, serial):
        self.dir = Path(directory)
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.post = post
        self.executor = executor
        self.version = version
        identity = json.dumps({"serialNumber": serial_number(serial)}, separators=(",", ":")).encode("ascii")
        self.batch_start = identity[:-1] + b',"events":['
        self.envelope_bytes = len(self.batch_start) + len(BATCH_END)
        self.max_record_bytes = MAX_BODY - self.envelope_bytes
        self.active = None
        self.cursor = read_json(self.dir / "checkpoint.json", {})
        self.status = read_json(self.dir / "status.json", {"dropped": 0})
        self.last_status = 0
        self.policy, self.expiry, self.poll = 3, 0, 0
        self.due, self.retry, self.failures = time.monotonic() + random.uniform(1, 3), 0, 0
        self.poll = self.due
        self.blocked = False
        self.records_since_send = self.bytes_since_send = 0
        for file in self.files():
            data = file.read_bytes()
            if data and not data.endswith(b"\n"):
                with file.open("rb+") as output:
                    output.truncate(data.rfind(b"\n") + 1)

    def files(self):
        return sorted(path for path in self.dir.iterdir() if SEGMENT_NAME.fullmatch(path.name))

    def position(self, file):
        return self.cursor.get("offset", 0) if self.cursor.get("file") == file.name else 0

    def level(self):
        return self.policy if time.monotonic() < self.expiry else 3

    def record(self, name, severity, attrs=None, *, event_version=None, **ids):
        if LEVELS.index(severity) < self.level():
            return
        event = {
            "eventId": str(uuid.uuid4()), "version": event_version or self.version, "eventName": name, "severity": severity,
            "occurredAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "component": ".".join(name.split(".")[:2]) if name.startswith("box.") else "box.diagnostics",
            "attributes": attrs or {},
        }
        for key in ("pairingId", "operationId"):
            if value := identifier(ids.get(key)):
                event[key] = value
        line = json.dumps(event, separators=(",", ":")).encode() + b"\n"
        if len(line) - 1 > self.max_record_bytes:
            self.drop(1)
            return
        if self.active is None or self.active.stat().st_size + len(line) > SEGMENT:
            self.active = self.dir / f"{int(time.time() * 1000):016d}-{uuid.uuid4()}.jsonl"
            self.active.touch(mode=0o600)
        with self.active.open("ab") as output:
            output.write(line)
        self.prune()
        self.records_since_send += 1
        self.bytes_since_send += len(line) + 1
        full = self.records_since_send >= 100 or self.bytes_since_send >= MAX_BODY - 1024
        self.due = min(self.due, time.monotonic() + (0 if full or severity in ("error", "critical") else 30))

    def receive(self, value):
        name = value.get("eventName") if isinstance(value, dict) else None
        if isinstance(name, str) and name in EVENTS:
            dropped = value.get("transportDropped")
            if type(dropped) is int and 0 < dropped <= 2**53 - 1:
                self.drop(dropped)
            version = value.get("version")
            self.record(name, EVENTS[name], gateway_attributes(value), event_version=version if isinstance(version, str) and RELEASE_ID.fullmatch(version) else None,
                        pairingId=value.get("pairingId"), operationId=value.get("operationId"))

    def persist(self, force=False):
        now = time.monotonic()
        if force or now - self.last_status >= 5:
            self.status["pending"] = sum(file.read_bytes()[self.position(file):].count(b"\n") for file in self.files())
            save(self.dir / "status.json", self.status)
            self.last_status = now

    def drop(self, count):
        self.status["dropped"] += count
        if "outage" in self.status:
            self.status["outageDrops"] = self.status.get("outageDrops", 0) + count
        self.persist()

    def prune(self):
        files = [(file, file.stat().st_size) for file in self.files()]
        total = sum(size for _, size in files)
        for file, size in files:
            if total <= 4 * SEGMENT and time.time() - int(file.name[:16]) / 1000 <= WEEK:
                break
            count = file.read_bytes()[self.position(file):].count(b"\n")
            self.remove(file)
            self.drop(count)
            total -= size

    def remove(self, file):
        file.unlink()
        if self.active == file:
            self.active = None

    def batch(self):
        for file in self.files():
            size, rows = self.envelope_bytes, []
            with file.open("rb") as source:
                source.seek(self.position(file))
                while line := source.readline():
                    if not line.endswith(b"\n"):
                        break
                    length = len(line) - 1
                    if not rows and length > self.max_record_bytes:
                        self.acknowledge(file, source.tell(), remove_consumed=False)
                        self.drop(1)
                        continue
                    addition = length + bool(rows)
                    if len(rows) == 100 or size + addition > MAX_BODY:
                        return file, rows, True
                    size += addition
                    rows.append((line[:-1], source.tell()))
            if rows:
                return file, rows, len(rows) == 100
            self.remove(file)
        return None, [], False

    def acknowledge(self, file, offset, remove_consumed=True):
        if not file.exists():
            return False
        self.cursor = {"file": file.name, "offset": offset}
        save(self.dir / "checkpoint.json", self.cursor)
        if remove_consumed and offset == file.stat().st_size:
            self.remove(file)
        return True

    def failure(self, code, wait=0):
        first = "outage" not in self.status
        self.status.setdefault("outage", time.time())
        self.status["failure"] = code
        self.persist(first)
        self.failures += 1
        self.retry = time.monotonic() + max(wait, min(300, 2 ** min(self.failures, 9)) * random.uniform(.5, 1))

    def apply_policy(self, payload):
        now = time.monotonic()
        self.poll = now + 300
        policy = payload.get("policy") if isinstance(payload, dict) else None
        if not isinstance(policy, dict):
            return
        level, ttl, poll = (policy.get(key) for key in ("minimumSeverity", "validForSeconds", "pollAfterSeconds"))
        if level in LEVELS and type(ttl) is int and type(poll) is int and 0 < poll <= ttl <= 86400:
            self.policy, self.expiry, self.poll = LEVELS.index(level), now + ttl, now + poll

    async def deliver(self, file, rows):
        if self.blocked or (rows and (self.level() == 6 or not file.exists())):
            return False
        try:
            body = self.batch_start + b",".join(row[0] for row in rows) + BATCH_END
            status, payload, after = await asyncio.get_running_loop().run_in_executor(self.executor, self.post, body)
        except (OSError, http.client.HTTPException):
            self.failure("network")
            return False
        if status == 200:
            self.failures = self.retry = 0
            self.apply_policy(payload)
            if rows:
                self.acknowledge(file, rows[-1][1])
                self.status["lastSuccess"] = time.time()
                if "outage" in self.status:
                    duration = max(0, int((time.time() - self.status.pop("outage")) * 1000))
                    dropped = self.status.pop("outageDrops", 0)
                    self.status.pop("failure", None)
                    self.record("diagnostics.upload_recovered", "warning", {
                        "outageDurationMs": duration, "droppedEventCount": dropped,
                    })
                    self.persist(True)
                else:
                    self.persist()
            return True
        if rows and status in (400, 413):
            index = payload.get("eventIndex") if isinstance(payload, dict) else None
            if status == 400 and type(index) is int and 0 <= index < len(rows):
                if index and not await self.deliver(file, rows[:index]):
                    return False
                if self.acknowledge(file, rows[index][1]):
                    self.drop(1)
                return index == len(rows) - 1 or await self.deliver(file, rows[index + 1:])
            if status == 413 and len(rows) > 1:
                middle = len(rows) // 2
                return await self.deliver(file, rows[:middle]) and await self.deliver(file, rows[middle:])
            if self.acknowledge(file, rows[-1][1]):
                self.drop(len(rows))
            self.failure(f"http_{status}")
            return True
        self.blocked = status in (401, 403)
        self.failure(f"http_{status}", retry_after(after))
        return False

    async def tick(self):
        self.prune()
        now = time.monotonic()
        if self.blocked or now < self.retry:
            return
        file, rows, _ = self.batch()
        if rows and self.level() != 6 and (now >= self.due or now >= self.poll):
            self.due = float("inf")
            self.records_since_send = self.bytes_since_send = 0
            await self.deliver(file, rows)
            if self.files():
                self.due = time.monotonic()
        elif now >= self.poll:
            await self.deliver(None, [])


def post_to_receiver(endpoint, token):
    connection_type = http.client.HTTPSConnection if endpoint.scheme == "https" else http.client.HTTPConnection

    def send(body):
        connection = connection_type(endpoint.hostname, endpoint.port, timeout=15)
        try:
            connection.request("POST", endpoint.path, body, {
                "Content-Type": "application/json", "Authorization": "Bearer " + token,
            })
            response = connection.getresponse()
            try:
                data = json.loads(response.read(4097)) if response.status in (200, 400) else None
            except (OSError, ValueError, http.client.HTTPException):
                data = None
            return response.status, data, response.getheader("Retry-After")
        finally:
            connection.close()
    return send


async def main():
    os.umask(0o077)
    serial = serial_number(SERIAL_FILE.read_text(encoding="utf-8").removesuffix("\n"))
    credentials = os.getenv("CREDENTIALS_DIRECTORY")
    token_path = Path(credentials) / "diagnostics-token" if credentials else None
    token = token_path.read_text(encoding="ascii").removesuffix("\n") if token_path else ""
    if not TOKEN_FORMAT.fullmatch(token):
        raise ValueError("Invalid diagnostics service credential")
    directory = Path("/var/lib/quantum-diagnostics/spool")
    signature = None
    worker = None
    Path(SOCKET).unlink(missing_ok=True)
    upload = None
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=1) as executor, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(SOCKET)
        server.setblocking(False)
        if address := os.getenv("NOTIFY_SOCKET"):
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
                notify.sendto(b"READY=1", "\0" + address[1:] if address.startswith("@") else address)
        while True:
            config = read_json(CONFIG_FILE, {})
            try:
                if config != signature:
                    if upload is not None:
                        upload.cancel()
                        await asyncio.gather(upload, return_exceptions=True)
                        upload = None
                    signature = config
                    worker = None
                    if config.get("enabled") is False:
                        if directory.is_dir():
                            for path in directory.iterdir():
                                if path.is_file():
                                    path.unlink()
                    elif config.get("enabled") is True:
                        url = diagnostics_endpoint(config.get("endpoint"))
                        # Standalone installations can still use their legacy version configuration.
                        release = VERSION or config["version"]
                        worker = Uploader(directory, release, post_to_receiver(url, token), executor, serial=serial)
                try:
                    data = await asyncio.wait_for(loop.sock_recv(server, 1025), timeout=.25)
                except TimeoutError:
                    pass
                else:
                    if worker and len(data) <= 1024:
                        worker.receive(json.loads(data))
                if worker:
                    if upload is not None and upload.done():
                        completed, upload = upload, None
                        completed.result()
                    if upload is None:
                        upload = asyncio.create_task(worker.tick())
            except (OSError, ValueError, KeyError, AttributeError):
                await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
