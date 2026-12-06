"""Authenticated, durable HTTP download queue for the Umbrel app gateway."""
import contextlib
import base64
from email.message import Message
import hmac
import http.client
import ipaddress
import json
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
from torrent_engine import EngineUnavailable, MAX_METAINFO, TorrentError, Transmission, prepare_magnet, prepare_torrent

MAX_BYTES = 32 * 1024**3
MAX_JOBS = 150
MAX_REDIRECTS = 6
MAX_REQUEST = ((MAX_METAINFO + 2) // 3) * 4 + 128
PART_SIZE = 256 * 1024
WEB_PAGE = pathlib.Path(__file__).with_name("index.html")
SSL_CONTEXT = ssl.create_default_context()


class DownloadError(Exception):
    pass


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
    def __init__(self, state, root, start=True):
        self.root = pathlib.Path(root).resolve()
        self.parts = self.root / ".uconnect-parts"
        self.parts.mkdir(exist_ok=True, mode=0o700)
        if self.parts.is_symlink() or not self.parts.is_dir():
            raise DownloadError("invalid_destination")
        self.database = pathlib.Path(state)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.signal = threading.Condition()
        self.speeds = {}
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, url TEXT NOT NULL, name TEXT NOT NULL,
                status TEXT NOT NULL, received INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '',
                etag TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL)""")
            db.execute("UPDATE jobs SET status='queued' WHERE status='running'")
        if start:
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
                "SELECT id,name,status,received,total,error,created FROM jobs ORDER BY created DESC")]
        for row in rows:
            row["kind"] = "http"
            row["download_speed"] = self.speeds.get(row["id"], 0) if row["status"] == "running" else 0
            row["upload_speed"] = 0
        return rows

    def add(self, url):
        parsed = clean_url(url)
        name = filename(urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1]))
        id_ = uuid.uuid4().hex
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] >= MAX_JOBS:
                raise DownloadError("queue_full")
            db.execute("INSERT INTO jobs(id,url,name,status,created) VALUES(?,?,?,'queued',?)",
                       (id_, parsed.geturl(), name, time.time_ns() // 1_000_000))
        with self.signal:
            self.signal.notify()
        return id_

    def change(self, id_, action):
        transitions = {
            "pause": (("queued", "running"), "paused"),
            "resume": (("paused",), "queued"),
            "cancel": (("queued", "running", "paused", "failed"), "cancelled"),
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
        size = part.stat().st_size if part.exists() and task["etag"] else 0
        headers = {"Accept-Encoding": "identity", "User-Agent": "UConnect Download"}
        if size:
            headers.update({"Range": f"bytes={size}-", "If-Range": task["etag"]})
        connection, response, _ = open_url(task["url"], headers)
        try:
            if response.status == 416 and size:
                size = 0
                connection.close()
                headers.pop("Range")
                headers.pop("If-Range")
                connection, response, _ = open_url(task["url"], headers)
            if response.status not in (200, 206):
                raise DownloadError(f"http_{response.status}")
            if response.status == 206:
                match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.getheader("Content-Range", ""))
                if not size or not match or int(match[1]) != size or response.getheader("ETag") != task["etag"]:
                    raise DownloadError("invalid_range")
                total = int(match[3])
            else:
                size = 0
                total = int(response.getheader("Content-Length", "0"))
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
                db.execute("UPDATE jobs SET total=?,received=?,etag=? WHERE id=?", (total, size, etag, id_))
            flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if size else os.O_TRUNC)
            sample_time = time.monotonic()
            sample_size = size
            with os.fdopen(os.open(part, flags | getattr(os, "O_NOFOLLOW", 0), 0o600), "wb") as target:
                while True:
                    with self.db() as db:
                        row = db.execute("SELECT status FROM jobs WHERE id=?", (id_,)).fetchone()
                    if not row or row["status"] != "running":
                        return
                    chunk = response.read(PART_SIZE)
                    if not chunk:
                        break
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
                name = self.publish(part, output_name)
                db.execute("UPDATE jobs SET status='completed',name=?,total=?,received=? WHERE id=?",
                           (name, size, size, id_))
        finally:
            connection.close()

    def publish(self, part, requested):
        stem, suffix = os.path.splitext(requested)
        for index in range(1000):
            name = requested if index == 0 else f"{stem} ({index}){suffix}"
            path = self.root / name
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
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def allowed(self):
        value = self.headers.get("Authorization", "").encode("utf-8")
        if hmac.compare_digest(value, self.server.authorization):
            return True
        self.output(401, {"error": "unauthorized"})
        return False

    def do_GET(self):
        if self.path == "/":
            self.output(200, WEB_PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/jobs":
            if self.allowed():
                self.output(200, self.snapshot())
        else:
            self.output(404, {"error": "not_found"})

    def do_POST(self):
        if not self.allowed():
            return
        try:
            if self.path == "/api/jobs":
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_REQUEST:
                    raise DownloadError("invalid_request")
                value = json.loads(self.rfile.read(size))
                if not isinstance(value, dict):
                    raise DownloadError("invalid_request")
                self.output(201, {"id": self.add_job(value)})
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
        except EngineUnavailable:
            self.output(503, {"error": "torrent_engine_unavailable"})
        except (ValueError, DownloadError, TorrentError) as error:
            self.output(400, {"error": str(error) if isinstance(error, (DownloadError, TorrentError)) else "invalid_request"})
        except (OSError, sqlite3.Error):
            self.output(500, {"error": "storage_unavailable"})

    def engine(self):
        engine = getattr(self.server, "torrent", None)
        if engine is None:
            raise EngineUnavailable("torrent_engine_unavailable")
        return engine

    def snapshot(self):
        rows = self.server.queue.jobs()
        available = False
        try:
            rows.extend(self.engine().jobs())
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
            return self.engine().add(identity, encoded, "torrent")
        if set(value) != {"url"}:
            raise DownloadError("invalid_request")
        link = value["url"]
        if isinstance(link, str) and link.startswith("magnet:"):
            identity, magnet = prepare_magnet(link)
            return self.engine().add(identity, magnet, "magnet")
        url = clean_url(link)
        if url.path.lower().endswith(".torrent"):
            engine = self.engine()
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
            return engine.add(identity, encoded, "torrent")
        return self.server.queue.add(link)


if __name__ == "__main__":
    secret = os.environ.get("UCONNECT_DOWNLOAD_KEY", "").strip()
    if len(secret) < 16:
        raise SystemExit("A strong Umbrel-generated application key is required.")
    server = ThreadingHTTPServer(("0.0.0.0", 8765), Handler)
    server.authorization = ("Bearer " + secret).encode("utf-8")
    server.queue = Queue("/state/jobs.sqlite3", "/downloads")
    server.torrent = Transmission(secret, os.environ.get("UCONNECT_TORRENT_HOST", "torrent"))
    server.serve_forever()
