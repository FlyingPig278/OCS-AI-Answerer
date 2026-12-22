import base64
import json
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
import urllib.request
import zlib
from contextlib import ExitStack, closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from server import AnswererServer, DEFAULT_CONFIG, deep_merge


def png_data_url(color):
    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )

    pixels = (b"\x00" + bytes(color) * 32) * 32
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


RED = png_data_url((255, 0, 0))
BLUE = png_data_url((0, 0, 255))


class ImageAnswerTests(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        tmpdir = self.resources.enter_context(tempfile.TemporaryDirectory())
        self.requests = []
        self.answers = []
        requests = self.requests
        answers = self.answers

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                answer = answers.pop(0) if answers else "B"
                body = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        self.start_server(provider)
        config = deep_merge(DEFAULT_CONFIG, {
            "cache_path": str(Path(tmpdir) / "answers.sqlite3"),
            "ai": {
                "endpoint": f"http://127.0.0.1:{provider.server_port}/chat/completions",
                "api_key": "test-key",
                "timeout_seconds": 3,
            },
        })
        self.server = AnswererServer(("127.0.0.1", 0), config)
        self.start_server(self.server)
        self.url = f"http://127.0.0.1:{self.server.server_port}/answer"

    def start_server(self, server):
        self.resources.callback(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.resources.callback(thread.join)
        self.resources.callback(server.shutdown)

    def post(self, payload):
        request = urllib.request.Request(
            self.url, json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.status, 200)
            return json.load(response)

    def picture_question(self):
        return {
            "title": "根据下图选择颜色 https://example.test/question.png",
            "type": "single",
            "options": "A. 红色\nB. 蓝色",
            "suggestion_title": "根据下图选择颜色 [图片1]",
            "images": [BLUE],
        }

    def test_images_and_option_mapping_reach_provider_in_order(self):
        payload = self.picture_question()
        payload.update({
            "options": "A. https://example.test/red.png\nB. https://example.test/blue.png",
            "suggestion_options": "A. [图片2]\nB. [图片1]",
            "images": [BLUE, RED],
        })
        result = self.post(payload)
        self.assertEqual(result["answer"], "B")
        self.assertEqual(result["question"], payload["title"])
        content = self.requests[0]["messages"][1]["content"]
        self.assertIn("根据下图选择颜色 [图片1]", content[0]["text"])
        self.assertIn("A. [图片2]\nB. [图片1]", content[0]["text"])
        self.assertEqual(
            [part["image_url"]["url"] for part in content if part["type"] == "image_url"],
            [BLUE, RED],
        )

    def test_missing_partial_and_invalid_images_never_reach_provider(self):
        cases = [
            {"title": "下图的颜色是什么？"},
            {"title": "选择正确项", "options": "A. https://example.test/a.png\nB. 蓝色"},
            {**self.picture_question(), "images": []},
            {**self.picture_question(), "suggestion_title": "[图片2]"},
            {**self.picture_question(), "suggestion_title": "[图片1] https://example.test/missing.png"},
            {**self.picture_question(), "suggestion_title": "[图片1] https://example.test/image?id=2"},
            {**self.picture_question(), "images": "not-an-array"},
            {**self.picture_question(), "images": [""]},
            {**self.picture_question(), "images": ["data:image/png;base64,aaaaa"]},
            {**self.picture_question(), "images": ["data:image/png;base64,aGVsbG8="]},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                result = self.post(payload)
                self.assertEqual(result["code"], 0)
                self.assertNotIn("answer", result)
        self.assertEqual(self.requests, [])

    def test_same_title_with_changed_or_reordered_images_does_not_reuse_cache(self):
        payload = self.picture_question()
        payload["images"] = [BLUE, RED]
        self.answers.extend(["B", "A"])
        first = self.post(payload)
        changed = {**payload, "images": [RED, BLUE]}
        second = self.post(changed)
        third = self.post(changed)
        self.assertEqual([first["answer"], second["answer"], third["answer"]], ["B", "A", "A"])
        self.assertFalse(second["cached"])
        self.assertTrue(third["cached"])
        self.assertEqual(len(self.requests), 2)
        missing = self.post({**changed, "images": []})
        self.assertEqual(missing["code"], 0)
        self.assertEqual(len(self.requests), 2)

    def test_model_refusal_empty_and_null_answers_are_not_filled_or_cached(self):
        payload = self.picture_question()
        self.answers.extend(["[[NO_ANSWER]]", "", None, "B"])
        for _ in range(3):
            result = self.post(payload)
            self.assertEqual(result["code"], 0)
            self.assertNotIn("answer", result)
        result = self.post(payload)
        self.assertEqual(result["answer"], "B")
        self.assertFalse(result["cached"])
        self.assertTrue(self.post(payload)["cached"])
        self.assertEqual(len(self.requests), 4)

    def test_plain_text_question_about_image_formats_still_works(self):
        result = self.post({"title": "哪种图片格式支持透明？", "options": "A. JPEG\nB. PNG"})
        self.assertEqual(result["answer"], "B")
        self.assertIsInstance(self.requests[0]["messages"][1]["content"], str)

    def test_legacy_guessed_answer_is_not_reused(self):
        import hashlib

        payload = {"title": "1+1=?", "type": "single", "options": "A. 1\nB. 2"}
        old_key = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        with closing(sqlite3.connect(self.server.cache.db_path)) as connection:
            connection.execute(
                "INSERT INTO answers VALUES (?, ?, ?, ?, ?, ?, ?)",
                (old_key, payload["title"], payload["type"], payload["options"], "A", int(time.time()), int(time.time())),
            )
            connection.commit()
        result = self.post(payload)
        self.assertEqual(result["answer"], "B")
        self.assertFalse(result["cached"])
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
