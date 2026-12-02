"""Windows credentials and an encrypted, crash-safe request journal."""
from contextlib import closing
import ctypes as c
from ctypes import wintypes as w
from dataclasses import asdict, dataclass
import json
import sqlite3
import time

from connector.transport import KEY_PATTERN, MODEL_PATTERN


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.POINTER(c.c_ubyte))]


class Credential(c.Structure):
    _fields_ = [("flags", w.DWORD), ("type", w.DWORD), ("target", w.LPWSTR),
                ("comment", w.LPWSTR), ("last_written", w.FILETIME),
                ("size", w.DWORD), ("data", c.POINTER(c.c_ubyte)), ("persist", w.DWORD),
                ("attribute_count", w.DWORD), ("attributes", c.c_void_p),
                ("alias", w.LPWSTR), ("username", w.LPWSTR)]


@dataclass(frozen=True)
class SavedConnection:
    key: str
    model_id: str
    enabled: bool


class WindowsCredentials:
    def __init__(self, target="ENTTY.Connector.v2"):
        self.target = target
        self.api = c.WinDLL("advapi32", use_last_error=True)
        self.api.CredReadW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(c.POINTER(Credential)))
        self.api.CredWriteW.argtypes = (c.POINTER(Credential), w.DWORD)
        self.api.CredDeleteW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD)
        self.api.CredFree.argtypes = (c.c_void_p,)
        self.api.CredFree.restype = None

    def read(self):
        result = c.POINTER(Credential)()
        if not self.api.CredReadW(self.target, 1, 0, c.byref(result)):
            if c.get_last_error() == 1168:
                return None
            raise c.WinError(c.get_last_error())
        try:
            item = result.contents
            data = json.loads(c.string_at(item.data, item.size))
            key, model_id, enabled = data["key"], data["model_id"], data["enabled"]
            if KEY_PATTERN.fullmatch(key) and MODEL_PATTERN.fullmatch(model_id) and type(enabled) is bool:
                return SavedConnection(key, model_id, enabled)
            return None
        except (TypeError, ValueError, KeyError):
            return None
        finally:
            self.api.CredFree(result)

    def save(self, connection):
        raw = json.dumps(asdict(connection)).encode()
        buffer = (c.c_ubyte * len(raw)).from_buffer_copy(raw)
        item = Credential(type=1, target=self.target, size=len(raw), data=buffer, persist=2, username="ENTTY")
        if not self.api.CredWriteW(c.byref(item), 0):
            raise c.WinError(c.get_last_error())

    def clear(self):
        if not self.api.CredDeleteW(self.target, 1, 0) and c.get_last_error() != 1168:
            raise c.WinError(c.get_last_error())


class WindowsProtection:
    def __init__(self):
        api = c.WinDLL("crypt32", use_last_error=True)
        self.protect_api = api.CryptProtectData
        self.unprotect_api = api.CryptUnprotectData
        common = (c.POINTER(Blob), c.c_void_p, c.c_void_p, w.DWORD, c.POINTER(Blob))
        self.protect_api.argtypes = (c.POINTER(Blob), w.LPCWSTR) + common
        self.unprotect_api.argtypes = (c.POINTER(Blob), c.c_void_p) + common
        self.free = c.WinDLL("kernel32").LocalFree
        self.free.argtypes = (c.c_void_p,)
        self.free.restype = c.c_void_p

    def protect(self, data):
        return self._call(self.protect_api, data)

    def unprotect(self, data):
        return self._call(self.unprotect_api, data)

    def _call(self, operation, data):
        buffer = (c.c_ubyte * len(data)).from_buffer_copy(data)
        source, result = Blob(len(data), buffer), Blob()
        if not operation(c.byref(source), None, None, None, None, 1, c.byref(result)):
            raise c.WinError(c.get_last_error())
        try:
            return c.string_at(result.data, result.size)
        finally:
            self.free(result.data)


class RequestJournal:
    def __init__(self, path, protection):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.protection = protection
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS requests
                (id TEXT PRIMARY KEY, expires INTEGER NOT NULL, state TEXT NOT NULL, answer BLOB)""")

    def start(self, request_id, remaining):
        now = int(time.time())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM requests WHERE expires < ?", (now - 86400,))
            db.execute("UPDATE requests SET answer=NULL, state='done' WHERE expires < ? AND answer IS NOT NULL", (now,))
            added = db.execute("INSERT OR IGNORE INTO requests VALUES (?, ?, 'started', NULL)",
                               (request_id, now + max(90, int(remaining) + 10))).rowcount
            if added:
                return "new", None
            state, blob = db.execute("SELECT state, answer FROM requests WHERE id=?", (request_id,)).fetchone()
        answer = json.loads(self.protection.unprotect(blob)) if state == "ready" and blob else None
        return state, answer

    def ready(self, request_id, answer):
        protected = self.protection.protect(json.dumps(answer, ensure_ascii=True, allow_nan=False).encode())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE requests SET state='ready', answer=? WHERE id=? AND state='started'",
                       (protected, request_id))

    def finish(self, request_id):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE requests SET state='done', answer=NULL WHERE id=?", (request_id,))
