# -*- coding: utf-8 -*-
"""本地假的 OpenAI 兼容接口，用来测试翻译流程（流式 + 非流式），不联网。

用法：python tests/mock_llm.py [端口，默认 8765]
然后把设置里的"接口地址"改成 http://127.0.0.1:8765/v1，API Key 随便填。
译文固定为"译："加上原文，按 6 个字符一块流式返回。

设置环境变量 MOCK_REQUIRE_HEADER="X-Relay-Token: abc" 可以模拟"中转站要求额外请求头"：
缺这个请求头就返回 403（此时不再检查 Authorization）。
设置 MOCK_ONLY_V1=1 可以模拟"地址必须带 /v1"：不带就返回 401。
GET /v1/models 返回 MOCK_MODELS（默认 mock-chat,mock-reasoner,mock-blocked）；
请求体里的 model 为 mock-blocked 时返回 400，用来测试失败后自动换下一个模型。
"""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _ClientGone(Exception):
    """客户端关闭了连接（翻译被取消）。"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if not self.path.endswith("/models"):
            self.send_error(404)
            return
        if os.environ.get("MOCK_ONLY_V1") and "/v1/" not in self.path:
            self._json(401, {"error": {"message": "invalid path, use /v1/models"}})
            return
        need = os.environ.get("MOCK_REQUIRE_HEADER", "")
        if need:
            name, _, value = need.partition(":")
            if self.headers.get(name.strip(), "") != value.strip():
                self._json(403, {"error": {"message": "missing or wrong header: %s" % name.strip()}})
                return
        elif not self.headers.get("Authorization", "").startswith("Bearer "):
            self._json(401, {"error": {"message": "Authentication Fails"}})
            return
        names = [m.strip() for m in os.environ.get(
            "MOCK_MODELS", "mock-chat,mock-reasoner,mock-blocked").split(",") if m.strip()]
        self._json(200, {"object": "list",
                         "data": [{"id": m, "object": "model"} for m in names]})

    def do_POST(self):
        if not self.path.endswith("/chat/completions"):
            self.send_error(404)
            return
        if os.environ.get("MOCK_ONLY_V1") and "/v1/" not in self.path:
            self._json(401, {"error": {"message": "invalid path, use /v1/chat/completions"}})
            return
        length = int(self.headers.get("Content-Length", "0"))
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            text = body["messages"][-1]["content"]
        except (ValueError, KeyError, IndexError):
            self._json(400, {"error": {"message": "bad request"}})
            return
        need = os.environ.get("MOCK_REQUIRE_HEADER", "")
        if need:
            name, _, value = need.partition(":")
            if self.headers.get(name.strip(), "") != value.strip():
                self._json(403, {"error": {"message": "missing or wrong header: %s" % name.strip()}})
                return
        elif not self.headers.get("Authorization", "").startswith("Bearer "):
            self._json(401, {"error": {"message": "Authentication Fails"}})
            return
        if body.get("model") == "mock-blocked":
            self._json(400, {"error": {"message": "content-blocked (mock)"}})
            return
        reply = "译：" + text
        if body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                for i in range(0, len(reply), 6):
                    chunk = {"choices": [{"delta": {"content": reply[i:i + 6]}}]}
                    self._chunk("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n")
                    time.sleep(0.03)
                self._chunk("data: [DONE]\n\n")
                self._chunk("")
            except _ClientGone:
                pass
        else:
            self._json(200, {"choices": [{"message": {"role": "assistant", "content": reply}}]})

    def _chunk(self, text):
        data = text.encode("utf-8")
        try:
            self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
            self.wfile.flush()
        except (ConnectionError, OSError):
            raise _ClientGone()

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    """客户端中途断开（比如翻译被取消）是正常情况，不打印一堆报错。"""

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    server = Server(("127.0.0.1", port), Handler)
    print("mock LLM on http://127.0.0.1:%d/v1" % port, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
