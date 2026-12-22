from __future__ import annotations

import base64
import errno
import json
import os
import re
import socket
import sqlite3
import struct
import sys
import threading
import urllib.parse
import zlib
from pathlib import Path
from typing import Any

from server import (
    DEFAULT_CONFIG,
    DEFAULT_SYSTEM_PROMPT_FILE,
    LOOPBACK_HOSTS,
    OCS_TOKEN_HEADER,
    AnswerError,
    AnswererServer,
    ask_ai,
    deep_merge,
    parse_question,
)

APP_DIR = Path(__file__).resolve().parent


class DesktopHTTPServer(AnswererServer):
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def check_endpoint(endpoint: str) -> None:
    try:
        url = urllib.parse.urlsplit(endpoint)
        _ = url.port
        valid = (
            url.hostname
            and url.username is None
            and not url.fragment
            and not any(c.isspace() or c == "\\" for c in endpoint)
            and (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in LOOPBACK_HOSTS)
            )
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("请输入完整的 HTTPS 接口地址；只有本机服务可使用 HTTP。")


def make_config(request: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    key = request.get("key", "").strip()
    if not re.fullmatch(r"[!-~]+", key):
        raise ValueError("请填写所选服务的 API 密钥，密钥不能包含空格。")
    ai = {
        "api_key": key,
        "thinking": request.get("thinking") is True,
        "system_prompt": (APP_DIR / DEFAULT_SYSTEM_PROMPT_FILE).read_text(encoding="utf-8").strip(),
    }
    if request.get("custom"):
        endpoint = request.get("endpoint", "").strip()
        model = request.get("model", "").strip()
        check_endpoint(endpoint)
        if not model:
            raise ValueError("请输入自定义服务的模型 ID。")
        ai.update(endpoint=endpoint, model=model)
    return deep_merge(DEFAULT_CONFIG, {
        "ai": ai,
        "cache_path": str(data_dir / "answers.sqlite3"),
        "text_only": request.get("text_only") is True,
    })


def sample_image() -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    red_row = b"\x00" + b"\xff\x00\x00" * 128
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 128, 128, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(red_row * 128))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def check_answer(payload: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    try:
        answer = ask_ai(parse_question(payload), config)
    except AnswerError as exc:
        message = str(exc)
    else:
        if answer == "B":
            return {"ok": True, "message": "通过：模型正确回答了示例题。"}
        message = "模型未给出预期答案，请确认模型可用且能按题型返回选项。"
    return {"ok": False, "message": message}


def test_provider(config: dict[str, Any]) -> dict[str, Any]:
    config = deep_merge(config, {"ai": {"timeout_seconds": 25}})
    text = check_answer({"title": "1 + 1 = 多少？", "type": "single", "options": "A. 1\nB. 2"}, config)
    if text["ok"]:
        image = check_answer({
            "title": "下图的正方形是什么颜色？",
            "suggestion_title": "[图片1] 中的正方形是什么颜色？",
            "type": "single",
            "options": "A. 蓝色\nB. 红色\nC. 绿色\nD. 黄色",
            "images": [sample_image()],
        }, config)
    else:
        image = {"ok": False, "message": "未测试，请先解决文字题测试中的问题。"}
    return {"ok": True, "text": text, "image": image}


class DesktopService:
    def __init__(self, data_dir: Path, port: int = DEFAULT_CONFIG["port"]):
        self.data_dir = data_dir
        self.port = port
        self.server: DesktopHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def status(self) -> dict[str, Any]:
        if self.server is None:
            return {"ok": True, "running": False, "ocs_received": False}
        return {
            "ok": True, "running": True, "ocs_received": self.server.ocs_received,
            "port": self.server.server_port,
            **self.server.activity(),
        }

    def start(self, config: dict[str, Any], token: str, port: int | None = None) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-fA-F]{32,128}", token):
            raise ValueError("本机连接凭据无效，请重新启动桌面应用。")
        if self.server is not None:
            if self.server.ocs_token != token:
                raise ValueError("请先停止服务，再更换本机连接凭据。")
            self.server.apply_config(config)
            return self.status()

        if port is not None and (type(port) is not int or not 0 <= port <= 65535):
            raise ValueError("本机服务端口无效。")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # Only the first setup (port 0) may pick a new port. Existing OCS clients have a saved URL.
        preferred = port or self.port
        try:
            server = DesktopHTTPServer((DEFAULT_CONFIG["host"], preferred), config, ocs_token=token)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, errno.EACCES) and getattr(exc, "winerror", None) not in (10013, 10048):
                raise
            if port != 0:
                raise ValueError(f"本机端口 {preferred} 已被占用，请先关闭旧题库服务，再重试。") from exc
            server = DesktopHTTPServer((DEFAULT_CONFIG["host"], 0), config, ocs_token=token)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        thread.start()
        self.server, self.thread = server, thread
        return self.status()

    def stop(self) -> dict[str, Any]:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.server = self.thread = None
        return self.status()

    def running_server(self) -> DesktopHTTPServer:
        if self.server is None:
            raise ValueError("请先启动本地服务。")
        return self.server

    def export(self) -> dict[str, Any]:
        server = self.running_server()
        entries = json.loads((APP_DIR / "ocs-answerer.example.json").read_text(encoding="utf-8"))
        base_url = f"http://{DEFAULT_CONFIG['host']}:{server.server_port}"
        for entry in entries:
            entry.update(url=f"{base_url}/answer", homepage=f"{base_url}/health")
            entry.setdefault("headers", {})[OCS_TOKEN_HEADER] = server.ocs_token
        return {"ok": True, "content": json.dumps(entries, ensure_ascii=False, indent=2)}

    def dispatch(self, request: dict[str, Any]) -> dict[str, Any]:
        action = request.get("action")
        if action == "status":
            return self.status()
        if action == "stop":
            return self.stop()
        if action == "export":
            return self.export()
        if action == "history":
            return {"ok": True, "rows": self.running_server().history()}
        if action == "cache":
            page = self.running_server().cache.page(request.get("offset", 0), request.get("query", ""))
            return {"ok": True, **page}
        if action == "delete_cache":
            self.running_server().cache.delete(request.get("key", ""))
            return {"ok": True}
        if action == "clear_cache":
            self.running_server().cache.clear()
            return {"ok": True}
        if action == "test":
            return test_provider(make_config(request, self.data_dir))
        if action == "start":
            return self.start(make_config(request, self.data_dir), request.get("token", ""), request.get("port"))
        raise ValueError("不支持此桌面操作。")


def main() -> None:
    service = DesktopService(Path(sys.argv[1]))
    try:
        for line in sys.stdin:
            try:
                response = service.dispatch(json.loads(line))
            except ValueError as exc:
                response = {"ok": False, "error": str(exc)}
            except (OSError, sqlite3.Error):
                response = {"ok": False, "error": "无法读取程序或缓存。请完整解压便携包，并检查本地数据目录权限。"}
            print(json.dumps(response), flush=True)
    finally:
        service.stop()


if __name__ == "__main__":
    main()
