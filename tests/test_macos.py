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

    def test_webkit_store_ids_are_stable_isolated_and_archivable(self):
        from backend.macos_views import profile_identifier
        first = profile_identifier(self.root, "first")
        self.assertEqual(profile_identifier(self.root, "first"), first)
        self.assertNotEqual(profile_identifier(self.root, "second"), first)
        archived = self.root / "profile-backups" / "first-archive"
        archived.parent.mkdir()
        (self.root / "profiles/first").rename(archived)
        self.assertNotEqual(profile_identifier(self.root, "first"), first)
        self.assertEqual(__import__("json").loads((archived / "webkit/store.json").read_text())["identifier"], first)

    def test_webkit_store_rejects_paths_and_symlinked_records(self):
        from backend.macos_views import profile_identifier
        for identifier in ("../outside", "", "a/b"):
            with self.assertRaises(ValueError): profile_identifier(self.root, identifier)
        folder = self.root / "profiles/test/webkit"
        folder.mkdir(parents=True)
        external = self.root / "external.json"
        external.write_text('{}')
        (folder / "store.json").symlink_to(external)
        with self.assertRaises(ValueError): profile_identifier(self.root, "test")
        self.assertEqual(external.read_text(), '{}')

    def test_native_capabilities_enable_quota_without_windows_updater(self):
        from types import SimpleNamespace
        desk = self.workspace()
        desk._account_views = SimpleNamespace(sessions={}, active=None, rail_collapsed=True)
        data = desk.dispatch("snapshot")["data"]
        self.assertTrue(data["capabilities"]["embeddedBrowser"])
        self.assertTrue(data["ui"]["autoQuota"])
        self.assertFalse(data["ui"]["autoUpdate"])
        self.assertFalse(data["capabilities"]["windowArrangement"])

    def test_native_open_checks_route_before_creating_webview_and_releases_on_failure(self):
        from unittest.mock import Mock
        from backend.macos_views import MacAccountViews
        views = MacAccountViews(None, self.root)
        views._invoke = lambda function, **kwargs: function()
        route = Mock()
        route.__enter__ = Mock(return_value=12345)
        route.__exit__ = Mock(return_value=False)
        account = {"id": "test", "name": "test"}
        with patch("backend.macos_views.direct_route", return_value=route), patch.object(views, "_create") as create:
            with self.assertRaisesRegex(ValueError, "exit rejected"):
                views.open(account, None, {}, verify_port=Mock(side_effect=ValueError("exit rejected")))
            create.assert_not_called()
        route.__exit__.assert_called_once()
        self.assertFalse(views.sessions)

    def test_cancelled_quota_does_not_create_native_session(self):
        from threading import Event
        from unittest.mock import Mock
        from backend.macos_views import MacAccountViews
        views = MacAccountViews(None, self.root)
        cancelled = Event()
        cancelled.set()
        with patch.object(views, "_create") as create:
            with self.assertRaises(InterruptedError):
                views.inspect_quota({"id": "test"}, None, {}, cancel_event=cancelled)
            create.assert_not_called()

    def test_copied_workspaces_do_not_share_webkit_login_store(self):
        from backend.macos_views import profile_identifier
        from backend.store import load, write_json
        desk = self.workspace()
        write_json(self.root / "workspace.json", load(self.root))
        original = profile_identifier(self.root, "first")
        (self.root / "profiles/first/webkit/cookies.bin").write_bytes(b"encrypted cookie checkpoint")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        destination = Path(folder.name)
        desk.choose_destination = lambda: destination
        result = desk.dispatch("copyWorkspace")
        self.assertTrue(result["ok"], result)
        self.assertIn("重新登录", result["data"])
        self.assertFalse((destination / "MuseDeskData/profiles/first/webkit/cookies.bin").exists())
        self.assertNotEqual(profile_identifier(destination / "MuseDeskData", "first"), original)
        self.assertEqual(profile_identifier(self.root, "first"), original)

    def test_persistent_cookie_checkpoint_preserves_security_flags_and_omits_session_cookies(self):
        from types import SimpleNamespace
        from Foundation import NSDate, NSHTTPCookie
        from backend.macos_views import MacAccountViews
        persistent = NSHTTPCookie.cookieWithProperties_({"Name": "login", "Value": "private-token",
            "Domain": "muse.ai", "Path": "/", "Expires": NSDate.dateWithTimeIntervalSinceNow_(3600),
            "Secure": "TRUE", "HttpOnly": "TRUE"})
        transient = NSHTTPCookie.cookieWithProperties_({"Name": "session", "Value": "temporary",
            "Domain": "muse.ai", "Path": "/"})
        restored = []
        class Cookies:
            def getAllCookies_(self, callback): callback([persistent, transient])
            def setCookie_completionHandler_(self, cookie, callback):
                restored.append(cookie)
                callback()
        store = Cookies()
        views = MacAccountViews(None, self.root)
        views._invoke = lambda function, **kwargs: function()
        session = {"account": {"id": "test"}, "store_id": "unit-test-store",
                   "store": SimpleNamespace(httpCookieStore=lambda: store)}
        with patch.object(secure_storage, "_mac_key", return_value=b"k" * 32):
            views.save_cookies(session)
            path = self.root / "profiles/test/webkit/cookies.bin"
            self.assertNotIn(b"private-token", path.read_bytes())
            views.restore_cookies(session)
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0].name(), "login")
        self.assertEqual(restored[0].value(), "private-token")
        self.assertTrue(restored[0].isSecure())
        self.assertTrue(restored[0].isHTTPOnly())

    def test_empty_cookie_store_removes_old_checkpoint_without_keychain_access(self):
        from types import SimpleNamespace
        from backend.macos_views import MacAccountViews
        views = MacAccountViews(None, self.root)
        views._invoke = lambda function, **kwargs: function()
        session = {"account": {"id": "test"}, "store_id": "unit-test-store",
                   "store": SimpleNamespace(httpCookieStore=lambda: SimpleNamespace(getAllCookies_=lambda callback: callback([])))}
        path = self.root / "profiles/test/webkit/cookies.bin"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"old encrypted state")
        with patch("backend.macos_views.protect") as protect:
            views.save_cookies(session)
            protect.assert_not_called()
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
