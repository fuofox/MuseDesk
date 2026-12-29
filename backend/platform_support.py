"""Small native operations shared by desktop entry points."""
import os
from pathlib import Path
import subprocess
import sys


def open_path(path):
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", str(Path(path).resolve())])
    elif sys.platform == "win32":
        os.startfile(path)
    else:
        raise ValueError("此平台尚未支持打开文件。")


def reveal_path(path):
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", "-R", str(Path(path).resolve())])
    else:
        open_path(Path(path).parent)
