from contextlib import nullcontext
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil
if sys.platform == "win32":
    from ctypes import windll
    import winreg
    import win32con
    import win32gui
    import win32process

from backend.proxy import proxy_port
from backend.store import BROWSERS, FROZEN, ROOT, load, read_json, write_json

MUSE_URL = "https://muse.ai/"
EXECUTABLES = ({"chrome": "Google Chrome", "edge": "Microsoft Edge"}
               if sys.platform == "darwin" else {"chrome": "chrome.exe", "edge": "msedge.exe"})


def detect_browser(kind):
    executable = EXECUTABLES[kind]
    if sys.platform == "darwin":
        for base in (Path("/Applications"), Path.home() / "Applications"):
            path = base / f"{executable}.app" / "Contents" / "MacOS" / executable
            if path.is_file():
                return str(path)
        return ""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{executable}") as key:
                path = Path(winreg.QueryValueEx(key, None)[0].strip('"'))
                if path.is_file():
                    return str(path)
        except OSError:
            pass
    folder = {"chrome": "Google/Chrome", "edge": "Microsoft/Edge"}[kind]
    for location in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if base := os.environ.get(location):
            path = Path(base) / folder / "Application" / executable
            if path.is_file():
                return str(path)
    return ""


def browser_paths(workspace):
    return {kind: workspace["browsers"].get(kind) or detect_browser(kind) for kind in BROWSERS}


def runtime_path(data_dir, account_id):
    return data_dir / "runtime" / f"{account_id}.json"


def running(data_dir, account_id):
    path = runtime_path(data_dir, account_id)
    record = read_json(path, {})
    if pid := record.get("pid"):
        try:
            process = psutil.Process(pid)
            if process.create_time() == record["started"] and process.is_running():
                return pid
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return None


def window_handles(pid):
    if sys.platform == "darwin":
        return [pid] if psutil.pid_exists(pid) else []
    handles = []

    def collect(handle, _):
        if (
            win32process.GetWindowThreadProcessId(handle)[1] == pid
            and win32gui.IsWindowVisible(handle)
            and win32gui.GetClassName(handle) == "Chrome_WidgetWin_1"
            and not win32gui.GetWindow(handle, win32con.GW_OWNER)
        ):
            handles.append(handle)
        return True

    win32gui.EnumWindows(collect, None)
    return handles


def focus(pid):
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/osascript", "-e",
                        f'tell application "System Events" to set frontmost of first process whose unix id is {int(pid)} to true'],
                       check=False, capture_output=True, timeout=5)
        return "浏览器已打开，可从 Dock 切换。"
    handles = window_handles(pid)
    if not handles:
        return "浏览器已启动，窗口正在准备。"
    handle = handles[0]
    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(handle)
    except win32gui.error:
        win32gui.FlashWindow(handle, True)
        return "浏览器已打开，可从任务栏切换。"
    return "已切换到浏览器。"


def close_windows(pid):
    if sys.platform == "darwin":
        try:
            psutil.Process(pid).terminate()
        except psutil.NoSuchProcess:
            pass
        return
    handles = window_handles(pid)
    if not handles:
        raise ValueError("浏览器暂时没有可关闭的窗口，请稍后重试。")
    for handle in handles:
        win32gui.PostMessage(handle, win32con.WM_CLOSE, 0, 0)


def start_worker(data_dir, account_id):
    if pid := running(data_dir, account_id):
        return focus(pid)
    path = runtime_path(data_dir, account_id)
    previous = read_json(path, {})
    args = ["--browser-worker"] if FROZEN else ["-m", "backend.browser"]
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"} if FROZEN else None
    worker = subprocess.Popen([sys.executable, *args, str(data_dir), account_id],
                              cwd=ROOT, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        record = read_json(path, {})
        if record != previous and running(data_dir, account_id):
            return "已打开 Muse 官网。"
        if worker.poll() is not None:
            raise ValueError("浏览器启动失败，请检查浏览器路径和代理配置。")
        time.sleep(0.1)
    raise ValueError("浏览器启动超时，请查看是否有浏览器窗口打开。")


def serve_browser(data_dir, account_id):
    workspace = load(data_dir)
    account = workspace["accounts"][account_id]
    kind = account["browser"]
    executable = browser_paths(workspace)[kind]
    profile = data_dir / "profiles" / account_id / kind
    profile.mkdir(parents=True, exist_ok=True)
    proxy = workspace["proxies"].get(account["proxyId"])
    with proxy_port(proxy, workspace.get("clash")) if proxy else nullcontext() as port:
        args = [
            executable, f"--user-data-dir={profile}", "--no-first-run",
            "--disable-background-mode", "--new-window",
        ]
        if language := account.get("language"):
            args.append(f"--lang={language}")
        if port is not None:
            args.extend([
                f"--proxy-server=http://127.0.0.1:{port}",
                "--disable-quic",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ])
        else:
            args.append("--no-proxy-server")
        path = runtime_path(data_dir, account_id)
        if FROZEN and sys.platform == "win32":
            windll.kernel32.SetDllDirectoryW(None)
        with subprocess.Popen([*args, MUSE_URL]) as process:
            try:
                started = psutil.Process(process.pid).create_time()
            except psutil.NoSuchProcess:
                return
            write_json(path, {"pid": process.pid, "started": started})
            process.wait()


if __name__ == "__main__":
    serve_browser(Path(sys.argv[1]), sys.argv[2])
