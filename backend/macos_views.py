"""Native, bridge-free WebKit account sessions on macOS 14 and later.

Only the trusted pywebview workbench has Python bindings. Each account owns a
persistent WKWebsiteDataStore and a fail-closed loopback CONNECT route.
"""
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
import socket
from threading import Event, RLock, Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

from backend.account_views import DRAFT_IN_MUSE_JS, UNSENT_WORK_JS
from backend.browser import MUSE_URL
from backend.proxy import ConnectHandler, proxy_port
from backend.quota_parser import CLOSE_SETTINGS_JS, QUOTA_PROBE_JS
from backend.store import read_json, write_json, write_bytes
from backend.secure_storage import protect, unprotect


@contextmanager
def direct_route():
    """Use direct sockets even when macOS has a global HTTP proxy configured."""
    class DirectServer(ThreadingHTTPServer):
        daemon_threads = True
        proxy = {"scheme": "direct"}

        def connect_upstream(self, host, port):
            if port != 443:
                raise OSError("Only HTTPS/WSS destinations are supported")
            return socket.create_connection((host, port), timeout=12)

    with DirectServer(("127.0.0.1", 0), ConnectHandler) as relay:
        thread = Thread(target=relay.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        try:
            yield relay.server_port
        finally:
            relay.shutdown()
            thread.join(timeout=2)


def profile_identifier(data_dir, identifier):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", identifier):
        raise ValueError("账号配置目录路径无效。")
    root = Path(data_dir).resolve()
    folder = root / "profiles" / identifier / "webkit"
    if folder.resolve() != folder:
        raise ValueError("账号配置目录不能使用符号链接。")
    path = folder / "store.json"
    if path.resolve() != path:
        raise ValueError("账号配置文件不能使用符号链接。")
    record = read_json(path, {})
    if record:
        try:
            return str(UUID(record["identifier"]))
        except (KeyError, ValueError, TypeError, AttributeError):
            raise ValueError("WebKit 账号配置损坏，请恢复备份或重置账号环境。") from None
    value = str(uuid4())
    write_json(path, {"identifier": value})
    return value


class MacAccountViews:
    def __init__(self, window, data_dir, command=None):
        self.window, self.data_dir, self.command = window, Path(data_dir), command
        self.sessions = {}
        self.active = None
        self.locked = False
        self.rail_collapsed = True
        self.positions = {}
        self.previous_windows = []
        self.previous_active = None
        self.performance_mode = "balanced"
        self.notify = None
        self._operation = RLock()
        self._monitor = None
        self._closing = False

    @staticmethod
    def available():
        import WebKit
        return hasattr(WebKit.WKWebsiteDataStore, "dataStoreForIdentifier_")

    def _invoke(self, function, timeout=15):
        from Foundation import NSThread
        from PyObjCTools import AppHelper
        if NSThread.isMainThread():
            return function()
        done, result = Event(), []
        cancelled = Event()
        def execute():
            if cancelled.is_set():
                return
            try:
                result.append((True, function()))
            except Exception as error:
                result.append((False, error))
            finally:
                done.set()
        AppHelper.callAfter(execute)
        if not done.wait(timeout):
            cancelled.set()
            raise ValueError("macOS 窗口响应超时，请稍后重试。")
        ok, value = result[0]
        if not ok:
            raise value
        return value

    def _eval(self, session, script, timeout=6):
        from Foundation import NSThread
        if NSThread.isMainThread():
            raise RuntimeError("JavaScript evaluation must run off the main thread")
        complete, result = Event(), []
        def callback(value, error):
            result.append((value, error))
            complete.set()
        def begin():
            view = session.get("view")
            if view is None:
                raise ValueError("账号页面已关闭。")
            view.evaluateJavaScript_completionHandler_("JSON.stringify(" + script + ")", callback)
        self._invoke(begin)
        if not complete.wait(timeout):
            raise ValueError("账号页面执行超时，请等待加载完成后重试。")
        value, error = result[0]
        if error:
            raise ValueError("账号页面尚未准备好，请稍后重试。")
        # Convert Foundation collections while still retaining no page objects.
        return json.loads(str(value)) if value is not None else None

    def _create(self, account, port, route, hidden=False):
        import AppKit
        import Foundation
        import Network
        import WebKit
        if not self.available() or self._closing:
            raise ValueError("内嵌账号页需要 macOS 14 或更高版本。")
        identifier = account["id"]
        value = profile_identifier(self.data_dir, identifier)
        store = WebKit.WKWebsiteDataStore.dataStoreForIdentifier_(Foundation.NSUUID.alloc().initWithUUIDString_(value))
        if port is not None:
            endpoint = Network.nw_endpoint_create_host(b"127.0.0.1", str(port).encode("ascii"))
            proxy = Network.nw_proxy_config_create_http_connect(endpoint, None)
            Network.nw_proxy_config_set_failover_allowed(proxy, False)
            store.setProxyConfigurations_([proxy])
        else:
            # Internal test fixtures only. Production open() always owns a relay.
            store.setProxyConfigurations_([])
        config = WebKit.WKWebViewConfiguration.alloc().init()
        config.setWebsiteDataStore_(store)
        config.preferences().setJavaScriptCanOpenWindowsAutomatically_(False)
        delegate = _delegate_class().alloc().init()
        delegate.owner, delegate.identifier = self, identifier
        frame = self.window.native.contentView().bounds()
        panel = AppKit.NSView.alloc().initWithFrame_(frame)
        panel.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        view = WebKit.WKWebView.alloc().initWithFrame_configuration_(AppKit.NSMakeRect(0, 0, frame.size.width, max(100, frame.size.height - 46)), config)
        view.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        view.setNavigationDelegate_(delegate)
        view.setUIDelegate_(delegate)
        panel.addSubview_(view)
        toolbar = AppKit.NSView.alloc().initWithFrame_(AppKit.NSMakeRect(0, frame.size.height - 46, frame.size.width, 46))
        toolbar.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewMinYMargin)
        panel.addSubview_(toolbar)
        target = _target_class().alloc().init()
        target.owner = self
        target.identifier = identifier
        for index, (label, action) in enumerate((("工作台", "leave"), ("后退", "back"), ("前进", "forward"),
                                                  ("刷新", "reload"), ("Muse 首页", "home"), ("外部浏览器", "external"), ("关闭账号", "close"))):
            button = AppKit.NSButton.alloc().initWithFrame_(AppKit.NSMakeRect(10 + index * 104, 8, 98, 30))
            button.setTitle_(label)
            button.setBezelStyle_(AppKit.NSBezelStyleRounded)
            button.setTarget_(target)
            button.setAction_("perform:")
            button.setIdentifier_(action)
            toolbar.addSubview_(button)
        session = {"view": view, "panel": panel, "store": store, "delegate": delegate,
                   "target": target, "route": route, "account": dict(account), "popups": [], "store_id": value,
                   "last_used": monotonic(), "probe": hidden, "unread": False}
        self.sessions[identifier] = session
        if not hidden:
            self._show(identifier)
        return session

    def _show(self, identifier):
        if self.locked and identifier:
            raise ValueError("工作台已锁定。")
        for key, session in self.sessions.items():
            session["panel"].removeFromSuperview()
            for popup in session["popups"]:
                if key != identifier:
                    popup["window"].orderOut_(None)
                elif not self.locked:
                    popup["window"].orderFront_(None)
        self.active = identifier
        if identifier:
            session = self.sessions[identifier]
            parent = self.window.native.contentView()
            session["panel"].setFrame_(parent.bounds())
            parent.addSubview_(session["panel"])
            self.window.native.makeFirstResponder_(session["view"])
            self.window.native.setTitle_(session["account"]["name"] + " · MuseDesk")
            session["last_used"] = monotonic()
        else:
            self.window.native.setTitle_("MuseDesk · macOS")
            self.window.native.makeFirstResponder_(self.window.native.contentView())

    def open(self, account, proxy, clash, verify_port=None):
        with self._operation:
            if self.locked:
                raise ValueError("工作台已锁定。")
            identifier = account["id"]
            if identifier in self.sessions:
                if self.sessions[identifier].get("quota_probe"):
                    raise ValueError("此账号正在更新额度，请稍后重试。")
                self._invoke(lambda: self._show(identifier))
                return
            if proxy and proxy.get("unavailable"):
                raise ValueError("此账号的代理节点不可用。")
            route = proxy_port(proxy, clash) if proxy else direct_route()
            port = route.__enter__()
            try:
                if verify_port:
                    verify_port(port)
                session = self._invoke(lambda: self._create(account, port, route))
                self.restore_cookies(session)
                self._invoke(lambda: self._load(session, MUSE_URL))
            except BaseException:
                self._invoke(lambda: self._dispose(identifier))
                route.__exit__(None, None, None)
                raise

    @staticmethod
    def _load(session, url):
        from Foundation import NSURL, NSURLRequest
        session["view"].loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(url)))

    def _dispose(self, identifier):
        session = self.sessions.pop(identifier, None)
        if not session:
            return None
        if self.active == identifier:
            self._show(None)
        for popup in list(session["popups"]):
            popup["view"].stopLoading()
            popup["view"].setUIDelegate_(None)
            popup["view"].setNavigationDelegate_(None)
            popup["window"].close()
        session["view"].stopLoading()
        session["view"].setUIDelegate_(None)
        session["view"].setNavigationDelegate_(None)
        session["panel"].removeFromSuperview()
        session["view"].removeFromSuperview()
        route = session["route"]
        session.clear()
        return route

    def _cookie_path(self, session):
        path = self.data_dir.resolve() / "profiles" / session["account"]["id"] / "webkit" / "cookies.bin"
        if path.resolve() != path:
            raise ValueError("账号 Cookie 文件不能使用符号链接。")
        return path

    def save_cookies(self, session):
        """Checkpoint only persistent cookies, via public WKHTTPCookieStore APIs."""
        from Foundation import NSDate
        complete, result = Event(), []
        def received(cookies):
            records = []
            for cookie in cookies:
                expiry = cookie.expiresDate()
                if expiry is None or expiry.timeIntervalSinceNow() <= 0:
                    continue
                record = {}
                for key, value in cookie.properties().items():
                    record[str(key)] = ({"date": value.timeIntervalSince1970()} if isinstance(value, NSDate)
                                        else value if isinstance(value, (str, int, float, bool)) else str(value))
                records.append(record)
            result.extend(records)
            complete.set()
        self._invoke(lambda: session["store"].httpCookieStore().getAllCookies_(received))
        if not complete.wait(6):
            raise ValueError("保存账号登录状态超时，请稍后重试关闭。")
        path = self._cookie_path(session)
        # Empty profiles need no key and must not generate Keychain prompts.
        if not result:
            path.unlink(missing_ok=True)
            return
        raw = json.dumps({"version": 1, "cookies": result}, ensure_ascii=False).encode()
        write_bytes(path, protect(raw, "MuseDesk WebKit cookies " + session["store_id"]))

    def restore_cookies(self, session):
        from Foundation import NSDate, NSHTTPCookie
        path = self._cookie_path(session)
        if not path.is_file():
            return
        raw = unprotect(path.read_bytes(), "MuseDesk WebKit cookies " + session["store_id"])
        try:
            payload = json.loads(raw)
            if payload["version"] != 1 or not isinstance(payload["cookies"], list):
                raise ValueError
            records = payload["cookies"]
        except (ValueError, KeyError, TypeError):
            raise ValueError("账号登录检查点损坏，请重置账号环境或恢复存档。") from None
        complete, failures = Event(), []
        def restore():
            remaining = [len(records)]
            if not remaining[0]:
                complete.set()
                return
            def restored():
                remaining[0] -= 1
                if remaining[0] == 0: complete.set()
            for record in records:
                properties = {key: NSDate.dateWithTimeIntervalSince1970_(value["date"])
                              if isinstance(value, dict) and "date" in value else value
                              for key, value in record.items()}
                cookie = NSHTTPCookie.cookieWithProperties_(properties)
                if cookie is None:
                    failures.append(True)
                    restored()
                elif cookie.expiresDate() is not None and cookie.expiresDate().timeIntervalSinceNow() <= 0:
                    restored()
                else:
                    session["store"].httpCookieStore().setCookie_completionHandler_(cookie, restored)
        self._invoke(restore)
        if not complete.wait(6) or failures:
            raise ValueError("恢复账号登录状态失败，请重置账号环境或恢复存档。")

    def close(self, identifier):
        with self._operation:
            if self.sessions.get(identifier, {}).get("quota_probe"):
                raise ValueError("请等待该账号的额度更新结束后再关闭。")
            session = self.sessions.get(identifier)
            if session:
                self.save_cookies(session)
            route = self._invoke(lambda: self._dispose(identifier))
            if route:
                route.__exit__(None, None, None)

    def leave(self):
        self._invoke(lambda: self._show(None))

    def set_locked(self, locked):
        self.locked = locked
        if locked:
            def hide():
                self._show(None)
                for session in self.sessions.values():
                    for popup in session["popups"]:
                        popup["window"].orderOut_(None)
            self._invoke(hide)

    def set_theme(self, theme):
        import AppKit
        name = {"dark": AppKit.NSAppearanceNameDarkAqua, "light": AppKit.NSAppearanceNameAqua}.get(theme)
        self._invoke(lambda: self.window.native.setAppearance_(AppKit.NSAppearance.appearanceNamed_(name) if name else None))

    def set_rail_collapsed(self, collapsed):
        self.rail_collapsed = collapsed

    def set_performance_mode(self, mode):
        self.performance_mode = mode

    def set_single_account_mode(self, enabled):
        self.performance_mode = "eco" if enabled else "balanced"

    def navigate(self, action):
        def navigate():
            session = self.sessions.get(self.active)
            if not session:
                return
            view = session["view"]
            if action == "back" and view.canGoBack(): view.goBack()
            elif action == "forward" and view.canGoForward(): view.goForward()
            elif action == "reload": view.reload()
            elif action == "home": self._load(session, MUSE_URL)
        self._invoke(navigate)

    def dispatch_command(self, key):
        self.leave()
        self.window.evaluate_js("window.dispatchEvent(new CustomEvent('musedeskshortcut', {detail:" + json.dumps(key) + "}))")

    def toolbar_action(self, identifier, action):
        def execute():
            if action == "leave": self.leave()
            elif action in {"back", "forward", "reload", "home"}: self.navigate(action)
            elif action == "close": self.close(identifier)
            elif action == "external" and self.command:
                self.leave()
                self.window.evaluate_js("window.dispatchEvent(new CustomEvent('musedeskexternal', {detail:" + json.dumps(identifier) + "}))")
        Thread(target=execute, daemon=True).start()

    def bind_main_shortcuts(self):
        import AppKit
        def install():
            def monitor(event):
                flags = event.modifierFlags()
                if flags & AppKit.NSEventModifierFlagCommand and not flags & AppKit.NSEventModifierFlagOption:
                    key = str(event.charactersIgnoringModifiers()).lower()
                    if key in "123456789" or key in {"k", "`"}:
                        Thread(target=lambda: self.dispatch_command("previous" if key == "`" else key), daemon=True).start()
                        return None
                return event
            self._monitor = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(AppKit.NSEventMaskKeyDown, monitor)
        self._invoke(install)

    def refresh_titles(self, accounts):
        for identifier, session in list(self.sessions.items()):
            if identifier in accounts:
                session["account"] = dict(accounts[identifier])

    def bookmark(self):
        session = self.sessions.get(self.active)
        if not session:
            raise ValueError("请先打开对话。")
        return self._eval(session, "({url:location.href,title:document.title})")

    def selected_text(self):
        session = self.sessions.get(self.active)
        return self._eval(session, "window.getSelection()?.toString() || ''") if session else ""

    def has_draft(self, identifier):
        session = self.sessions.get(identifier)
        return self._eval(session, UNSENT_WORK_JS) is not False if session else False

    def visit_bookmark(self, identifier, url):
        self._invoke(lambda: self._load(self.sessions[identifier], url))

    def fill_skill_draft(self, identifier, text):
        script = "(() => { const draft = " + json.dumps(text) + ";" + DRAFT_IN_MUSE_JS + "})()"
        deadline = monotonic() + 8
        while monotonic() < deadline:
            session = self.sessions.get(identifier)
            if not session or self.active != identifier:
                return "unavailable"
            result = self._eval(session, script)
            if result in {"filled", "occupied", "unsupported"}:
                return result
            sleep(0.3)
        return "unavailable"

    def copy_file(self, path):
        import AppKit
        from Foundation import NSURL
        def copy():
            board = AppKit.NSPasteboard.generalPasteboard()
            board.clearContents()
            board.writeObjects_([NSURL.fileURLWithPath_(str(Path(path).resolve()))])
        self._invoke(copy)

    def inspect_quota(self, account, proxy, clash, verify_port=None, cancel_event=None, timeout=35):
        identifier = account["id"]
        owned = False
        opened_settings = False
        route = None
        def check_cancel():
            if cancel_event and cancel_event.is_set():
                raise InterruptedError("cancelled")
        with self._operation:
            check_cancel()
            session = self.sessions.get(identifier)
            if session and (self.active == identifier or session["popups"] or self.has_draft(identifier)):
                raise ValueError("请先保存草稿并返回工作台，再更新此账号额度。")
            if session is None:
                route = proxy_port(proxy, clash) if proxy else direct_route()
                port = route.__enter__()
                try:
                    if verify_port: verify_port(port)
                    session = self._invoke(lambda: self._create(account, port, route, hidden=True))
                    owned = True
                    self.restore_cookies(session)
                    self._invoke(lambda: self._load(session, MUSE_URL))
                except BaseException:
                    self._invoke(lambda: self._dispose(identifier))
                    route.__exit__(None, None, None)
                    raise
            session["quota_probe"] = True
        try:
            deadline = monotonic() + timeout
            last = {}
            while monotonic() < deadline:
                check_cancel()
                try:
                    result = self._eval(session, QUOTA_PROBE_JS)
                except ValueError:
                    result = None
                if isinstance(result, dict):
                    last = result
                    opened_settings |= bool(result.get("openedSettings"))
                    if result.get("status") in {"ok", "needsLogin"}:
                        return result
                if cancel_event:
                    if cancel_event.wait(0.45): check_cancel()
                else: sleep(0.45)
            return {**last, "status": "noUsage"}
        finally:
            try:
                if opened_settings and not owned:
                    self._eval(session, CLOSE_SETTINGS_JS)
            finally:
                session.pop("quota_probe", None)
                if owned:
                    self.close(identifier)

    def sleep_others(self):
        # WebKit manages process suspension; do not destroy unsaved page state.
        self.leave()

    def close_others(self):
        for identifier in list(self.sessions):
            if identifier != self.active and not self.sessions[identifier].get("quota_probe") and not self.has_draft(identifier):
                self.close(identifier)

    def delete_profiles(self, folders):
        import Foundation
        import WebKit
        import gc
        gc.collect()
        seen = set()
        for folder in folders:
            path = folder / "webkit" / "store.json"
            if not path.is_file():
                continue
            value = str(UUID(read_json(path, {})["identifier"]))
            if value in seen:
                continue
            seen.add(value)
            deadline = monotonic() + 10
            last_error = None
            while monotonic() < deadline:
                complete, errors = Event(), []
                def deleted(error):
                    errors.append(error)
                    complete.set()
                self._invoke(lambda: WebKit.WKWebsiteDataStore.removeDataStoreForIdentifier_completionHandler_(
                    Foundation.NSUUID.alloc().initWithUUIDString_(value), deleted))
                if not complete.wait(3):
                    raise ValueError("清理 WebKit 登录数据超时，请重试。")
                if errors[0] is None:
                    break
                last_error = errors[0]
                # WebKit releases its network-process store asynchronously after
                # the final view disappears, including after an app restart.
                sleep(0.3)
            else:
                raise ValueError("WebKit 登录数据尚未释放，请关闭账号后重试：" + str(last_error.localizedDescription()))

    def shutdown(self):
        self._closing = True
        def dispose():
            import AppKit
            if self._monitor:
                AppKit.NSEvent.removeMonitor_(self._monitor)
                self._monitor = None
            return [self._dispose(identifier) for identifier in list(self.sessions)]
        routes = self._invoke(dispose)
        for route in routes:
            if route:
                route.__exit__(None, None, None)


_DELEGATE = None
_TARGET = None


def _target_class():
    global _TARGET
    if _TARGET is None:
        from Foundation import NSObject
        class MuseDeskMacToolbarTarget(NSObject):
            def perform_(self, sender):
                self.owner.toolbar_action(self.identifier, str(sender.identifier()))
        _TARGET = MuseDeskMacToolbarTarget
    return _TARGET


def _delegate_class():
    global _DELEGATE
    if _DELEGATE is None:
        import AppKit
        import WebKit
        from Foundation import NSObject
        class MuseDeskMacAccountDelegate(NSObject):
            def webView_decidePolicyForNavigationAction_decisionHandler_(self, view, action, decide):
                url = action.request().URL()
                scheme = str(url.scheme() or "").lower()
                # Remote content never receives native bindings or local-file access.
                local_fixture = scheme == "http" and str(url.host()) in {"127.0.0.1", "localhost"}
                allowed = scheme in {"https", "about", "blob"} or local_fixture
                decide(2 if allowed and action.shouldPerformDownload() else 1 if allowed else 0)

            def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, parent, config, action, features):
                if self.owner.locked:
                    return None
                session = self.owner.sessions.get(self.identifier)
                if not session:
                    return None
                rect = AppKit.NSMakeRect(100, 100, 900, 700)
                window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(rect, 15, AppKit.NSBackingStoreBuffered, False)
                window.setReleasedWhenClosed_(False)
                child = WebKit.WKWebView.alloc().initWithFrame_configuration_(AppKit.NSMakeRect(0, 0, 900, 700), config)
                child.setNavigationDelegate_(self)
                child.setUIDelegate_(self)
                window.setDelegate_(self)
                window.setContentView_(child)
                window.setTitle_("账号登录 · MuseDesk")
                session["popups"].append({"window": window, "view": child})
                window.makeKeyAndOrderFront_(None)
                return child

            def windowWillClose_(self, notification):
                session = self.owner.sessions.get(self.identifier)
                if session:
                    for popup in list(session["popups"]):
                        if popup["window"] == notification.object():
                            popup["view"].stopLoading()
                            popup["view"].setUIDelegate_(None)
                            popup["view"].setNavigationDelegate_(None)
                            session["popups"].remove(popup)

            def webView_decidePolicyForNavigationResponse_decisionHandler_(self, view, response, decide):
                decide(1 if response.canShowMIMEType() else 2)

            def webView_navigationAction_didBecomeDownload_(self, view, action, download):
                download.setDelegate_(self)

            def webView_navigationResponse_didBecomeDownload_(self, view, response, download):
                download.setDelegate_(self)

            def download_decideDestinationUsingResponse_suggestedFilename_completionHandler_(self, download, response, filename, done):
                if self.owner.locked:
                    done(None)
                    return
                panel = AppKit.NSSavePanel.savePanel()
                panel.setNameFieldStringValue_(Path(str(filename)).name or "download")
                panel.setCanCreateDirectories_(True)
                done(panel.URL().path() if panel.runModal() == AppKit.NSModalResponseOK and not self.owner.locked else None)

            def webViewDidClose_(self, view):
                session = self.owner.sessions.get(self.identifier)
                if session:
                    for popup in list(session["popups"]):
                        if popup["view"] == view:
                            view.setUIDelegate_(None)
                            view.setNavigationDelegate_(None)
                            popup["window"].close()
                            session["popups"].remove(popup)

            def webView_runJavaScriptAlertPanelWithMessage_initiatedByFrame_completionHandler_(self, view, message, frame, done):
                if self.owner.locked:
                    done()
                    return
                alert = AppKit.NSAlert.alloc().init()
                alert.setMessageText_("Muse 账号页面")
                alert.setInformativeText_(str(message)[:2000])
                alert.runModal()
                done()

            def webView_runJavaScriptConfirmPanelWithMessage_initiatedByFrame_completionHandler_(self, view, message, frame, done):
                if self.owner.locked:
                    done(False)
                    return
                alert = AppKit.NSAlert.alloc().init()
                alert.setMessageText_("Muse 账号页面")
                alert.setInformativeText_(str(message)[:2000])
                alert.addButtonWithTitle_("确认")
                alert.addButtonWithTitle_("取消")
                done(alert.runModal() == AppKit.NSAlertFirstButtonReturn and not self.owner.locked)

            def webView_runOpenPanelWithParameters_initiatedByFrame_completionHandler_(self, view, params, frame, done):
                if self.owner.locked:
                    done(None)
                    return
                panel = AppKit.NSOpenPanel.openPanel()
                panel.setAllowsMultipleSelection_(params.allowsMultipleSelection())
                panel.setCanChooseDirectories_(False)
                panel.setCanChooseFiles_(True)
                done(panel.URLs() if panel.runModal() == AppKit.NSModalResponseOK and not self.owner.locked else None)
        _DELEGATE = MuseDeskMacAccountDelegate
    return _DELEGATE
