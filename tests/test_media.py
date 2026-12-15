from __future__ import annotations

import hashlib
import http.client
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from urllib.parse import quote

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "uconnect-photos" / "hooks"))
from service import create_server

PHOTO = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63606060000000040001f61738550000000049454e44ae426082")


class MediaTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = pathlib.Path(directory.name)

    def serve(self, kind, **paths):
        roots = {slot: self.root / name for slot, name in paths.items()}
        for path in roots.values():
            path.mkdir()
        server = create_server(kind, self.root / "state", roots, ("127.0.0.1", 0))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(server.shutdown)
        return server, roots

    def request(self, server, path, body=None, method=None, extra=None, authorized=True):
        headers = {"X-UConnect-Client": "1"} if authorized else {}
        headers.update(extra or {})
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection(*server.server_address, timeout=5)
        try:
            connection.request(method or ("GET" if body is None else "POST"), path, body, headers)
            response = connection.getresponse()
            content = response.read()
            if response.getheader("Content-Type").startswith("application/json"):
                content = json.loads(content)
            return response.status, response.headers, content
        finally:
            connection.close()

    def upload(self, server, workspace, name, data):
        return self.request(server, "/api/photos?path=" + quote(name), data, "PUT",
                            {"X-UConnect-Workspace": workspace, "X-Content-SHA256": hashlib.sha256(data).hexdigest()})

    def test_photo_sync_conflicts_sources_and_trash(self):
        server, roots = self.serve("photos", photos="main", network="nas")
        (roots["photos"] / "Umbrel.png").write_bytes(PHOTO)
        (roots["network"] / "Screenshot.png").write_bytes(PHOTO)
        self.assertEqual(self.request(server, "/api/sync", authorized=False)[0], 403)
        sync = self.request(server, "/api/sync")[2]
        self.assertEqual([item["path"] for item in sync["items"]], ["Umbrel.png"])
        self.assertEqual(hashlib.sha256(PHOTO).hexdigest(), sync["items"][0]["sha"])
        self.assertEqual(self.request(server, "/media/" + sync["items"][0]["id"])[2], PHOTO)
        workspace = sync["workspace"]
        status, _, first = self.upload(server, workspace, "Trips/Pixel.png", PHOTO + b"first")
        self.assertEqual(status, 201)
        self.assertEqual(self.upload(server, workspace, "Trips/Pixel.png", PHOTO + b"first")[2]["id"], first["id"])
        status, _, second = self.upload(server, workspace, "Trips/Pixel.png", PHOTO + b"second")
        self.assertEqual(status, 201)
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual((roots["photos"] / first["path"]).read_bytes(), PHOTO + b"first")
        self.assertEqual(self.upload(server, workspace, "../outside.png", PHOTO)[0], 400)
        self.assertEqual(self.upload(server, "wrong-library", "x.png", PHOTO)[0], 409)
        self.assertEqual(len(self.request(server, "/api/items?view=screenshots")[2]["items"]), 1)
        self.assertEqual(self.request(server, "/api/albums")[2]["albums"][0]["count"], 2)
        self.request(server, "/api/items/" + first["id"], {"favorite": True})
        self.assertEqual(len(self.request(server, "/api/items?view=favorites")[2]["items"]), 1)
        self.request(server, "/api/items/" + first["id"], {"trashed": True})
        self.assertEqual(len(self.request(server, "/api/items?view=trash")[2]["items"]), 1)
        self.assertTrue((roots["photos"] / first["path"]).exists())
        self.assertTrue(next(item for item in self.request(server, "/api/sync")[2]["items"] if item["id"] == first["id"])["trashed"])
        self.request(server, "/api/items/" + first["id"], {"trashed": False})
        self.assertEqual(len(self.request(server, "/api/sync")[2]["items"]), 3)

    def test_photo_and_video_sync_opt_in_and_legacy_compatibility(self):
        server, roots = self.serve("photos", photos="main", network="nas")
        clip = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12
        (roots["photos"] / "Phone.mp4").write_bytes(clip)
        (roots["photos"] / "Photo.png").write_bytes(PHOTO)
        (roots["network"] / "ReadOnly.mp4").write_bytes(clip)
        # Reproduce an existing catalog created before video checksums were supported.
        server.catalog.scan()
        with server.catalog.database() as db:
            db.execute("UPDATE items SET sha='' WHERE path='Phone.mp4'")
        server.catalog.last_scan = 0
        legacy = self.request(server, "/api/sync")[2]
        self.assertEqual([item["path"] for item in legacy["items"]], ["Photo.png"])
        both = self.request(server, "/api/sync?media=all")[2]
        self.assertEqual(both["mediaSync"], 2)
        self.assertEqual({item["path"] for item in both["items"]}, {"Photo.png", "Phone.mp4"})
        video = self.request(server, "/api/sync?media=videos")[2]["items"][0]
        self.assertEqual(video["sha"], hashlib.sha256(clip).hexdigest())
        self.assertEqual(video["mediaType"], "video")
        self.assertEqual(self.request(server, "/media/" + video["id"])[2], clip)
        status, _, first = self.upload(server, both["workspace"], "DCIM/New.mp4", clip)
        self.assertEqual(status, 201)
        self.assertEqual(first["sha"], hashlib.sha256(clip).hexdigest())
        self.assertEqual(self.upload(server, both["workspace"], "DCIM/New.mp4", clip)[2]["id"], first["id"])
        status, _, second = self.upload(server, both["workspace"], "DCIM/New.mp4", clip + b"new")
        self.assertEqual(status, 201)
        self.assertNotEqual(first["path"], second["path"])
        self.assertEqual((roots["photos"] / first["path"]).read_bytes(), clip)
        self.assertEqual(len(self.request(server, "/api/sync?media=videos")[2]["items"]), 3)
        self.assertEqual(len(self.request(server, "/api/sync")[2]["items"]), 1)
        self.assertEqual(self.request(server, "/api/sync?media=unknown")[0], 400)

    def test_video_categories_metadata_and_range(self):
        server, roots = self.serve("video", movies="library")
        chosen = roots["movies"] / "Independent"
        chosen.mkdir()
        (chosen / "Cedar.2024.1080p.mp4").write_bytes(b"0123456789")
        (chosen / "Cedar.2024.1080p.nfo").write_text("<movie><title>Cedar</title><plot>Test plot</plot></movie>")
        (roots["movies"] / "Other.mp4").write_bytes(b"outside category")
        data = self.request(server, "/api/categories", {"name":"Independent","slot":"movies","folder":"Independent","kind":"movie"})[2]
        category = data["categories"][0]["id"]
        items = self.request(server, "/api/items?category=" + category)[2]["items"]
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual((item["title"], item["year"], item["overview"]), ("Cedar", 2024, "Test plot"))
        status, headers, body = self.request(server, "/media/" + item["id"], extra={"Range":"bytes=2-5"})
        self.assertEqual((status, headers["Content-Range"], body), (206,"bytes 2-5/10",b"2345"))
        self.assertEqual(self.request(server, "/media/" + item["id"], extra={"Range":"bytes=20-"})[0], 416)
        self.request(server, "/api/items/" + item["id"], {"position":20,"duration":60})
        self.assertEqual(self.request(server, "/api/items?view=continue")[2]["items"][0]["position"], 20)
        self.request(server, "/api/settings", {"tmdb":"test-token","language":"it"})
        self.assertNotIn("test-token", json.dumps(self.request(server, "/api/config")[2]))

        def provider(route, **query):
            if route == "search/movie":
                self.assertEqual(query["language"], "it-IT")
                return {"results":[{"id":8,"title":"Cedar","release_date":"2024-01-01","poster_path":"/c.jpg"}]}
            self.assertEqual(route, "movie/8")
            return {"title":"Cedar","overview":"TMDB plot","poster_path":"/c.jpg"}

        server.catalog.tmdb = provider
        self.assertEqual(self.request(server, "/api/categories/match", {"id":category})[0], 202)
        for _ in range(50):
            status = self.request(server, "/api/categories/match?id=" + category)[2]
            if not status["running"]:
                break
            time.sleep(.025)
        self.assertEqual((status["matched"], status["total"]), (1, 1))
        self.assertEqual(self.request(server, "/api/items/" + item["id"])[2]["overview"], "TMDB plot")
        self.request(server, "/api/categories/remove", {"id":category})
        self.assertTrue((chosen / "Cedar.2024.1080p.mp4").exists())

    def test_photo_albums_virtual_and_folder_based(self):
        server, roots = self.serve("photos", photos="main", network="nas")
        (roots["photos"] / "Trip").mkdir()
        (roots["photos"] / "Trip" / "A.png").write_bytes(PHOTO)
        (roots["photos"] / "Trip" / "B.png").write_bytes(PHOTO + b"b")
        (roots["photos"] / "Home.png").write_bytes(PHOTO + b"home")
        self.request(server, "/api/items")[2]
        albums = self.request(server, "/api/albums")[2]["albums"]
        folder_album = next(a for a in albums if a["path"] == "Trip")
        self.assertEqual(folder_album["count"], 2)
        status, _, created = self.request(server, "/api/albums", {"name": "Vacation"})
        self.assertEqual(status, 201)
        all_items = self.request(server, "/api/items")[2]["items"]
        item_id = all_items[0]["id"]
        self.request(server, "/api/albums/items", {"album": created["id"], "item": item_id})
        albums = self.request(server, "/api/albums")[2]["albums"]
        virtual = next(a for a in albums if a.get("id") == created["id"])
        self.assertEqual(virtual["count"], 1)
        self.request(server, "/api/albums/items", {"album": created["id"], "item": item_id, "remove": True})
        albums = self.request(server, "/api/albums")[2]["albums"]
        virtual = next(a for a in albums if a.get("id") == created["id"])
        self.assertEqual(virtual["count"], 0)

    def test_photo_views_and_favorites(self):
        server, roots = self.serve("photos", photos="main")
        (roots["photos"] / "Screenshot_2024.png").write_bytes(PHOTO)
        (roots["photos"] / "Normal.png").write_bytes(PHOTO + b"n")
        clip = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 12
        (roots["photos"] / "Clip.mp4").write_bytes(clip)
        items = self.request(server, "/api/items")[2]["items"]
        self.assertEqual(len(items), 3)
        screenshots = self.request(server, "/api/items?view=screenshots")[2]["items"]
        self.assertEqual(len(screenshots), 1)
        self.assertIn("Screenshot", screenshots[0]["path"])
        photos_only = self.request(server, "/api/items?view=photos")[2]["items"]
        self.assertEqual(len(photos_only), 2)
        videos_only = self.request(server, "/api/items?view=clips")[2]["items"]
        self.assertEqual(len(videos_only), 1)

    def test_photo_search(self):
        server, roots = self.serve("photos", photos="main")
        (roots["photos"] / "Beach.png").write_bytes(PHOTO)
        (roots["photos"] / "Mountain.png").write_bytes(PHOTO + b"m")
        self.request(server, "/api/items")[2]
        results = self.request(server, "/api/items?search=beach")[2]["items"]
        self.assertEqual(len(results), 1)
        self.assertIn("Beach", results[0]["path"])
        no_results = self.request(server, "/api/items?search=desert")[2]["items"]
        self.assertEqual(len(no_results), 0)

    def test_video_multiple_categories(self):
        server, roots = self.serve("video", movies="films", series="shows", personal="home")
        (roots["movies"] / "Action").mkdir()
        (roots["movies"] / "Action" / "Film.2023.mp4").write_bytes(b"0123456789")
        (roots["movies"] / "Action" / "Film.2023.nfo").write_text(
            "<movie><title>Film</title><year>2023</year><genre>Action</genre></movie>")
        (roots["series"] / "Show.S01E01.mp4").write_bytes(b"episode01")
        self.request(server, "/api/categories",
                     {"name": "Action Films", "slot": "movies", "folder": "Action", "kind": "movie"})
        self.request(server, "/api/categories",
                     {"name": "My Shows", "slot": "series", "folder": "", "kind": "tv"})
        config = self.request(server, "/api/config")[2]
        self.assertEqual(len(config["categories"]), 2)
        action_cat = next(c for c in config["categories"] if c["name"] == "Action Films")
        items = self.request(server, "/api/items?category=" + action_cat["id"])[2]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Film")
        self.assertEqual(items[0]["year"], 2023)
        shows_cat = next(c for c in config["categories"] if c["name"] == "My Shows")
        episodes = self.request(server, "/api/items?category=" + shows_cat["id"])[2]["items"]
        self.assertEqual(len(episodes), 1)
        self.assertTrue(episodes[0].get("episode") or "S01E01" in episodes[0]["path"].upper())

    def test_video_favorites_and_continue_watching(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"0123456789")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        self.request(server, "/api/items/" + item_id, {"favorite": True})
        favs = self.request(server, "/api/items?view=favorites")[2]["items"]
        self.assertEqual(len(favs), 1)
        self.request(server, "/api/items/" + item_id, {"position": 30, "duration": 120})
        cont = self.request(server, "/api/items?view=continue")[2]["items"]
        self.assertEqual(len(cont), 1)
        self.assertEqual(cont[0]["position"], 30)
        self.request(server, "/api/items/" + item_id, {"position": 118, "duration": 120})
        cont = self.request(server, "/api/items?view=continue")[2]["items"]
        self.assertEqual(len(cont), 0)

    def test_video_series_grouping_and_seasons(self):
        server, roots = self.serve("video", series="shows")
        show_dir = roots["series"] / "Breaking Bad"
        show_dir.mkdir()
        for s, e in ((1, 1), (1, 2), (1, 3), (2, 1), (2, 2)):
            (show_dir / f"Breaking.Bad.S{s:02d}E{e:02d}.720p.mp4").write_bytes(b"ep%d%d" % (s, e))
        self.request(server, "/api/categories",
                     {"name": "TV Shows", "slot": "series", "folder": "", "kind": "tv"})
        all_series = self.request(server, "/api/series")[2]["series"]
        self.assertEqual(len(all_series), 1)
        show = all_series[0]
        self.assertIn("Breaking Bad", show["title"])
        self.assertEqual(show["episodeCount"], 5)
        detail = self.request(server, "/api/series/" + show["id"])[2]
        self.assertEqual(len(detail["seasons"]), 2)
        s1 = next(s for s in detail["seasons"] if s["season"] == 1)
        self.assertEqual(len(s1["episodes"]), 3)
        s2 = next(s for s in detail["seasons"] if s["season"] == 2)
        self.assertEqual(len(s2["episodes"]), 2)
        s1_eps = self.request(server, f"/api/series/{show['id']}/season/1")[2]["episodes"]
        self.assertEqual(len(s1_eps), 3)
        self.assertEqual(s1_eps[0]["seasonNum"], 1)
        self.assertEqual(s1_eps[0]["episodeNum"], 1)

    def test_video_next_episode(self):
        server, roots = self.serve("video", series="shows")
        show_dir = roots["series"] / "ShowX"
        show_dir.mkdir()
        (show_dir / "ShowX.S01E01.mp4").write_bytes(b"ep01")
        (show_dir / "ShowX.S01E02.mp4").write_bytes(b"ep02")
        (show_dir / "ShowX.S02E01.mp4").write_bytes(b"ep03")
        self.request(server, "/api/categories",
                     {"name": "Shows", "slot": "series", "folder": "", "kind": "tv"})
        items = self.request(server, "/api/items")[2]["items"]
        ep1 = next(i for i in items if "S01E01" in i["path"].upper())
        nxt = self.request(server, f"/api/items/{ep1['id']}/next")[2]
        self.assertIn("S01E02", nxt.get("path", "").upper() or "")
        ep2 = next(i for i in items if "S01E02" in i["path"].upper())
        nxt2 = self.request(server, f"/api/items/{ep2['id']}/next")[2]
        self.assertIn("S02E01", nxt2.get("path", "").upper() or "")

    def test_video_watched_state(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"movie01")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item = items[0]
        self.assertFalse(item["watched"])
        self.request(server, "/api/items/" + item["id"], {"position": 100, "duration": 110})
        updated = self.request(server, "/api/items/" + item["id"])[2]
        self.assertTrue(updated["watched"])

    def test_video_recently_added(self):
        server, roots = self.serve("video", movies="films")
        for i in range(5):
            (roots["movies"] / f"Film{i}.mp4").write_bytes(b"f%d" % i)
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        recent = self.request(server, "/api/recent?limit=3")[2]["items"]
        self.assertEqual(len(recent), 3)

    def test_video_genres_and_years(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Action.2023.mp4").write_bytes(b"action")
        (roots["movies"] / "Action.2023.nfo").write_text(
            "<movie><title>Action</title><year>2023</year><genre>Action</genre><genre>Thriller</genre></movie>")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        self.request(server, "/api/items")[2]
        genres = self.request(server, "/api/genres")[2]["genres"]
        self.assertIn("Action", genres)
        self.assertIn("Thriller", genres)
        years = self.request(server, "/api/years")[2]["years"]
        self.assertIn("2023", years)

    def test_video_probe_no_ffprobe(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"movie01")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        status, _, data = self.request(server, f"/api/items/{item_id}/info")
        self.assertEqual(status, 200)
        self.assertIsInstance(data, dict)

    def test_video_thumb_fallback(self):
        server, roots = self.serve("video", movies="films")
        movie = roots["movies"] / "Movie.mp4"
        movie.write_bytes(b"movie01")
        poster = roots["movies"] / "Movie.jpg"
        poster.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 100)
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        status, _, _ = self.request(server, f"/thumb/{item_id}", authorized=False)
        self.assertEqual(status, 200)

    def test_video_media_info_column_in_db(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"movie01")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        self.assertIn("watched", items[0])
        item_id = items[0]["id"]
        self.request(server, f"/api/items/{item_id}/info")
        item = self.request(server, f"/api/items/{item_id}")[2]
        self.assertIn("id", item)

    def test_static_files_no_404_on_missing_tmdb_svg(self):
        server, _ = self.serve("photos", photos="main")
        status, _, _ = self.request(server, "/app.css", authorized=False)
        self.assertEqual(status, 200)
        status, _, _ = self.request(server, "/tmdb.svg", authorized=False)
        self.assertEqual(status, 404)

    def test_video_stream_info_direct(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"fake-mp4")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        status, _, data = self.request(server, f"/api/items/{item_id}/stream")
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "direct")

    def test_video_stream_info_hls(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mkv").write_bytes(b"fake-mkv")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        status, _, data = self.request(server, f"/api/items/{item_id}/stream")
        self.assertEqual(status, 200)
        self.assertEqual(data["mode"], "hls")
        self.assertIn("/stream/", data["hlsUrl"])

    def test_video_subtitles_discovery(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"fake-mp4")
        (roots["movies"] / "Movie.srt").write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
        (roots["movies"] / "Movie.en.srt").write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nHello\n", encoding="utf-8")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        status, _, data = self.request(server, f"/api/items/{item_id}/subtitles")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["subtitles"]), 2)

    def test_video_subtitle_srt_to_vtt(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"fake-mp4")
        (roots["movies"] / "Movie.srt").write_text(
            "1\n00:00:01,500 --> 00:00:03,000\nTest line\n", encoding="utf-8")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        items = self.request(server, "/api/items")[2]["items"]
        item_id = items[0]["id"]
        status, _, body = self.request(server, f"/sub/{item_id}/Movie.srt",
                                       authorized=False)
        self.assertEqual(status, 200)
        self.assertIn(b"WEBVTT", body)
        self.assertIn(b"00:00:01.500", body)

    def test_scan_progress_api(self):
        server, _ = self.serve("video", movies="films")
        status, _, data = self.request(server, "/api/scan/progress")
        self.assertEqual(status, 200)
        self.assertIn("running", data)

    def test_scan_log_api(self):
        server, roots = self.serve("video", movies="films")
        (roots["movies"] / "Movie.mp4").write_bytes(b"fake")
        self.request(server, "/api/categories",
                     {"name": "Films", "slot": "movies", "folder": "", "kind": "movie"})
        self.request(server, "/api/scan", {})
        status, _, data = self.request(server, "/api/scan/log")
        self.assertEqual(status, 200)
        self.assertIsInstance(data["log"], list)
        self.assertGreater(len(data["log"]), 0)

    def test_cache_limit_setting(self):
        server, _ = self.serve("video", movies="films")
        status, _, data = self.request(server, "/api/settings", {"cacheLimit": 500})
        self.assertEqual(status, 200)
        self.assertEqual(data["cacheLimit"], 500)

    def test_profiles_crud(self):
        server, _ = self.serve("video", movies="films")
        status, _, data = self.request(server, "/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(data["profiles"], [])
        status, _, data = self.request(server, "/api/profiles",
                                       {"name": "Alice", "color": "#ff0000", "isChild": True, "maxRating": "PG"})
        self.assertEqual(status, 201)
        self.assertIn("id", data)
        pid = data["id"]
        status, _, data = self.request(server, "/api/profiles")
        self.assertEqual(len(data["profiles"]), 1)
        self.assertEqual(data["profiles"][0]["name"], "Alice")
        status, _, data = self.request(server, "/api/profiles/" + pid, {"name": "Bob"})
        self.assertEqual(data["name"], "Bob")
        self.request(server, "/api/profiles/" + pid, None, "DELETE")
        status, _, data = self.request(server, "/api/profiles")
        self.assertEqual(len(data["profiles"]), 0)

    def test_profile_pin_verification(self):
        server, _ = self.serve("video", movies="films")
        _, _, data = self.request(server, "/api/profiles",
                                  {"name": "Kid", "pin": "1234"})
        pid = data["id"]
        status, _, _ = self.request(server, "/api/profiles/verify",
                                    {"id": pid, "pin": "1234"})
        self.assertEqual(status, 200)
        status, _, _ = self.request(server, "/api/profiles/verify",
                                    {"id": pid, "pin": "9999"})
        self.assertEqual(status, 403)

    def test_packages_share_runtime(self):
        for name in ("catalog.py", "service.py", "app.css", "app.js", "i18n.js", "index.html", "hls.min.js"):
            self.assertEqual((ROOT/"uconnect-photos"/"hooks"/name).read_bytes(),
                             (ROOT/"uconnect-video"/"hooks"/name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
