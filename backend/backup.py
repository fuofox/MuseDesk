from datetime import datetime
import json

from backend.secure_storage import protect, unprotect, ProtectionError

from backend.store import validate_workspace, write_bytes

EXTENSION = ".musedesk"


def export_settings(path, workspace):
    if not path.name.lower().endswith(EXTENSION):
        path = path.with_name(path.name + EXTENSION)
    raw = json.dumps({"version": 1, "workspace": workspace}, ensure_ascii=False).encode()
    encrypted = protect(raw, "Muse Desk backup")
    write_bytes(path, encrypted)
    return path


def read_settings(path):
    try:
        raw = unprotect(path.read_bytes(), "Muse Desk backup")
        payload = json.loads(raw)
        if payload["version"] != 1:
            raise ValueError
        return validate_workspace(payload["workspace"])
    except (OSError, ValueError, KeyError, TypeError, ProtectionError):
        raise ValueError("无法读取备份。请选择由当前系统用户创建且密钥仍可用的 Muse Desk 备份；Windows 备份须在原 Windows 环境导出迁移。") from None


def backup_name():
    return f"MuseDesk-{datetime.now():%Y%m%d-%H%M%S-%f}{EXTENSION}"
