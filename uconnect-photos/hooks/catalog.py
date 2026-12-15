"""On-disk catalogs for UConnect Foto and UConnect Video."""
try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass

import errno
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager

PHOTOS = dict(jpg="image/jpeg", jpeg="image/jpeg", png="image/png", webp="image/webp",
              gif="image/gif", avif="image/avif", heic="image/heic", heif="image/heif")
VIDEOS = dict(mp4="video/mp4", m4v="video/mp4", webm="video/webm", mov="video/quicktime",
              mkv="video/x-matroska", avi="video/x-msvideo", mpg="video/mpeg", mpeg="video/mpeg",
              ts="video/mp2t", m2ts="video/mp2t", ogv="video/ogg")
PHOTO_UPLOAD_LIMIT = 256 * 1024 * 1024
VIDEO_UPLOAD_LIMIT = 8 * 1024 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
ART = re.compile(r"/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)")
EPISODE = re.compile(r"(?i)\bS(\d{1,2})E(\d{1,3})\b")
SUBTITLE_EXT = {".srt", ".vtt", ".ass", ".ssa", ".sub"}
SRT_TIME = re.compile(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        return None


class Error(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code


def relative(value, empty=False):
    if empty and value == "":
        return ""
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise Error(400, "invalid_path")
    segments = value.split("/")
    if any(not part or part.startswith(".") or len(part.encode()) > 240
           or any(ord(char) < 32 or char in '\\:*?"<>|' for char in part) for part in segments):
        raise Error(400, "invalid_path")
    return value


def contained(root, value="", empty=True):
    path = root / relative(value, empty)
    if path.resolve() != path or not path.is_relative_to(root):
        raise Error(400, "invalid_path")
    return path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def image_signature(head, mime):
    if mime == "image/jpeg":
        return head.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if mime == "image/webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    brands = {"image/avif": (b"avif", b"avis"), "image/heic": (b"heic", b"heix", b"mif1"),
              "image/heif": (b"mif1", b"msf1", b"heic", b"heix")}
    return head[4:8] == b"ftyp" and any(brand in head[8:64] for brand in brands.get(mime, ()))


def artwork(value, width):
    return "https://image.tmdb.org/t/p/" + width + value if isinstance(value, str) and ART.fullmatch(value) else ""


def video_title(path):
    name = re.sub(r"[._]+", " ", path.stem)
    year = re.search(r"\b(?:19|20)\d{2}\b", name)
    stop = re.search(r"(?i)\b(?:720p|1080p|2160p|4k|bluray|webrip|web-dl|x26[45]|hevc)\b", name)
    title = name[:min([match.start() for match in (year, stop) if match] or [len(name)])].strip(" -([")
    return title or path.stem, int(year.group()) if year else None


def series_title_from_path(path):
    """Extract a series title from an episode file path.

    Tries the parent folder name first (common convention), then falls back
    to the filename portion before S##E##.
    """
    episode = EPISODE.search(path.stem)
    if not episode:
        return None, None, None
    season, ep = int(episode[1]), int(episode[2])
    name = re.sub(r"[._]+", " ", path.stem)
    prefix = name[:episode.start()].strip(" -([")
    if not prefix:
        prefix = re.sub(r"[._]+", " ", path.parent.name).strip()
    year = re.search(r"\b(?:19|20)\d{2}\b", prefix)
    if year:
        prefix = prefix[:year.start()].strip(" -([")
    return prefix or path.parent.name, season, ep


def nfo_details(path):
    for candidate in (path.with_suffix(".nfo"), path.parent / "movie.nfo"):
        if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size > 256_000:
            continue
        try:
            content = candidate.read_bytes()
            if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
                continue
            root = ET.fromstring(content)
        except (OSError, ET.ParseError):
            continue
        values = {key: root.findtext(key, "").strip() for key in ("title", "plot", "year", "runtime", "director")}
        values["overview"] = values.pop("plot")
        if values.get("year") and values["year"].isdigit():
            values["year"] = int(values["year"])
        values["genres"] = [node.text for node in root.findall("genre")[:12] if node.text]
        values["cast"] = [{"name": node.findtext("name"), "role": node.findtext("role", "")}
                          for node in root.findall("actor")[:18] if node.findtext("name")]
        return {key: value for key, value in values.items() if value}
    return {}


DIRECT_PLAY = {"mp4", "m4v", "webm"}
HLS_SEGMENT_DURATION = 6
MAX_STREAM_SESSIONS = 3


class StreamSession:
    __slots__ = ("item_id", "output_dir", "process", "created", "last_access", "ready")

    def __init__(self, item_id, output_dir):
        self.item_id = item_id
        self.output_dir = pathlib.Path(output_dir)
        self.process = None
        self.created = time.monotonic()
        self.last_access = self.created
        self.ready = False

    def touch(self):
        self.last_access = time.monotonic()


class StreamManager:
    def __init__(self, state_dir):
        self.state = pathlib.Path(state_dir) / "streams"
        self.state.mkdir(parents=True, exist_ok=True)
        self.sessions = {}
        self.lock = threading.Lock()
        self._cleanup_old()

    def _cleanup_old(self):
        for child in self.state.iterdir():
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)

    def can_direct_play(self, path):
        return path.suffix[1:].lower() in DIRECT_PLAY

    def get_or_create(self, item_id, source_path, start_time=0):
        with self.lock:
            session = self.sessions.get(item_id)
            if session and session.process and session.process.poll() is None:
                session.touch()
                return session
            self._evict_expired()
            if len(self.sessions) >= MAX_STREAM_SESSIONS:
                oldest = min(self.sessions.values(), key=lambda s: s.last_access)
                self._stop(oldest)
            output = self.state / item_id
            output.mkdir(exist_ok=True)
            session = StreamSession(item_id, output)
            self.sessions[item_id] = session
        self._start_transcode(session, source_path, start_time)
        return session

    def _start_transcode(self, session, source_path, start_time):
        exe = shutil.which("ffmpeg")
        if not exe:
            return
        playlist = session.output_dir / "master.m3u8"
        args = [exe, "-hide_banner", "-loglevel", "error"]
        if start_time > 0:
            args += ["-ss", str(int(start_time))]
        args += [
            "-i", str(source_path),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k", "-ac", "2",
            "-f", "hls",
            "-hls_time", str(HLS_SEGMENT_DURATION),
            "-hls_list_size", "0",
            "-hls_segment_filename", str(session.output_dir / "seg_%05d.ts"),
            "-hls_flags", "delete_segments+independent_segments",
            str(playlist),
        ]
        try:
            session.process = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            session.ready = True
        except OSError:
            session.ready = False

    def playlist(self, item_id):
        session = self.sessions.get(item_id)
        if not session:
            return None
        session.touch()
        path = session.output_dir / "master.m3u8"
        if path.is_file():
            return path
        return None

    def segment(self, item_id, name):
        session = self.sessions.get(item_id)
        if not session:
            return None
        session.touch()
        path = session.output_dir / name
        if path.is_file() and path.suffix == ".ts" and path.resolve().parent == session.output_dir.resolve():
            return path
        return None

    def stop(self, item_id):
        with self.lock:
            session = self.sessions.pop(item_id, None)
            if session:
                self._stop(session)

    def _stop(self, session):
        if session.process and session.process.poll() is None:
            session.process.terminate()
            try:
                session.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                session.process.kill()
        shutil.rmtree(session.output_dir, ignore_errors=True)
        self.sessions.pop(session.item_id, None)

    def _evict_expired(self):
        now = time.monotonic()
        expired = [s for s in self.sessions.values() if now - s.last_access > 300]
        for session in expired:
            self._stop(session)

    def cleanup_all(self):
        with self.lock:
            for session in list(self.sessions.values()):
                self._stop(session)


class Catalog:
    def __init__(self, kind, state, roots):
        self.kind = kind
        self.state = pathlib.Path(state)
        self.roots = {slot: pathlib.Path(directory).resolve() for slot, directory in roots.items()}
        self.types = {**PHOTOS, "mp4":"video/mp4","mov":"video/quicktime","webm":"video/webm", "m4v":"video/mp4", "3gp":"video/3gpp", "mkv":"video/x-matroska"} if kind == "photos" else VIDEOS
        self.state.mkdir(parents=True, exist_ok=True)
        self.db = self.state / "catalog.sqlite"
        self.scan_lock = threading.Lock()
        self.upload_lock = threading.Lock()
        self.last_scan = 0
        self.last_unavailable = []
        self.scan_progress = {"running": False, "total": 0, "done": 0, "category": ""}
        self.scan_log = []
        self.cache_limit = 0
        self.streams = StreamManager(state) if kind == "video" else None
        self.match_lock = threading.Lock()
        self.matches = {}
        with self.database() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS options (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS categories (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, slot TEXT NOT NULL, folder TEXT NOT NULL, kind TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY, category TEXT NOT NULL, path TEXT NOT NULL,
                    mtime INTEGER NOT NULL, size INTEGER NOT NULL, sha TEXT NOT NULL, details TEXT NOT NULL,
                    scraped TEXT NOT NULL DEFAULT '{}', favorite INTEGER NOT NULL DEFAULT 0,
                    position REAL NOT NULL DEFAULT 0, duration REAL NOT NULL DEFAULT 0,
                    trashed INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS items_category ON items(category, id);
                CREATE INDEX IF NOT EXISTS items_date ON items(mtime DESC, id);
                CREATE INDEX IF NOT EXISTS items_sha ON items(sha);
                CREATE TABLE IF NOT EXISTS albums (id TEXT PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS album_items (
                    album TEXT NOT NULL, item TEXT NOT NULL, PRIMARY KEY(album,item)
                );
                CREATE TABLE IF NOT EXISTS series (
                    id TEXT PRIMARY KEY, category TEXT NOT NULL, title TEXT NOT NULL,
                    folder TEXT NOT NULL DEFAULT '', year TEXT,
                    scraped TEXT NOT NULL DEFAULT '{}'
                );
                CREATE INDEX IF NOT EXISTS series_category ON series(category, title COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS profiles (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT NOT NULL DEFAULT '#5b8def',
                    pin TEXT NOT NULL DEFAULT '', max_rating TEXT NOT NULL DEFAULT '',
                    is_child INTEGER NOT NULL DEFAULT 0
                );
            """)
            for col in ("series_id", "season_num", "episode_num", "media_info"):
                try:
                    db.execute("ALTER TABLE items ADD COLUMN %s TEXT" % col if col in ("series_id", "media_info") else
                               "ALTER TABLE items ADD COLUMN %s INTEGER" % col)
                except sqlite3.OperationalError:
                    pass
            db.execute("CREATE INDEX IF NOT EXISTS items_series ON items(series_id, season_num, episode_num)")
            db.execute("INSERT OR IGNORE INTO options VALUES('workspace', ?)", (uuid.uuid4().hex,))
            if kind == "photos":
                for slot in self.roots:
                    db.execute("INSERT OR IGNORE INTO categories VALUES(?,?,?,?,?)",(slot,slot,slot,"","photos"))
                db.execute("DELETE FROM categories WHERE slot NOT IN (" + ",".join("?" for _ in self.roots) + ")", tuple(self.roots))
                db.execute("DELETE FROM items WHERE category NOT IN (SELECT id FROM categories)")

    @contextmanager
    def database(self):
        db = sqlite3.connect(self.db, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def config(self):
        with self.database() as db:
            settings = dict(db.execute("SELECT key,value FROM options"))
            categories = [dict(row) for row in db.execute("SELECT * FROM categories ORDER BY name COLLATE NOCASE")]
        self.cache_limit = int(settings.get("cache_limit", 0))
        return {"app": self.kind, "workspace": settings["workspace"], "language": settings.get("language", "en"),
                "theme": settings.get("theme", "dark"), "tmdb": bool(settings.get("tmdb")),
                "cacheLimit": self.cache_limit,
                "categories": categories, "slots": list(self.roots)}

    def configure(self, body):
        values = {}
        for key, choices in {"language": ("en", "it"), "theme": ("light", "dark", "auto")}.items():
            if key in body:
                if body[key] not in choices:
                    raise Error(400, "invalid_settings")
                values[key] = body[key]
        if "tmdb" in body:
            token = body["tmdb"]
            if self.kind != "video" or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{0,2048}", token):
                raise Error(400, "invalid_token")
            values["tmdb"] = token
        if "cacheLimit" in body:
            limit = body["cacheLimit"]
            if not isinstance(limit, int) or limit < 0:
                raise Error(400, "invalid_settings")
            values["cache_limit"] = str(limit)
        with self.database() as db:
            db.executemany("INSERT OR REPLACE INTO options VALUES(?, ?)", values.items())
        return self.config()

    def list_profiles(self):
        with self.database() as db:
            return [dict(row) for row in db.execute("SELECT id, name, color, max_rating, is_child FROM profiles ORDER BY name")]

    def create_profile(self, body):
        name = body.get("name", "").strip()
        if not name or len(name) > 40:
            raise Error(400, "invalid_name")
        color = body.get("color", "#5b8def")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = "#5b8def"
        pin = body.get("pin", "")
        if pin and not re.fullmatch(r"\d{4,6}", pin):
            raise Error(400, "invalid_pin")
        max_rating = body.get("maxRating", "")
        is_child = 1 if body.get("isChild") else 0
        profile_id = uuid.uuid4().hex[:12]
        with self.database() as db:
            db.execute("INSERT INTO profiles(id, name, color, pin, max_rating, is_child) VALUES(?,?,?,?,?,?)",
                       (profile_id, name, color, pin, max_rating, is_child))
        return {"id": profile_id, "name": name, "color": color, "maxRating": max_rating, "isChild": is_child}

    def update_profile(self, profile_id, body):
        with self.database() as db:
            row = db.execute("SELECT * FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            raise Error(404, "not_found")
        name = body.get("name", row["name"]).strip()
        color = body.get("color", row["color"])
        pin = body.get("pin", row["pin"])
        max_rating = body.get("maxRating", row["max_rating"])
        is_child = 1 if body.get("isChild", bool(row["is_child"])) else 0
        with self.database() as db:
            db.execute("UPDATE profiles SET name=?, color=?, pin=?, max_rating=?, is_child=? WHERE id=?",
                       (name, color, pin, max_rating, is_child, profile_id))
        return {"id": profile_id, "name": name, "color": color, "maxRating": max_rating, "isChild": is_child}

    def delete_profile(self, profile_id):
        with self.database() as db:
            db.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
        return {"ok": True}

    def verify_pin(self, profile_id, pin):
        with self.database() as db:
            row = db.execute("SELECT pin FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            raise Error(404, "not_found")
        if row["pin"] and row["pin"] != pin:
            raise Error(403, "wrong_pin")
        return {"ok": True}

    def folder(self, slot, folder):
        if not isinstance(slot, str) or slot not in self.roots:
            raise Error(400, "invalid_source")
        path = contained(self.roots[slot], folder)
        if not path.is_dir():
            raise Error(404, "folder_unavailable")
        return path

    def folders(self, slot, folder):
        path = self.folder(slot, folder)
        return sorted((entry.name for entry in path.iterdir()
                       if not entry.name.startswith(".") and not entry.is_symlink() and entry.is_dir()
                       and entry.name not in ("lost+found", "@eaDir")), key=str.casefold)

    def category(self, body):
        if self.kind != "video":
            raise Error(404, "not_found")
        name, slot, path, kind = (body.get(key, "") for key in ("name", "slot", "folder", "kind"))
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or kind not in ("movie", "tv", "personal"):
            raise Error(400, "invalid_category")
        self.folder(slot, path)
        key = body.get("id") or uuid.uuid4().hex
        with self.scan_lock, self.database() as db:
            existing = db.execute("SELECT * FROM categories WHERE id=?", (key,)).fetchone()
            if body.get("id") and existing is None:
                raise Error(404, "not_found")
            if existing and (existing["slot"], existing["folder"]) != (slot, path):
                db.execute("DELETE FROM items WHERE category=?", (key,))
            db.execute("INSERT OR REPLACE INTO categories VALUES(?,?,?,?,?)", (key, name.strip(), slot, path, kind))
            self.last_scan = 0
        return self.config()

    def remove_category(self, key):
        if self.kind != "video":
            raise Error(404, "not_found")
        with self.scan_lock, self.database() as db:
            db.execute("DELETE FROM categories WHERE id=?", (key,))
            db.execute("DELETE FROM items WHERE category=?", (key,))
            db.execute("DELETE FROM series WHERE category=?", (key,))
        return self.config()

    def details(self, path, stat):
        if self.kind == "video":
            title, year = video_title(path)
            episode = EPISODE.search(path.stem)
            return {"title": title, "year": year,
                    **({"episode": "S" + episode[1] + "E" + episode[2]} if episode else {}),
                    **nfo_details(path)}
        ext = path.suffix[1:].lower()
        details = {"title": path.stem, "taken": round(stat.st_mtime),
                   "mediaType": "photo" if ext in PHOTOS else "video"}
        if ext not in PHOTOS:
            return details
        if re.search(r"(?i)screenshot|screen[ _-]?shot|schermata", path.name):
            details["utility"] = "screenshots"
        try:
            from PIL import Image
            with Image.open(path) as image:
                details["width"], details["height"] = image.size
                xmp = str(image.info.get("xmp",""))[:65536].casefold()
                if "equirectangular" in xmp:
                    details["utility"] = "sphere"
                elif details["width"] >= 2.45 * details["height"] and "utility" not in details:
                    details["utility"] = "panoramas"
                exif = image.getexif()
                for key, tag in (("camera", 272), ("make", 271)):
                    if exif.get(tag):
                        details[key] = str(exif[tag])[:120]
                date = exif.get_ifd(34665).get(36867) or exif.get(306)
                if isinstance(date, str):
                    details["taken"] = round(time.mktime(time.strptime(date, "%Y:%m:%d %H:%M:%S")))
        except (ImportError, OSError, ValueError, OverflowError, TypeError, SyntaxError):
            pass
        return details

    def scan(self, force=False):
        if not force and time.monotonic() - self.last_scan < 20:
            return list(self.last_unavailable)
        unavailable = []
        with self.scan_lock:
            if not force and time.monotonic() - self.last_scan < 20:
                return list(self.last_unavailable)
            categories = self.config()["categories"]
            self.scan_progress = {"running": True, "total": len(categories), "done": 0, "category": ""}
            log_entry = {"start": time.time(), "categories": len(categories), "added": 0, "removed": 0, "errors": 0}
            for category in categories:
                key = category["id"]
                self.scan_progress["category"] = category.get("name", key)
                try:
                    root = self.folder(category["slot"], category["folder"])
                except Error:
                    unavailable.append(key)
                    self.scan_progress["done"] += 1
                    log_entry["errors"] += 1
                    continue
                with self.database() as db:
                    old = {row["id"]: row for row in db.execute(
                        "SELECT id,mtime,size,sha FROM items WHERE category=?", (key,))}
                found, updates, errors = set(), [], []
                for directory, folders, files in os.walk(root, onerror=errors.append):
                    folders[:] = [name for name in folders if not name.startswith(".")
                                  and not (pathlib.Path(directory) / name).is_symlink()]
                    for name in files:
                        path = pathlib.Path(directory) / name
                        ext = path.suffix[1:].lower()
                        if ext not in self.types or path.is_symlink() or not path.is_file():
                            continue
                        value = path.relative_to(root).as_posix()
                        try:
                            relative(value)
                            stat = path.stat()
                            item_id = hashlib.sha256((key + "\0" + value).encode()).hexdigest()
                            found.add(item_id)
                            row = old.get(item_id)
                            if row and row["size"] == stat.st_size and row["mtime"] == stat.st_mtime_ns and not force and (self.kind != "photos" or key != "photos" or row["sha"]):
                                continue
                            sha = digest(path) if self.kind == "photos" and key == "photos" else ""
                            # Never publish a hash for a file that changed while being read.
                            if sha:
                                current = path.stat()
                                if (current.st_size, current.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                                    errors.append(path)
                                    continue
                            details = self.details(path, stat)
                            if self.kind == "photos" and details.get("mediaType") == "photo":
                                for extension in (".mov", ".MOV", ".mp4", ".MP4"):
                                    clip = path.with_suffix(extension)
                                    if not clip.is_symlink() and clip.is_file():
                                        motion = clip.relative_to(root).as_posix()
                                        details["motionId"] = hashlib.sha256((key + "\0" + motion).encode()).hexdigest()
                                        break
                            updates.append((item_id, key, value, stat.st_mtime_ns, stat.st_size, sha, json.dumps(details)))
                        except OSError as error:
                            errors.append(error)
                            continue
                        except Error:
                            continue
                removed_ids = old.keys() - found
                with self.database() as db:
                    db.executemany("""INSERT INTO items(id,category,path,mtime,size,sha,details) VALUES(?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET mtime=excluded.mtime,size=excluded.size,sha=excluded.sha,details=excluded.details""", updates)
                    if not errors:
                        db.executemany("DELETE FROM items WHERE id=?", ((item_id,) for item_id in removed_ids))
                log_entry["added"] += len(updates)
                log_entry["removed"] += len(removed_ids) if not errors else 0
                log_entry["errors"] += len(errors)
                if errors:
                    unavailable.append(key)
                self.scan_progress["done"] += 1
            if self.kind == "video":
                self._group_series()
            self.last_unavailable = list(unavailable)
            self.last_scan = time.monotonic()
            self.scan_progress = {"running": False, "total": 0, "done": 0, "category": ""}
            log_entry["end"] = time.time()
            log_entry["duration"] = round(log_entry["end"] - log_entry["start"], 2)
            self.scan_log.append(log_entry)
            if len(self.scan_log) > 50:
                self.scan_log = self.scan_log[-50:]
            if self.cache_limit > 0:
                self._cleanup_cache()
        return unavailable

    def _cleanup_cache(self):
        thumb_dir = self.state / "thumbnails"
        if not thumb_dir.is_dir():
            return
        files = sorted(thumb_dir.iterdir(), key=lambda f: f.stat().st_mtime)
        total = sum(f.stat().st_size for f in files)
        limit = self.cache_limit * 1024 * 1024
        while total > limit and files:
            oldest = files.pop(0)
            total -= oldest.stat().st_size
            oldest.unlink(missing_ok=True)

    def _group_series(self):
        with self.database() as db:
            categories = {row["id"]: row for row in db.execute("SELECT * FROM categories WHERE kind='tv'")}
            if not categories:
                return
            rows = db.execute("SELECT id, category, path FROM items WHERE category IN (%s)"
                              % ",".join("?" for _ in categories), tuple(categories)).fetchall()
        series_map = {}
        item_updates = []
        for row in rows:
            path = pathlib.PurePosixPath(row["path"])
            title, season, ep = series_title_from_path(path)
            if title is None:
                continue
            normalized = self.normal_title(title)
            series_key = hashlib.sha256((row["category"] + "\0series\0" + normalized).encode()).hexdigest()
            if series_key not in series_map:
                year_match = re.search(r"\b(?:19|20)\d{2}\b", row["path"])
                series_map[series_key] = (series_key, row["category"], title, path.parts[0] if len(path.parts) > 1 else "", str(year_match.group()) if year_match else None)
            item_updates.append((series_key, season, ep, row["id"]))
        with self.database() as db:
            for s in series_map.values():
                db.execute("INSERT OR IGNORE INTO series(id,category,title,folder,year) VALUES(?,?,?,?,?)", s)
            db.executemany("UPDATE items SET series_id=?, season_num=?, episode_num=? WHERE id=?", item_updates)
            db.execute("DELETE FROM series WHERE id NOT IN (SELECT DISTINCT series_id FROM items WHERE series_id IS NOT NULL)")

    @staticmethod
    def public(row):
        details = json.loads(row["details"])
        details.update({key: value for key, value in json.loads(row["scraped"]).items() if value})
        result = {**details, **{key: row[key] for key in ("id", "category", "path", "size", "sha", "position", "duration")},
                  "favorite": bool(row["favorite"]), "trashed": bool(row["trashed"]), "mtime": row["mtime"] // 1_000_000_000}
        if row["series_id"]:
            result["seriesId"] = row["series_id"]
            if row["season_num"] is not None:
                result["seasonNum"] = row["season_num"]
            if row["episode_num"] is not None:
                result["episodeNum"] = row["episode_num"]
        watched = row["position"] >= 5 and row["duration"] > 0 and row["position"] >= row["duration"] * 0.9
        result["watched"] = watched
        return result

    def list(self, query, sync=False):
        unavailable = self.scan()
        if sync and ("photos" in unavailable or not self.roots["photos"].is_dir()):
            raise Error(503, "folder_unavailable")
        conditions, args = [], []
        if not sync:
            conditions.append("trashed=?")
            args.append(int(query.get("view") == "trash"))
        if sync:
            after = query.get("after", "")
            if after and not SHA.fullmatch(after):
                raise Error(400, "invalid_cursor")
            mode = query.get("media", "photos")
            if mode not in ("photos", "videos", "all"):
                raise Error(400, "invalid_request")
            conditions.extend(("category='photos'", "sha<>''", "id>?"))
            args.append(after)
            if mode != "all":
                conditions.append("json_extract(details,'$.mediaType')=?")
                args.append("photo" if mode == "photos" else "video")
        if sync and self.kind != "photos":
            raise Error(404, "not_found")
        for key in ("category", "album", "folder", "search", "view") if not sync else ():
            value = query.get(key, "")
            if value and key == "category":
                conditions.append("category=?")
                args.append(value)
            elif value and key == "album":
                conditions.append("id IN (SELECT item FROM album_items WHERE album=?)")
                args.append(value)
            elif value and key == "folder":
                prefix = relative(value) + "/"
                conditions.append("substr(path,1,?)=?")
                args.extend((len(prefix), prefix))
            elif value and key == "search":
                conditions.append("instr(lower(path||details||scraped),lower(?))>0")
                args.append(value[:200])
            elif value == "favorites" and key == "view":
                conditions.append("favorite=1")
            elif key == "view" and self.kind == "photos" and value in ("photos", "clips"):
                conditions.append("json_extract(details,'$.mediaType')=?")
                args.append("photo" if value == "photos" else "video")
            elif key == "view" and self.kind == "photos" and value == "live":
                conditions.append("json_extract(details,'$.motionId') IN (SELECT id FROM items WHERE trashed=0)")
            elif key == "view" and self.kind == "photos" and value in ("screenshots","panoramas","sphere"):
                conditions.append("json_extract(details,'$.utility')=?")
                args.append(value)
            elif value == "continue" and key == "view":
                conditions.append("position>=5 AND (duration=0 OR position<duration*0.95)")
        try:
            offset = 0 if sync else min(max(int(query.get("offset", "0")), 0), 2_000_000)
        except ValueError:
            raise Error(400, "invalid_cursor")
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        order = "id" if sync else "mtime DESC, id" if self.kind == "photos" or query.get("sort") == "recent" else "path COLLATE NOCASE, id"
        if self.kind == "photos" and not sync:
            order = "CAST(json_extract(details,'$.taken') AS INTEGER) DESC, id"
        with self.database() as db:
            rows = db.execute(f"SELECT * FROM items{where} ORDER BY {order} LIMIT 97 OFFSET ?", (*args, offset)).fetchall()
        result = [self.public(row) for row in rows[:96]]
        return {"items": result, "next": (result[-1]["id"] if sync else offset + 96) if len(rows) > 96 else None}

    def albums(self):
        if self.kind != "photos":
            raise Error(404, "not_found")
        self.scan()
        albums = {}
        with self.database() as db:
            for row in db.execute("SELECT path,id FROM items WHERE trashed=0 ORDER BY mtime DESC"):
                folder = row["path"].rpartition("/")[0]
                if not folder:
                    continue
                album = albums.setdefault(folder, {"path": folder, "items": [], "count": 0})
                album["count"] += 1
                if len(album["items"]) < 4:
                    album["items"].append(row["id"])
            for album in db.execute("SELECT id,name FROM albums"):
                members = db.execute("SELECT id FROM items JOIN album_items ON items.id=album_items.item "
                                     "WHERE album=? AND trashed=0 ORDER BY mtime DESC", (album["id"],)).fetchall()
                albums["virtual:" + album["id"]] = {
                    "id": album["id"], "path": album["name"], "count": len(members),
                    "items": [member["id"] for member in members[:4]],
                }
        return sorted(albums.values(), key=lambda album: album["path"].casefold())

    def add_album(self, body):
        name = body.get("name")
        if self.kind != "photos" or not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise Error(400, "invalid_album")
        key = uuid.uuid4().hex
        with self.database() as db:
            db.execute("INSERT INTO albums VALUES(?, ?)", (key, name.strip()))
        return {"id": key, "path": name.strip()}

    def add_to_album(self, body):
        key, item = body.get("album"), body.get("item")
        if self.kind != "photos" or not isinstance(key, str) or not isinstance(item, str):
            raise Error(400, "invalid_album")
        self.item(item)
        with self.database() as db:
            if db.execute("SELECT 1 FROM albums WHERE id=?", (key,)).fetchone() is None:
                raise Error(404, "not_found")
            if body.get("remove") is True:
                db.execute("DELETE FROM album_items WHERE album=? AND item=?", (key, item))
            else:
                db.execute("INSERT OR IGNORE INTO album_items VALUES(?, ?)", (key, item))
        return {"ok": True}

    def item(self, key):
        with self.database() as db:
            row = db.execute("SELECT items.*,slot,folder,kind FROM items JOIN categories "
                             "ON items.category=categories.id WHERE items.id=?", (key,)).fetchone()
        if row is None:
            raise Error(404, "not_found")
        return row

    def file(self, row):
        path = contained(self.folder(row["slot"], row["folder"]), row["path"], False)
        if not path.is_file():
            raise Error(404, "not_found")
        return path

    def update_item(self, key, body):
        self.item(key)
        with self.database() as db:
            if self.kind == "photos" and type(body.get("trashed")) is bool:
                db.execute("UPDATE items SET trashed=? WHERE id=?", (body["trashed"], key))
            if type(body.get("favorite")) is bool:
                db.execute("UPDATE items SET favorite=? WHERE id=?", (body["favorite"], key))
            position, duration = body.get("position"), body.get("duration")
            if self.kind == "video" and type(position) in (float, int) and type(duration) in (float, int):
                if not 0 <= position <= duration <= 864000:
                    raise Error(400, "invalid_position")
                db.execute("UPDATE items SET position=?,duration=? WHERE id=?", (position, duration, key))
        return self.public(self.item(key))

    def list_series(self, query):
        if self.kind != "video":
            raise Error(404, "not_found")
        self.scan()
        category = query.get("category", "")
        genre = query.get("genre", "")
        year = query.get("year", "")
        search = query.get("search", "")
        conditions, args = [], []
        if category:
            conditions.append("s.category=?")
            args.append(category)
        with self.database() as db:
            where = " WHERE " + " AND ".join(conditions) if conditions else ""
            rows = db.execute(f"""
                SELECT s.*, COUNT(i.id) as episode_count,
                       MAX(i.mtime) as latest_mtime,
                       SUM(CASE WHEN i.position>=5 AND i.duration>0 AND i.position>=i.duration*0.9 THEN 1 ELSE 0 END) as watched_count
                FROM series s LEFT JOIN items i ON i.series_id=s.id AND i.trashed=0
                {where} GROUP BY s.id ORDER BY s.title COLLATE NOCASE
            """, args).fetchall()
        result = []
        for row in rows:
            scraped = json.loads(row["scraped"])
            entry = {"id": row["id"], "category": row["category"], "title": row["title"],
                     "folder": row["folder"], "year": row["year"],
                     "episodeCount": row["episode_count"], "watchedCount": row["watched_count"],
                     "latestMtime": row["latest_mtime"] // 1_000_000_000 if row["latest_mtime"] else 0}
            entry.update({k: v for k, v in scraped.items() if v})
            if genre and genre.lower() not in [g.lower() for g in entry.get("genres", [])]:
                continue
            if year and str(entry.get("year", "")) != year:
                continue
            if search and search.lower() not in entry["title"].lower():
                continue
            result.append(entry)
        return result

    def get_series(self, series_id):
        if self.kind != "video":
            raise Error(404, "not_found")
        with self.database() as db:
            row = db.execute("SELECT * FROM series WHERE id=?", (series_id,)).fetchone()
            if row is None:
                raise Error(404, "not_found")
            episodes = db.execute("""SELECT * FROM items WHERE series_id=? AND trashed=0
                                     ORDER BY season_num, episode_num, path COLLATE NOCASE""",
                                  (series_id,)).fetchall()
        scraped = json.loads(row["scraped"])
        seasons = {}
        for ep in episodes:
            sn = ep["season_num"] or 0
            season = seasons.setdefault(sn, {"season": sn, "episodes": [], "watchedCount": 0})
            pub = self.public(ep)
            season["episodes"].append(pub)
            if pub["watched"]:
                season["watchedCount"] += 1
        info = {"id": row["id"], "category": row["category"], "title": row["title"],
                "folder": row["folder"], "year": row["year"],
                "episodeCount": len(episodes),
                "watchedCount": sum(s["watchedCount"] for s in seasons.values()),
                "seasons": sorted(seasons.values(), key=lambda s: s["season"])}
        info.update({k: v for k, v in scraped.items() if v})
        return info

    def series_episodes(self, series_id, season_num):
        if self.kind != "video":
            raise Error(404, "not_found")
        with self.database() as db:
            row = db.execute("SELECT * FROM series WHERE id=?", (series_id,)).fetchone()
            if row is None:
                raise Error(404, "not_found")
            episodes = db.execute("""SELECT * FROM items WHERE series_id=? AND season_num=? AND trashed=0
                                     ORDER BY episode_num, path COLLATE NOCASE""",
                                  (series_id, season_num)).fetchall()
        return [self.public(ep) for ep in episodes]

    def next_episode(self, item_id):
        if self.kind != "video":
            raise Error(404, "not_found")
        row = self.item(item_id)
        if not row["series_id"] or row["season_num"] is None:
            return None
        with self.database() as db:
            candidates = db.execute("""SELECT * FROM items WHERE series_id=? AND trashed=0
                AND (season_num>? OR (season_num=? AND episode_num>?))
                ORDER BY season_num, episode_num LIMIT 1""",
                (row["series_id"], row["season_num"], row["season_num"], row["episode_num"] or 0)).fetchone()
        return self.public(candidates) if candidates else None

    def recently_added(self, limit=24):
        if self.kind != "video":
            raise Error(404, "not_found")
        self.scan()
        with self.database() as db:
            rows = db.execute("SELECT * FROM items WHERE trashed=0 ORDER BY mtime DESC LIMIT ?", (limit,)).fetchall()
        return [self.public(row) for row in rows]

    def scrape_series(self, series_id, tmdb_id):
        if self.kind != "video" or type(tmdb_id) is not int or not 0 < tmdb_id < 2**31:
            raise Error(400, "invalid_metadata")
        with self.database() as db:
            row = db.execute("SELECT * FROM series WHERE id=?", (series_id,)).fetchone()
        if row is None:
            raise Error(404, "not_found")
        data = self.tmdb(f"tv/{tmdb_id}", language=self.language(), append_to_response="credits")
        credits = data.get("credits", {})
        info = {
            "tmdbId": tmdb_id, "title": data.get("name"),
            "year": (data.get("first_air_date") or "")[:4],
            "overview": data.get("overview"),
            "rating": data.get("vote_average"),
            "genres": [genre["name"] for genre in data.get("genres", [])],
            "poster": artwork(data.get("poster_path"), "w500"),
            "backdrop": artwork(data.get("backdrop_path"), "w1280"),
            "seasonCount": data.get("number_of_seasons"),
            "totalEpisodes": data.get("number_of_episodes"),
            "status": data.get("status"),
            "cast": [{"name": m["name"], "role": m.get("character", ""),
                      "picture": artwork(m.get("profile_path"), "w185")} for m in credits.get("cast", [])[:18]],
        }
        with self.database() as db:
            db.execute("UPDATE series SET scraped=?, title=COALESCE(?,title), year=COALESCE(?,year) WHERE id=?",
                       (json.dumps(info), info.get("title"), info.get("year"), series_id))
        return self.get_series(series_id)

    def series_candidates(self, series_id, title="", year=""):
        if self.kind != "video":
            raise Error(404, "not_found")
        with self.database() as db:
            row = db.execute("SELECT * FROM series WHERE id=?", (series_id,)).fetchone()
        if row is None:
            raise Error(404, "not_found")
        title = (title or row["title"])[:160]
        year = year or row["year"]
        params = {"query": title, "include_adult": "false", "language": self.language()}
        if str(year).isdigit():
            params["first_air_date_year"] = year
        data = self.tmdb("search/tv", **params)
        return [{"id": result["id"], "title": result.get("name"),
                 "year": (result.get("first_air_date") or "")[:4],
                 "poster": artwork(result.get("poster_path"), "w342")}
                for result in data.get("results", [])[:12]]

    def video_genres(self):
        if self.kind != "video":
            raise Error(404, "not_found")
        genres = set()
        with self.database() as db:
            for row in db.execute("SELECT details, scraped FROM items WHERE trashed=0"):
                for source in (row["scraped"], row["details"]):
                    for genre in json.loads(source).get("genres", []):
                        genres.add(genre)
            for row in db.execute("SELECT scraped FROM series WHERE scraped<>'{}'"):
                for genre in json.loads(row["scraped"]).get("genres", []):
                    genres.add(genre)
        return sorted(genres, key=str.casefold)

    def video_years(self):
        if self.kind != "video":
            raise Error(404, "not_found")
        years = set()
        with self.database() as db:
            for row in db.execute("SELECT details, scraped FROM items WHERE trashed=0"):
                details = json.loads(row["details"])
                scraped = json.loads(row["scraped"])
                y = scraped.get("year") or details.get("year")
                if y and str(y).isdigit():
                    years.add(str(y))
            for row in db.execute("SELECT year FROM series WHERE year IS NOT NULL AND year<>''"):
                years.add(row["year"])
        return sorted(years, reverse=True)

    @staticmethod
    def _ffprobe(path):
        """Run ffprobe on a file and return parsed JSON, or None."""
        exe = shutil.which("ffprobe")
        if not exe:
            return None
        try:
            result = subprocess.run(
                [exe, "-v", "quiet", "-print_format", "json",
                 "-show_format", "-show_streams", str(path)],
                capture_output=True, timeout=30)
            if result.returncode == 0:
                return json.loads(result.stdout)
        except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
            pass
        return None

    def probe_item(self, item_id):
        """Probe a video file and cache media_info in the DB."""
        row = self.item(item_id)
        cached = row["media_info"]
        if cached:
            return json.loads(cached)
        path = self.file(row)
        info = self._ffprobe(path)
        if not info:
            return {}
        media = {"duration": 0, "streams": []}
        fmt = info.get("format", {})
        media["duration"] = float(fmt.get("duration", 0))
        media["bitrate"] = int(fmt.get("bit_rate", 0))
        media["container"] = fmt.get("format_long_name", "")
        for stream in info.get("streams", []):
            entry = {"index": stream.get("index", 0), "codec": stream.get("codec_name", ""),
                     "type": stream.get("codec_type", "")}
            if entry["type"] == "video":
                entry["width"] = stream.get("width", 0)
                entry["height"] = stream.get("height", 0)
                fps = stream.get("r_frame_rate", "0/1")
                try:
                    num, den = fps.split("/")
                    entry["fps"] = round(int(num) / max(int(den), 1), 2)
                except (ValueError, ZeroDivisionError):
                    entry["fps"] = 0
            elif entry["type"] == "audio":
                entry["channels"] = stream.get("channels", 0)
                entry["sampleRate"] = int(stream.get("sample_rate", 0))
                entry["language"] = stream.get("tags", {}).get("language", "")
            elif entry["type"] == "subtitle":
                entry["language"] = stream.get("tags", {}).get("language", "")
            media["streams"].append(entry)
        with self.database() as db:
            db.execute("UPDATE items SET media_info=? WHERE id=?", (json.dumps(media), item_id))
        if media["duration"] > 0:
            with self.database() as db:
                db.execute("UPDATE items SET duration=? WHERE id=? AND duration=0", (media["duration"], item_id))
        return media

    def video_thumb(self, row):
        """Generate a thumbnail for a video file using ffmpeg."""
        path = self.file(row)
        ext = path.suffix[1:].lower()
        if ext in PHOTOS:
            return self.thumb(row)
        exe = shutil.which("ffmpeg")
        if not exe:
            art = self.local_art(row)
            if art:
                return art
            raise Error(404, "not_found")
        directory = self.state / "thumbnails"
        directory.mkdir(exist_ok=True)
        result = directory / (row["id"] + "-" + str(row["mtime"]) + ".jpg")
        if result.exists():
            return result
        seek = min(max(row["duration"] * 0.1, 2), 300) if row["duration"] > 5 else 0
        try:
            fd, temp = tempfile.mkstemp(suffix=".jpg", dir=directory)
            os.close(fd)
            subprocess.run(
                [exe, "-ss", str(int(seek)), "-i", str(path),
                 "-frames:v", "1", "-vf", "scale=560:-1", "-q:v", "5",
                 "-y", temp],
                capture_output=True, timeout=30)
            if os.path.getsize(temp) > 0:
                os.replace(temp, result)
                return result
        except (subprocess.TimeoutExpired, OSError):
            pass
        finally:
            pathlib.Path(temp).unlink(missing_ok=True)
        art = self.local_art(row)
        if art:
            return art
        raise Error(404, "not_found")

    def local_art(self, row):
        path = self.file(row)
        names = [path.with_suffix(".jpg"), path.with_name(path.stem + "-poster.jpg"),
                 path.parent / "poster.jpg", path.parent / "folder.jpg", path.with_suffix(".png")]
        return next((file for file in names if not file.is_symlink() and file.is_file()), None)

    def thumb(self, row):
        path = self.file(row)
        if path.suffix[1:].lower() not in PHOTOS:
            if self.kind == "video":
                return self.video_thumb(row)
            raise Error(404, "not_found")
        try:
            from PIL import Image, ImageOps
        except ImportError:
            return path
        try:
            directory = self.state / "thumbnails"
            directory.mkdir(exist_ok=True)
            result = directory / ((row["sha"] or row["id"] + "-" + str(row["mtime"])) + ".jpg")
            if not result.exists():
                with Image.open(path) as source:
                    image = ImageOps.exif_transpose(source)
                    image.thumbnail((560, 560))
                    fd, temp = tempfile.mkstemp(dir=directory)
                    try:
                        with os.fdopen(fd, "wb") as stream:
                            image.convert("RGB").save(stream, "JPEG", quality=83)
                        os.replace(temp, result)
                    finally:
                        pathlib.Path(temp).unlink(missing_ok=True)
            return result
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return path

    def subtitles(self, item_id):
        """Find subtitle files adjacent to the video file."""
        if self.kind != "video":
            return []
        row = self.item(item_id)
        path = self.file(row)
        result = []
        for sub in sorted(path.parent.iterdir()):
            if sub.suffix.lower() not in SUBTITLE_EXT:
                continue
            if not sub.stem.lower().startswith(path.stem.lower()):
                continue
            rest = sub.stem[len(path.stem):]
            lang = rest.lstrip(".").lower() if rest else ""
            label = lang if lang else "default"
            result.append({"file": sub.name, "lang": lang or "und", "label": label,
                           "format": sub.suffix[1:].lower()})
        return result

    def subtitle_file(self, item_id, filename):
        """Serve a subtitle file, converting SRT to WebVTT if needed."""
        if self.kind != "video":
            raise Error(404, "not_found")
        row = self.item(item_id)
        path = self.file(row)
        sub = path.parent / filename
        if not sub.is_file() or sub.suffix.lower() not in SUBTITLE_EXT:
            raise Error(404, "not_found")
        if not sub.resolve().parent == path.resolve().parent:
            raise Error(400, "invalid_path")
        if sub.suffix.lower() == ".srt":
            return self._srt_to_vtt(sub), "text/vtt"
        if sub.suffix.lower() in (".ass", ".ssa"):
            return self._ass_to_vtt(sub), "text/vtt"
        return sub, "text/vtt"

    @staticmethod
    def _srt_to_vtt(path):
        text = path.read_text(encoding="utf-8", errors="replace")
        vtt = "WEBVTT\n\n" + SRT_TIME.sub(r"\1:\2:\3.\4", text)
        cache = path.with_suffix(".vtt.cache")
        cache.write_text(vtt, encoding="utf-8")
        return cache

    @staticmethod
    def _ass_to_vtt(path):
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        vtt_lines = ["WEBVTT", ""]
        in_events = False
        fmt = []
        for line in lines:
            if line.strip().lower() == "[events]":
                in_events = True
                continue
            if line.strip().startswith("[") and in_events:
                break
            if in_events and line.lower().startswith("format:"):
                fmt = [f.strip().lower() for f in line.split(":", 1)[1].split(",")]
            elif in_events and line.lower().startswith("dialogue:"):
                parts = line.split(":", 1)[1].split(",", len(fmt) - 1)
                if len(parts) >= len(fmt):
                    vals = dict(zip(fmt, parts))
                    start = vals.get("start", "0:00:00.00").strip()
                    end = vals.get("end", "0:00:00.00").strip()
                    text = vals.get("text", "").strip()
                    text = re.sub(r"\{[^}]*\}", "", text).replace("\\N", "\n")
                    if len(start.split(":")[0]) == 1:
                        start = "0" + start
                    if len(end.split(":")[0]) == 1:
                        end = "0" + end
                    vtt_lines.append(f"{start} --> {end}")
                    vtt_lines.append(text)
                    vtt_lines.append("")
        cache = path.with_suffix(".vtt.cache")
        cache.write_text("\n".join(vtt_lines), encoding="utf-8")
        return cache

    def stream_info(self, item_id):
        """Return streaming mode info for a video item."""
        if self.kind != "video":
            raise Error(404, "not_found")
        row = self.item(item_id)
        path = self.file(row)
        direct = self.streams.can_direct_play(path) if self.streams else True
        return {"mode": "direct" if direct else "hls", "directUrl": "/media/" + item_id if direct else None,
                "hlsUrl": None if direct else "/stream/" + item_id + "/master.m3u8"}

    def start_stream(self, item_id, start_time=0):
        """Start an HLS transcode session for a video item."""
        if self.kind != "video" or not self.streams:
            raise Error(404, "not_found")
        row = self.item(item_id)
        path = self.file(row)
        self.streams.get_or_create(item_id, path, start_time)
        return {"session": item_id, "hlsUrl": "/stream/" + item_id + "/master.m3u8"}

    def stop_stream(self, item_id):
        """Stop an HLS transcode session."""
        if self.streams:
            self.streams.stop(item_id)
        return {"ok": True}

    def upload(self, path, stream, length, expected, workspace):
        if self.kind != "photos":
            raise Error(404, "not_found")
        if workspace != self.config()["workspace"]:
            raise Error(409, "workspace_changed")
        value = relative(path)
        root = self.folder("photos", "")
        destination = contained(root, value, False)
        mime = self.types.get(destination.suffix[1:].lower())
        if not mime or length < 1 or expected and not SHA.fullmatch(expected):
            raise Error(400, "invalid_image")
        if length > (PHOTO_UPLOAD_LIMIT if mime.startswith("image/") else VIDEO_UPLOAD_LIMIT):
            raise Error(413, "file_too_large")
        with self.upload_lock:
            destination.parent.mkdir(parents=True, exist_ok=True)
            fd, temp = tempfile.mkstemp(prefix=".upload-", dir=destination.parent)
            temp = pathlib.Path(temp)
            try:
                checksum = hashlib.sha256()
                remaining = length
                with os.fdopen(fd, "wb") as output:
                    header = stream.read(min(remaining, 64))
                    valid = image_signature(header, mime) if mime.startswith("image/") else (
                        header.startswith(b"\x1aE\xdf\xa3") if mime in ("video/webm", "video/x-matroska") else header[4:8] == b"ftyp")
                    if not valid:
                        raise Error(400, "invalid_image")
                    checksum.update(header)
                    output.write(header)
                    remaining -= len(header)
                    while remaining:
                        chunk = stream.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise Error(400, "incomplete_upload")
                        checksum.update(chunk)
                        output.write(chunk)
                        remaining -= len(chunk)
                sha = checksum.hexdigest()
                if expected and sha != expected:
                    raise Error(400, "checksum_mismatch")
                alternate = 0
                while True:
                    try:
                        self.publish(temp, destination)
                        break
                    except FileExistsError:
                        if destination.is_file() and not destination.is_symlink() and digest(destination) == sha:
                            break
                        alternate += 1
                        original = pathlib.Path(value)
                        suffix = sha[:12] + (f"-{alternate}" if alternate > 1 else "")
                        destination = contained(root, str(original.with_name(original.stem[:50] + "-" + suffix + original.suffix)).replace("\\", "/"))
                path = destination.relative_to(root).as_posix()
                stat = destination.stat()
                key = hashlib.sha256(("photos\0" + path).encode()).hexdigest()
                with self.scan_lock, self.database() as db:
                    db.execute("""INSERT INTO items(id,category,path,mtime,size,sha,details) VALUES(?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET mtime=excluded.mtime,size=excluded.size,sha=excluded.sha,details=excluded.details""",
                               (key, "photos", path, stat.st_mtime_ns, stat.st_size, sha,
                                json.dumps(self.details(destination, stat))))
                return self.public(self.item(key))
            finally:
                temp.unlink(missing_ok=True)

    @staticmethod
    def publish(source, destination):
        try:
            os.link(source, destination)
        except OSError as error:
            if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.EXDEV, errno.ENOSYS):
                raise
            # Some mounted filesystems do not support hard links. Reserve the name
            # exclusively before atomically replacing our own empty reservation.
            with destination.open("xb"):
                pass
            try:
                os.replace(source, destination)
            except OSError:
                destination.unlink(missing_ok=True)
                raise

    def tmdb(self, route, **query):
        with self.database() as db:
            token = db.execute("SELECT value FROM options WHERE key='tmdb'").fetchone()
        if not token or not token[0]:
            raise Error(409, "missing_token")
        url = "https://api.themoviedb.org/3/" + route + "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token[0], "Accept": "application/json"})
        try:
            with urllib.request.build_opener(NoRedirect()).open(request, timeout=12) as response:
                if response.url != url:
                    raise Error(502, "metadata_unavailable")
                return json.loads(response.read(4 * 1024 * 1024))
        except (OSError, ValueError) as error:
            raise Error(502, "metadata_unavailable") from error

    def candidates(self, key, title="", year=""):
        row = self.item(key)
        if row["kind"] not in ("movie", "tv"):
            raise Error(400, "invalid_category")
        item = self.public(row)
        title = (title or item["title"])[:160]
        if row["kind"] == "tv" and EPISODE.search(row["path"]):
            title = EPISODE.split(title)[0].strip(" -") or pathlib.PurePosixPath(row["path"]).parts[0]
        year = year or item.get("year")
        params = {"query": title, "include_adult": "false", "language": self.language()}
        if str(year).isdigit():
            params["year" if row["kind"] == "movie" else "first_air_date_year"] = year
        data = self.tmdb("search/" + row["kind"], **params)
        return [{"id": result["id"], "title": result.get("title") or result.get("name"),
                 "year": (result.get("release_date") or result.get("first_air_date") or "")[:4],
                 "poster": artwork(result.get("poster_path"), "w342")}
                for result in data.get("results", [])[:12]]

    def language(self):
        return "it-IT" if self.config()["language"] == "it" else "en-US"

    def scrape(self, key, tmdb_id):
        row = self.item(key)
        if row["kind"] not in ("movie", "tv") or type(tmdb_id) is not int or not 0 < tmdb_id < 2**31:
            raise Error(400, "invalid_metadata")
        route = f"{row['kind']}/{tmdb_id}"
        data = self.tmdb(route, language=self.language(), append_to_response="credits")
        episode_data = {}
        if row["kind"] == "tv" and (episode := EPISODE.search(row["path"])):
            episode_data = self.tmdb(f"{route}/season/{int(episode[1])}/episode/{int(episode[2])}", language=self.language())
        credits = data.get("credits", {})
        info = {
            "tmdbId": tmdb_id, "title": data.get("title") or data.get("name"),
            "episodeTitle": episode_data.get("name"),
            "year": (data.get("release_date") or data.get("first_air_date") or "")[:4],
            "overview": episode_data.get("overview") or data.get("overview"),
            "runtime": episode_data.get("runtime") or data.get("runtime"),
            "rating": data.get("vote_average"), "genres": [genre["name"] for genre in data.get("genres", [])],
            "director": ", ".join(member["name"] for member in credits.get("crew", []) if member.get("job") == "Director"),
            "poster": artwork(data.get("poster_path"), "w500"),
            "backdrop": artwork(episode_data.get("still_path") or data.get("backdrop_path"), "w1280"),
            "cast": [{"name": member["name"], "role": member.get("character"),
                      "picture": artwork(member.get("profile_path"), "w185")} for member in credits.get("cast", [])[:18]],
        }
        with self.database() as db:
            db.execute("UPDATE items SET scraped=? WHERE id=?", (json.dumps(info), key))
        return self.public(self.item(key))

    def match_status(self, category):
        with self.match_lock:
            return dict(self.matches.get(category, {"id": category, "running": False, "matched": 0, "total": 0}))

    def match_category(self, key):
        if self.kind != "video":
            raise Error(404, "not_found")
        category = next((value for value in self.config()["categories"] if value["id"] == key), None)
        if not category or category["kind"] not in ("movie", "tv"):
            raise Error(404, "not_found")
        if not self.config()["tmdb"]:
            raise Error(409, "missing_token")
        with self.match_lock:
            if any(job["running"] for job in self.matches.values()):
                current = self.matches.get(key)
                if current and current["running"]:
                    return dict(current)
                raise Error(409, "match_busy")
            status = {"id": key, "running": True, "matched": 0, "total": 0, "error": False}
            self.matches[key] = status
        threading.Thread(target=self.match_worker, args=(category, status), daemon=True).start()
        return dict(status)

    @staticmethod
    def normal_title(value):
        return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())

    def match_worker(self, category, status):
        try:
            self.scan()
            with self.database() as db:
                rows = db.execute("SELECT id,details FROM items WHERE category=? AND scraped='{}'", (category["id"],)).fetchall()
            with self.match_lock:
                status["total"] = len(rows)
            resolved = {}
            for row in rows:
                details = json.loads(row["details"])
                title = details["title"]
                if category["kind"] == "tv" and EPISODE.search(title):
                    title = EPISODE.split(title)[0].strip(" -")
                normalized = self.normal_title(title)
                year = str(details.get("year") or "")
                lookup = normalized, year
                if lookup not in resolved:
                    candidates = self.candidates(row["id"], title, year)
                    exact = [match for match in candidates if match["title"] and self.normal_title(match["title"]) == normalized
                             and (not year or match["year"] == year)]
                    resolved[lookup] = exact[0]["id"] if len(exact) == 1 else None
                if match_id := resolved[lookup]:
                    self.scrape(row["id"], match_id)
                    with self.match_lock:
                        status["matched"] += 1
        except (Error, OSError, sqlite3.Error, ValueError):
            with self.match_lock:
                status["error"] = True
        finally:
            with self.match_lock:
                status["running"] = False
