"""Restricted adapter for the private Transmission 4.1 JSON-RPC endpoint."""
import base64
import hashlib
import http.client
import ipaddress
import json
import re
import threading
import urllib.parse

MAX_METAINFO = 2 * 1024 * 1024
MAX_TORRENTS = 150
MAX_TRACKERS = 24
HASH = re.compile(r"[a-f0-9]{40}")
TORRENT_ROOT = "Torrent"
ACTION_METHODS = {
    "pause": "torrent_stop", "resume": "torrent_start", "retry": "torrent_start",
    "cancel": "torrent_remove", "forget": "torrent_remove",
}


class TorrentError(Exception):
    pass


class EngineUnavailable(TorrentError):
    pass


def decode_bencode(data):
    position = 0

    def parse(depth=0):
        nonlocal position
        if depth > 24 or position >= len(data):
            raise TorrentError("invalid_torrent")
        kind = data[position:position + 1]
        if kind in (b"l", b"d"):
            position += 1
            result = [] if kind == b"l" else {}
            while data[position:position + 1] != b"e":
                item = parse(depth + 1)
                if isinstance(result, list):
                    result.append(item)
                else:
                    if not isinstance(item, bytes) or item in result:
                        raise TorrentError("invalid_torrent")
                    result[item] = parse(depth + 1)
            position += 1
            return result
        if kind == b"i":
            end = data.find(b"e", position + 1, position + 24)
            value = data[position + 1:end] if end >= 0 else b""
            if not re.fullmatch(rb"-?(0|[1-9][0-9]*)", value) or value == b"-0":
                raise TorrentError("invalid_torrent")
            position = end + 1
            return int(value)
        end = data.find(b":", position, position + 9)
        length = data[position:end] if end >= 0 else b""
        if not re.fullmatch(rb"0|[1-9][0-9]*", length):
            raise TorrentError("invalid_torrent")
        start = end + 1
        position = start + int(length)
        if position > len(data):
            raise TorrentError("invalid_torrent")
        return data[start:position]

    result = parse()
    if position != len(data):
        raise TorrentError("invalid_torrent")
    return result


def encode_bencode(value):
    if isinstance(value, bytes):
        return str(len(value)).encode("ascii") + b":" + value
    if isinstance(value, int):
        return b"i" + str(value).encode("ascii") + b"e"
    if isinstance(value, list):
        return b"l" + b"".join(encode_bencode(entry) for entry in value) + b"e"
    if isinstance(value, dict):
        return b"d" + b"".join(encode_bencode(key) + encode_bencode(value[key]) for key in sorted(value)) + b"e"
    raise TorrentError("invalid_torrent")


def validate_path(parts):
    if not isinstance(parts, list) or not 1 <= len(parts) <= 64:
        raise TorrentError("unsafe_torrent_path")
    for part in parts:
        if (not isinstance(part, bytes) or not 1 <= len(part) <= 255 or
                not part.strip(b" .") or part.endswith((b".", b" ")) or
                re.search(rb"[/\\:\x00-\x1f\x7f]", part)):
            raise TorrentError("unsafe_torrent_path")


def allowed_tracker(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048:
        return False
    if "\\" in value or any(ord(char) < 33 or ord(char) > 126 for char in value):
        return False
    try:
        url = urllib.parse.urlsplit(value)
        if (url.scheme not in ("http", "https", "udp") or not url.hostname or url.username is not None
                or url.fragment or url.port == 0):
            return False
        host = url.hostname.rstrip(".").lower()
        try:
            address = ipaddress.ip_address(host)
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            return address.is_global and not address.is_multicast and not address.is_reserved
        except ValueError:
            return bool("." in host and re.fullmatch(r"[a-z0-9.-]+", host) and
                        not re.fullmatch(r"[0-9.]+", host) and
                        not host.endswith((".local", ".lan", ".internal", ".localhost", ".home.arpa")))
    except ValueError:
        return False


def prepare_magnet(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 8192 or not value.startswith("magnet:?"):
        raise TorrentError("invalid_magnet")
    try:
        parsed = urllib.parse.urlsplit(value)
        fields = urllib.parse.parse_qsl(parsed.query, max_num_fields=100)
        hashes = set()
        trackers = []
        display = ""
        for key, data in fields:
            if key == "xt" and data.lower().startswith("urn:btih:"):
                identity = data[9:].lower()
                if re.fullmatch(r"[a-z2-7]{32}", identity):
                    identity = base64.b32decode(identity.upper()).hex()
                if HASH.fullmatch(identity):
                    hashes.add(identity)
            if key == "tr" and allowed_tracker(data) and data not in trackers and len(trackers) < MAX_TRACKERS:
                trackers.append(data)
            if key == "dn" and not display:
                display = re.sub(r"[\x00-\x1f\x7f]", "", data)[:160]
        if parsed.netloc or parsed.path or parsed.fragment or len(hashes) != 1:
            raise TorrentError("invalid_magnet")
        identity = hashes.pop()
        uri = "magnet:?xt=urn:btih:" + identity
        fields = []
        if display:
            fields.append(("dn", display))
        fields.extend(("tr", tracker) for tracker in trackers)
        if fields:
            uri += "&" + urllib.parse.urlencode(fields)
        return identity, uri
    except ValueError as exc:
        raise TorrentError("invalid_magnet") from exc


def prepare_torrent(data):
    if not 1 <= len(data) <= MAX_METAINFO:
        raise TorrentError("invalid_torrent")
    metadata = decode_bencode(data)
    if not isinstance(metadata, dict) or not isinstance(info := metadata.get(b"info"), dict):
        raise TorrentError("invalid_torrent")
    # Keep the canonical info dictionary intact so stripping external sources cannot change its hash.
    if encode_bencode(metadata) != data:
        raise TorrentError("invalid_torrent")
    if b"file tree" in info or not isinstance(info.get(b"pieces"), bytes):
        raise TorrentError("torrent_version_unsupported")
    for key in (b"name", b"name.utf-8"):
        if key in info or key == b"name":
            validate_path([info.get(key)])
    entries = info.get(b"files", [info])
    if not isinstance(entries, list) or not 1 <= len(entries) <= 10000:
        raise TorrentError("invalid_torrent")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get(b"length"), int) or entry[b"length"] < 0:
            raise TorrentError("invalid_torrent")
        attrs = entry.get(b"attr", b"")
        if not isinstance(attrs, bytes) or b"l" in attrs or b"symlink path" in entry:
            raise TorrentError("unsafe_torrent_path")
        if b"files" in info:
            validate_path(entry.get(b"path"))
            if b"path.utf-8" in entry:
                validate_path(entry[b"path.utf-8"])
    clean = {b"info": info}
    tiers = metadata.get(b"announce-list", [])
    tiers = list(tiers) if isinstance(tiers, list) else []
    tiers.append([metadata.get(b"announce")])
    parsed_tiers = []
    seen = set()
    for tier in tiers:
        if not isinstance(tier, list):
            continue
        trackers = []
        for entry in tier:
            if not isinstance(entry, bytes) or entry in seen or len(seen) >= MAX_TRACKERS:
                continue
            try:
                url = entry.decode("ascii")
            except UnicodeDecodeError:
                continue
            if allowed_tracker(url):
                seen.add(entry)
                trackers.append(entry)
        if trackers:
            parsed_tiers.append(trackers)
    if parsed_tiers:
        clean[b"announce"] = parsed_tiers[0][0]
        clean[b"announce-list"] = parsed_tiers
    identity = hashlib.sha1(encode_bencode(info), usedforsecurity=False).hexdigest()
    return identity, base64.b64encode(encode_bencode(clean)).decode("ascii")


class Transmission:
    def __init__(self, secret, host="torrent", port=9091):
        self.host = host
        self.port = port
        encoded = base64.b64encode(("uconnect:" + secret).encode("utf-8")).decode("ascii")
        self.authorization = "Basic " + encoded
        self.session = ""
        self.lock = threading.RLock()
        self.configured = None

    def call(self, method, params):
        request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        with self.lock:
            for _ in range(2):
                connection = http.client.HTTPConnection(self.host, self.port, timeout=5)
                try:
                    headers = {"Authorization": self.authorization, "Content-Type": "application/json"}
                    if self.session:
                        headers["X-Transmission-Session-Id"] = self.session
                    connection.request("POST", "/transmission/rpc", request, headers)
                    response = connection.getresponse()
                    if response.status == 409:
                        self.session = response.getheader("X-Transmission-Session-Id", "")
                        self.configured = None
                        continue
                    if response.status != 200:
                        raise EngineUnavailable("torrent_engine_unavailable")
                    limit = 8 * 1024 * 1024
                    payload = response.read(limit + 1)
                    if len(payload) > limit:
                        raise EngineUnavailable("torrent_engine_unavailable")
                    content = json.loads(payload)
                    if "error" in content:
                        raise TorrentError("torrent_rejected")
                    return content["result"]
                except (OSError, http.client.HTTPException, ValueError, KeyError) as exc:
                    raise EngineUnavailable("torrent_engine_unavailable") from exc
                finally:
                    connection.close()
        raise EngineUnavailable("torrent_engine_unavailable")

    def configure(self, settings):
        parameters = {
            "incomplete_dir_enabled": True, "incomplete_dir": self.temporary_path(settings),
            "lpd_enabled": False, "port_forwarding_enabled": False,
            "speed_limit_down_enabled": settings["download_limit"] > 0,
            "speed_limit_down": settings["download_limit"],
            "speed_limit_up_enabled": settings["upload_limit"] > 0,
            "speed_limit_up": settings["upload_limit"],
            "download_queue_enabled": True, "download_queue_size": settings["active_torrents"],
            "seed_ratio_limited": True, "seed_ratio_limit": settings["seed_ratio"],
            "idle_seeding_limit_enabled": True, "idle_seeding_limit": 30,
        }
        with self.lock:
            if self.configured != parameters:
                self.call("session_set", parameters)
                self.configured = parameters

    @staticmethod
    def temporary_path(settings):
        return ("/torrent-incomplete/" + settings["temporary_subfolder"]).rstrip("/")

    def add(self, identity, source, kind, settings):
        with self.lock:
            current = self.jobs()
            if any(row["id"] == "t-" + identity for row in current):
                raise TorrentError("torrent_duplicate")
            if len(current) >= MAX_TORRENTS:
                raise TorrentError("torrent_queue_full")
            self.configure(settings)
            # Transmission saves the current incomplete directory in each torrent's resume data.
            temporary_snapshot = self.temporary_path(settings) + "/" + identity
            destination = "/downloads/" + settings["download_subfolder"]
            params = {("filename" if kind == "magnet" else "metainfo"): source,
                      "download_dir": f"{destination.rstrip('/')}/{TORRENT_ROOT}/{identity}",
                      "labels": ["uconnect", kind], "peer_limit": 60}
            self.configured = None
            self.call("session_set", {"incomplete_dir": temporary_snapshot})
            try:
                result = self.call("torrent_add", params)
            finally:
                try:
                    self.configure(settings)
                except TorrentError:
                    self.configured = None
            if "torrent_duplicate" in result:
                raise TorrentError("torrent_duplicate")
            if result.get("torrent_added", {}).get("hash_string", "").lower() != identity:
                raise TorrentError("torrent_rejected")
            return "t-" + identity

    def jobs(self):
        fields = ["hash_string", "name", "status", "size_when_done", "left_until_done", "rate_download",
                  "rate_upload", "metadata_percent_complete", "added_date", "labels", "error", "download_dir",
                  "eta", "peers_connected"]
        rows = self.call("torrent_get", {"fields": fields}).get("torrents", [])
        return [self.job(row) for row in rows if "uconnect" in row.get("labels", []) and HASH.fullmatch(row.get("hash_string", ""))]

    @staticmethod
    def job(row):
        state = row["status"]
        identity = row["hash_string"]
        total = max(0, row["size_when_done"])
        left = max(0, row["left_until_done"])
        complete = row["metadata_percent_complete"] >= 1 and left == 0
        if row.get("error") == 3:
            status = "failed"
        elif state in (5, 6):
            status = "seeding"
        elif state == 0:
            status = "completed" if complete else "paused"
        elif row["metadata_percent_complete"] < 1:
            status = "metadata"
        else:
            status = {1: "queued", 2: "checking", 3: "queued", 4: "running"}.get(state, "paused")
        directory = row.get("download_dir", "")
        relative = directory.removeprefix("/downloads/")
        safe_folder = (directory.startswith("/downloads/") and relative.endswith(f"{TORRENT_ROOT}/{identity}")
                       and all(part not in ("", ".", "..") for part in relative.split("/")))
        return {
            "id": "t-" + identity, "name": str(row["name"])[:180], "status": status,
            "kind": "magnet" if "magnet" in row.get("labels", []) else "torrent",
            "received": max(0, total - left), "total": total,
            "download_speed": row["rate_download"], "upload_speed": row["rate_upload"],
            "created": row["added_date"] * 1000, "error": "transfer_failed" if status == "failed" else "",
            "folder": relative if safe_folder else "", "eta": row.get("eta", -1),
            "peers": row.get("peers_connected", 0), "has_metadata": row["metadata_percent_complete"] >= 1,
        }

    def files(self, identity):
        rows = self.call("torrent_get", {"ids": [identity], "fields": ["hash_string", "labels", "files",
                                                                      "file_stats", "metadata_percent_complete"]}).get("torrents", [])
        row = next((item for item in rows if item.get("hash_string") == identity and "uconnect" in item.get("labels", [])), None)
        if row is None:
            raise TorrentError("job_not_found")
        return {"metadata_ready": row["metadata_percent_complete"] >= 1,
                "files": [{"name": item["name"], "received": item["bytes_completed"], "total": item["length"],
                           "wanted": stats["wanted"]}
                          for item, stats in zip(row["files"], row["file_stats"], strict=True)]}

    def action(self, identity, action):
        if not HASH.fullmatch(identity) or action not in ACTION_METHODS:
            raise TorrentError("invalid_state")
        rows = self.call("torrent_get", {"ids": [identity], "fields": ["hash_string", "labels"]}).get("torrents", [])
        if not any(row.get("hash_string") == identity and "uconnect" in row.get("labels", []) for row in rows):
            raise TorrentError("invalid_state")
        params = {"ids": [identity]}
        if action in ("cancel", "forget"):
            params["delete_local_data"] = False
        self.call(ACTION_METHODS[action], params)
