"""Exercise native WebKit isolation with disposable profiles and local fixtures.

No real Muse account, external page, Keychain entry or system proxy is used.
The temporary WebKit data stores are removed before the test exits.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socketserver
import sys
import tempfile
from threading import Event, Thread
from time import monotonic, sleep
import traceback
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import webview
import backend.macos_views as native_views
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import os

def fixture_protect(raw, purpose):
    nonce = os.urandom(12)
    return nonce + AESGCM(b"t" * 32).encrypt(nonce, raw, purpose.encode())

def fixture_unprotect(data, purpose):
    return AESGCM(b"t" * 32).decrypt(data[:12], data[12:], purpose.encode())

native_views.protect, native_views.unprotect = fixture_protect, fixture_unprotect
from backend.macos_views import MacAccountViews, profile_identifier
from backend.macos_workspace import MacWorkspace


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_GET(self):
        body = b'<!doctype html><title>Local account fixture</title><textarea></textarea>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class RejectProxy(socketserver.StreamRequestHandler):
    def handle(self):
        line = self.rfile.readline(4096)
        self.server.requests.append(line.decode("ascii", "replace").strip())
        self.wfile.write(b"HTTP/1.1 502 Test proxy rejects traffic\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        self.server.seen.set()


def wait_for(function, timeout=12):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        try:
            result = function()
            if result: return result
        except ValueError:
            pass
        sleep(0.15)
    raise AssertionError("WebKit fixture timed out")


def main():
    outcome = {}
    with tempfile.TemporaryDirectory(prefix="musedesk-webkit-") as temporary, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server, socketserver.ThreadingTCPServer(("127.0.0.1", 0), RejectProxy) as proxy:
        proxy.requests, proxy.seen = [], Event()
        for service in (server, proxy): Thread(target=service.serve_forever, daemon=True).start()
        root = Path(temporary)
        desk = MacWorkspace(root)
        window = webview.create_window("MuseDesk · WebKit 隔离验证", (ROOT / "frontend/dist/index.html").as_uri(), width=1160, height=760)
        views = MacAccountViews(window, root, command=desk.dispatch)
        desk._account_views = views
        window.expose(desk.dispatch)
        accounts = [{"id": name, "name": name, "browser": "chrome", "proxyId": None} for name in ("first", "second", "proxied")]
        url = f"http://127.0.0.1:{server.server_port}/"
        def create(account, port=None):
            session = views._invoke(lambda: views._create(account, port, None))
            views.restore_cookies(session)
            views._invoke(lambda: views._load(session, url))
            wait_for(lambda: views._eval(session, "document.title") == "Local account fixture")
            return session
        def verify():
            try:
                if not window.events.loaded.wait(15): raise AssertionError("Workbench load timed out")
                views.bind_main_shortcuts()
                first = create(accounts[0])
                views._eval(first, "(() => { localStorage.setItem('account','first'); document.cookie='account=first; path=/'; return true })()")
                second = create(accounts[1])
                assert views._eval(second, "localStorage.getItem('account')") is None
                assert "account=first" not in views._eval(second, "document.cookie")
                assert views._eval(second, "typeof window.pywebview") == "undefined"
                assert profile_identifier(root, "first") != profile_identifier(root, "second")
                outcome["isolation"] = True
                views.close("first")
                first = create(accounts[0])
                assert views._eval(first, "localStorage.getItem('account')") == "first"
                assert "account=first" in views._eval(first, "document.cookie")
                outcome["persistence"] = True
                views.set_locked(True)
                assert views.active is None
                try:
                    views._invoke(lambda: views._show("first"))
                except ValueError: pass
                else: raise AssertionError("Locked account became visible")
                views.set_locked(False)
                outcome["lock"] = True
                # Test the real account routing API: a rejecting local CONNECT
                # proxy must see the request, and no page may load by fallback.
                proxied = views._invoke(lambda: views._create(accounts[2], proxy.server_address[1], None))
                views._invoke(lambda: views._load(proxied, "https://musedesk-test.invalid/"))
                assert proxy.seen.wait(12), "WebKit did not use account proxy"
                assert any(line.startswith("CONNECT musedesk-test.invalid:443") for line in proxy.requests), proxy.requests
                outcome["proxy"] = True
                # Shared quota service must use the native account view adapter.
                with patch("backend.macos_views.QUOTA_PROBE_JS", "({status:'ok',text:'Weekly usage 25% used'})"):
                    views.leave()
                    views._eval(first, "document.querySelector('textarea').value = ''")
                    result = views.inspect_quota(accounts[0], None, {}, timeout=2)
                    assert result["status"] == "ok"
                outcome["quota_adapter"] = True
            except Exception:
                outcome["error"] = traceback.format_exc()
            finally:
                try:
                    for identifier in list(views.sessions): views.close(identifier)
                    views.delete_profiles([root / "profiles" / account["id"] for account in accounts])
                    outcome["cleanup"] = True
                except Exception:
                    outcome["cleanup_error"] = traceback.format_exc()
                views.shutdown()
                window.destroy()
        webview.start(verify, gui="cocoa", private_mode=True)
        server.shutdown()
        proxy.shutdown()
    print(json.dumps(outcome, ensure_ascii=False))
    if "error" in outcome or "cleanup_error" in outcome or not outcome.get("cleanup"):
        raise SystemExit(1)


if __name__ == "__main__": main()
