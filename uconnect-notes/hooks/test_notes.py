import base64
import hashlib
import http.client
import json
import pathlib
import tempfile
import threading
import unittest
import uuid

from service import APIError, Handler, Notebook, ThreadingHTTPServer, clean_note, store_json


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jCxoAAAAASUVORK5CYII=")


def note():
    return {"id": str(uuid.uuid4()), "title": "Places", "body": "**Travel**\n- [ ] Plan", "modified": 100,
            "group": "Personal", "tags": ["holiday"], "contacts": [{"name": "Alex", "email": "alex@example.com"}]}


class NotebookTests(unittest.TestCase):
    def test_import_reads_latest_legacy_revision_and_leaves_files(self):
        with tempfile.TemporaryDirectory() as work:
            root = pathlib.Path(work)
            sample = note()
            for modified in (1, 2):
                row = {**sample, "modified": modified}
                data = json.dumps(row).encode()
                path = root / f"ucnote-v1-{row['id']}-{hashlib.sha256(data).hexdigest()}.json"
                path.write_bytes(data)
            book = Notebook(root)
            self.assertEqual(book.records("")["records"][0]["note"]["modified"], 2)
            self.assertEqual(book.workspace, Notebook(root).workspace)
            self.assertEqual(len(list(root.glob("ucnote-v1-*"))), 2)

    def test_conflicts_and_replay_preserve_current_record(self):
        with tempfile.TemporaryDirectory() as work:
            book = Notebook(work)
            sample = note()
            request = {"workspace": book.workspace, "base": "", "revision": "1"*64, "note": sample}
            first = book.save(request)
            self.assertEqual(book.save(request), first)
            new = book.save({**request, "base": "1"*64, "revision": "2"*64, "note": {**sample, "body": "Second"}})
            with self.assertRaises(APIError) as raised:
                book.save({**request, "revision": "3"*64, "note": {**sample, "body": "Offline edit"}})
            self.assertEqual((raised.exception.status, raised.exception.data["current"]), (409, new))
            self.assertEqual(Notebook(work).records("")["records"], [new])

    def test_trash_restore_and_purge(self):
        with tempfile.TemporaryDirectory() as work:
            book = Notebook(work)
            identity = hashlib.sha256(PNG).hexdigest()
            book.save_media(identity, "image/png", PNG)
            sample = {**note(), "media": [{"id": identity, "mime": "image/png", "size": len(PNG), "name": "photo.png"}]}
            common = {"workspace": book.workspace}
            book.save({**common, "base": "", "revision": "1"*64, "note": sample})
            hidden = book.save({**common, "base": "1"*64, "revision": "2"*64, "note": {**sample, "deleted": True}})
            self.assertEqual(hidden["note"]["title"], sample["title"])
            restored = book.save({**common, "base": "2"*64, "revision": "3"*64, "note": sample})
            self.assertFalse(restored["note"]["deleted"])
            deleted = book.save({**common, "base": "3"*64, "revision": "4"*64, "note": {**sample, "purged": True}})
            self.assertEqual(deleted["note"]["media"], [])
            self.assertTrue(deleted["note"]["purged"])
            self.assertFalse((book.media / identity).exists())

    def test_checklists_migrate_to_an_independent_collection(self):
        with tempfile.TemporaryDirectory() as work:
            initial = Notebook(work)
            sample = {**note(), "body": "Cura del viaggio\r\n- [x] Treno\r\n- [ ] Hotel"}
            store_json(initial.notes / (sample["id"] + ".json"), {"revision": "1"*64, "note": clean_note(sample)})
            task = {**note(), "title": "Solo attività", "body": "- [ ] Solo attività", "group": "", "tags": [], "contacts": []}
            store_json(initial.notes / (task["id"] + ".json"), {"revision": "2"*64, "note": clean_note(task)})
            migrated = Notebook(work)
            self.assertEqual(migrated.record(sample["id"])["note"]["body"], "Cura del viaggio\r\n- Treno\r\n- Hotel")
            self.assertTrue(migrated.record(task["id"])["note"]["deleted"])
            lists = migrated.records("", tasks=True)["records"]
            self.assertEqual({row["note"]["body"] for row in lists}, {"- [x] Treno\n- [ ] Hotel", "- [ ] Solo attività"})
            self.assertEqual(Notebook(work).records("", tasks=True)["records"], lists)
            received = {**note(), "body": "- [x] Created offline"}
            data = {"workspace": initial.workspace, "base": "", "revision": "3"*64, "note": received}
            self.assertEqual(migrated.save(data)["note"]["body"], "- Created offline")
            migrated.save(data)
            self.assertEqual(len(migrated.records("", tasks=True)["records"]), 3)

    def test_http_media_and_client_header(self):
        with tempfile.TemporaryDirectory() as work:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.book = Notebook(work)
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            client = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                client.request("GET", "/api/notes")
                response = client.getresponse()
                self.assertEqual(response.status, 403)
                response.read()
                client.request("GET", "/api/storage", headers={"X-UConnect-Client": "1"})
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertGreaterEqual(json.load(response)["freeBytes"], 0)
                headers = {"Content-Type": "image/png", "X-UConnect-Client": "1"}
                client.request("POST", "/api/attachments", PNG, headers)
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                identity = json.load(response)["id"]
                client.request("GET", "/api/attachments/" + identity, headers={"Range": "bytes=0-7"})
                response = client.getresponse()
                self.assertEqual((response.status, response.read()), (206, PNG[:8]))
            finally:
                client.close()
                server.shutdown()
                server.server_close()
                worker.join()
