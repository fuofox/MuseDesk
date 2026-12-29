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
    data_dir = (options.data_dir or DATA).expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (data_dir / ".instance.lock").open("a") as instance:
        try:
            fcntl.flock(instance, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("此 MuseDesk 工作区已打开。") from None
        continuity.start_log(data_dir)
        interrupted = continuity.begin_session(data_dir, updates.VERSION)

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
                                 choose_context=lambda: choose_export("context.md"))
        workspace.interrupted = interrupted
        window = webview.create_window("MuseDesk · macOS 开发版", index.as_uri(),
                                       width=1160, height=760, min_size=(850, 590))
        # Only the trusted local workbench receives the native bridge.
        window.expose(workspace.dispatch)
        webview.start(gui="cocoa", private_mode=True, debug=options.debug)
        if not workspace.pending_changes:
            continuity.end_session(data_dir, updates.VERSION)


if __name__ == "__main__":
    main()
