"""Platform-bound encryption. Windows keeps its existing DPAPI wire format."""
import base64
import os
import sys
from threading import Lock


class ProtectionError(ValueError):
    pass


_KEY_LOCK = Lock()
_SERVICE = "com.fuofox.MuseDesk"
_ACCOUNT = "workspace-key-v1"
_MAGIC = b"MuseDesk-macOS-v1\0"


def _mac_key(create):
    # Select the native backend explicitly: never fall back to plaintext keyrings.
    from keyring.backends.macOS import Keyring
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    with _KEY_LOCK:
        ring = Keyring()
        value = ring.get_password(_SERVICE, _ACCOUNT)
        if value is None:
            if not create:
                raise ProtectionError("macOS 钥匙串中的 MuseDesk 密钥不存在。")
            value = base64.b64encode(AESGCM.generate_key(bit_length=256)).decode("ascii")
            ring.set_password(_SERVICE, _ACCOUNT, value)
        key = base64.b64decode(value, validate=True)
        if len(key) != 32:
            raise ProtectionError("MuseDesk 钥匙串密钥无效。")
        return key


def protect(raw, purpose):
    try:
        if sys.platform == "win32":
            import win32crypt
            return win32crypt.CryptProtectData(raw, purpose, None, None, None, 1)
        if sys.platform == "darwin":
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            nonce = os.urandom(12)
            return _MAGIC + nonce + AESGCM(_mac_key(True)).encrypt(nonce, raw, purpose.encode())
        raise ProtectionError("此系统尚未实现安全存储。")
    except ProtectionError:
        raise
    except Exception as exc:
        raise ProtectionError("无法访问系统安全存储，请检查钥匙串或系统凭据权限。") from exc


def unprotect(data, purpose):
    try:
        if sys.platform == "win32":
            import win32crypt
            return win32crypt.CryptUnprotectData(data, None, None, None, 1)[1]
        if sys.platform == "darwin":
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            if not data.startswith(_MAGIC) or len(data) < len(_MAGIC) + 28:
                raise ProtectionError("不支持此加密格式；Windows 数据须在原 Windows 环境迁移。")
            body = data[len(_MAGIC):]
            return AESGCM(_mac_key(False)).decrypt(body[:12], body[12:], purpose.encode())
        raise ProtectionError("此系统尚未实现安全存储。")
    except ProtectionError:
        raise
    except Exception as exc:
        raise ProtectionError("无法解密数据，请确认当前系统用户及钥匙串密钥。") from exc
