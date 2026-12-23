"""Secure secret storage.

Primary backend: Windows Credential Manager (via `keyring`).
Fallback: a DPAPI-encrypted JSON blob bound to the current Windows user.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import logging
import threading

from avelin.app.config import KEYRING_SERVICE, SECRETS_FALLBACK_PATH

log = logging.getLogger(__name__)

try:
    import keyring
    from keyring.errors import PasswordDeleteError
except Exception:  # pragma: no cover
    keyring = None  # type: ignore
    PasswordDeleteError = Exception  # type: ignore


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data: bytes, protect: bool) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out))
    if not ok:
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


class SecretStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._use_keyring = keyring is not None
        if self._use_keyring:
            try:
                keyring.get_password(KEYRING_SERVICE, "__probe__")
            except Exception as exc:
                log.warning("keyring unavailable, using DPAPI fallback: %s", exc)
                self._use_keyring = False

    @property
    def backend_name(self) -> str:
        return "Windows Credential Manager" if self._use_keyring else "DPAPI encrypted file"

    # fallback file helpers
    def _load_file(self) -> dict:
        if not SECRETS_FALLBACK_PATH.exists():
            return {}
        try:
            return json.loads(_dpapi(SECRETS_FALLBACK_PATH.read_bytes(), False).decode("utf-8"))
        except Exception as exc:
            log.error("Failed to decrypt secrets: %s", exc)
            return {}

    def _save_file(self, data: dict) -> None:
        SECRETS_FALLBACK_PATH.write_bytes(_dpapi(json.dumps(data).encode("utf-8"), True))

    def set(self, name: str, value: str) -> None:
        with self._lock:
            if self._use_keyring:
                try:
                    keyring.set_password(KEYRING_SERVICE, name, value)
                    return
                except Exception as exc:
                    log.warning("keyring set failed (%s); falling back to DPAPI", exc)
            data = self._load_file()
            data[name] = value
            self._save_file(data)

    def get(self, name: str) -> str | None:
        with self._lock:
            if self._use_keyring:
                try:
                    v = keyring.get_password(KEYRING_SERVICE, name)
                    if v is not None:
                        return v
                except Exception as exc:
                    log.warning("keyring get failed: %s", exc)
            return self._load_file().get(name)

    def delete(self, name: str) -> None:
        with self._lock:
            if self._use_keyring:
                try:
                    keyring.delete_password(KEYRING_SERVICE, name)
                except PasswordDeleteError:
                    pass
                except Exception as exc:
                    log.warning("keyring delete failed: %s", exc)
            data = self._load_file()
            if name in data:
                del data[name]
                self._save_file(data)
