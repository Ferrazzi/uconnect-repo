"""UConnect Note web app and revision API for an Umbrel-granted notebook."""
import hashlib
import hmac
import json
import os
import pathlib
import re
import shutil
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


ROOT = pathlib.Path(__file__).parent
ID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
HASH = re.compile(r"[a-f0-9]{64}")
LEGACY = re.compile(r"ucnote-v1-([a-f0-9-]{36})-([a-f0-9]{64})\.json")
CHECK_ITEM = re.compile(r"^- \[[ xX]\] ([^\r\n]+)(?=\r?$)", re.MULTILINE)
MAX_NOTE = 512 * 1024
MAX_MEDIA = 16 * 1024 * 1024
PAGE = 16
MEDIA_TYPES = {
    "image/jpeg": "image", "image/png": "image", "image/webp": "image", "image/gif": "image",
    "audio/mpeg": "audio", "audio/mp4": "audio", "audio/aac": "audio", "audio/ogg": "audio",
    "audio/wav": "audio", "audio/webm": "audio", "audio/flac": "audio",
}


class APIError(Exception):
    def __init__(self, status, code, **data):
        self.status = status
        self.data = {"error": code, **data}


def bad(code="invalid_note"):
    return APIError(400, code)


def text(value, limit):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise bad()
    value.encode("utf-8")
    return value


def clean_note(value):
    if not isinstance(value, dict) or not ID.fullmatch(text(value.get("id"), 36)):
        raise bad()
    modified = value.get("modified")
    if type(modified) is not int or not 1 <= modified <= 9_000_000_000_000_000:
        raise bad()
    tags, media, contacts = (value.get(key, []) for key in ("tags", "media", "contacts"))
    if any(not isinstance(items, list) or len(items) > cap for items, cap in ((tags, 24), (media, 24), (contacts, 24))):
        raise bad()
    cleaned = {
        "id": value["id"], "title": text(value.get("title", ""), 160), "body": text(value.get("body", ""), 64000),
        "modified": modified, "pinned": value.get("pinned") is True, "deleted": value.get("deleted") is True,
        "purged": value.get("purged") is True, "group": text(value.get("group", ""), 80),
        "tags": list(dict.fromkeys(tag for item in tags if (tag := text(item, 48).strip()))),
        "media": [], "contacts": [],
    }
    if cleaned["purged"]:
        return {**cleaned, "title": "", "body": "", "group": "", "tags": [], "deleted": True, "pinned": False}
    for item in media:
        if not isinstance(item, dict):
            raise bad()
        identity, mime, size = text(item.get("id"), 64), text(item.get("mime"), 64), item.get("size")
        if not HASH.fullmatch(identity) or mime not in MEDIA_TYPES or type(size) is not int or not 0 < size <= MAX_MEDIA:
            raise bad()
        name = text(item.get("name", ""), 140).strip()
        if any(c in name for c in "/\\") or name and not name.isprintable():
            raise bad()
        cleaned["media"].append({"id": identity, "mime": mime, "size": size, "name": name or "Attachment"})
    for item in contacts:
        if not isinstance(item, dict):
            raise bad()
        card = {key: text(item.get(key, ""), maximum).strip()
                for key, maximum in (("name", 120), ("email", 254), ("phone", 40))}
        if any(card.values()):
            cleaned["contacts"].append(card)
    return cleaned


def atomic(path, data):
    fd, tmp = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        os.replace(tmp, path)
    finally:
        pathlib.Path(tmp).unlink(missing_ok=True)


def store_json(path, value):
    atomic(path, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def media_signature(data, mime):
    match mime:
        case "image/jpeg": return data.startswith(b"\xff\xd8\xff")
        case "image/png": return data.startswith(b"\x89PNG\r\n\x1a\n")
        case "image/webp": return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
        case "image/gif": return data.startswith((b"GIF87a", b"GIF89a"))
        case "audio/mpeg" | "audio/aac": return data.startswith(b"ID3") or len(data) >= 2 and data[0] == 255 and data[1] & 224 == 224
        case "audio/mp4": return data[4:8] == b"ftyp"
        case "audio/wav": return (data.startswith(b"RIFF") and data[8:12] == b"WAVE")
        case "audio/ogg": return data.startswith(b"OggS")
        case "audio/webm": return data.startswith(b"\x1a\x45\xdf\xa3")
        case "audio/flac": return data.startswith(b"fLaC")
        case _: return False


class Notebook:
    def __init__(self, folder):
        self.source = pathlib.Path(folder)
        self.data = self.source / "UConnect Notes"
        self.notes = self.data / "notes"
        self.tasks = self.data / "tasks"
        self.media = self.data / "attachments"
        self.lock = threading.RLock()
        for path in (self.data, self.notes, self.tasks, self.media):
            path.mkdir(exist_ok=True)
            if path.is_symlink() or not path.is_dir():
                raise OSError("Notebook path is not a directory")
        marker = self.data / ".notebook.json"
        with self.lock:
            if not marker.exists():
                self.import_legacy()
                store_json(marker, {"id": str(uuid.uuid4())})
            self.workspace = json.loads(marker.read_text(encoding="utf-8"))["id"]
            if not ID.fullmatch(self.workspace):
                raise OSError("Invalid notebook identifier")
            self.migrate_checklists()

    def split_checklist(self, note):
        if note["deleted"]:
            return note, None
        checks = [line for line in note["body"].splitlines() if CHECK_ITEM.fullmatch(line)]
        if not checks:
            return note, None
        body = "\n".join(checks)
        signature = hashlib.sha256(body.encode()).hexdigest()
        identity = str(uuid.uuid5(uuid.UUID(self.workspace), "legacy-checklist:" + note["id"] + ":" + signature))
        task_list = clean_note({"id": identity, "title": note["title"], "modified": note["modified"],
                                "group": note["group"], "body": body})
        if (len(checks) == 1 and note["body"].strip() == checks[0] and checks[0][6:] == note["title"]
                and not any(note[key] for key in ("group", "tags", "contacts", "media", "pinned"))):
            return {**note, "deleted": True}, task_list
        return {**note, "body": CHECK_ITEM.sub(r"- \1", note["body"])}, task_list

    def save_migrated_list(self, task_list):
        identity = task_list["id"]
        if not self.record(identity, tasks=True):
            store_json(self.tasks / (identity + ".json"),
                       {"note": task_list, "revision": hashlib.sha256(identity.encode()).hexdigest()})

    def migrate_checklists(self):
        for path in self.notes.glob("*.json"):
            if not ID.fullmatch(path.stem) or path.is_symlink():
                continue
            try:
                current = self.record(path.stem)
                if current is None:
                    continue
                revised, task_list = self.split_checklist(current["note"])
            except (OSError, ValueError, TypeError, KeyError):
                continue
            if task_list is None:
                continue
            self.save_migrated_list(task_list)
            revision = hashlib.sha256((current["revision"] + ":separate-checklist").encode()).hexdigest()
            store_json(path, {"note": revised, "revision": revision})

    def import_legacy(self):
        latest = {}
        for entry in self.source.iterdir():
            match = LEGACY.fullmatch(entry.name)
            if not match or entry.is_symlink() or not entry.is_file() or entry.stat().st_size > MAX_NOTE:
                continue
            data = entry.read_bytes()
            if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), match[2]):
                continue
            try:
                note = clean_note(json.loads(data))
            except (APIError, ValueError):
                continue
            identity = note["id"]
            if identity != match[1]:
                continue
            if identity not in latest or (note["modified"], match[2]) > latest[identity][0]:
                latest[identity] = ((note["modified"], match[2]), note)
        for identity, ((_, revision), note) in latest.items():
            path = self.notes / (identity + ".json")
            if not path.exists():
                store_json(path, {"note": note, "revision": revision})

    def record(self, identity, tasks=False):
        path = (self.tasks if tasks else self.notes) / (identity + ".json")
        if not path.exists():
            return None
        if path.is_symlink():
            raise OSError("Invalid note path")
        with path.open("rb") as source:
            return json.loads(source.read(MAX_NOTE + 1))

    def records(self, after, tasks=False):
        source = self.tasks if tasks else self.notes
        with self.lock:
            ids = sorted(p.stem for p in source.glob("*.json") if ID.fullmatch(p.stem) and p.stem > after)
            values = [self.record(identity, tasks) for identity in ids[:PAGE]]
            return {"workspace": self.workspace, "records": values, "next": ids[PAGE - 1] if len(ids) > PAGE else ""}

    def save(self, data, tasks=False):
        note = clean_note(data.get("note"))
        if tasks and (note["contacts"] or note["media"] or any(not CHECK_ITEM.fullmatch(line) for line in note["body"].splitlines())):
            raise bad()
        note, task_list = (note, None) if tasks else self.split_checklist(note)
        revision = data.get("revision")
        base = data.get("base", "")
        if (not isinstance(revision, str) or not HASH.fullmatch(revision) or not isinstance(base, str)
                or base and not HASH.fullmatch(base)):
            raise bad()
        if data.get("workspace") != self.workspace:
            raise APIError(409, "workspace_changed")
        with self.lock:
            current = self.record(note["id"], tasks)
            if current and current["revision"] == revision and current["note"] == note:
                return current
            if (current["revision"] if current else "") != base or current and current["revision"] == revision:
                raise APIError(409, "conflict", current=current)
            for entry in note["media"]:
                try:
                    path, mime = self.attachment(entry["id"])
                except APIError as error:
                    raise APIError(400, "missing_attachment") from error
                if path.stat().st_size != entry["size"] or mime != entry["mime"]:
                    raise APIError(400, "missing_attachment")
            if task_list is not None:
                self.save_migrated_list(task_list)
            record = {"note": note, "revision": revision}
            store_json((self.tasks if tasks else self.notes) / (note["id"] + ".json"), record)
            if note["purged"] and current and current["note"]["media"]:
                self.discard_unreferenced(current["note"]["media"])
            return record

    def discard_unreferenced(self, old):
        remaining = {item["id"] for item in old}
        try:
            for path in self.notes.glob("*.json"):
                if ID.fullmatch(path.stem):
                    record = self.record(path.stem)
                    if record:
                        remaining.difference_update(item["id"] for item in record["note"]["media"])
            for identity in remaining:
                path = self.media / identity
                path.unlink(missing_ok=True)
                path.with_suffix(".json").unlink(missing_ok=True)
        except (OSError, ValueError):
            pass

    def save_media(self, identity, mime, data):
        if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), identity) or not media_signature(data, mime):
            raise bad("invalid_attachment")
        with self.lock:
            path = self.media / identity
            if path.is_symlink():
                raise OSError("Invalid attachment path")
            if not path.exists():
                atomic(path, data)
            meta = path.with_suffix(".json")
            if not meta.exists():
                store_json(meta, {"mime": mime})
        return {"id": identity}

    def attachment(self, identity):
        path = self.media / identity
        meta = path.with_suffix(".json")
        if path.is_symlink() or meta.is_symlink() or not path.is_file() or not meta.is_file():
            raise APIError(404, "not_found")
        mime = json.loads(meta.read_text(encoding="utf-8")).get("mime")
        if mime not in MEDIA_TYPES:
            raise APIError(404, "not_found")
        return path, mime


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def headers_for(self, status, size, mime, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; img-src 'self' blob:; media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def send_json(self, status, value):
        payload = json.dumps(value, ensure_ascii=False).encode()
        self.headers_for(status, len(payload), "application/json; charset=utf-8")
        self.wfile.write(payload)

    def client(self):
        if self.headers.get("X-UConnect-Client") != "1":
            raise APIError(403, "invalid_client")

    def body(self, maximum):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= maximum:
            raise bad("invalid_size")
        data = self.rfile.read(size)
        if len(data) != size:
            raise bad("invalid_size")
        return data

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def do_HEAD(self):
        try:
            match = re.fullmatch(r"/api/attachments/([a-f0-9]{64})", urlsplit(self.path).path)
            if not match:
                self.headers_for(404, 0, "application/octet-stream")
                return
            path, mime = self.server.book.attachment(match[1])
            self.headers_for(200, path.stat().st_size, mime)
        except APIError as error:
            self.headers_for(error.status, 0, "application/octet-stream")
        except (OSError, ValueError):
            self.headers_for(500, 0, "application/octet-stream")

    def dispatch(self, post):
        try:
            url = urlsplit(self.path)
            static = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/app.css": ("app.css", "text/css; charset=utf-8"), "/icon.png": ("icon.png", "image/png"),
                      "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8")}
            if not post and url.path in static:
                name, mime = static[url.path]
                data = (ROOT / name).read_bytes()
                self.headers_for(200, len(data), mime)
                self.wfile.write(data)
                return
            book = self.server.book
            media = re.fullmatch(r"/api/attachments/([a-f0-9]{64})", url.path)
            if media and not post:
                path, mime = book.attachment(media[1])
                with path.open("rb") as source:
                    size = os.fstat(source.fileno()).st_size
                    start, end = 0, size - 1
                    extra = {"Accept-Ranges": "bytes"}
                    requested = self.headers.get("Range")
                    if requested:
                        match = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", requested)
                        if match and match[1]:
                            start = int(match[1])
                            end = min(end, int(match[2])) if match[2] else end
                        elif match and match[2]:
                            start = max(0, size - int(match[2]))
                        else:
                            start = size
                        if not 0 <= start <= end:
                            self.headers_for(416, 0, mime, {"Content-Range": f"bytes */{size}"})
                            return
                        extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                    source.seek(start)
                    remaining = end - start + 1
                    self.headers_for(206 if requested else 200, remaining, mime, extra)
                    while remaining and (chunk := source.read(min(remaining, 64 * 1024))):
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                return
            self.client()
            if post and (media or url.path == "/api/attachments"):
                mime = self.headers.get_content_type()
                if mime not in MEDIA_TYPES:
                    raise bad("invalid_attachment")
                data = self.body(MAX_MEDIA)
                identity = media[1] if media else hashlib.sha256(data).hexdigest()
                self.send_json(200, book.save_media(identity, mime, data))
                return
            if not post and url.path == "/api/storage":
                self.send_json(200, {"freeBytes": shutil.disk_usage(book.data).free})
                return
            if url.path in ("/api/notes", "/api/tasks"):
                tasks = url.path == "/api/tasks"
                if post:
                    if self.headers.get_content_type() != "application/json":
                        raise bad()
                    try:
                        data = json.loads(self.body(MAX_NOTE))
                    except (ValueError, UnicodeError) as error:
                        raise bad() from error
                    if not isinstance(data, dict):
                        raise bad()
                    self.send_json(200, book.save(data, tasks))
                else:
                    after = parse_qs(url.query).get("after", [""])[0]
                    if after and not ID.fullmatch(after):
                        raise bad()
                    self.send_json(200, book.records(after, tasks))
                return
            raise APIError(404, "not_found")
        except APIError as error:
            self.send_json(error.status, error.data)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, ValueError):
            self.send_json(500, {"error": "storage_unavailable"})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", 8766), Handler)
    server.book = Notebook(os.environ.get("UCONNECT_NOTES_FOLDER", "/notes"))
    print("UConnect Note listening on port 8766", flush=True)
    server.serve_forever()
