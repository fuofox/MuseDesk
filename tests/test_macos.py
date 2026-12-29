"""Portable macOS adapter tests; no live Keychain or browser is modified."""
import base64
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from backend import secure_storage


@unittest.skipUnless(sys.platform == "darwin", "macOS adapters")
class MacPortTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def workspace(self):
        from backend.macos_workspace import MacWorkspace
        with patch("backend.proxy_service.detect_core", return_value=""):
            return MacWorkspace(self.root)

    def test_account_roundtrip_and_delta_capabilities(self):
        desk = self.workspace()
        first = desk.dispatch("snapshot")["data"]
        self.assertEqual(first["platform"], "darwin")
        saved = desk.dispatch("saveAccount", {"name": "Mac test", "browser": "chrome", "proxyId": None})
        self.assertTrue(saved["ok"], saved)
        snapshot = desk.dispatch("snapshot")["data"]
        self.assertEqual(snapshot["accounts"][0]["name"], "Mac test")
        self.assertFalse(snapshot["ui"]["autoUpdate"])
        delta = desk.dispatch("runtimeState", {"since": first["syncRevision"]})["data"]
        self.assertEqual(delta["changes"]["platform"], "darwin")
        restarted = desk.dispatch("runtimeState", {"since": 999999})["data"]
        self.assertEqual(restarted["snapshot"]["platform"], "darwin")

    def test_primary_open_uses_verified_external_launch(self):
        desk = self.workspace()
        with patch.object(desk, "_open_account", return_value="opened") as launch:
            result = desk.dispatch("openEmbedded", {"id": "test", "acceptedExitIp": "127.0.0.1"})
        self.assertTrue(result["ok"])
        launch.assert_called_once_with({"id": "test", "acceptedExitIp": "127.0.0.1"})

    def test_launch_respects_workspace_lock(self):
        desk = self.workspace()
        desk.access.locked = True
        with patch.object(desk, "_open_account") as launch:
            self.assertFalse(desk.dispatch("openEmbedded", {"id": "test"})["ok"])
        launch.assert_not_called()

    def test_unsupported_features_return_explicit_errors(self):
        desk = self.workspace()
        for command in ("refreshQuota", "installUpdate", "screenshot", "arrange"):
            with self.subTest(command=command):
                result = desk.dispatch(command)
                self.assertFalse(result["ok"])
                self.assertIn("macOS", result["error"])

    def test_native_browser_locations(self):
        from backend.browser import detect_browser
        expected = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        with patch.object(Path, "is_file", lambda path: str(path) == expected):
            self.assertEqual(detect_browser("chrome"), expected)
            self.assertEqual(detect_browser("edge"), "")

    def test_custom_mac_browser_path_is_accepted(self):
        desk = self.workspace()
        path = self.root / "Google Chrome"
        path.touch()
        self.assertTrue(desk.dispatch("saveBrowsers", {"chrome": str(path)})["ok"])
        self.assertFalse(desk.dispatch("saveBrowsers", {"chrome": "/tmp/chrome.exe"})["ok"])

    def test_platform_bound_credentials_and_backups(self):
        from backend.store import seal, unseal, load
        from backend.backup import export_settings, read_settings
        with patch.object(secure_storage, "_mac_key", return_value=b"k" * 32):
            encoded = seal(("alice", "secret"))
            self.assertEqual(unseal(encoded), ["alice", "secret"])
            path = export_settings(self.root / "backup", load(self.root))
            self.assertEqual(read_settings(path), load(self.root))
            with self.assertRaises(secure_storage.ProtectionError):
                secure_storage.unprotect(base64.b64decode(encoded), "Muse Desk backup")
            damaged = bytearray(base64.b64decode(encoded))
            damaged[-1] ^= 1
            with self.assertRaises(secure_storage.ProtectionError):
                secure_storage.unprotect(bytes(damaged), "Muse Desk")

    def test_foreign_format_is_rejected_without_creating_a_key(self):
        with patch.object(secure_storage, "_mac_key") as key:
            with self.assertRaises(secure_storage.ProtectionError):
                secure_storage.unprotect(b"Windows DPAPI data", "Muse Desk")
            key.assert_not_called()

    def test_missing_key_is_not_regenerated_on_read(self):
        with patch("keyring.backends.macOS.Keyring") as ring:
            ring.return_value.get_password.return_value = None
            with self.assertRaises(secure_storage.ProtectionError):
                secure_storage._mac_key(False)
            ring.return_value.set_password.assert_not_called()

    def test_tun_mihomo_fails_closed(self):
        from backend.network import mihomo_network_config
        with patch("backend.network.outbound_network", return_value={"tun": True, "interface": "utun4"}):
            with self.assertRaisesRegex(ValueError, "TUN"):
                mihomo_network_config()

    def test_physical_route_is_forwarded_to_mihomo(self):
        from backend.network import mihomo_network_config
        with patch("backend.network.outbound_network", return_value={"tun": False, "interface": "en0"}):
            self.assertEqual(mihomo_network_config(), {"interface-name": "en0"})

    def test_finder_receives_path_as_one_argument(self):
        from backend.platform_support import reveal_path
        with patch("backend.platform_support.subprocess.Popen") as spawn:
            reveal_path(self.root / "a file.md")
        spawn.assert_called_once_with(["/usr/bin/open", "-R", str((self.root / "a file.md").resolve())])


if __name__ == "__main__":
    unittest.main()
