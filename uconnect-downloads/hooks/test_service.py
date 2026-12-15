import http.client
import io
import json
import pathlib
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

import service


class QueueTests(unittest.TestCase):
    def test_public_mega_file_is_saved_from_the_server_adapter(self):
        canonical = "https://mega.nz/file/N90lwbqL#" + "A" * 43
        legacy = "https://mega.nz/#!N90lwbqL!" + "A" * 43
        self.assertTrue(service.public_mega_file(canonical))
        self.assertTrue(service.public_mega_file(legacy))
        for invalid in (canonical.replace("mega.nz", "mega.nz.example.com"),
                        canonical.replace("/file/", "/folder/"), canonical[:-1]):
            self.assertFalse(service.public_mega_file(invalid))

        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            (root / "Files").mkdir()
            queue = service.Queue(root / "state.db", root, start=False, mega_host="mega", mega_key="test-key")
            queue.save_settings({**queue.settings(), "download_subfolder": "Files"})
            identity = queue.add(canonical)
            with queue.db() as db:
                db.execute("UPDATE jobs SET status='running' WHERE id=?", (identity,))
                task = db.execute("SELECT * FROM jobs WHERE id=?", (identity,)).fetchone()
            response = io.BytesIO(b"MEGA fixture")
            response.status = 200
            headers = {"Content-Disposition": "attachment; filename*=UTF-8''MEGA%20file.txt",
                       "X-UConnect-File-Size": "12"}
            response.getheader = lambda key, default="": headers.get(key, default)
            with patch.object(service, "open_mega", return_value=(response, response, None)) as adapter:
                queue.download(task)
                adapter.assert_called_once_with(canonical, "mega", "test-key")
            row = queue.jobs()[0]
            self.assertEqual((row["id"], row["status"], row["kind"], row["total"]), (identity, "completed", "mega", 12))
            self.assertNotIn("url", row)
            self.assertEqual((root / "Files" / "MEGA file.txt").read_bytes(), b"MEGA fixture")

    def test_browser_verification_retains_job_and_preserves_ordinary_html(self):
        def finish_http(queue, identity, status, headers, body):
            with queue.db() as db:
                db.execute("UPDATE jobs SET status='running' WHERE id=?", (identity,))
                task = db.execute("SELECT * FROM jobs WHERE id=?", (identity,)).fetchone()
            response = io.BytesIO(body)
            response.status = status
            response.getheader = lambda key, default="": headers.get(key, default)
            with patch.object(service, "open_url", return_value=(response, response, service.clean_url(task["url"]))):
                queue.download(task)

        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            (root / "Files").mkdir()
            queue = service.Queue(root / "state.db", root, start=False)
            queue.save_settings({**queue.settings(), "download_subfolder": "Files"})
            original = "https://example.com/download.zip"
            identity = queue.add(original)
            finish_http(queue, identity, 403, {"CF-Mitigated": "challenge"}, b"verification page")
            self.assertEqual(queue.jobs()[0]["error"], "verification_required")
            self.assertEqual(queue.jobs()[0]["status"], "waiting")
            self.assertNotIn("url", queue.jobs()[0])
            self.assertEqual(queue.files(identity), {"metadata_ready": False, "files": []})
            self.assertFalse((root / "Files" / "download.zip").exists())
            queue = service.Queue(root / "state.db", root, start=False)
            self.assertEqual(queue.browser_url(identity), original)
            queue.continue_download(identity, "https://example.com/verified.html")
            body = b"<html>ordinary page</html>" * 1000
            finish_http(queue, identity, 200, {"Content-Type": "text/html", "Content-Length": str(len(body))}, body)
            self.assertEqual((root / "Files" / "verified.html").read_bytes(), body)
            self.assertEqual(queue.jobs()[0]["id"], identity)
            self.assertEqual(queue.jobs()[0]["status"], "completed")
            mega = queue.add("https://mega.nz/file/example#fixture")
            finish_http(queue, mega, 200, {"Content-Type": "text/html"}, b"<html>download page</html>")
            self.assertEqual(queue.browser_url(mega), "https://mega.nz/file/example#fixture")
            with self.assertRaisesRegex(service.DownloadError, "incomplete"):
                queue.import_file(mega, "Browser file.zip", 10, io.BytesIO(b"short"))
            self.assertEqual(list(queue.parts.glob("*.upload")), [])
            queue.import_file(mega, "Browser file.zip", 7, io.BytesIO(b"fixture"))
            self.assertEqual((root / "Files" / "Browser file.zip").read_bytes(), b"fixture")
            self.assertEqual(next(row for row in queue.jobs() if row["id"] == mega)["status"], "completed")

    def test_dashboard_defaults_to_english_and_saves_locale_independently(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            queue = service.Queue(root / "state.db", root, start=False)
            self.assertEqual(queue.language(), "en")
            queue.set_language("it")
            self.assertEqual(queue.settings()["revision"], 0)
            queue.save_settings({**queue.settings(), "active_torrents": 5})
            reopened = service.Queue(root / "state.db", root, start=False)
            self.assertEqual(reopened.language(), "it")
            with self.assertRaisesRegex(service.DownloadError, "invalid_language"):
                reopened.set_language("fr")
            self.assertEqual(reopened.set_language("en"), "en")

    def test_folder_picker_lists_directories_inside_each_mount(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            (root / "downloads" / "Film" / "Familia").mkdir(parents=True)
            (root / "downloads" / ".hidden").mkdir()
            (root / "downloads" / "file.txt").write_text("fixture")
            queue = service.Queue(root / "state.db", root / "downloads", start=False)
            (queue.temporary_root / "Cache").mkdir()
            self.assertEqual(queue.folder_choices("downloads", "", 0)["folders"], [{"name": "Film", "path": "Film"}])
            self.assertEqual(queue.folder_choices("downloads", "Film", 0)["folders"],
                             [{"name": "Familia", "path": "Film/Familia"}])
            self.assertEqual(queue.folder_choices("temporary", "", 0)["folders"], [{"name": "Cache", "path": "Cache"}])
            with self.assertRaisesRegex(service.DownloadError, "invalid_folder"):
                queue.folder_choices("downloads", "Film/../", 0)

    def test_folder_changes_apply_to_new_jobs_and_survive_restart(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            queue = service.Queue(root / "state.db", root, start=False)
            first = queue.add("https://example.com/first.txt")
            (root / "Finished").mkdir()
            (queue.temporary_root / "Partial").mkdir()
            settings = {**queue.settings(), "download_subfolder": "Finished", "temporary_subfolder": "Partial"}
            self.assertEqual(queue.save_settings(settings)["revision"], 1)
            second = queue.add("https://example.com/second.txt")
            with queue.db() as db:
                snapshots = dict(db.execute("SELECT id,destination FROM jobs"))
            self.assertEqual(snapshots, {first: "", second: "Finished"})
            reopened = service.Queue(root / "state.db", root, start=False)
            self.assertEqual(reopened.settings()["temporary_subfolder"], "Partial")
            with self.assertRaisesRegex(service.DownloadError, "settings_changed"):
                reopened.save_settings(settings)
            with self.assertRaisesRegex(service.DownloadError, "invalid_folder"):
                reopened.save_settings({**reopened.settings(), "download_subfolder": "Finished/../"})

    def test_public_links_and_address_filter(self):
        self.assertEqual(service.clean_url("https://example.com/a.zip").hostname, "example.com")
        for value in ("file:///etc/hosts", "http://host:123/a", "https://user@example.com/a", "https://x/a b"):
            with self.assertRaises(service.DownloadError):
                service.clean_url(value)
        with patch.object(socket, "getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 80))
        ]):
            with self.assertRaisesRegex(service.DownloadError, "address_not_public"):
                service.public_address("fixture.invalid", 80)

    def test_download_progress_and_collision(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            queue = service.Queue(root / "state.db", root, start=False)
            (root / "song.mp3").write_bytes(b"existing")
            job = queue.add("https://example.com/song.mp3")
            queue.change(job, "pause")
            self.assertEqual(queue.jobs()[0]["status"], "paused")
            queue.change(job, "resume")
            with queue.db() as db:
                db.execute("UPDATE jobs SET status='running' WHERE id=?", (job,))
                task = db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
            response = io.BytesIO(b"payload")
            response.status = 200
            response.getheader = lambda key, default="": {"Content-Length": "7"}.get(key, default)
            with patch.object(service, "open_url", return_value=(response, response, None)):
                queue.download(task)
            record = queue.jobs()[0]
            self.assertEqual((record["status"], record["received"], record["name"]), ("completed", 7, "song (1).mp3"))
            self.assertEqual((root / "song.mp3").read_bytes(), b"existing")
            self.assertEqual((root / "song (1).mp3").read_bytes(), b"payload")
            queue.change(job, "forget")
            self.assertEqual(queue.jobs(), [])
            self.assertTrue((root / "song (1).mp3").is_file())

    def test_api_requires_client_header_and_validates_operations(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            server = service.ThreadingHTTPServer(("127.0.0.1", 0), service.Handler)
            server.queue = service.Queue(root / "state.db", root, start=False)
            server.access = service.AppAccess(server.queue.db)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            connection = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                connection.request("GET", "/api/jobs")
                response = connection.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
                headers = {"X-UConnect-Client": "1", "Content-Type": "application/json"}
                connection.request("GET", "/api/storage", headers=headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                storage = json.load(response)
                self.assertTrue(storage["available"])
                self.assertGreater(storage["total"], 0)
                self.assertGreaterEqual(storage["used"], 0)
                self.assertGreaterEqual(storage["free"], 0)
                self.assertNotIn("path", storage)
                connection.request("POST", "/api/jobs", json.dumps({"url": "https://example.com/fixture.zip"}), headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 201)
                id_ = json.load(response)["id"]
                connection.request("GET", "/api/jobs/" + id_ + "/files", headers=headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["files"][0]["name"], "fixture.zip")
                browser_path = "/api/jobs/" + id_
                with server.queue.db() as db:
                    db.execute("UPDATE jobs SET status='waiting' WHERE id=?", (id_,))
                connection.request("GET", browser_path + "/browser")
                response = connection.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
                connection.request("GET", browser_path + "/browser", headers=headers)
                response = connection.getresponse()
                self.assertEqual(json.load(response)["url"], "https://example.com/fixture.zip")
                connection.request("POST", browser_path + "/continue", json.dumps({"url": "https://example.com/real.zip"}), headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                self.assertEqual(server.queue.jobs()[0]["status"], "queued")
                with server.queue.db() as db:
                    db.execute("UPDATE jobs SET status='waiting' WHERE id=?", (id_,))
                connection.request("POST", browser_path + "/import?name=Browser+file.zip", b"verified",
                                   {**headers, "Content-Type": "application/octet-stream"})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                self.assertEqual((root / "Browser file.zip").read_bytes(), b"verified")
                with server.queue.db() as db:
                    db.execute("UPDATE jobs SET status='waiting' WHERE id=?", (id_,))
                connection.request("POST", "/api/settings", json.dumps(service.DEFAULT_SETTINGS), headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.load(response)["revision"], 1)
                connection.request("POST", "/api/jobs/" + id_ + "/cancel", "{}", headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                response.read()
                self.assertEqual(server.queue.jobs()[0]["status"], "cancelled")
            finally:
                connection.close()
                server.shutdown()
                server.server_close()
                thread.join()

    def test_access_can_change_credentials_and_revoke_old_sessions(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            queue = service.Queue(root / "state.db", root, start=False)
            access = service.AppAccess(queue.db)
            self.assertTrue(access.status("")["authenticated"])
            data = {"required": True, "username": "Guest", "revision": 0}
            with self.assertRaisesRegex(service.AccessError, "password_required"):
                access.save(data, "")
            first = access.save({**data, "password": "fixture-password"}, "")["token"]
            second = access.login({"username": "Guest", "password": "fixture-password"})["token"]
            self.assertFalse(access.status("")["authenticated"])
            self.assertTrue(access.status(second)["authenticated"])
            with self.assertRaisesRegex(service.AccessError, "auth_required"):
                access.save({**data, "revision": 1}, "")
            third = access.save({"required": True, "username": "Owner", "password": "different-fixture", "revision": 1},
                                first)["token"]
            self.assertFalse(access.status(first)["authenticated"])
            self.assertFalse(access.status(second)["authenticated"])
            self.assertTrue(access.status(third)["authenticated"])
            with self.assertRaisesRegex(service.AccessError, "invalid_credentials"):
                access.login({"username": "Guest", "password": "fixture-password"})
            reopened = service.AppAccess(queue.db)
            self.assertTrue(reopened.settings()["required"])
            self.assertFalse(reopened.status(third)["authenticated"])
            refreshed = reopened.login({"username": "Owner", "password": "different-fixture"})["token"]
            reopened.save({"required": False, "username": "Owner", "revision": 2}, refreshed)
            self.assertTrue(reopened.status("")["authenticated"])


if __name__ == "__main__":
    unittest.main()
