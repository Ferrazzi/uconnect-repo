"""HTTP entry point for the two UConnect media apps."""
import json
import mimetypes
import os
import pathlib
import re
import socket
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from catalog import Catalog, Error, VIDEO_UPLOAD_LIMIT

ROOT = pathlib.Path(__file__).parent
FILES = {"/": "index.html", "/app.css": "app.css", "/app.js": "app.js", "/i18n.js": "i18n.js", "/icon.png": "icon.png", "/hls.min.js": "hls.min.js"}
if (ROOT / "tmdb.svg").is_file():
    FILES["/tmdb.svg"] = "tmdb.svg"
CSP = ("default-src 'self'; img-src 'self' https://image.tmdb.org; script-src 'self'; "
       "style-src 'self'; connect-src 'self'; media-src 'self'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(45)

    def send(self, status, content_type, length, *, cache="no-store", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def json(self, data, status=200):
        value = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send(status, "application/json; charset=utf-8", len(value))
        if self.command != "HEAD":
            self.wfile.write(value)

    def body(self):
        length = self.length(64 * 1024)
        if self.headers.get_content_type() != "application/json":
            raise Error(415, "invalid_body")
        try:
            body = json.loads(self.rfile.read(length))
        except (ValueError, UnicodeError) as error:
            raise Error(400, "invalid_body") from error
        if not isinstance(body, dict):
            raise Error(400, "invalid_body")
        return body

    def length(self, maximum):
        value = self.headers.get("Content-Length", "")
        if self.headers.get("Transfer-Encoding") or not value.isascii() or not value.isdecimal() or len(value) > 10:
            raise Error(411, "invalid_length")
        length = int(value)
        if length > maximum:
            raise Error(413, "file_too_large")
        return length

    def serve_file(self, path, *, media=False, attachment=False, filename=None, content_type=None):
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            size = stat.st_size
            etag = f'"{stat.st_mtime_ns:x}-{size:x}"'
            headers = {"Accept-Ranges": "bytes", "ETag": etag} if media else {}
            cache = "private, max-age=300" if media else "no-cache"
            if attachment:
                headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(filename or path.name)
            start, end = 0, size - 1
            header = self.headers.get("Range") if media else None
            if header and self.headers.get("If-Range", etag) == etag:
                match = re.fullmatch(r"bytes=(\d{0,16})-(\d{0,16})", header)
                if match and any(match.groups()):
                    first, last = match.groups()
                    start = int(first) if first else max(0, size - int(last))
                    end = min(end, int(last)) if first and last else end
                else:
                    start = size
                if start > end:
                    self.send(416, "application/octet-stream", 0,
                              headers={**headers, "Content-Range": f"bytes */{size}"})
                    return
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            elif media and self.headers.get("If-None-Match") == etag:
                self.send(304, mimetypes.guess_type(str(path))[0] or "application/octet-stream",
                          0, cache=cache, headers=headers)
                return
            mime = content_type or mimetypes.guess_type(str(path))[0]
            if not content_type and media:
                mime = self.server.catalog.types.get(path.suffix[1:].lower(), mime)
            if mime and (mime.startswith("text/") or path.suffix == ".js"):
                mime += "; charset=utf-8"
            length = end - start + 1
            self.send(206 if "Content-Range" in headers else 200, mime or "application/octet-stream",
                      length, cache=cache, headers=headers)
            if self.command == "HEAD":
                return
            stream.seek(start)
            while length:
                chunk = stream.read(min(length, 256 * 1024))
                if not chunk:
                    break
                self.wfile.write(chunk)
                length -= len(chunk)

    def dispatch(self):
        catalog = self.server.catalog
        address = urlsplit(self.path)
        route = address.path
        args = {key: values[0] for key, values in parse_qs(address.query, max_num_fields=16).items()}
        get = self.command in ("GET", "HEAD")
        if get and route in FILES and (ROOT / FILES[route]).is_file():
            return self.serve_file(ROOT / FILES[route])
        media = re.fullmatch(r"/(media|thumb|art)/([0-9a-f]{64})", route)
        if get and media:
            mode, key = media.groups()
            row = catalog.item(key)
            if mode == "art":
                path = catalog.local_art(row) if catalog.kind == "video" else None
            elif mode == "thumb":
                path = catalog.thumb(row)
            else:
                path = catalog.file(row)
            if not path:
                raise Error(404, "not_found")
            return self.serve_file(path, media=True, attachment=args.get("download") == "1")
        stream = re.fullmatch(r"/stream/([0-9a-f]{64})/(master\.m3u8|seg_\d{5}\.ts)", route)
        if get and stream and catalog.kind == "video":
            sid, name = stream.groups()
            if name == "master.m3u8":
                path = catalog.streams.playlist(sid) if catalog.streams else None
            else:
                path = catalog.streams.segment(sid, name) if catalog.streams else None
            if not path:
                raise Error(404, "not_found")
            ctype = "application/vnd.apple.mpegurl" if name.endswith(".m3u8") else "video/mp2t"
            return self.serve_file(path, media=True, content_type=ctype)
        sub = re.fullmatch(r"/sub/([0-9a-f]{64})/(.+)", route)
        if get and sub and catalog.kind == "video":
            sid, fname = sub.groups()
            path, ctype = catalog.subtitle_file(sid, fname)
            return self.serve_file(path, media=True, content_type=ctype)
        if not route.startswith("/api/") and not route.startswith("/stream/") and not route.startswith("/sub/"):
            raise Error(404, "not_found")
        if self.headers.get("X-UConnect-Client") != "1":
            raise Error(403, "invalid_client")
        if get and route == "/api/config":
            return self.json(catalog.config())
        if get and route == "/api/items":
            return self.json(catalog.list(args))
        if get and route == "/api/albums":
            return self.json({"albums": catalog.albums()})
        if get and route == "/api/sync" and catalog.kind == "photos":
            return self.json({**catalog.list(args, sync=True), "workspace": catalog.config()["workspace"],
                              "mediaSync": 2, "videoUploadLimit": VIDEO_UPLOAD_LIMIT})
        if get and route == "/api/scan/progress":
            return self.json(catalog.scan_progress)
        if get and route == "/api/scan/log":
            return self.json({"log": catalog.scan_log})
        if get and route == "/api/categories/match":
            return self.json(catalog.match_status(args.get("id", "")))
        if get and route == "/api/series" and catalog.kind == "video":
            return self.json({"series": catalog.list_series(args)})
        if get and route == "/api/genres" and catalog.kind == "video":
            return self.json({"genres": catalog.video_genres()})
        if get and route == "/api/years" and catalog.kind == "video":
            return self.json({"years": catalog.video_years()})
        if get and route == "/api/recent" and catalog.kind == "video":
            return self.json({"items": catalog.recently_added(int(args.get("limit", "24")))})
        if get and route == "/api/profiles":
            return self.json({"profiles": catalog.list_profiles()})
        if get and route == "/api/folders":
            return self.json({"folders": catalog.folders(args.get("slot", ""), args.get("path", ""))})
        profile = re.fullmatch(r"/api/profiles/([0-9a-f]{12})", route)
        if profile and get:
            return self.json(catalog.update_profile(profile.group(1), {}))
        if profile and self.command == "DELETE":
            return self.json(catalog.delete_profile(profile.group(1)))
        if self.command == "PUT" and route == "/api/photos":
            self.close_connection = True
            return self.json(catalog.upload(args.get("path", ""), self.rfile, self.length(VIDEO_UPLOAD_LIMIT),
                        self.headers.get("X-Content-SHA256", ""), self.headers.get("X-UConnect-Workspace", "")), 201)
        if self.command == "POST":
            body = self.body()
            if route == "/api/settings":
                return self.json(catalog.configure(body))
            if route == "/api/scan":
                return self.json({"unavailable": catalog.scan(force=True)})
            if route == "/api/profiles":
                return self.json(catalog.create_profile(body), 201)
            if route == "/api/profiles/verify":
                return self.json(catalog.verify_pin(body.get("id", ""), body.get("pin", "")))
            if profile:
                return self.json(catalog.update_profile(profile.group(1), body))
            if route == "/api/albums":
                return self.json(catalog.add_album(body), 201)
            if route == "/api/albums/items":
                return self.json(catalog.add_to_album(body))
            if route == "/api/categories":
                return self.json(catalog.category(body))
            if route == "/api/categories/match":
                return self.json(catalog.match_category(body.get("id", "")), 202)
            if route == "/api/categories/remove":
                return self.json(catalog.remove_category(body.get("id", "")))
        series_match = re.fullmatch(r"/api/series/([0-9a-f]{64})(?:/(season)/(\d+)|(candidates)|(metadata)|(next))?", route)
        if series_match and catalog.kind == "video":
            sid = series_match[1]
            if series_match[2] == "season":
                if get:
                    return self.json({"episodes": catalog.series_episodes(sid, int(series_match[3]))})
            elif series_match[4] == "candidates":
                if get:
                    return self.json({"matches": catalog.series_candidates(sid, args.get("title", ""), args.get("year", ""))})
            elif series_match[5] == "metadata":
                if self.command == "POST":
                    return self.json(catalog.scrape_series(sid, body.get("tmdbId")))
            elif series_match[6] == "next":
                raise Error(400, "use_item_next")
            else:
                if get:
                    return self.json(catalog.get_series(sid))
        item = re.fullmatch(r"/api/items/([0-9a-f]{64})(?:/(candidates|metadata|next|info|stream|stream-stop|subtitles))?", route)
        if item:
            key, action = item.groups()
            if action is None:
                if get:
                    return self.json(catalog.public(catalog.item(key)))
                if self.command == "POST":
                    return self.json(catalog.update_item(key, body))
            if action == "candidates" and get:
                return self.json({"matches": catalog.candidates(key, args.get("title", ""), args.get("year", ""))})
            if action == "metadata" and self.command == "POST":
                return self.json(catalog.scrape(key, body.get("tmdbId")))
            if action == "next" and get and catalog.kind == "video":
                result = catalog.next_episode(key)
                return self.json(result if result else {"next": None})
            if action == "info" and get and catalog.kind == "video":
                return self.json(catalog.probe_item(key))
            if action == "stream" and get and catalog.kind == "video":
                return self.json(catalog.stream_info(key))
            if action == "stream" and self.command == "POST" and catalog.kind == "video":
                return self.json(catalog.start_stream(key, body.get("startTime", 0)))
            if action == "stream-stop" and self.command == "POST" and catalog.kind == "video":
                return self.json(catalog.stop_stream(key))
            if action == "subtitles" and get and catalog.kind == "video":
                return self.json({"subtitles": catalog.subtitles(key)})
        raise Error(404, "not_found")

    def serve(self):
        try:
            self.dispatch()
        except Error as error:
            self.json({"error": error.code}, error.status)
        except (ConnectionError, socket.timeout):
            self.close_connection = True
        except (OSError, sqlite3.Error):
            self.log_error("Storage operation failed for %s", self.command)
            self.json({"error": "storage_unavailable"}, 503)
        except (ValueError, TypeError):
            self.json({"error": "invalid_request"}, 400)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = serve


def create_server(kind, state, roots, bind):
    server = ThreadingHTTPServer(bind, Handler)
    server.catalog = Catalog(kind, state, roots)
    return server


if __name__ == "__main__":
    kind = os.environ.get("UCONNECT_MEDIA_KIND", "photos")
    port = int(os.environ.get("PORT", "8767" if kind == "photos" else "8768"))
    slots = ("photos", "external", "network") if kind == "photos" else ("movies", "series", "personal", "external", "network")
    roots = {}
    for slot in slots:
        granted = pathlib.Path("/" + slot)
        fallback = pathlib.Path("/data") / slot
        if slot.upper() + "_ROOT" in os.environ:
            roots[slot] = os.environ[slot.upper() + "_ROOT"]
        elif granted.is_dir():
            roots[slot] = granted
        elif kind == 'video' or slot == 'photos':
            fallback.mkdir(parents=True, exist_ok=True)
            roots[slot] = fallback
    create_server(kind, os.environ.get("STATE_ROOT", "/state"), roots, ("0.0.0.0", port)).serve_forever()
