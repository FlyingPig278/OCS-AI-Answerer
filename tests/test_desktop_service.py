import io
import json
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import ExitStack, redirect_stderr
from http.client import IncompleteRead, RemoteDisconnected
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from desktop_service import DesktopService, make_config, sample_image
from server import DEEPSEEK_ENDPOINT, DEEPSEEK_MODEL, OCS_TOKEN_HEADER, Question, parse_question


class DesktopServiceTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.data_dir = Path(resources.enter_context(tempfile.TemporaryDirectory()))
        self.service = DesktopService(self.data_dir, port=0)
        self.requests = []
        self.provider_reply = lambda _: (200, "B")
        test = self

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                test.requests.append((self.path, self.headers['Authorization'], payload))
                status, value = test.provider_reply(payload)
                self.send_response(status)
                if status == 302:
                    self.send_header('Location', value)
                self.end_headers()
                if isinstance(value, bytes):
                    self.wfile.write(value)
                else:
                    self.wfile.write(json.dumps({"choices": [{"message": {"content": value}}]}).encode())

        provider = resources.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Provider))
        thread = threading.Thread(target=provider.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        resources.callback(thread.join)
        resources.callback(provider.shutdown)
        resources.callback(self.service.stop)
        self.settings = {
            "custom": True,
            "endpoint": f"http://127.0.0.1:{provider.server_port}/v1/chat/completions",
            "model": "vision-model",
            "key": "provider-key",
            "token": "a1" * 16,
        }

    def command(self, action, **settings):
        return self.service.dispatch({"action": action, **self.settings, **settings})

    def stop_and_restart(self):
        port = self.service.server.server_port
        self.assertFalse(self.command("stop")["running"])
        self.service.port = port
        return self.command("start")

    def post(self, payload, headers=None):
        url = f"http://127.0.0.1:{self.service.server.server_port}/answer"
        request = urllib.request.Request(
            url, json.dumps(payload).encode(), headers={"Content-Type": "application/json", **(headers or {})},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)

    def answer(self, title="测试题"):
        return self.post({"title": title}, {OCS_TOKEN_HEADER: self.settings["token"]})

    def answer_error(self, expected_status, title="测试题"):
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.answer(title)
        with err.exception as response:
            self.assertEqual(response.code, expected_status)
            result = json.load(response)
            self.assertEqual(result["code"], 0)
            self.assertNotIn("answer", result)
            return result["msg"]

    def test_flash_thinking_and_cache_isolation_only_for_exact_default(self):
        sent = []

        def transport(request, timeout):
            sent.append((json.loads(request.data), timeout))
            response = io.BytesIO(b'{"choices":[{"message":{"content":"B"}}]}')
            response.status = 200
            return response

        with patch("server.PROVIDER_OPENER.open", side_effect=transport):
            self.command("start", custom=False)
            self.assertFalse(self.answer()["cached"])
            self.command("start", custom=False, thinking=True)
            self.assertFalse(self.answer()["cached"])
            self.command("start", custom=False)
            self.assertTrue(self.answer()["cached"])
            self.command("start", endpoint=DEEPSEEK_ENDPOINT, thinking=True)
            self.assertFalse(self.answer()["cached"])

        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[0][0]["thinking"], {"type": "disabled"})
        self.assertEqual(sent[0][1], 90)
        self.assertEqual(sent[1][0]["thinking"], {"type": "enabled"})
        self.assertNotIn("thinking", sent[2][0])
        self.command("start", model=DEEPSEEK_MODEL, thinking=True)
        self.assertFalse(self.answer()["cached"])
        self.assertNotIn("thinking", self.requests[-1][2])

    def test_only_first_setup_can_move_off_an_occupied_port(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as busy:
            self.service.port = busy.server_port
            with self.assertRaisesRegex(ValueError, "已被占用"):
                self.command("start", port=busy.server_port)
            chosen = self.command("start", port=0)["port"]
            self.assertNotEqual(chosen, busy.server_port)
            wrapper = json.loads(self.command("export")["content"])[0]
            self.assertEqual(wrapper["url"], f"http://127.0.0.1:{chosen}/answer")
            self.command("stop")
        self.assertEqual(self.command("start", port=chosen)["port"], chosen)
        self.assertEqual(self.post({"title": "新端口"}, wrapper["headers"])["answer"], "B")

    def test_timeout_and_disconnect_are_not_retried_or_cached(self):
        config = make_config(self.settings, self.data_dir)
        config["ai"]["timeout_seconds"] = 60
        self.service.start(config, self.settings["token"])
        secret = "sensitive-upstream-detail"
        for index, (error, status, category) in enumerate([
            (TimeoutError(secret), 504, "timeout"),
            (urllib.error.URLError(TimeoutError(secret)), 504, "timeout"),
            (RemoteDisconnected(secret), 502, "network"),
            (IncompleteRead(secret.encode()), 502, "network"),
            (urllib.error.URLError(secret), 502, "network"),
        ]):
            title = f"题目 {index}"
            log = io.StringIO()
            with self.subTest(error=error), redirect_stderr(log), patch(
                "server.DIRECT_PROVIDER_OPENER.open", side_effect=error,
            ) as transport:
                message = self.answer_error(status, title)
                self.assertIn("60 秒" if status == 504 else "连接", message)
                self.assertEqual(transport.call_count, 1)
                self.assertEqual(transport.call_args.kwargs["timeout"], 60)
                self.assertIn(f"category={category}", log.getvalue())
                self.assertIn("elapsed_ms=", log.getvalue())
                self.assertNotIn(secret, message + log.getvalue() + str(self.command("history")))
            self.assertFalse(self.answer(title)["cached"])
            self.assertTrue(self.answer(title)["cached"])
        self.assertEqual(len(self.requests), 5)
        self.assertEqual(self.command("status")["today_calls"], 10)

    def test_upstream_status_invalid_response_and_query_are_not_leaked(self):
        endpoint = self.settings["endpoint"] + "?key=secret-query"
        self.command("start", endpoint=endpoint)
        secret = b"secret-provider-body"
        for index, (upstream, local, value) in enumerate([
            (429, 429, secret), (502, 502, secret), (503, 503, secret), (401, 502, secret),
            (200, 502, secret), (200, 502, b'{"error":"secret-provider-body"}'),
            (200, 502, {"text": secret.decode()}),
        ]):
            self.provider_reply = lambda _: (upstream, value)
            log = io.StringIO()
            url = f"http://127.0.0.1:{self.service.server.server_port}/search?title=secret-question"
            request = urllib.request.Request(url, headers={OCS_TOKEN_HEADER: self.settings["token"]})
            with self.subTest(upstream=upstream), redirect_stderr(log):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    urllib.request.urlopen(request, timeout=3)
                with err.exception as response:
                    self.assertEqual(response.code, local)
                    message = json.load(response)["msg"]
                self.assertIn(f"upstream_status={upstream}", log.getvalue())
                self.assertIn(f"HTTP {upstream}" if upstream != 200 else "响应", message)
                self.assertEqual(self.command("status")["last_error"], message)
                for private in ("secret-query", "secret-question", secret.decode(), self.settings["key"], self.settings["token"]):
                    self.assertNotIn(private, message + log.getvalue())
                self.assertEqual(len(self.requests), index + 1)
                self.assertEqual(self.command("status")["cache_count"], 0)

        self.provider_reply = lambda _: (200, "B")
        self.assertFalse(self.answer("secret-question")["cached"])
        self.assertEqual(self.command("history")["rows"][1]["source"], "error")

    def test_local_failures_are_not_reported_as_provider_failures(self):
        config = make_config(self.settings, self.data_dir)
        config["ai"]["api_key"] = ""
        self.service.start(config, self.settings["token"])
        self.assertIn("密钥", self.answer_error(500))
        self.assertEqual(self.command("status")["today_calls"], 0)
        self.command("start")
        for operation in ("get", "set"):
            with patch.object(self.service.server.cache, operation, side_effect=sqlite3.OperationalError("private-path")):
                message = self.answer_error(500)
                self.assertIn("缓存", message)
                self.assertNotIn("private-path", message)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.command("status")["cache_count"], 0)
        self.assertFalse(self.answer()["cached"])

    def test_daily_activity_across_models_restart_and_midnight(self):
        status = self.command("start")
        self.assertEqual(status["last_at"], 0)
        self.assertEqual(status["last_error"], "")
        self.command("test")
        self.assertEqual(self.command("status")["today_requests"], 0)
        self.assertEqual(self.command("history")["rows"], [])

        usage = iter([27, -1, "8", True, 10])

        def respond(_):
            body = {"choices": [{"message": {"content": "B"}}], "usage": {"total_tokens": next(usage)}}
            return 200, json.dumps(body).encode()

        self.provider_reply = respond
        self.answer()
        self.assertTrue(self.answer()["cached"])
        self.assertEqual(self.answer("如图所示")["code"], 0)
        self.command("start", model="another-model")
        for title in ("测试题", "问题二", "问题三", "问题四"):
            self.answer(title)

        rows = self.command("history")["rows"]
        self.assertEqual([row["source"] for row in rows], ["ai"] * 4 + ["skipped", "cache", "ai"])
        self.assertIn("图片", rows[4]["answer"])
        self.assertEqual(rows[0]["title"], "问题四")
        self.assertGreaterEqual(rows[0]["elapsed_ms"], 0)
        self.assertEqual(rows[0]["at"], self.command("status")["last_at"])
        status = self.stop_and_restart()
        self.assertEqual(status["today_requests"], 7)
        self.assertEqual(status["today_hits"], 1)
        self.assertEqual(status["today_calls"], 5)
        self.assertEqual(status["today_tokens"], 37)
        self.assertEqual(status["cache_count"], 5)
        self.assertEqual(status["last_at"], 0)
        self.assertEqual(self.command("history")["rows"], [])
        with patch("server.time.strftime", return_value="2100-01-01"):
            self.assertEqual(self.command("status")["today_requests"], 0)
            self.assertTrue(self.answer()["cached"])
            self.assertEqual(self.command("status")["today_hits"], 1)
        self.assertEqual(self.command("status")["today_requests"], 7)

    def test_cache_search_paging_and_deletion_across_models(self):
        for action in ("cache", "clear_cache", "delete_cache", "history"):
            with self.assertRaisesRegex(ValueError, "启动"):
                self.command(action)
        self.command("start")
        cache = self.service.server.cache
        for i in range(30):
            cache.set(Question(f"问题 {i}"), "A")
        cache.set(Question("问题 29"), "B")
        self.command("start", model="another-model")
        self.answer("问题 29")
        self.answer("100% 正确")
        first = self.command("cache", offset=0, query="")
        second = self.command("cache", offset=30, query="")
        self.assertEqual(first["total"], 32)
        self.assertEqual(len(first["rows"]), 30)
        self.assertEqual([r["title"] for r in second["rows"]], ["问题 1", "问题 0"])
        self.assertEqual(first["rows"][:1], self.command("cache", query="%")["rows"])
        self.assertEqual(self.command("cache", query="问题 29")["total"], 2)
        key = first["rows"][1]["key"]
        self.assertTrue(self.command("delete_cache", key=key)["ok"])
        self.assertEqual(self.command("status")["cache_count"], 31)
        self.assertFalse(self.answer("问题 29")["cached"])
        self.assertTrue(self.command("clear_cache")["ok"])
        self.assertEqual(self.command("cache")["total"], 0)
        self.assertEqual(self.command("status")["cache_count"], 0)
        self.assertEqual(self.command("status")["today_calls"], 3)
        for invalid in ({"offset": -1}, {"offset": True}, {"query": None}):
            with self.assertRaises(ValueError):
                self.command("cache", **invalid)

    def test_history_and_cache_previews_are_bounded_without_inline_image_data(self):
        self.command("start")
        server = self.service.server
        text = "\U00020000" * 10000
        for i in range(102):
            server.remember(f"{i} {text}", text, "ai", 10)
        history = self.command("history")
        self.assertLess(len(json.dumps(history)), 2_000_000)
        self.assertEqual(len(history["rows"]), 100)
        self.assertTrue(history["rows"][-1]["title"].startswith("2 "))
        raw = "图片 " + sample_image()
        self.assertEqual(self.answer(raw)["code"], 0)
        server.cache.set(Question(raw), raw)
        for action in ("history", "cache"):
            self.assertNotIn("base64", str(self.command(action)["rows"][0]))

    def test_default_ignores_stale_custom_address_and_model(self):
        config = make_config({**self.settings, "custom": False}, self.data_dir)
        self.assertEqual(config["ai"]["endpoint"], "https://api.deepseek.com/chat/completions")
        self.assertEqual(config["ai"]["model"], "deepseek-flash")

    def test_custom_endpoint_rejects_remote_plaintext_and_user_info(self):
        for endpoint in ("http://example.test/chat", "https://user@example.test/chat", "https://example.test:bad/chat"):
            with self.subTest(endpoint=endpoint), self.assertRaisesRegex(ValueError, "HTTPS"):
                self.command("test", endpoint=endpoint)
        self.assertFalse(self.requests)

    def test_fresh_sample_checks_bypass_and_do_not_write_cache(self):
        self.command("start")
        cache = self.service.server.cache
        sample = parse_question({"title": "1 + 1 = 多少？", "type": "single", "options": "A. 1\nB. 2"})
        cache.set(sample, "A")

        result = self.command("test")

        self.assertTrue(result["text"]["ok"])
        self.assertTrue(result["image"]["ok"])
        self.assertEqual(len(self.requests), 2)
        text_payload = self.requests[0][2]
        image_payload = self.requests[1][2]
        self.assertIsInstance(text_payload["messages"][1]["content"], str)
        parts = image_payload["messages"][1]["content"]
        self.assertTrue(any(
            part["type"] == "image_url" and part["image_url"]["url"].startswith("data:image/png;base64,iVBOR")
            for part in parts
        ))
        self.assertEqual(cache.get(sample), "A")
        self.assertFalse(self.command("status")["ocs_received"])

    def test_image_rejection_does_not_hide_passed_text_check(self):
        self.provider_reply = lambda payload: (400, "ignored") if isinstance(payload["messages"][1]["content"], list) else (200, "B")
        result = self.command("test")
        self.assertTrue(result["text"]["ok"])
        self.assertFalse(result["image"]["ok"])
        self.assertIn("Base64", result["image"]["message"])

    def test_invalid_key_is_actionable_and_skips_image_check(self):
        self.provider_reply = lambda _: (401, self.settings["key"])
        result = self.command("test")
        self.assertFalse(result["text"]["ok"])
        self.assertIn("密钥", result["text"]["message"])
        self.assertFalse(result["image"]["ok"])
        self.assertIn("未测试", result["image"]["message"])
        self.assertNotIn(self.settings["key"], str(result))
        self.assertEqual(len(self.requests), 1)

    def test_ocs_connection_requires_exported_local_token_and_resets_on_restart(self):
        self.assertFalse(self.command("start")["ocs_received"])
        content = self.command("export")["content"]
        wrapper = json.loads(content)[0]
        self.assertNotIn(self.settings["key"], content)
        with urllib.request.urlopen(wrapper["homepage"], timeout=3) as response:
            self.assertTrue(json.load(response)["ok"])
        payload = {"title": "OCS 搜题测试", "options": "A. 1\nB. 2"}
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.post(payload, headers={OCS_TOKEN_HEADER: "wrong"})
        with err.exception:
            self.assertEqual(err.exception.code, 403)
        self.assertFalse(self.command("status")["ocs_received"])
        self.assertFalse(self.requests)

        self.assertEqual(self.post(payload, wrapper["headers"])["answer"], "B")
        self.assertTrue(self.command("status")["ocs_received"])
        self.assertFalse(self.stop_and_restart()["ocs_received"])
        self.assertEqual(self.command("export")["content"], content)

    def test_cache_is_separate_for_models_and_endpoints(self):
        self.command("start")
        headers = json.loads(self.command("export")["content"])[0]["headers"]
        question = {"title": "模型切换测试"}
        self.assertEqual(self.post(question, headers)["answer"], "B")
        self.assertTrue(self.post(question, headers)["cached"])
        self.provider_reply = lambda _: (200, "A")
        self.command("start", model="second-model")
        self.assertEqual(self.post(question, headers)["answer"], "A")
        self.command("start", endpoint=self.settings["endpoint"] + "/other", key="other-provider-key")
        self.assertFalse(self.post(question, headers)["cached"])
        self.assertEqual(self.requests[-1][1], "Bearer other-provider-key")
        self.command("start")
        self.assertEqual(self.post(question, headers)["answer"], "B")
        self.assertEqual(len(self.requests), 3)

    def test_text_only_mode_skips_images_before_cache_and_provider(self):
        self.command("start")
        headers = json.loads(self.command("export")["content"])[0]["headers"]
        question = {
            "title": "下图是什么颜色？",
            "suggestion_title": "[图片1] 是什么颜色？",
            "images": [sample_image()],
        }
        self.assertEqual(self.post(question, headers)["answer"], "B")

        self.command("start", text_only=True)
        for payload in (question, {**question, "title": "另一张图是什么颜色？"}):
            with self.subTest(title=payload["title"]):
                result = self.post(payload, headers)
                self.assertEqual(result["code"], 0)
                self.assertNotIn("answer", result)
                self.assertIn("仅答文字题", result["msg"])
        self.assertEqual(self.post({"title": "如图所示，颜色是什么？"}, headers)["code"], 0)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.post({"title": "普通文字题"}, headers)["answer"], "B")
        self.assertEqual(len(self.requests), 2)

        self.command("start", text_only=False)
        self.assertTrue(self.post(question, headers)["cached"])
        self.assertEqual(len(self.requests), 2)

    def test_misconfigured_endpoint_does_not_follow_redirects(self):
        self.provider_reply = lambda _: (302, "/other")
        result = self.command("test")
        self.assertFalse(result["text"]["ok"])
        self.assertIn("跳转", result["text"]["message"])
        self.assertEqual(len(self.requests), 1)


if __name__ == "__main__":
    unittest.main()
