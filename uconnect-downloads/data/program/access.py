"""Optional UConnect login for clients already behind the Umbrel app gateway."""
import hashlib
import hmac
import secrets
import threading
import time
from collections import deque

SESSION_DURATION = 12 * 60 * 60
MAX_SESSIONS = 128


class AccessError(Exception):
    pass


class AppAccess:
    def __init__(self, database):
        self.database = database
        self.lock = threading.RLock()
        self.sessions = {}
        self.failures = deque()
        with self.database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS web_access (
                id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, username TEXT NOT NULL,
                salt BLOB NOT NULL, digest BLOB NOT NULL, revision INTEGER NOT NULL)""")
            db.execute("INSERT OR IGNORE INTO web_access VALUES(1,0,'uconnect',X'',X'',0)")

    def row(self):
        with self.database() as db:
            return db.execute("SELECT * FROM web_access WHERE id=1").fetchone()

    @staticmethod
    def password_digest(password, salt):
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64*1024**2)

    @staticmethod
    def preferences(row):
        return {"required": bool(row["enabled"]), "username": row["username"],
                "has_password": bool(row["digest"]), "revision": row["revision"]}

    def settings(self):
        with self.lock:
            return self.preferences(self.row())

    def valid_session(self, token):
        return bool(token and self.sessions.get(token, 0) > time.monotonic())

    def status(self, token):
        with self.lock:
            required = bool(self.row()["enabled"])
            return {"required": required, "authenticated": not required or self.valid_session(token)}

    def issue_session(self):
        now = time.monotonic()
        self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry > now}
        if len(self.sessions) >= MAX_SESSIONS:
            self.sessions.pop(next(iter(self.sessions)))
        token = secrets.token_urlsafe(32)
        self.sessions[token] = now + SESSION_DURATION
        return token

    def login(self, data):
        username, password = data.get("username"), data.get("password")
        if (not isinstance(username, str) or not isinstance(password, str)
                or len(username) > 64 or len(password) > 128
                or not username.isprintable() or not password.isprintable()):
            raise AccessError("invalid_credentials")
        with self.lock:
            row = self.row()
            if not row["enabled"]:
                return {"token": ""}
            now = time.monotonic()
            while self.failures and self.failures[0] <= now - 60:
                self.failures.popleft()
            if len(self.failures) >= 8:
                raise AccessError("too_many_attempts")
            digest = self.password_digest(password, row["salt"])
            correct_password = hmac.compare_digest(digest, row["digest"])
            correct_user = hmac.compare_digest(username.strip().encode("utf-8"), row["username"].encode("utf-8"))
            if not (correct_password and correct_user):
                self.failures.append(now)
                raise AccessError("invalid_credentials")
            self.failures.clear()
            return {"token": self.issue_session()}

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def save(self, data, token):
        required, username = data.get("required"), data.get("username")
        password, revision = data.get("password", ""), data.get("revision")
        if type(required) is not bool or type(revision) is not int or not isinstance(username, str):
            raise AccessError("invalid_access_settings")
        username = username.strip()
        if not 1 <= len(username) <= 64 or not username.isprintable():
            raise AccessError("invalid_access_settings")
        if not isinstance(password, str) or (password and (
                not 8 <= len(password) <= 128 or not password.isprintable() or password.isspace())):
            raise AccessError("invalid_password")
        with self.lock, self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM web_access WHERE id=1").fetchone()
            if row["enabled"] and not self.valid_session(token):
                raise AccessError("auth_required")
            if revision != row["revision"]:
                raise AccessError("settings_changed")
            if required and not (password or row["digest"]):
                raise AccessError("password_required")
            unchanged = not password and required == bool(row["enabled"]) and username == row["username"]
            if unchanged:
                return {**self.preferences(row), "token": token if required else ""}
            salt = secrets.token_bytes(16) if password else row["salt"]
            digest = self.password_digest(password, salt) if password else row["digest"]
            db.execute("UPDATE web_access SET enabled=?,username=?,salt=?,digest=?,revision=? WHERE id=1",
                       (required, username, salt, digest, revision + 1))
            db.commit()
            self.sessions.clear()
            return {"required": required, "username": username, "has_password": bool(digest),
                    "revision": revision + 1, "token": self.issue_session() if required else ""}
