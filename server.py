from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from contextlib import closing
from dataclasses import dataclass, field
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


CONFIG_FILE = Path("ai-answerer.config.json")
DEFAULT_SYSTEM_PROMPT_FILE = Path("prompts/default-system-prompt.md")
DEEPSEEK_ENDPOINT = "https://api.deepseek.com/chat/completions"
DEEPSEEK_MODEL = "deepseek-flash"
OCS_TOKEN_HEADER = "X-OCS-Token"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


DEFAULT_SYSTEM_PROMPT = """你是一个严谨的网课答题助手。只输出最终答案，不要解释。

输出规则：
1. 单选题只输出一个选项字母，例如 A。
2. 多选题输出多个选项字母，并用 # 分隔，例如 A#C。
3. 判断题只输出 正确 或 错误。
4. 填空题直接输出填空内容。
5. 不要输出题型、解析、标点装饰、Markdown、代码块或多余文字。
6. 缺图、图片无法辨认或信息不足时，只输出 [[NO_ANSWER]]，禁止猜测。
"""


DEFAULT_CONFIG: dict[str, Any] = {
    "host": "127.0.0.1",
    "port": 8765,
    "cache_path": "answers.sqlite3",
    "cache_ttl_seconds": 30 * 24 * 60 * 60,
    "cors_allow_origin": "*",
    "ai": {
        "endpoint": DEEPSEEK_ENDPOINT,
        "api_key": "",
        "model": DEEPSEEK_MODEL,
        "thinking": False,
        "timeout_seconds": 90,
        "response_path": "choices.0.message.content",
        "system_prompt_file": str(DEFAULT_SYSTEM_PROMPT_FILE),
        "system_prompt": DEFAULT_SYSTEM_PROMPT,
        "temperature": 0,
    },
}


NO_ANSWER = "[[NO_ANSWER]]"
ANSWER_CONTRACT = (
    "图片按消息中的顺序对应 [图片1]、[图片2] 等占位符。"
    "若图片缺失、无法辨认或题目信息不足以确定答案，只输出 "
    f"{NO_ANSWER}，禁止猜测；否则只输出最终答案。"
)
IMAGE_REFERENCE = re.compile(
    r"<img\b|data:image/|https?://[^\s<>\"']+\.(?:png|jpe?g|gif|bmp|webp|svg)\b",
    re.IGNORECASE,
)
IMAGE_PLACEHOLDER = re.compile(r"\[图片(\d+)\]")
FIGURE_REFERENCE = re.compile(
    r"如(?:下)?图|见图|下图|上图|图中|图示|图所示|看图|附图|"
    r"(?:根据|观察|参照|结合).{0,12}(?:图片|图像)"
)


class NoAnswer(Exception):
    """The question cannot be answered safely; return no answer to OCS."""


class AnswerError(RuntimeError):
    """Only fixed diagnostics, never provider bodies, URLs or exception text."""

    def __init__(self, category: str, status: int, message: str):
        super().__init__(message)
        self.category = category
        self.status = status


@dataclass
class RequestStats:
    day: str = field(default_factory=lambda: time.strftime("%Y-%m-%d"))
    called: bool = False
    status: int | None = None
    tokens: int = 0


def provider_http_error(status: int, images: bool) -> AnswerError:
    if status in (401, 403):
        message = "鉴权失败，请检查该服务的 API 密钥和权限。"
    elif status == 402:
        message = "余额不足，请检查服务账户。"
    elif status == 429:
        message = "请求被限流，请降低搜题并发数或稍后重试。"
    elif status == 404:
        message = "未找到接口或模型，请检查接口地址和模型 ID。"
    elif status in (400, 415, 422) and images:
        message = "服务拒绝了图片请求，请确认此模型和端点接受 Base64 图片。"
    elif status in (400, 415, 422):
        message = "服务拒绝了请求，请检查模型 ID 和 Chat Completions 兼容性。"
    elif 300 <= status < 400:
        message = "接口发生跳转，请填写最终的接口地址。"
    elif status in (408, 504):
        message = "上游请求超时，请稍后重试或切换更快的模型。"
    else:
        message = "服务暂时不可用，请检查服务状态或稍后重试。"
    local_status = {408: 504, 429: 429, 503: 503, 504: 504}.get(status, 502)
    return AnswerError("provider_http", local_status, f"AI 接口 HTTP {status}：{message}")


def thinking_type(ai: dict[str, Any]) -> str | None:
    if (ai.get("endpoint"), ai.get("model")) == (DEEPSEEK_ENDPOINT, DEEPSEEK_MODEL):
        return "enabled" if ai.get("thinking") is True else "disabled"
    return None


class NoProviderRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


PROVIDER_OPENER = urllib.request.build_opener(NoProviderRedirects())
DIRECT_PROVIDER_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoProviderRedirects())


@dataclass(frozen=True)
class Question:
    title: str
    question_type: str = ""
    options: str = ""
    images: tuple[str, ...] = ()
    suggestion_title: str = ""
    suggestion_options: str = ""


def parse_question(payload: dict[str, Any], *, text_only: bool = False) -> Question:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    images = payload.get("images", [])
    if not isinstance(images, list):
        raise NoAnswer("图片字段必须是数组，请更新 OCS 题库配置")
    question = Question(
        title=str(payload.get("title") or "").strip(),
        question_type=str(payload.get("type") or payload.get("question_type") or "").strip(),
        options=str(payload.get("options") or "").strip(),
        images=tuple(images),
        suggestion_title=str(payload.get("suggestion_title") or "").strip(),
        suggestion_options=str(payload.get("suggestion_options") or "").strip(),
    )
    if not question.title:
        raise ValueError("Missing title")
    if text_only and images:
        raise NoAnswer("当前仅答文字题，已跳过图片题")
    for image in question.images:
        if not isinstance(image, str):
            raise NoAnswer("图片数据无效，已跳过本题")
        match = re.fullmatch(
            r"data:image/(?:png|jpe?g|gif|webp);base64,([A-Za-z0-9+/=\r\n]+)",
            image,
            re.IGNORECASE,
        )
        if not match:
            raise NoAnswer("图片必须是 PNG、JPEG、GIF 或 WebP 的 Base64 数据")
        try:
            data = base64.b64decode(match[1].replace("\r", "").replace("\n", ""), validate=True)
        except (ValueError, binascii.Error) as exc:
            raise NoAnswer("图片 Base64 数据损坏，已跳过本题") from exc
        if not (
            data.startswith(b"\x89PNG\r\n\x1a\n")
            or data.startswith(b"\xff\xd8\xff")
            or data.startswith((b"GIF87a", b"GIF89a"))
            or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
        ):
            raise NoAnswer("图片格式无法识别，已跳过本题")
    text = "\n".join((
        question.suggestion_title or question.title,
        question.suggestion_options or question.options,
    ))
    if IMAGE_REFERENCE.search(text):
        raise NoAnswer("题目图片未完整传入，请开启图片题优化并更新题库配置")
    for index in IMAGE_PLACEHOLDER.findall(text):
        if not 1 <= int(index) <= len(question.images):
            raise NoAnswer("题目引用的图片缺失，已跳过本题")
    if not question.images and (
        IMAGE_REFERENCE.search(question.title + "\n" + question.options)
        or FIGURE_REFERENCE.search(text)
    ):
        raise NoAnswer("题目需要图片但未收到图片，已跳过本题")
    if question.images and re.search(r"https?://", text, re.IGNORECASE):
        raise NoAnswer("图片题仍含未转换的链接，无法确认图片完整，已跳过本题")
    return question


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(config_path: Path = CONFIG_FILE) -> dict[str, Any]:
    config = DEFAULT_CONFIG
    if config_path.exists():
        config = deep_merge(config, json.loads(config_path.read_text(encoding="utf-8")))

    env_map = {
        "AI_ANSWERER_HOST": ("host",),
        "AI_ANSWERER_PORT": ("port",),
        "AI_ANSWERER_CACHE_PATH": ("cache_path",),
        "AI_ENDPOINT": ("ai", "endpoint"),
        "AI_API_KEY": ("ai", "api_key"),
        "AI_MODEL": ("ai", "model"),
    }
    config = json.loads(json.dumps(config))
    for env_name, path in env_map.items():
        value = os.getenv(env_name)
        if value is None:
            continue
        target = config
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = int(value) if path[-1] == "port" else value
    prompt_file = config.get("ai", {}).get("system_prompt_file")
    if prompt_file:
        prompt_path = Path(prompt_file)
        if not prompt_path.is_absolute():
            prompt_path = config_path.parent / prompt_path
        if prompt_path.exists():
            config["ai"]["system_prompt"] = prompt_path.read_text(encoding="utf-8").strip()
    return config


TITLE_LIMIT = 512
ANSWER_LIMIT = 768
MAX_SQLITE_INT = 2**63 - 1


def preview(text: str, limit: int) -> str:
    # Bound even the worst-case escaped JSON for 100 rows, and omit inline images.
    visible = text[:limit]
    image = re.search(r"data:image/|<img\b", visible, re.IGNORECASE)
    if image:
        return visible[:image.start()] + "[图片]"
    return visible + "…" if len(text) > limit else visible


class AnswerCache:
    def __init__(
        self, db_path: str | Path, ttl_seconds: int, provider: tuple[str, ...] = ("", ""),
    ):
        self.db_path = Path(db_path)
        self.ttl_seconds = ttl_seconds
        self.provider = provider
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_db(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS answers (
                    cache_key TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    question_type TEXT NOT NULL,
                    options TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
                """
            )
            conn.executescript("""
                CREATE INDEX IF NOT EXISTS answers_by_time ON answers(updated_at);
                CREATE TABLE IF NOT EXISTS daily_usage (
                    day TEXT PRIMARY KEY,
                    requests INTEGER NOT NULL,
                    hits INTEGER NOT NULL,
                    calls INTEGER NOT NULL,
                    tokens INTEGER NOT NULL
                );
                -- Polling the desktop status should not recount a large cache.
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS cache_size (total INTEGER NOT NULL);
                INSERT INTO cache_size SELECT (SELECT count(*) FROM answers)
                    WHERE NOT EXISTS (SELECT 1 FROM cache_size);
                CREATE TRIGGER IF NOT EXISTS answers_insert AFTER INSERT ON answers
                BEGIN UPDATE cache_size SET total = total + 1; END;
                CREATE TRIGGER IF NOT EXISTS answers_delete AFTER DELETE ON answers
                BEGIN UPDATE cache_size SET total = total - 1; END;
                COMMIT;
            """)

    @staticmethod
    def _record(conn: sqlite3.Connection, source: str, usage: RequestStats) -> None:
        conn.execute("""
            INSERT INTO daily_usage VALUES (?, 1, ?, ?, ?)
            ON CONFLICT(day) DO UPDATE SET
                requests = requests + 1,
                hits = hits + excluded.hits,
                calls = calls + excluded.calls,
                tokens = min(?, tokens + excluded.tokens)
        """, (usage.day, source == "cache", usage.called, usage.tokens, MAX_SQLITE_INT))

    def record(self, source: str, usage: RequestStats) -> None:
        with closing(self._connect()) as conn:
            self._record(conn, source, usage)
            conn.commit()

    def stats(self) -> dict[str, int]:
        with closing(self._connect()) as conn:
            total, requests, hits, calls, tokens = conn.execute("""
                SELECT total, requests, hits, calls, tokens
                FROM cache_size LEFT JOIN daily_usage ON day = ?
            """, (time.strftime("%Y-%m-%d"),)).fetchone()
        return {
            "cache_count": total, "today_requests": requests or 0, "today_hits": hits or 0,
            "today_calls": calls or 0, "today_tokens": tokens or 0,
        }

    def page(self, offset: int, query: str) -> dict[str, Any]:
        if type(offset) is not int or not 0 <= offset <= MAX_SQLITE_INT or not isinstance(query, str):
            raise ValueError("缓存查询参数无效。")
        where = " WHERE instr(lower(title), lower(?)) OR instr(lower(answer), lower(?))" if query else ""
        params = (query, query) if query else ()
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            total = conn.execute(
                "SELECT count(*) FROM answers" + where if query else "SELECT total FROM cache_size", params,
            ).fetchone()[0]
            rows = conn.execute(
                "SELECT cache_key, updated_at, substr(title, 1, ?), substr(answer, 1, ?) FROM answers"
                + where + " ORDER BY updated_at DESC, rowid DESC LIMIT 30 OFFSET ?",
                (TITLE_LIMIT + 1, ANSWER_LIMIT + 1, *params, offset),
            )
            return {"total": total, "rows": [
                {"key": key, "at": at, "title": preview(title, TITLE_LIMIT), "answer": preview(answer, ANSWER_LIMIT)}
                for key, at, title, answer in rows
            ]}

    def delete(self, key: str) -> None:
        if not isinstance(key, str) or not key:
            raise ValueError("请选择要删除的缓存记录。")
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM answers WHERE cache_key = ?", (key,))
            conn.commit()

    def clear(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM answers")
            conn.commit()

    @staticmethod
    def key_for(question: Question, provider: tuple[str, ...] = ("", "")) -> str:
        normalized = json.dumps(
            {
                "version": 3,
                "provider": provider,
                "title": " ".join(question.title.split()),
                "type": question.question_type.strip().lower(),
                "options": "\n".join(line.strip() for line in question.options.splitlines() if line.strip()),
                "suggestion_title": " ".join(question.suggestion_title.split()),
                "suggestion_options": question.suggestion_options.strip(),
                "images": [
                    hashlib.sha256(image.encode("utf-8")).hexdigest()
                    for image in question.images
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def get(self, question: Question) -> str | None:
        cache_key = self.key_for(question, self.provider)
        cutoff = int(time.time()) - self.ttl_seconds if self.ttl_seconds > 0 else 0
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT answer, updated_at FROM answers WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if not row:
            return None
        answer, updated_at = row
        if self.ttl_seconds > 0 and updated_at < cutoff:
            return None
        return str(answer)

    def set(self, question: Question, answer: str, usage: RequestStats | None = None) -> None:
        now = int(time.time())
        cache_key = self.key_for(question, self.provider)
        with closing(self._connect()) as conn:
            conn.execute(
                """
                INSERT INTO answers(cache_key, title, question_type, options, answer, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    answer = excluded.answer,
                    updated_at = excluded.updated_at
                """,
                (cache_key, question.title, question.question_type, question.options, answer, now, now),
            )
            if usage is not None:
                # Save a successful answer and its usage in a single transaction.
                self._record(conn, "ai", usage)
            conn.commit()


def build_user_prompt(question: Question) -> str:
    parts = [f"题目：{(question.suggestion_title or question.title).strip()}"]
    if question.question_type:
        parts.append(f"题型：{question.question_type.strip()}")
    options = question.suggestion_options or question.options
    if options:
        parts.append(f"选项：\n{options.strip()}")
    parts.append(f"请只返回最终答案；信息不足或无法看清图片时只返回 {NO_ANSWER}。")
    return "\n\n".join(parts)


def read_path(data: Any, path: str) -> Any:
    current = data
    for part in path.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(path)
    return current


def ask_ai(
    question: Question, config: dict[str, Any], usage: RequestStats | None = None,
) -> str | None:
    if usage is None:
        usage = RequestStats()
    ai_config = config["ai"]
    api_key = ai_config.get("api_key")
    if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]+", api_key):
        raise AnswerError("config", 500, "请在本地配置中填写有效的 AI API 密钥。")
    try:
        endpoint = ai_config["endpoint"]
        url = urllib.parse.urlsplit(endpoint)
        _ = url.port
        timeout = int(ai_config.get("timeout_seconds", DEFAULT_CONFIG["ai"]["timeout_seconds"]))
        path = ai_config.get("response_path", DEFAULT_CONFIG["ai"]["response_path"])
        if (
            url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or not endpoint.isascii() or any(c.isspace() for c in endpoint)
            or not isinstance(ai_config["model"], str) or not ai_config["model"].strip()
            or not isinstance(ai_config["system_prompt"], str)
            or timeout <= 0 or not isinstance(path, str) or not path.strip()
        ):
            raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise AnswerError("config", 500, "请检查本地 AI 接口地址、模型、超时和响应路径配置。") from exc

    content: str | list[dict[str, Any]] = build_user_prompt(question)
    if question.images:
        content = [{"type": "text", "text": content}]
        for index, image in enumerate(question.images, 1):
            content.append({"type": "text", "text": f"[图片{index}]"})
            content.append({"type": "image_url", "image_url": {"url": image}})

    payload = {
        "model": ai_config["model"],
        "messages": [
            {"role": "system", "content": ai_config["system_prompt"] + "\n\n" + ANSWER_CONTRACT},
            {"role": "user", "content": content},
        ],
        "temperature": ai_config.get("temperature", 0),
    }
    mode = thinking_type(ai_config)
    if mode is not None:
        payload["thinking"] = {"type": mode}
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    # A loopback provider must not send its requests or credentials through a system proxy.
    opener = DIRECT_PROVIDER_OPENER if url.hostname in LOOPBACK_HOSTS else PROVIDER_OPENER

    # After a disconnect the provider may already have billed this request. Never replay it here.
    usage.called = True
    try:
        with opener.open(request, timeout=timeout) as response:
            usage.status = response.status
            response_bytes = response.read()
    except urllib.error.HTTPError as exc:
        usage.status = exc.code
        exc.close()
        raise provider_http_error(exc.code, bool(question.images)) from exc
    except (OSError, HTTPException) as exc:
        reason = exc
        while isinstance(reason, urllib.error.URLError):
            reason = reason.reason
        if isinstance(reason, TimeoutError):
            raise AnswerError(
                "timeout", 504, f"等待 AI 接口超时（{timeout} 秒），请检查网络、关闭深度思考或切换更快的模型。",
            ) from exc
        raise AnswerError("network", 502, "AI 接口连接失败或中断，请检查网络和接口地址。") from exc
    except (ValueError, OverflowError) as exc:
        raise AnswerError("config", 500, "请检查本地 AI 接口地址和超时配置。") from exc

    try:
        parsed = json.loads(response_bytes)
        reported = parsed.get("usage") if isinstance(parsed, dict) else None
        if isinstance(reported, dict):
            tokens = reported.get("total_tokens")
            if type(tokens) is int and 0 <= tokens <= MAX_SQLITE_INT:
                usage.tokens = tokens
        answer = read_path(parsed, path)
    except (ValueError, KeyError, IndexError, RecursionError) as exc:
        raise AnswerError("provider_response", 502, "AI 响应格式无效，请检查接口兼容性和响应路径。") from exc
    if answer is None:
        return None
    if not isinstance(answer, str) or re.search(r"[\ud800-\udfff]", answer):
        raise AnswerError("provider_response", 502, "AI 返回的答案不是有效文本，请检查模型和响应路径。")
    answer = answer.strip()
    if not answer or NO_ANSWER in answer:
        return None
    return answer


class AnswererServer(ThreadingHTTPServer):
    def __init__(
        self, server_address: tuple[str, int], config: dict[str, Any], *, ocs_token: str = "",
    ):
        self.ocs_token = ocs_token
        self.ocs_received = False
        self._activity_lock = threading.Lock()
        self._history: deque[dict[str, Any]] = deque(maxlen=100)
        self._last_error = ""
        self.apply_config(config)
        super().__init__(server_address, AnswererHandler)

    def apply_config(self, config: dict[str, Any]) -> None:
        ai = config["ai"]
        provider = (ai.get("endpoint", ""), ai.get("model", ""))
        mode = thinking_type(ai)
        if mode is not None:
            provider += (mode,)
        cache = AnswerCache(config["cache_path"], int(config.get("cache_ttl_seconds", 0)), provider)
        # Publish the cache and provider together; in-flight requests keep their original pair.
        self.settings = (config, cache)

    @property
    def cache(self) -> AnswerCache:
        return self.settings[1]

    def remember(self, title: str, answer: str, source: str, elapsed_ms: int) -> None:
        with self._activity_lock:
            self._history.appendleft({
                "at": int(time.time()), "title": preview(title, TITLE_LIMIT),
                "answer": preview(answer, ANSWER_LIMIT), "source": source, "elapsed_ms": elapsed_ms,
            })
            if source == "error":
                self._last_error = answer

    def history(self) -> list[dict[str, Any]]:
        with self._activity_lock:
            return list(self._history)

    def activity(self) -> dict[str, Any]:
        stats = self.cache.stats()
        with self._activity_lock:
            stats["last_at"] = self._history[0]["at"] if self._history else 0
            return {**stats, "last_error": self._last_error}

    def handle_error(self, request: Any, client_address: Any) -> None:
        # socketserver's default traceback may include a raw request or provider URL.
        category = "client_disconnect" if isinstance(sys.exc_info()[1], OSError) else "internal"
        print(f"category={category}", file=sys.stderr)


class AnswererHandler(BaseHTTPRequestHandler):
    server: AnswererServer

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        # Never log self.requestline: GET queries contain question text.
        print(f"[{self.log_date_time_string()}] HTTP {code}", file=sys.stderr)

    def log_error(self, fmt: str, *args: Any) -> None:
        print(f"[{self.log_date_time_string()}] category=http_protocol", file=sys.stderr)

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", self.server.settings[0].get("cors_allow_origin", "*"))
        self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", f"Content-Type, Authorization, {OCS_TOKEN_HEADER}")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.end_headers()

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        status = 200 if parsed.path in {"", "/", "/health", "/answer", "/search"} else 404
        self.send_response(status)
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in {"", "/"}:
            self.write_json(
                {
                    "ok": True,
                    "service": "OCS AI Answerer API",
                    "answer_endpoint": "/answer",
                }
            )
            return
        if parsed.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if parsed.path == "/health":
            self.write_json({"ok": True})
            return
        if parsed.path not in {"/answer", "/search"}:
            self.write_json({"code": 0, "msg": "Not found"}, status=404)
            return
        if not self.authorize_ocs():
            return
        query = urllib.parse.parse_qs(parsed.query)
        self.handle_answer(
            {
                "title": first(query.get("title")),
                "type": first(query.get("type")),
                "options": first(query.get("options")),
            }
        )

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in {"/answer", "/search"}:
            self.write_json({"code": 0, "msg": "Not found"}, status=404)
            return
        if not self.authorize_ocs():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 0:
                raise ValueError
            raw_body = self.rfile.read(length).decode("utf-8") if length else "{}"
            try:
                payload = json.loads(raw_body)
            except json.JSONDecodeError:
                payload = dict(urllib.parse.parse_qsl(raw_body))
        except (ValueError, RecursionError):
            payload = None
        self.handle_answer(payload)

    def authorize_ocs(self) -> bool:
        token = self.server.ocs_token
        if not token:
            return True
        supplied = self.headers.get(OCS_TOKEN_HEADER, "").encode("latin-1")
        if not hmac.compare_digest(supplied, token.encode("ascii")):
            self.write_json({"code": 0, "msg": "请从桌面应用重新复制并保存 OCS 题库配置"}, status=403)
            return False
        self.server.ocs_received = True
        return True

    def handle_answer(self, payload: Any) -> None:
        started = time.monotonic()
        config, cache = self.server.settings
        usage = RequestStats()
        title = payload.get("title") if isinstance(payload, dict) else None
        title = title if isinstance(title, str) else ""
        status, source, category = 200, "error", ""
        try:
            question = parse_question(payload, text_only=config.get("text_only", False))
            title = question.suggestion_title or question.title
            answer = cache.get(question)
            if answer is not None:
                source = "cache"
            else:
                answer = ask_ai(question, config, usage)
                if answer is None:
                    raise NoAnswer("AI 无法确定答案或无法辨认图片，已跳过本题")
                cache.set(question, answer, usage)
                source = "ai"
        except NoAnswer as exc:
            source, answer = "skipped", str(exc)
        except AnswerError as exc:
            status, category, answer = exc.status, exc.category, str(exc)
        except ValueError:
            status, category, answer = 400, "request", "请检查请求格式并提供有效的题目。"
        except sqlite3.Error:
            status, category, answer = 500, "cache", "读写本地缓存失败，请检查数据目录权限和磁盘空间。"

        try:
            if source != "ai":
                cache.record(source, usage)
        except sqlite3.Error:
            if source != "error":
                source, status, category = "error", 500, "cache"
                answer = "写入本地统计失败，请检查数据目录权限和磁盘空间。"
        elapsed_ms = int((time.monotonic() - started) * 1000)
        self.server.remember(title, answer, source, elapsed_ms)
        if source == "error":
            print(
                f"[{self.log_date_time_string()}] category={category} elapsed_ms={elapsed_ms} "
                f"status={status} upstream_status={usage.status or '-'}", file=sys.stderr,
            )
        if source in ("ai", "cache"):
            self.write_json({
                "code": 1, "question": question.title, "answer": answer,
                "source": source, "cached": source == "cache",
            })
        else:
            self.write_json({"code": 0, "msg": answer}, status=status)

    def write_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def first(values: list[str] | None) -> str:
    return values[0] if values else ""


def main() -> None:
    parser = argparse.ArgumentParser(description="OCS AI Answerer API")
    parser.add_argument("--config", default=str(CONFIG_FILE), help="Path to config JSON file.")
    args = parser.parse_args()

    config = load_config(Path(args.config))
    host = str(config["host"])
    port = int(config["port"])
    server = AnswererServer((host, port), config)
    print(f"OCS AI Answerer API listening on http://{host}:{port}")
    print(f"Answer endpoint: http://{host}:{port}/answer")
    server.serve_forever()


if __name__ == "__main__":
    main()
