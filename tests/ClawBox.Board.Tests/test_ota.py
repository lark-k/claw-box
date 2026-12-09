import base64
from contextlib import ExitStack
import hashlib
from http.client import HTTPConnection
import importlib.util
import io
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import sys
import tarfile
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/ClawBox.Board.Ota"))
from release import MANIFEST_CONTEXT, RELEASE_ARTIFACTS, checkpoint_path, read_manifest, verify_artifact
from service import Authority, Control, PROOF
from updater import Updater, unpack

publishing_spec = importlib.util.spec_from_file_location(
    "ota_publishing", Path(__file__).resolve().parents[2] / "scripts/release/publish-ota-cnb.py",
)
publishing = importlib.util.module_from_spec(publishing_spec)
publishing_spec.loader.exec_module(publishing)
prepare_spec = importlib.util.spec_from_file_location(
    "ota_prepare", Path(__file__).resolve().parents[2] / "scripts/release/prepare-ota-release.py",
)
prepare = importlib.util.module_from_spec(prepare_spec)
prepare_spec.loader.exec_module(prepare)
bootstrap_spec = importlib.util.spec_from_file_location(
    "ota_bootstrap", Path(__file__).resolve().parents[2] / "scripts/board/bootstrap-ota.py",
)
bootstrap = importlib.util.module_from_spec(bootstrap_spec)
bootstrap_spec.loader.exec_module(bootstrap)


class DiagnosticsProvisioningTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.serial = root / "clawbox/serial-number"
        self.config = root / "quantum-diagnostics/config.json"
        self.token = root / "quantum-diagnostics/token"
        for name, path in (("SERIAL_FILE", self.serial), ("CONFIG_FILE", self.config), ("TOKEN_FILE", self.token)):
            stack.enter_context(patch.object(bootstrap, name, path))
        self.args = SimpleNamespace(
            box_serial="BOX-EXAMPLE-001", diagnostics_endpoint="https://example.test/api/v1/diagnostics/logs",
            diagnostics_token_stdin=True,
        )
        self.secret = "test-diagnostics-credential"

    def test_initial_provisioning_validates_then_writes_files(self):
        provisioning = bootstrap.diagnostics_provisioning(self.args, io.StringIO(self.secret + "\n"))
        self.assertFalse(self.serial.exists())
        created = []
        bootstrap.write_diagnostics(provisioning, created)
        self.assertEqual(self.args.box_serial, self.serial.read_text(encoding="utf-8").strip())
        self.assertEqual(self.secret, self.token.read_text(encoding="ascii").strip())
        self.assertEqual({"endpoint": self.args.diagnostics_endpoint, "enabled": True},
                         json.loads(self.config.read_text(encoding="utf-8")))
        if sys.platform != "win32":
            self.assertEqual(0o600, self.token.stat().st_mode & 0o777)

    def test_redeploy_reuses_existing_provisioning(self):
        provisioning = bootstrap.diagnostics_provisioning(self.args, io.StringIO(self.secret))
        bootstrap.write_diagnostics(provisioning, [])
        self.config.write_text(json.dumps({"enabled": False, "endpoint": self.args.diagnostics_endpoint}), encoding="utf-8")
        args = SimpleNamespace(box_serial=None, diagnostics_endpoint=None, diagnostics_token_stdin=False)
        before = {path: path.read_bytes() for path in provisioning}
        installed_token_stat = SimpleNamespace(st_uid=0, st_mode=0o600)
        with patch.object(bootstrap, "TOKEN_FILE", Mock(wraps=self.token, spec=Path)) as token:
            token.__fspath__ = Mock(return_value=str(self.token))
            token.stat.return_value = installed_token_stat
            self.assertIsNone(bootstrap.diagnostics_provisioning(args, io.StringIO()))
        self.assertEqual(before, {path: path.read_bytes() for path in provisioning})
        with self.assertRaisesRegex(ValueError, "reused without new inputs"):
            bootstrap.diagnostics_provisioning(self.args, io.StringIO(self.secret))

    def test_rejects_incomplete_or_invalid_provisioning_without_writing(self):
        for options, secret in (({"box_serial": None}, self.secret),
                                ({"box_serial": "bad\nserial"}, self.secret),
                                ({"diagnostics_endpoint": "ftp://example.test/api/v1/diagnostics/logs"}, self.secret),
                                ({}, self.secret + "\nextra")):
            args = SimpleNamespace(**(vars(self.args) | options))
            with self.subTest(options=options), self.assertRaises(ValueError):
                bootstrap.diagnostics_provisioning(args, io.StringIO(secret))
        self.assertFalse(self.serial.exists())
        self.assertFalse(self.config.exists())
        self.assertFalse(self.token.exists())

    def test_provisioning_accepts_http_for_log_uploads(self):
        self.args.diagnostics_endpoint = "http://example.test:9003/api/v1/diagnostics/logs"
        provisioning = bootstrap.diagnostics_provisioning(self.args, io.StringIO(self.secret))
        self.assertEqual(self.args.diagnostics_endpoint, json.loads(provisioning[self.config])["endpoint"])


RELEASE_FILES = {
    "installer": ("windows-x64", "installer"),
    "blockmap": ("windows-x64", "blockmap"),
    "windows_metadata": ("windows-x64", "update_metadata"),
    "box_bundle": ("rk3568", "bundle"),
}


def encoded(data):
    return base64.b64encode(data).decode("ascii")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.digest = hashlib.sha256(b"package").hexdigest()
        artifact = {"url": "https://example.test/releases/v1.2.0/file", "sha256": self.digest, "size": 7}
        self.release = {
            "format": 3,
            "release": "1.2.0", "hardware": "rk3568", "state_schema": 1,
            "artifacts": [dict(artifact, target=target, role=role) for target, role in RELEASE_FILES.values()],
        }

    def envelope(self, release=None):
        payload = json.dumps(release if release is not None else self.release).encode()
        return json.dumps({"payload": encoded(payload), "signature": encoded(self.key.sign(MANIFEST_CONTEXT + payload))}).encode()

    def test_signed_manifest_has_no_channel_sequence_or_expiry(self):
        self.assertEqual(read_manifest(self.envelope(), self.key.public_key()), self.release)
        with self.assertRaises(InvalidSignature):
            read_manifest(self.envelope(), Ed25519PrivateKey.generate().public_key())
        for field in ("channel", "sequence", "expires"):
            with self.assertRaisesRegex(ValueError, "Invalid manifest fields"):
                read_manifest(self.envelope(dict(self.release, **{field: "unused"})), self.key.public_key())

    def test_manifest_rejects_unsupported_formats(self):
        for manifest_format in (1, 2, 4):
            with self.subTest(manifest_format=manifest_format):
                with self.assertRaisesRegex(ValueError, "Unsupported manifest format"):
                    read_manifest(self.envelope(dict(self.release, format=manifest_format)), self.key.public_key())

    def test_stable_promotion_reuses_exact_versioned_manifest(self):
        for artifact in self.release["artifacts"]:
            artifact["url"] = f"{publishing.DOWNLOAD}/v1.2.0/{artifact['role']}"
        envelope = self.envelope()
        previous = self.envelope(dict(self.release, format=2, release="1.1.0", channel="stable",
                                      sequence=100, expires="2000-01-01T00:00:00Z",
                                      artifacts=[dict(a, url=a["url"].replace("/v1.2.0/", "/v1.1.0/"))
                                                 for a in self.release["artifacts"]]))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            key = root / "test.pem"
            key.write_bytes(self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            args = SimpleNamespace(key=key, release="1.2.0", workspace=root, pilot_manifest=None,
                                   pilot_feed=f"{publishing.DOWNLOAD}/ota-pilot/manifest.json",
                                   stable_feed=f"{publishing.DOWNLOAD}/ota-stable/manifest.json")
            with (patch.object(publishing, "read_feed", side_effect=[envelope, previous, envelope, envelope]),
                  patch.object(publishing, "verify_public", return_value=True),
                  patch.object(publishing, "release_id", return_value="stable"),
                  patch.object(publishing, "upload") as upload):
                publishing.publish(args)
            upload.assert_called_once_with("stable", root / "manifest.json", overwrite=True)
            self.assertEqual((root / "manifest.json").read_bytes(), envelope)

    def test_artifact_selection_rejects_duplicates_missing_roles_and_tampering(self):
        assets = self.release["artifacts"]
        mac = dict(assets[0], target="macos-arm64")
        self.assertEqual(read_manifest(self.envelope(dict(self.release, artifacts=[mac, *assets])),
                                       self.key.public_key(), required=RELEASE_ARTIFACTS)["artifacts"][0], mac)
        for malformed in ([*assets, assets[0]], assets[:-1]):
            with self.assertRaises(ValueError):
                read_manifest(self.envelope(dict(self.release, artifacts=malformed)), self.key.public_key())
        body = json.loads(self.envelope())
        payload = json.loads(base64.b64decode(body["payload"]))
        payload["artifacts"][0]["sha256"] = "a" * 64
        body["payload"] = encoded(json.dumps(payload).encode())
        with self.assertRaises(InvalidSignature):
            read_manifest(json.dumps(body).encode(), self.key.public_key())

    def test_new_pilot_manifest_signs_four_artifact_digests_with_one_signature(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            key = root / "test.pem"
            key.write_bytes(self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            paths = {name: root / name for name in RELEASE_FILES}
            for name, path in paths.items():
                path.write_bytes(name.encode())
            output = root / "manifest.json"
            prepare.sign_manifest(SimpleNamespace(
                key=key, release="1.2.0",
                artifact_base="https://example.test/releases/v1.2.0", output=output, **paths,
            ))
            manifest = read_manifest(output.read_bytes(), self.key.public_key())
            self.assertEqual(manifest["format"], 3)
            self.assertEqual(len(manifest["artifacts"]), len(paths))
            for name, artifact in zip(paths, manifest["artifacts"], strict=True):
                self.assertEqual(set(artifact), {"target", "role", "url", "size", "sha256"})
                self.assertEqual((artifact["target"], artifact["role"]), RELEASE_FILES[name])
                self.assertEqual(artifact["sha256"], hashlib.sha256(name.encode()).hexdigest())
            self.assertEqual(set(json.loads(output.read_bytes())), {"payload", "signature"})
            public = root / "public.pem"
            public.write_bytes(self.key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))
            command = [sys.executable, "-B", str(Path(prepare.__file__).with_name("verify-ota-release.py")),
                       "--manifest", str(output), "--key", str(public), "--version", "1.2.0",
                       "--installer", str(paths["installer"])]
            self.assertIn("Verified windows-x64/installer", subprocess.check_output(command, text=True))
            paths["installer"].write_bytes(b"Installer")
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            bundle_command = [*command[:-2], "--bundle", str(paths["box_bundle"])]
            self.assertIn("Verified rk3568/bundle", subprocess.check_output(bundle_command, text=True))

    def test_device_checkpoints_are_independent_per_channel(self):
        with tempfile.TemporaryDirectory() as work:
            state = Path(work)
            checkpoint_path(state, "pilot").write_text('{"release":"9.9.9","digest":"pilot"}')
            updater = object.__new__(Updater)
            updater.state = state
            updater.key = self.key.public_key()
            updater.configuration = {"channel": "stable", "url": "https://example.test/stable", "state_schema": 1}
            updater.installed = Mock(return_value="1.1.0")
            with (patch("updater.board_compatible"), patch("updater.fetch", return_value=io.BytesIO(self.envelope())),
                  patch("updater.write_json") as write):
                updater.selected("1.2.0")
            self.assertEqual(write.call_args.args[0], checkpoint_path(state, "stable"))
            self.assertEqual(write.call_args.args[1]["release"], "1.2.0")

    def test_box_rejects_downgrade_and_changed_manifest_for_accepted_version(self):
        with tempfile.TemporaryDirectory() as work:
            state = Path(work)
            updater = object.__new__(Updater)
            updater.state = state
            updater.key = self.key.public_key()
            updater.configuration = {"channel": "pilot", "url": "https://example.test/pilot", "state_schema": 1}
            updater.installed = Mock(return_value="1.3.0")
            with patch("updater.board_compatible"), patch("updater.fetch", return_value=io.BytesIO(self.envelope())):
                with self.assertRaisesRegex(ValueError, "eligible upgrade"):
                    updater.selected("1.2.0")
            checkpoint = checkpoint_path(state, "pilot")
            self.assertFalse(checkpoint.exists())
            updater.installed.return_value = "1.1.0"
            for previous in ("1.2.0", "1.10.0"):
                checkpoint.write_text(json.dumps({"release": previous, "digest": "different"}))
                with patch("updater.board_compatible"), patch("updater.fetch", return_value=io.BytesIO(self.envelope())):
                    with self.assertRaisesRegex(ValueError, "Stale"):
                        updater.selected("1.2.0")

    def test_digest_and_size_are_verified(self):
        output = io.BytesIO()
        artifact = self.release["artifacts"][0]
        verify_artifact(io.BytesIO(b"package"), output, artifact)
        self.assertEqual(output.getvalue(), b"package")
        for data in (b"wrong!!", b"packag", b"packages"):
            with self.assertRaises(ValueError):
                verify_artifact(io.BytesIO(data), io.BytesIO(), artifact)

    def test_upload_confirmation_uses_cnb_media_types_without_a_body(self):
        confirmation = f"{publishing.API}/42/asset-upload-confirmation/upload-id/package"
        prepared = {"upload_url": "https://example.test/upload", "verify_url": confirmation}
        with tempfile.TemporaryDirectory() as work:
            package = Path(work) / "package"
            package.write_bytes(b"package")
            with (patch.dict(publishing.os.environ, {"QUANTUM_CNB_RELEASE_TOKEN": "test-token"}),
                  patch.object(publishing, "api", return_value=prepared),
                  patch.object(publishing, "send") as send):
                publishing.upload("/42", package)
        self.assertEqual(send.call_count, 2)
        send.assert_called_with(confirmation, "POST", headers={
            "Authorization": "Bearer test-token",
            "Accept": "application/vnd.cnb.api+json",
            "Content-Type": "application/json",
        })

    def test_pilot_retry_reuses_uploaded_artifacts_and_publishes_feed_last(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name, artifact in zip(RELEASE_FILES, self.release["artifacts"], strict=True):
                artifact["url"] = f"{publishing.DOWNLOAD}/v1.2.0/{name}"
                (root / name).write_bytes(b"package")
            envelope = self.envelope()
            manifest = root / "pilot.json"
            manifest.write_bytes(envelope)
            key = root / "test.pem"
            key.write_bytes(self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            args = SimpleNamespace(key=key, release="1.2.0", workspace=root, pilot_manifest=manifest,
                                   pilot_feed=f"{publishing.DOWNLOAD}/ota-pilot/manifest.json",
                                   stable_feed=f"{publishing.DOWNLOAD}/ota-stable/manifest.json")
            with (patch.object(publishing, "read_feed", side_effect=[None, None, envelope, envelope]),
                  patch.object(publishing, "verify_public", side_effect=[True, False, True, True, True]),
                  patch.object(publishing, "release_id", side_effect=lambda tag: tag),
                  patch.object(publishing, "upload") as upload):
                publishing.publish(args)
            self.assertEqual([call.args for call in upload.call_args_list],
                             [("v1.2.0", root / "blockmap"), ("v1.2.0", root / "manifest.json"),
                              ("ota-pilot", root / "manifest.json")])
            self.assertEqual(upload.call_args.kwargs, {"overwrite": True})
            with (patch.object(publishing, "read_feed", side_effect=[envelope, envelope]),
                  patch.object(publishing, "verify_public", return_value=True),
                  patch.object(publishing, "upload") as upload):
                publishing.publish(args)
            upload.assert_not_called()

    def test_publisher_rejects_same_version_conflicts_and_older_releases(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = root / "pilot.json"
            manifest.write_bytes(self.envelope())
            key = root / "test.pem"
            key.write_bytes(self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            args = SimpleNamespace(key=key, release="1.2.0", workspace=root, pilot_manifest=manifest,
                                   pilot_feed="https://example.test/pilot", stable_feed="https://example.test/stable")
            changed = self.envelope(dict(self.release, artifacts=list(reversed(self.release["artifacts"]))))
            higher = self.envelope(dict(self.release, release="1.10.0",
                                        artifacts=[dict(a, url=a["url"].replace("/v1.2.0/", "/v1.10.0/"))
                                                   for a in self.release["artifacts"]]))
            for feeds, error in (([changed], "different manifest"), ([higher], "backwards"),
                                 ([None, changed], "versioned release manifest")):
                with (patch.object(publishing, "read_feed", side_effect=feeds),
                      patch.object(publishing, "upload") as upload,
                      self.assertRaisesRegex(ValueError, error)):
                    publishing.publish(args)
                upload.assert_not_called()


class BoardTests(unittest.TestCase):
    def test_ota_challenge_advertises_that_the_connection_closes(self):
        authority = Authority(set, Mock())
        with Control(Mock(), authority, ("127.0.0.1", 0)) as server:
            server.timeout = 2
            request = Thread(target=server.handle_request)
            request.start()
            client = HTTPConnection(*server.server_address, timeout=2)
            try:
                client.request("GET", "/challenge")
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Connection"), "close")
                self.assertRegex(json.load(response)["nonce"], r"^[0-9a-f]{64}$")
            finally:
                client.close()
                request.join()

    def test_pairing_proof_binds_operation_and_is_single_use(self):
        key = Ed25519PrivateKey.generate()
        owners = {"paired"}
        authority = Authority(lambda: owners, lambda _: key.public_key())
        nonce = authority.issue()
        message = PROOF + "\0".join((nonce, "start", "1.2.0")).encode()
        request = {"nonce": nonce, "key": "paired", "proof": encoded(key.sign(message))}
        authority.check(request, "start", "1.2.0")
        with self.assertRaises(PermissionError):
            authority.check(request, "start", "1.2.0")
        nonce = authority.issue()
        request.update(nonce=nonce, proof=encoded(key.sign(PROOF + "\0".join((nonce, "start", "1.2.0")).encode())))
        with self.assertRaises(InvalidSignature):
            authority.check(request, "start", "1.2.1")
        owners.clear()
        with self.assertRaises(PermissionError):
            authority.check(dict(request, nonce=authority.issue()), "start", "1.2.0")

    def test_archive_rejects_traversal_and_links(self):
        with tempfile.TemporaryDirectory() as work:
            for name, typeflag in (("../outside", tarfile.REGTYPE), ("gateway/model-gateway.py", tarfile.SYMTYPE)):
                archive = io.BytesIO()
                with tarfile.open(fileobj=archive, mode="w:gz") as tar:
                    entry = tarfile.TarInfo(name)
                    entry.type = typeflag
                    entry.linkname = "../outside"
                    tar.addfile(entry)
                archive.seek(0)
                with self.assertRaises(ValueError):
                    unpack(archive, Path(work))

    def test_built_bundle_installs_both_diagnostics_modules(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            bundle = root / "box.tar.gz"
            destination = root / "release"
            destination.mkdir()
            prepare.build_bundle(bundle)
            with bundle.open("rb") as stream, patch("updater.sync_directory"):
                unpack(stream, destination)
            self.assertEqual(
                {path.name for path in (destination / "diagnostics").iterdir()},
                {"diagnostic_events.py", "diagnostics_uploader.py"},
            )

    def test_health_failure_restores_previous_release(self):
        update = object.__new__(Updater)
        update.installed = Mock(return_value="1.1.0")
        update.selected = Mock(return_value={})
        update.stage = Mock()
        update.record = Mock()
        operations = Mock()
        update.switch = operations.switch
        update.check_health = Mock(side_effect=[RuntimeError("bad health"), None])
        with patch("updater.systemctl", operations.systemctl), patch("updater.stop_services", operations.stop_services):
            with self.assertRaises(RuntimeError):
                update.update("1.2.0")
        self.assertEqual([call.args for call in update.switch.call_args_list], [("1.2.0",), ("1.1.0",)])
        self.assertEqual(
            [(operation[0], operation.args[0]) for operation in operations.mock_calls if operation.args],
            [("switch", "1.2.0"), ("systemctl", "restart"), ("systemctl", "start"),
             ("systemctl", "stop"), ("systemctl", "stop"), ("switch", "1.1.0"),
             ("systemctl", "restart"), ("systemctl", "start")],
        )
        self.assertEqual(
            [call.args for call in operations.systemctl.call_args_list if "quantum-diagnostics.service" in call.args],
            [("restart", "quantum-diagnostics.service"), ("stop", "quantum-diagnostics.service"),
             ("restart", "quantum-diagnostics.service")],
        )
        update.record.assert_called_with("rolled_back", "1.2.0", "1.1.0")

    def test_diagnostics_failure_does_not_roll_back_healthy_release(self):
        update = object.__new__(Updater)
        update.installed = Mock(return_value="1.1.0")
        update.selected = Mock()
        update.stage = Mock()
        update.record = Mock()
        update.switch = Mock()
        update.check_health = Mock()
        update.rollback = Mock()

        def systemctl(action, *units):
            if (action, *units) == ("restart", "quantum-diagnostics.service"):
                raise subprocess.CalledProcessError(1, "systemctl")

        with patch("updater.systemctl", side_effect=systemctl), patch("updater.stop_services"):
            update.update("1.2.0")
        update.rollback.assert_not_called()
        update.record.assert_called_with("succeeded", "1.2.0", "1.1.0")

    def test_reboot_recovers_unconfirmed_activation(self):
        update = object.__new__(Updater)
        update.status = Mock(return_value={"phase": "checking_health", "target": "1.2.0", "previous": "1.1.0"})
        update.rollback = Mock()
        update.recover()
        update.rollback.assert_called_once_with("1.2.0", "1.1.0")
