"""Real Cocoa smoke check using disposable data; no login or Keychain access."""
import json
import sys
from pathlib import Path
import tempfile
import time
import traceback
import webview
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.macos_workspace import MacWorkspace

outcome = {}
with tempfile.TemporaryDirectory(prefix="musedesk-cocoa-") as temporary:
    desk = MacWorkspace(Path(temporary))
    window = webview.create_window("MuseDesk macOS · 启动验证", (ROOT / "frontend/dist/index.html").as_uri(), width=1160, height=760)
    window.expose(desk.dispatch)

    def verify():
        try:
            if not window.events.loaded.wait(15):
                raise RuntimeError("WebKit page load timed out")
            window.evaluate_js("document.dispatchEvent(new Event('visibilitychange'))")
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                text = window.evaluate_js("document.body.innerText") or ""
                if "macOS 开发版" in text:
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("Workbench did not render: " + text[:500])
            outcome["rendered"] = True
            window.evaluate_js("window.pywebview.api.dispatch('snapshot').then(r => { window.__bridgeResult = {ok:r.ok, platform:r.data.platform} })")
            for _ in range(50):
                if window.evaluate_js("Boolean(window.__bridgeResult)"):
                    break
                time.sleep(0.1)
            outcome["bridge"] = window.evaluate_js("window.__bridgeResult")
            window.evaluate_js("window.pywebview.api.dispatch('saveAccount', {name:'Cocoa smoke', browser:'chrome', proxyId:null}).then(r => { window.__accountResult = {ok:r.ok} })")
            for _ in range(50):
                if window.evaluate_js("Boolean(window.__accountResult)"):
                    break
                time.sleep(0.1)
            outcome["account"] = window.evaluate_js("window.__accountResult")
            outcome["errors"] = window.evaluate_js("document.querySelector('[role=alert]')?.innerText || ''")
        except Exception:
            outcome["error"] = traceback.format_exc()
        finally:
            window.destroy()
    webview.start(verify, gui="cocoa", private_mode=True)
print(json.dumps(outcome, ensure_ascii=False))
if outcome.get("error") or not outcome.get("rendered") or not outcome.get("bridge", {}).get("ok") or not outcome.get("account", {}).get("ok"):
    raise SystemExit(1)
