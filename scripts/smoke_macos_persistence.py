"""Verify WebKit cookies/localStorage survive a complete application restart."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
from time import monotonic, sleep
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_GET(self):
        body = b'<!doctype html><title>Persistence fixture</title>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def child(phase, folder, url):
    import webview
    from backend.macos_views import MacAccountViews
    import backend.macos_views as native_views
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    import os
    def protect_fixture(raw, purpose):
        nonce = os.urandom(12)
        return nonce + AESGCM(b"t" * 32).encrypt(nonce, raw, purpose.encode())
    def unprotect_fixture(data, purpose):
        return AESGCM(b"t" * 32).decrypt(data[:12], data[12:], purpose.encode())
    native_views.protect, native_views.unprotect = protect_fixture, unprotect_fixture
    account = {"id": "restart-test", "name": "Restart test"}
    window = webview.create_window("MuseDesk · 持久化验证", html="<h1>Local fixture</h1>")
    views = MacAccountViews(window, folder)
    outcome = {}
    def verify():
        try:
            if not window.events.loaded.wait(15): raise AssertionError("Window load timeout")
            session = views._invoke(lambda: views._create(account, None, None))
            views.restore_cookies(session)
            views._invoke(lambda: views._load(session, url))
            deadline = monotonic() + 12
            while monotonic() < deadline:
                if views._eval(session, "document.title") == "Persistence fixture": break
                sleep(0.2)
            else: raise AssertionError("Local fixture timeout")
            if phase == "save":
                views._eval(session, "(() => {localStorage.setItem('restart','persisted'); document.cookie='restart=persisted; max-age=3600; path=/'; return true})()")
                sleep(1)
            else:
                assert views._eval(session, "localStorage.getItem('restart')") == "persisted"
                assert "restart=persisted" in views._eval(session, "document.cookie")
            views.close(account["id"])
            if phase == "read": views.delete_profiles([folder / "profiles" / account["id"]])
            outcome["ok"] = True
        except Exception:
            outcome["error"] = traceback.format_exc()
        finally:
            views.shutdown()
            window.destroy()
    webview.start(verify, gui="cocoa", private_mode=True)
    print(json.dumps({"phase": phase, **outcome}))
    if not outcome.get("ok"): raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=["save", "read"])
    parser.add_argument("--root", type=Path)
    parser.add_argument("--url")
    options = parser.parse_args()
    if options.phase:
        return child(options.phase, options.root, options.url)
    with tempfile.TemporaryDirectory(prefix="musedesk-restart-") as temporary, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            for phase in ("save", "read"):
                subprocess.run([sys.executable, __file__, "--phase", phase, "--root", temporary,
                                "--url", f"http://127.0.0.1:{server.server_port}/"], check=True, timeout=45)
        finally:
            server.shutdown()


if __name__ == "__main__": main()
