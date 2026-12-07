import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/ClawBox.Board.Ota"))
from release import BUNDLE_CONTEXT, MANIFEST_CONTEXT, checkpoint_path, read_manifest, verify_artifact
from service import Authority, PROOF
from updater import Updater, unpack

publishing_spec = importlib.util.spec_from_file_location(
    "ota_publishing", Path(__file__).resolve().parents[2] / "scripts/release/publish-ota-cnb.py",
)
publishing = importlib.util.module_from_spec(publishing_spec)
publishing_spec.loader.exec_module(publishing)


def encoded(data):
    return base64.b64encode(data).decode("ascii")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.key = Ed25519PrivateKey.generate()
        self.digest = hashlib.sha256(b"package").hexdigest()
        artifact = {"url": "https://example.test/releases/v1.2.0/file", "sha256": self.digest, "size": 7}
        self.release = {
            "format": 1, "channel": "pilot", "sequence": 1, "expires": "2099-12-31T00:00:00Z",
            "release": "1.2.0", "hardware": "rk3568", "state_schema": 1,
            "artifacts": dict.fromkeys(("installer", "blockmap", "windows_metadata"), artifact) | {
                "box_bundle": dict(artifact, signature=encoded(self.key.sign(BUNDLE_CONTEXT + bytes.fromhex(self.digest)))),
            },
        }

    def envelope(self):
        payload = json.dumps(self.release).encode()
        return json.dumps({"payload": encoded(payload), "signature": encoded(self.key.sign(MANIFEST_CONTEXT + payload))}).encode()

    def test_signed_manifest_is_channel_and_expiry_bound(self):
        self.assertEqual(read_manifest(self.envelope(), self.key.public_key(), "pilot"), self.release)
        with self.assertRaises(ValueError):
            read_manifest(self.envelope(), self.key.public_key(), "stable")
        with self.assertRaises(InvalidSignature):
            read_manifest(self.envelope(), Ed25519PrivateKey.generate().public_key(), "pilot")
        self.release["expires"] = "2000-01-01T00:00:00Z"
        with self.assertRaises(ValueError):
            read_manifest(self.envelope(), self.key.public_key(), "pilot")

    def test_wrong_box_digest_fails_even_with_a_valid_manifest_signature(self):
        self.release["artifacts"]["box_bundle"]["sha256"] = "a" * 64
        with self.assertRaises(InvalidSignature):
            read_manifest(self.envelope(), self.key.public_key(), "pilot")

    def test_stable_publication_sequence_is_independent_of_pilot(self):
        with tempfile.TemporaryDirectory() as work:
            state = Path(work)
            checkpoint_path(state, "pilot").write_text('{"sequence":99,"digest":"pilot"}')
            self.release["channel"] = "stable"
            updater = object.__new__(Updater)
            updater.state = state
            updater.key = self.key.public_key()
            updater.configuration = {"channel": "stable", "url": "https://example.test/stable", "state_schema": 1}
            updater.installed = Mock(return_value="1.1.0")
            with (patch("updater.board_compatible"), patch("updater.fetch", return_value=io.BytesIO(self.envelope())),
                  patch("updater.write_json") as write):
                updater.selected("1.2.0")
            self.assertEqual(write.call_args.args[0], checkpoint_path(state, "stable"))

    def test_digest_and_size_are_verified(self):
        output = io.BytesIO()
        artifact = self.release["artifacts"]["installer"]
        verify_artifact(io.BytesIO(b"package"), output, artifact)
        self.assertEqual(output.getvalue(), b"package")
        for data in (b"wrong!!", b"packag", b"packages"):
            with self.assertRaises(ValueError):
                verify_artifact(io.BytesIO(data), io.BytesIO(), artifact)

    def test_pilot_retry_reuses_uploaded_artifacts_and_publishes_feed_last(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for name, artifact in self.release["artifacts"].items():
                self.release["artifacts"][name] = dict(artifact, url=f"{publishing.DOWNLOAD}/v1.2.0/{name}")
                (root / name).write_bytes(b"package")
            envelope = self.envelope()
            manifest = root / "pilot.json"
            manifest.write_bytes(envelope)
            key = root / "test.pem"
            key.write_bytes(self.key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
            args = SimpleNamespace(key=key, release="1.2.0", workspace=root, pilot_manifest=manifest,
                                   pilot_feed=f"{publishing.DOWNLOAD}/ota-pilot/manifest.json",
                                   stable_feed=f"{publishing.DOWNLOAD}/ota-stable/manifest.json")
            with (patch.object(publishing, "read_feed", side_effect=[None, envelope]),
                  patch.object(publishing, "verify_public", side_effect=[True, False, True, True, True]),
                  patch.object(publishing, "release_id", side_effect=lambda tag: tag),
                  patch.object(publishing, "upload") as upload):
                publishing.publish(args)
            self.assertEqual([call.args for call in upload.call_args_list],
                             [("v1.2.0", root / "blockmap"), ("ota-pilot", root / "manifest.json")])
            self.assertEqual(upload.call_args.kwargs, {"overwrite": True})


class BoardTests(unittest.TestCase):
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
            [("switch", "1.2.0"), ("systemctl", "start"), ("systemctl", "stop"),
             ("switch", "1.1.0"), ("systemctl", "start")],
        )
        update.record.assert_called_with("rolled_back", "1.2.0", "1.1.0")

    def test_reboot_recovers_unconfirmed_activation(self):
        update = object.__new__(Updater)
        update.status = Mock(return_value={"phase": "checking_health", "target": "1.2.0", "previous": "1.1.0"})
        update.rollback = Mock()
        update.recover()
        update.rollback.assert_called_once_with("1.2.0", "1.1.0")
