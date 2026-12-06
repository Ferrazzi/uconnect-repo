import base64
import hashlib
import json
import unittest
from unittest.mock import patch

from service import DEFAULT_SETTINGS
from torrent_engine import TorrentError, Transmission, decode_bencode, encode_bencode, prepare_magnet, prepare_torrent


def fixture_info():
    return {b"name": b"sample.txt", b"length": 6, b"piece length": 16384, b"pieces": hashlib.sha1(b"sample").digest()}


class TorrentTests(unittest.TestCase):
    def test_metadata_keeps_identity_and_trackers(self):
        info = fixture_info()
        data = encode_bencode({b"info": info, b"announce": b"https://tracker.example.org/announce",
                               b"url-list": [b"https://example.org/sample.txt"]})
        identity, prepared = prepare_torrent(data)
        self.assertEqual(identity, hashlib.sha1(encode_bencode(info)).hexdigest())
        self.assertEqual(decode_bencode(base64.b64decode(prepared)), {
            b"info": info, b"announce": b"https://tracker.example.org/announce",
            b"announce-list": [[b"https://tracker.example.org/announce"]],
        })

    def test_magnet_normalizes_btih_and_keeps_tracker(self):
        identity, uri = prepare_magnet("magnet:?xt=urn:btih:" + "A" * 32 +
                                       "&dn=Sample&tr=https%3A%2F%2Ftracker.example.org%2Fannounce")
        self.assertEqual(identity, "0" * 40)
        self.assertTrue(uri.startswith("magnet:?xt=urn:btih:" + identity))
        self.assertIn("dn=Sample", uri)
        self.assertIn("tr=https%3A%2F%2Ftracker.example.org%2Fannounce", uri)
        with self.assertRaisesRegex(TorrentError, "invalid_magnet"):
            prepare_magnet("magnet:?dn=Sample")

    def test_add_and_remove_use_private_folder_and_keep_files(self):
        identity, source = prepare_torrent(encode_bencode({b"info": fixture_info()}))
        engine = Transmission("fixture")
        stored = {"hash_string": identity, "labels": ["uconnect", "torrent"]}
        with patch.object(engine, "call", side_effect=[
            {"torrents": []}, {}, {}, {"torrent_added": stored}, {}, {"torrents": [stored]}, {},
        ]) as call:
            settings = {**DEFAULT_SETTINGS, "download_subfolder": "Finished", "temporary_subfolder": "Partial",
                        "upload_limit": 120}
            self.assertEqual(engine.add(identity, source, "torrent", settings), "t-" + identity)
            session = call.call_args_list[1].args[1]
            self.assertEqual(session["speed_limit_up"], 120)
            self.assertTrue(session["speed_limit_up_enabled"])
            self.assertEqual(call.call_args_list[2].args[1]["incomplete_dir"], f"/torrent-incomplete/Partial/{identity}")
            self.assertEqual(call.call_args_list[3].args[1]["download_dir"], f"/downloads/Finished/Torrent/{identity}")
            self.assertEqual(call.call_args_list[3].args[1]["metainfo"], source)
            self.assertEqual(call.call_args_list[4].args[1]["incomplete_dir"], "/torrent-incomplete/Partial")
            engine.action(identity, "forget")
            call.assert_called_with("torrent_remove", {"ids": [identity], "delete_local_data": False})

    def test_file_details_report_bytes_and_selection(self):
        identity = "ab" * 20
        engine = Transmission("fixture")
        with patch.object(engine, "call", return_value={"torrents": [{
            "hash_string": identity, "labels": ["uconnect"], "metadata_percent_complete": 1,
            "files": [{"name": "folder/sample.txt", "bytes_completed": 3, "length": 6}],
            "file_stats": [{"wanted": True}],
        }]}):
            self.assertEqual(engine.files(identity), {"metadata_ready": True, "files": [
                {"name": "folder/sample.txt", "received": 3, "total": 6, "wanted": True},
            ]})

    def test_rpc_renews_transmission_session(self):
        with patch("torrent_engine.http.client.HTTPConnection") as connector:
            first = connector.return_value.getresponse.return_value
            first.status = 409
            first.getheader.return_value = "fixture-session"
            second = unittest.mock.Mock(status=200)
            second.read.return_value = json.dumps({"result": {"torrents": []}}).encode()
            connector.return_value.getresponse.side_effect = [first, second]
            self.assertEqual(Transmission("fixture").jobs(), [])
            method, path, body, headers = connector.return_value.request.call_args.args
            self.assertEqual((method, path), ("POST", "/transmission/rpc"))
            self.assertEqual(headers["X-Transmission-Session-Id"], "fixture-session")
            self.assertEqual(json.loads(body)["method"], "torrent_get")
