"""Authenticated, durable HTTP download queue for the Umbrel app gateway."""
import contextlib
import base64
from email.message import Message
import http.client
import ipaddress
import itertools
import json
import math
import os
import pathlib
import re
import shutil
import socket
import sqlite3
import ssl
import threading
import time
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from access import AccessError, AppAccess
from torrent_engine import EngineUnavailable, MAX_METAINFO, TorrentError, Transmission, prepare_magnet, prepare_torrent

MAX_BYTES = 32 * 1024**3
MAX_JOBS = 150
MAX_REDIRECTS = 6
MAX_REQUEST = ((MAX_METAINFO + 2) // 3) * 4 + 128
PART_SIZE = 256 * 1024
WEB_PAGE = pathlib.Path(__file__).with_name("index.html")
APP_ICON = pathlib.Path(__file__).with_name("icon.png")
WEB_TRANSLATIONS = pathlib.Path(__file__).with_name("i18n.js")
SSL_CONTEXT = ssl.create_default_context()
DEFAULT_SETTINGS = {"download_subfolder": "", "temporary_subfolder": "", "download_limit": 0,
                    "upload_limit": 0, "active_torrents": 4, "seed_ratio": 1.0, "revision": 0}
FILE_PAGE_SIZE = 80
FOLDER_PAGE_SIZE = 100
PAGE_INSPECTION_BYTES = 16 * 1024
JOB_ID = r"[a-f0-9]{32}"
CAPTCHA_WIDGET = re.compile(rb"(?:class|id)\s*=\s*['\"][^'\"]*\b(?:g-recaptcha|h-captcha|cf-turnstile)\b")
MEGA_HOSTS = {f"{prefix}mega.{domain}" for prefix in ("", "www.") for domain in ("nz", "io", "co.nz")}
MEGA_HANDLE = r"[A-Za-z0-9_-]{8}"
MEGA_KEY = r"[A-Za-z0-9_-]{43}"


class DownloadError(Exception):
    pass


def browser_step(response, url):
    if response.getheader("CF-Mitigated", "").lower() == "challenge":
        return "verification_required", b""
    content_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
    disposition = response.getheader("Content-Disposition", "").split(";", 1)[0].strip().lower()
    if content_type not in ("text/html", "application/xhtml+xml") or disposition == "attachment":
        return "", b""
    if response.status not in (200, 401, 403, 429, 503):
        return "", b""
    prefix = response.read(PAGE_INSPECTION_BYTES)
    lower = prefix.lower()
    if CAPTCHA_WIDGET.search(lower) or b"/cdn-cgi/challenge-platform/" in lower:
        return "verification_required", b""
    if url is not None and (url.hostname in MEGA_HOSTS or response.status in (401, 403) or
                            response.status == 200 and not url.path.lower().endswith((".htm", ".html", ".xhtml"))):
        return "browser_required", b""
    return "", prefix


def public_mega_file(value):
    url = urllib.parse.urlsplit(value)
    if url.scheme != "https" or url.hostname not in MEGA_HOSTS or url.query:
        return False
    return bool((re.fullmatch(rf"/file/{MEGA_HANDLE}", url.path) and re.fullmatch(MEGA_KEY, url.fragment)) or
                (url.path == "/" and re.fullmatch(rf"!{MEGA_HANDLE}!{MEGA_KEY}", url.fragment)))


def open_mega(url, host, key):
    connection = http.client.HTTPConnection(host, 8780, timeout=70)
    try:
        connection.request("POST", "/transfer", json.dumps({"url": url}),
                           {"Content-Type": "application/json", "Authorization": "Bearer " + key})
        return connection, connection.getresponse(), None
    except Exception:
        connection.close()
        raise


def folder_component(part):
    return (bool(part) and part == part.strip() and not part.startswith(".") and part.isprintable()
            and len(part.encode("utf-8")) <= 255 and not any(c in part for c in '\\:'))


def subfolder(root, user_path):
    if not isinstance(user_path, str) or len(user_path) > 250:
        raise DownloadError("invalid_folder")
    if not user_path:
        return root
    result = root
    for part in user_path.split("/"):
        if not folder_component(part):
            raise DownloadError("invalid_folder")
        result = result / part
        if result.is_symlink() or not result.is_dir():
            raise DownloadError("invalid_folder")
    return result


def clean_url(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 8192:
        raise DownloadError("invalid_url")
    if any(ord(c) < 33 or ord(c) == 127 for c in value) or "\\" in value:
        raise DownloadError("invalid_url")
    try:
        url = urllib.parse.urlsplit(value)
        if not url.hostname or url.username is not None or url.scheme not in ("http", "https"):
            raise DownloadError("invalid_url")
        # Direct public HTTP(S) downloads use the standard ports.
        if url.port not in (None, 443 if url.scheme == "https" else 80):
            raise DownloadError("invalid_url")
    except ValueError as exc:
        raise DownloadError("invalid_url") from exc
    return url


def public_address(host, port):
    addresses = []
    try:
        for answer in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
            address = ipaddress.ip_address(answer[4][0])
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            if not address.is_global or address.is_multicast or address.is_reserved:
                raise DownloadError("address_not_public")
            if isinstance(address, ipaddress.IPv6Address) and any(
                address in prefix for prefix in (
                    ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"),
                    ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32")
                )
            ):
                raise DownloadError("address_not_public")
            addresses.append(str(address))
    except OSError as exc:
        raise DownloadError("lookup_failed") from exc
    if not addresses:
        raise DownloadError("lookup_failed")
    return addresses


def make_connection(url):
    port = 443 if url.scheme == "https" else 80
    host = url.hostname.encode("idna").decode("ascii")
    addresses = public_address(host, port)
    if url.scheme == "https":
        connection = http.client.HTTPSConnection(host, port, timeout=20, context=SSL_CONTEXT)
    else:
        connection = http.client.HTTPConnection(host, port, timeout=20)

    def connect(_address, timeout, source_address):
        exc = None
        for ip in addresses:
            try:
                return socket.create_connection((ip, port), timeout, source_address)
            except OSError as err:
                exc = err
        raise exc

    # Pin the validated IP. HTTPS still verifies the original DNS name.
    connection._create_connection = connect
    return connection


def open_url(value, headers):
    for _ in range(MAX_REDIRECTS + 1):
        url = clean_url(value)
        connection = make_connection(url)
        try:
            path = urllib.parse.urlunsplit(("", "", url.path or "/", url.query, ""))
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            if response.status not in (301, 302, 303, 307, 308):
                return connection, response, url
            next_url = clean_url(urllib.parse.urljoin(value, response.getheader("Location", "")))
            if url.scheme == "https" and next_url.scheme != "https":
                raise DownloadError("unsafe_redirect")
            value = next_url.geturl()
        except Exception:
            connection.close()
            raise
        connection.close()
    raise DownloadError("too_many_redirects")


def filename(value):
    name = re.sub(r'[\x00-\x1f\x7f/\\<>:"|?*]', "_", value).strip(" .")
    return name.encode("utf-8")[:180].decode("utf-8", "ignore").strip(" .") or "download"


class Queue:
    def __init__(self, state, root, start=True, temporary_root=None, mega_host="", mega_key=""):
        self.root = pathlib.Path(root).resolve()
        self.temporary_root = pathlib.Path(temporary_root or pathlib.Path(state).parent / "torrent-incomplete").resolve()
        self.temporary_root.mkdir(exist_ok=True, parents=True)
        self.parts = self.root / ".uconnect-parts"
        self.parts.mkdir(exist_ok=True, mode=0o700)
        if self.parts.is_symlink() or not self.parts.is_dir():
            raise DownloadError("invalid_destination")
        self.database = pathlib.Path(state)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.signal = threading.Condition()
        self.settings_lock = threading.RLock()
        self.speeds = {}
        self.mega_host = mega_host
        self.mega_key = mega_key
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, url TEXT NOT NULL, name TEXT NOT NULL,
                status TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
                etag TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL, destination TEXT NOT NULL DEFAULT '')""")
            if "destination" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN destination TEXT NOT NULL DEFAULT ''")
            db.execute("CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
            db.execute("UPDATE jobs SET status='queued' WHERE status='running'")
        if start:
            for part in self.parts.glob("*.upload"):
                if re.fullmatch(JOB_ID + "-" + JOB_ID + r"\.upload", part.name):
                    part.unlink(missing_ok=True)
            threading.Thread(target=self.worker, daemon=True).start()

    @contextlib.contextmanager
    def db(self):
        with contextlib.closing(sqlite3.connect(self.database, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def jobs(self):
        with self.db() as db:
            rows = [dict(row) for row in db.execute(
                "SELECT id,name,status,received,total,error,created,url FROM jobs ORDER BY created DESC")]
        for row in rows:
            row["kind"] = "mega" if public_mega_file(row.pop("url")) else "http"
            row["download_speed"] = self.speeds.get(row["id"], 0) if row["status"] == "running" else 0
            row["upload_speed"] = 0
        return rows

    def settings(self):
        with self.db() as db:
            row = db.execute("SELECT data FROM settings WHERE id=1").fetchone()
        return {**DEFAULT_SETTINGS, **(json.loads(row["data"]) if row else {})}

    def language(self):
        with self.db() as db:
            row = db.execute("SELECT data FROM settings WHERE id=2").fetchone()
        return row["data"] if row and row["data"] in ("en", "it") else "en"

    def set_language(self, language):
        if language not in ("en", "it"):
            raise DownloadError("invalid_language")
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO settings(id,data) VALUES(2,?)", (language,))
        return language

    def save_settings(self, data):
        if set(data) != set(DEFAULT_SETTINGS) or type(data["revision"]) is not int:
            raise DownloadError("invalid_settings")
        for key, low, high in (("download_limit", 0, 1000000), ("upload_limit", 0, 1000000), ("active_torrents", 1, 25)):
            if type(data[key]) is not int or not low <= data[key] <= high:
                raise DownloadError("invalid_settings")
        ratio = data["seed_ratio"]
        if type(ratio) not in (float, int) or not 0 <= ratio <= 20 or not math.isfinite(ratio):
            raise DownloadError("invalid_settings")
        for root, key in ((self.root, "download_subfolder"), (self.temporary_root, "temporary_subfolder")):
            if not os.access(subfolder(root, data[key]), os.W_OK | os.X_OK):
                raise DownloadError("invalid_folder")
        with self.settings_lock, self.db() as db:
            current = self.settings()
            if data["revision"] != current["revision"]:
                raise DownloadError("settings_changed")
            data = {**data, "revision": current["revision"] + 1}
            db.execute("INSERT OR REPLACE INTO settings(id,data) VALUES(1,?)", (json.dumps(data),))
        return data

    def files(self, identity):
        with self.db() as db:
            row = db.execute("SELECT name,received,total,status FROM jobs WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise DownloadError("job_not_found")
        data = dict(row)
        if data.pop("status") == "waiting":
            return {"metadata_ready": False, "files": []}
        return {"metadata_ready": True, "files": [{**data, "wanted": True}]}

    def folder_choices(self, kind, path, offset):
        mounts = {"downloads": self.root, "temporary": self.temporary_root}
        if kind not in mounts or offset < 0:
            raise DownloadError("invalid_request")
        current = subfolder(mounts[kind], path)
        with os.scandir(current) as listing:
            names = sorted((entry.name for entry in listing
                            if entry.is_dir(follow_symlinks=False) and folder_component(entry.name)
                            and len(f"{path}/{entry.name}".lstrip("/")) <= 250), key=str.casefold)
        return {"path": path, "parent": path.rpartition("/")[0], "writable": os.access(current, os.W_OK | os.X_OK),
                "folders": [{"name": name, "path": f"{path}/{name}".lstrip("/")}
                            for name in names[offset:offset + FOLDER_PAGE_SIZE]],
                "next_offset": offset + FOLDER_PAGE_SIZE if offset + FOLDER_PAGE_SIZE < len(names) else None}

    def add(self, url):
        parsed = clean_url(url)
        name = filename(urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1]))
        id_ = uuid.uuid4().hex
        with self.settings_lock, self.db() as db:
            destination = self.settings()["download_subfolder"]
            subfolder(self.root, destination)
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] >= MAX_JOBS:
                raise DownloadError("queue_full")
            db.execute("INSERT INTO jobs(id,url,name,status,created,destination) VALUES(?,?,?,'queued',?,?)",
                       (id_, parsed.geturl(), name, time.time_ns() // 1_000_000, destination))
        with self.signal:
            self.signal.notify()
        return id_

    def change(self, id_, action):
        transitions = {
            "pause": (("queued", "running"), "paused"),
            "resume": (("paused",), "queued"),
            "cancel": (("queued", "running", "paused", "failed", "waiting"), "cancelled"),
            "retry": (("failed",), "queued"),
            "forget": (("completed", "cancelled", "failed"), None),
        }
        sources, target = transitions[action]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM jobs WHERE id=?", (id_,)).fetchone()
            if not row or row["status"] not in sources:
                raise DownloadError("invalid_state")
            if target:
                db.execute("UPDATE jobs SET status=?,error='' WHERE id=?", (target, id_))
            else:
                db.execute("DELETE FROM jobs WHERE id=?", (id_,))
        if action in ("cancel", "forget"):
            (self.parts / id_).unlink(missing_ok=True)
        with self.signal:
            self.signal.notify()

    def browser_job(self, identity, db):
        row = db.execute("SELECT * FROM jobs WHERE id=?", (identity,)).fetchone()
        if row is None:
            raise DownloadError("job_not_found")
        if row["status"] != "waiting":
            raise DownloadError("invalid_state")
        return row

    def browser_url(self, identity):
        with self.db() as db:
            return self.browser_job(identity, db)["url"]

    def continue_download(self, identity, url):
        parsed = clean_url(url)
        name = filename(urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1]))
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.browser_job(identity, db)
            db.execute("UPDATE jobs SET status='queued',url=?,name=?,error='',etag='',received=0,total=0 WHERE id=?",
                       (parsed.geturl(), name, identity))
        with self.signal:
            self.signal.notify()

    def import_file(self, identity, name, size, source):
        if not name or len(name.encode("utf-8")) > 1024 or not 0 <= size <= MAX_BYTES:
            raise DownloadError("invalid_request")
        with self.db() as db:
            original = self.browser_job(identity, db)
        part = self.parts / (identity + "-" + uuid.uuid4().hex + ".upload")
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            with os.fdopen(os.open(part, flags, 0o600), "wb") as target:
                remaining = size
                while remaining:
                    chunk = source.read(min(remaining, PART_SIZE))
                    if not chunk:
                        raise DownloadError("incomplete")
                    target.write(chunk)
                    remaining -= len(chunk)
                target.flush()
                os.fsync(target.fileno())
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                current = self.browser_job(identity, db)
                if current["url"] != original["url"]:
                    raise DownloadError("invalid_state")
                output_name = self.publish(part, filename(name), subfolder(self.root, current["destination"]))
                db.execute("UPDATE jobs SET status='completed',name=?,total=?,received=?,error='',etag='' WHERE id=?",
                           (output_name, size, size, identity))
            (self.parts / identity).unlink(missing_ok=True)
        finally:
            part.unlink(missing_ok=True)

    def worker(self):
        while True:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
                if row:
                    db.execute("UPDATE jobs SET status='running' WHERE id=?", (row["id"],))
            if not row:
                with self.signal:
                    self.signal.wait(2)
                continue
            try:
                self.download(row)
            except Exception as error:
                public_error = str(error) if isinstance(error, DownloadError) else "transfer_failed"
                with self.db() as db:
                    db.execute("UPDATE jobs SET status='failed',error=? WHERE id=? AND status='running'",
                               (public_error, row["id"]))
            finally:
                self.speeds.pop(row["id"], None)

    def download(self, task):
        id_ = task["id"]
        part = self.parts / id_
        if part.is_symlink():
            raise DownloadError("invalid_destination")
        mega = bool(self.mega_host and public_mega_file(task["url"]))
        size = part.stat().st_size if not mega and part.exists() and task["etag"] else 0
        headers = {"Accept-Encoding": "identity", "User-Agent": "UConnect Download"}
        if size:
            headers.update({"Range": f"bytes={size}-", "If-Range": task["etag"]})
        try:
            connection, response, final_url = (open_mega(task["url"], self.mega_host, self.mega_key) if mega else
                                               open_url(task["url"], headers))
        except OSError:
            if not mega:
                raise
            self.wait_for_browser(id_, "browser_required")
            return
        try:
            if response.status == 416 and size:
                size = 0
                connection.close()
                headers.pop("Range")
                headers.pop("If-Range")
                connection, response, final_url = open_url(task["url"], headers)
            reason, prefix = browser_step(response, final_url)
            if mega and response.status == 413:
                raise DownloadError("file_too_large")
            if mega and response.status != 200:
                reason = "browser_required"
            if reason:
                self.wait_for_browser(id_, reason)
                return
            if response.status not in (200, 206):
                raise DownloadError(f"http_{response.status}")
            if response.status == 206:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.getheader("Content-Range", ""))
                if not size or not match or int(match[1]) != size or response.getheader("ETag") != task["etag"]:
                    raise DownloadError("invalid_range")
                total = int(match[3])
            else:
                size = 0
                total = int(response.getheader("X-UConnect-File-Size" if mega else "Content-Length", "0"))
            if total > MAX_BYTES or size > MAX_BYTES:
                raise DownloadError("file_too_large")
            etag = response.getheader("ETag", "")
            if not etag.startswith('"') or len(etag) > 256:
                etag = ""
            disposition = Message()
            disposition["Content-Disposition"] = response.getheader("Content-Disposition", "")
            requested = disposition.get_filename()
            output_name = filename(requested) if isinstance(requested, str) and requested else task["name"]
            with self.db() as db:
                db.execute("UPDATE jobs SET total=?,received=?,etag=?,name=? WHERE id=?", (total, size, etag, output_name, id_))
            flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if size else os.O_TRUNC)
            sample_time = time.monotonic()
            sample_size = size
            with os.fdopen(os.open(part, flags | getattr(os, "O_NOFOLLOW", 0), 0o600), "wb") as target:
                chunks = itertools.chain((prefix,) if prefix else (), iter(lambda: response.read(PART_SIZE), b""))
                for chunk in chunks:
                    with self.db() as db:
                        row = db.execute("SELECT status FROM jobs WHERE id=?", (id_,)).fetchone()
                    if not row or row["status"] != "running":
                        return
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise DownloadError("file_too_large")
                    target.write(chunk)
                    now = time.monotonic()
                    if now - sample_time >= 0.6:
                        self.speeds[id_] = int((size - sample_size) / (now - sample_time))
                        sample_time, sample_size = now, size
                    with self.db() as db:
                        db.execute("UPDATE jobs SET received=? WHERE id=?", (size, id_))
                target.flush()
                os.fsync(target.fileno())
            if total and size != total:
                raise DownloadError("incomplete")
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT status FROM jobs WHERE id=?", (id_,)).fetchone()
                if not row or row["status"] != "running":
                    return
                name = self.publish(part, output_name, subfolder(self.root, task["destination"]))
                db.execute("UPDATE jobs SET status='completed',name=?,total=?,received=? WHERE id=?",
                           (name, size, size, id_))
        finally:
            connection.close()

    def wait_for_browser(self, identity, reason):
        with self.db() as db:
            db.execute("UPDATE jobs SET status='waiting',error=? WHERE id=? AND status='running'", (reason, identity))

    def publish(self, part, requested, destination):
        stem, suffix = os.path.splitext(requested)
        for index in range(1000):
            name = requested if index == 0 else f"{stem} ({index}){suffix}"
            path = destination / name
            try:
                os.link(part, path)
            except FileExistsError:
                continue
            except OSError:
                try:
                    output = path.open("xb")
                except FileExistsError:
                    continue
                try:
                    with output, part.open("rb") as source:
                        shutil.copyfileobj(source, output, PART_SIZE)
                except Exception:
                    path.unlink(missing_ok=True)
                    raise
            part.unlink()
            return name
        raise DownloadError("name_collisions")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        # URLs and authorization headers can contain confidential values.
        pass

    def output(self, status, value, content_type="application/json"):
        payload = json.dumps(value).encode("utf-8") if content_type == "application/json" else value
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def token(self):
        value = self.headers.get("Authorization", "")
        return value[7:] if value.startswith("Bearer ") else ""

    def require_client(self):
        if self.headers.get("X-UConnect-Client") != "1":
            raise AccessError("client_header_required")

    def require_access(self):
        self.require_client()
        if not self.server.access.status(self.token())["authenticated"]:
            raise AccessError("auth_required")

    def json_body(self, maximum):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= maximum or self.headers.get_content_type() != "application/json":
            raise DownloadError("invalid_request")
        value = json.loads(self.rfile.read(size))
        if not isinstance(value, dict):
            raise DownloadError("invalid_request")
        return value

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/":
            self.output(200, WEB_PAGE.read_bytes(), "text/html; charset=utf-8")
            return
        if url.path == "/icon.png":
            self.output(200, APP_ICON.read_bytes(), "image/png")
            return
        if url.path in ("/app.css", "/app.js"):
            content = WEB_PAGE.with_name(url.path[1:])
            mime = "text/css" if url.path.endswith(".css") else "application/javascript"
            self.output(200, content.read_bytes(), mime + "; charset=utf-8")
            return
        if url.path == "/i18n.js":
            self.output(200, WEB_TRANSLATIONS.read_bytes(), "application/javascript; charset=utf-8")
            return
        try:
            if url.path == "/api/access":
                self.require_client()
                self.output(200, {**self.server.access.status(self.token()), "language": self.server.queue.language()})
                return
            self.require_access()
            if url.path == "/api/access/settings":
                self.output(200, self.server.access.settings())
                return
            if url.path == "/api/jobs":
                self.output(200, self.snapshot())
                return
            if url.path == "/api/storage":
                # Separate from queue polling so a slow mounted drive cannot delay
                # updates of transfer progress. Do not expose filesystem paths.
                queue = self.server.queue
                try:
                    destination = subfolder(queue.root, queue.settings()["download_subfolder"])
                    usage = shutil.disk_usage(destination)
                    data = {"available": True, "total": usage.total, "used": usage.used, "free": usage.free}
                except (OSError, DownloadError):
                    data = {"available": False}
                self.output(200, data)
                return
            if url.path == "/api/settings":
                self.output(200, self.server.queue.settings())
                return
            if url.path == "/api/folders":
                query = urllib.parse.parse_qs(url.query)
                kind = query.get("kind", [""])[0]
                path = query.get("path", [""])[0]
                offset = int(query.get("offset", ["0"])[0])
                self.output(200, self.server.queue.folder_choices(kind, path, offset))
                return
            browser = re.fullmatch(rf"/api/jobs/({JOB_ID})/browser", url.path)
            if browser:
                self.output(200, {"url": self.server.queue.browser_url(browser.group(1))})
                return
            detail = re.fullmatch(r"/api/jobs/([a-f0-9]{32}|t-[a-f0-9]{40})/files", url.path)
            if detail:
                identity = detail.group(1)
                offset = int(urllib.parse.parse_qs(url.query).get("offset", ["0"])[0])
                if offset < 0:
                    raise DownloadError("invalid_request")
                data = self.engine().files(identity[2:]) if identity.startswith("t-") else self.server.queue.files(identity)
                files = data["files"]
                self.output(200, {"metadata_ready": data["metadata_ready"], "total": len(files), "offset": offset,
                                  "files": files[offset:offset + FILE_PAGE_SIZE]})
                return
            self.output(404, {"error": "not_found"})
        except (ValueError, DownloadError, TorrentError, AccessError, OSError, sqlite3.Error) as error:
            self.error_response(error)

    def do_POST(self):
        try:
            self.require_client()
            if self.path == "/api/access/login":
                self.output(200, self.server.access.login(self.json_body(4096)))
                return
            if self.path == "/api/access/logout":
                self.server.access.logout(self.token())
                self.output(200, {"ok": True})
                return
            self.require_access()
            if self.path == "/api/access/settings":
                self.output(200, self.server.access.save(self.json_body(4096), self.token()))
                return
            if self.path == "/api/language":
                language = self.server.queue.set_language(self.json_body(1024).get("language"))
                self.output(200, {"language": language})
                return
            if self.path in ("/api/jobs", "/api/settings"):
                value = self.json_body(4096 if self.path == "/api/settings" else MAX_REQUEST)
                if self.path == "/api/settings":
                    with self.server.queue.settings_lock:
                        settings = self.server.queue.save_settings(value)
                        applied = self.configure_engine(settings)
                    self.output(200, {**settings, "torrent_applied": applied})
                else:
                    self.output(201, {"id": self.add_job(value)})
                return
            url = urllib.parse.urlsplit(self.path)
            completion = re.fullmatch(rf"/api/jobs/({JOB_ID})/(continue|import)", url.path)
            if completion:
                identity, action = completion.groups()
                if action == "continue":
                    self.server.queue.continue_download(identity, self.json_body(32768).get("url"))
                else:
                    if self.headers.get_content_type() != "application/octet-stream":
                        raise DownloadError("invalid_request")
                    name = urllib.parse.parse_qs(url.query).get("name", [""])[0]
                    self.connection.settimeout(30)
                    self.server.queue.import_file(identity, name, int(self.headers.get("Content-Length", "-1")), self.rfile)
                self.output(200, {"ok": True})
                return
            match = re.fullmatch(r"/api/jobs/([a-f0-9]{32}|t-[a-f0-9]{40})/(pause|resume|cancel|retry|forget)", self.path)
            if not match:
                self.output(404, {"error": "not_found"})
                return
            identity, action = match.groups()
            if identity.startswith("t-"):
                self.engine().action(identity[2:], action)
            else:
                self.server.queue.change(identity, action)
            self.output(200, {"ok": True})
        except (ValueError, DownloadError, TorrentError, AccessError, OSError, sqlite3.Error) as error:
            self.error_response(error)

    def error_response(self, error):
        if isinstance(error, EngineUnavailable):
            self.output(503, {"error": "torrent_engine_unavailable"})
        elif isinstance(error, AccessError):
            code = str(error)
            self.output({"auth_required": 401, "invalid_credentials": 401, "client_header_required": 403,
                         "too_many_attempts": 429, "settings_changed": 409}.get(code, 400), {"error": code})
        elif isinstance(error, (DownloadError, TorrentError)):
            code = str(error)
            self.output({"job_not_found": 404, "settings_changed": 409, "invalid_state": 409}.get(code, 400), {"error": code})
        elif isinstance(error, ValueError):
            self.output(400, {"error": "invalid_request"})
        else:
            self.output(500, {"error": "storage_unavailable"})

    def engine(self):
        engine = getattr(self.server, "torrent", None)
        if engine is None:
            raise EngineUnavailable("torrent_engine_unavailable")
        return engine

    def configure_engine(self, settings):
        try:
            self.engine().configure(settings)
            return True
        except TorrentError:
            return False

    def snapshot(self):
        rows = self.server.queue.jobs()
        available = False
        try:
            with self.server.queue.settings_lock:
                engine = self.engine()
                engine.configure(self.server.queue.settings())
                rows.extend(engine.jobs())
            available = True
        except TorrentError:
            pass
        rows.sort(key=lambda job: job["created"], reverse=True)
        return {"jobs": rows, "torrent_available": available,
                "download_speed": sum(job["download_speed"] for job in rows),
                "upload_speed": sum(job["upload_speed"] for job in rows)}

    def add_job(self, value):
        if set(value) == {"torrent"} and isinstance(value["torrent"], str):
            metainfo = base64.b64decode(value["torrent"], validate=True)
            identity, encoded = prepare_torrent(metainfo)
            return self.add_torrent(identity, encoded, "torrent")
        if set(value) != {"url"}:
            raise DownloadError("invalid_request")
        link = value["url"]
        if isinstance(link, str) and link.startswith("magnet:"):
            identity, magnet = prepare_magnet(link)
            return self.add_torrent(identity, magnet, "magnet")
        url = clean_url(link)
        if url.path.lower().endswith(".torrent"):
            connection, response, _ = open_url(link, {"Accept-Encoding": "identity", "User-Agent": "UConnect Download"})
            try:
                if response.status != 200:
                    raise DownloadError("torrent_download_failed")
                declared = int(response.getheader("Content-Length", "0"))
                if declared > MAX_METAINFO:
                    raise DownloadError("invalid_torrent")
                metainfo = response.read(MAX_METAINFO + 1)
            except http.client.HTTPException as exc:
                raise DownloadError("torrent_download_failed") from exc
            finally:
                connection.close()
            identity, encoded = prepare_torrent(metainfo)
            return self.add_torrent(identity, encoded, "torrent")
        return self.server.queue.add(link)

    def add_torrent(self, identity, source, kind):
        queue = self.server.queue
        with queue.settings_lock:
            settings = queue.settings()
            destination = subfolder(queue.root, settings["download_subfolder"])
            temporary = subfolder(queue.temporary_root, settings["temporary_subfolder"])
            for root, parts in ((destination, ("Torrent", identity)), (temporary, (identity,))):
                for part in parts:
                    root = root / part
                    if root.is_symlink() or (root.exists() and not root.is_dir()):
                        raise DownloadError("invalid_folder")
            return self.engine().add(identity, source, kind, settings)


if __name__ == "__main__":
    secret = os.environ.get("UCONNECT_TRANSMISSION_PASSWORD", os.environ.get("UCONNECT_DOWNLOAD_KEY", "")).strip()
    if len(secret) < 16:
        raise SystemExit("A strong Umbrel-generated application key is required.")
    server = ThreadingHTTPServer(("0.0.0.0", 8765), Handler)
    server.queue = Queue("/state/jobs.sqlite3", "/downloads", temporary_root="/torrent-incomplete",
                         mega_host=os.environ.get("UCONNECT_MEGA_HOST", ""), mega_key=secret)
    server.access = AppAccess(server.queue.db)
    server.torrent = Transmission(secret, os.environ.get("UCONNECT_TORRENT_HOST", "torrent"))
    print("UConnect Download listening on port 8765", flush=True)
    server.serve_forever()
