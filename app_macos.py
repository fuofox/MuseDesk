"""macOS development entry point; Windows continues to use app_main.py."""
import argparse
from pathlib import Path
import sys


def main():
    if sys.platform != "darwin":
        raise SystemExit("app_macos.py 仅支持 macOS。")
    if len(sys.argv) == 4 and sys.argv[1] == "--browser-worker":
        from backend.browser import serve_browser
        serve_browser(Path(sys.argv[2]), sys.argv[3])
        return
    parser = argparse.ArgumentParser(description="MuseDesk macOS 开发版")
    parser.add_argument("--data-dir", type=Path, help="独立工作区目录（默认使用 Application Support）")
    parser.add_argument("--external-only", action="store_true", help="仅使用外部浏览器（兼容旧版 macOS）")
    parser.add_argument("--smoke-test", action="store_true", help="使用临时工作区执行启动验证后退出")
    parser.add_argument("--debug", action="store_true", help="启用 WebKit 调试器")
    options = parser.parse_args()

    import fcntl
    import webview
    from backend import continuity, updates
    from backend.macos_workspace import MacWorkspace
    from backend.store import ASSETS, DATA

    index = ASSETS / "frontend" / "dist" / "index.html"
    if not index.is_file():
        raise SystemExit("请先执行 pnpm --dir frontend install 和 pnpm --dir frontend build。")
    import tempfile
    temporary = tempfile.TemporaryDirectory(prefix="musedesk-app-smoke-") if options.smoke_test else None
    data_dir = (Path(temporary.name) if temporary else options.data_dir or DATA).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (data_dir / ".instance.lock").open("a") as instance:
        try:
            fcntl.flock(instance, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("此 MuseDesk 工作区已打开。") from None
        continuity.start_log(data_dir)
        interrupted = False if options.smoke_test else continuity.begin_session(data_dir, updates.VERSION)

        def choose_backup(name):
            paths = window.create_file_dialog(webview.FileDialog.SAVE if name else webview.FileDialog.OPEN,
                                              save_filename=name or "", file_types=("MuseDesk (*.musedesk)",))
            return Path(paths[0]) if paths else None

        def choose_file(kind):
            paths = window.create_file_dialog(webview.FileDialog.OPEN)
            if not paths:
                return None
            path = Path(paths[0])
            if kind in {"chrome", "edge"} and path.suffix == ".app":
                from backend.browser import EXECUTABLES
                path = path / "Contents" / "MacOS" / EXECUTABLES[kind]
            return path

        def choose_files():
            return window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True) or []

        def choose_folder():
            paths = window.create_file_dialog(webview.FileDialog.FOLDER)
            return Path(paths[0]) if paths else None

        def choose_export(name):
            paths = window.create_file_dialog(webview.FileDialog.SAVE, save_filename=name)
            return Path(paths[0]) if paths else None

        workspace = MacWorkspace(data_dir=data_dir, choose_backup=choose_backup,
                                 choose_clash_file=choose_file, choose_skill_files=choose_files,
                                 choose_files=choose_files, choose_skill_folder=choose_folder,
                                 choose_destination=choose_folder, choose_skill_export=choose_export,
                                 choose_context=lambda: choose_export("context.md"), hide_window=lambda: window.minimize())
        workspace.interrupted = interrupted
        window = webview.create_window("MuseDesk · macOS 开发版", index.as_uri(),
                                       width=1160, height=760, min_size=(850, 590))
        # Only the trusted local workbench receives the native bridge.
        window.expose(workspace.dispatch)
        from backend.macos_views import MacAccountViews
        views = None
        if not options.external_only and MacAccountViews.available():
            views = MacAccountViews(window, data_dir, command=workspace.dispatch)
            workspace._account_views = views

        smoke_result = {}

        def initialize():
            if views:
                views.bind_main_shortcuts()
                from backend.store import load
                views.set_theme(load(data_dir).get("ui", {}).get("theme", "system"))
            if options.smoke_test:
                import json
                from time import monotonic, sleep
                try:
                    if not window.events.loaded.wait(15):
                        raise RuntimeError("WebKit 页面加载超时")
                    deadline = monotonic() + 15
                    while monotonic() < deadline:
                        if window.evaluate_js("Boolean(document.querySelector('.macos-preview-notice'))"):
                            break
                        sleep(0.2)
                    else:
                        raise RuntimeError("工作台首次渲染超时")
                    snapshot = workspace.dispatch("snapshot")
                    if not snapshot.get("ok") or snapshot["data"].get("platform") != "darwin":
                        raise RuntimeError("工作台数据桥接失败")
                    if views:
                        # Exercise dynamically bundled WebKit/Network APIs too,
                        # without loading any external site or using real data.
                        account = {"id": "packaged-smoke", "name": "Packaged smoke"}
                        session = views._invoke(lambda: views._create(account, 9, None))
                        def load_fixture():
                            from Foundation import NSURL
                            session["view"].loadHTMLString_baseURL_(
                                "<!doctype html><title>Packaged native fixture</title><p>Local test</p>",
                                NSURL.URLWithString_("https://musedesk-test.invalid/"))
                        views._invoke(load_fixture)
                        deadline = monotonic() + 10
                        while monotonic() < deadline:
                            if views._eval(session, "document.title") == "Packaged native fixture":
                                break
                            sleep(0.2)
                        else:
                            raise RuntimeError("原生账号容器未能渲染")
                        if views._eval(session, "typeof window.pywebview") != "undefined":
                            raise RuntimeError("账号页面不应暴露原生桥接")
                        views.close(account["id"])
                        views.delete_profiles([data_dir / "profiles" / account["id"]])
                    smoke_result.update(ok=True, nativeAccounts=views is not None)
                except Exception as error:
                    smoke_result.update(ok=False, error=str(error))
                finally:
                    window.destroy()

        closing = {"ready": False, "working": False}

        def cleanup():
            if closing["ready"]:
                return
            if closing["working"]:
                return False
            closing["working"] = True
            from threading import Thread
            def finish():
                from time import monotonic, sleep
                try:
                    workspace.quotas.cancel({})
                    deadline = monotonic() + 15
                    while workspace.pending_changes and monotonic() < deadline:
                        sleep(0.1)
                    if workspace.pending_changes:
                        raise ValueError("操作尚未结束，请稍后再退出。")
                    if views:
                        for identifier in list(views.sessions):
                            views.close(identifier)
                        views.shutdown()
                    if not options.smoke_test:
                        continuity.end_session(data_dir, updates.VERSION)
                    closing["ready"] = True
                    window.destroy()
                except Exception as error:
                    closing["working"] = False
                    if views:
                        views._closing = False
                    continuity.log.error("macOS shutdown failed: %s", type(error).__name__)
                    from PyObjCTools import AppHelper
                    message = str(error) if isinstance(error, ValueError) else "保存登录状态失败，请检查目录权限或钥匙串权限后重试。"
                    def show_error():
                        import AppKit
                        alert = AppKit.NSAlert.alloc().init()
                        alert.setMessageText_("MuseDesk 尚未退出")
                        alert.setInformativeText_(message)
                        alert.runModal()
                    AppHelper.callAfter(show_error)
            Thread(target=finish, daemon=True).start()
            # Keep the Cocoa run loop alive for asynchronous cookie checkpoints.
            return False

        window.events.closing += cleanup
        webview.start(initialize, gui="cocoa", private_mode=True, debug=options.debug)
        if options.smoke_test:
            import json
            print(json.dumps(smoke_result, ensure_ascii=False))
            temporary.cleanup()
            if not smoke_result.get("ok"):
                raise SystemExit(1)


if __name__ == "__main__":
    main()
