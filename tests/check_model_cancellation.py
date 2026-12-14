"""用本机 HTTP 服务检查改令时的断开、排队和后续回答。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from decision_service import ChatModel, Decisions


class ModelStub(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["messages"][-1]["content"]
        if prompt == "等待响应头":
            return self.wait_for_disconnect()
        if prompt == "服务繁忙":
            self.send_error(429)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if prompt == "等待第一行":
            return self.wait_for_disconnect()

        # 新请求分两次返回同一条选择，只有读完第二段才能解析出动作。
        for part in ('{"choice":"', 'turn"}'):
            chunk = {"choices": [{"delta": {"content": part}}]}
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def wait_for_disconnect(self):
        # 请求正文已读完。服务端不再发送数据，只有客户端主动断开才会收到 EOF。
        self.connection.settimeout(3)
        self.server.waiting.set()
        try:
            if self.connection.recv(1):
                return
        except TimeoutError:
            return
        except ConnectionResetError:
            pass
        self.server.disconnected.set()

    def log_message(self, *args):
        pass


class ModelCancellation(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, NO_PROXY="127.0.0.1", REDFLAG_MODEL_TOKEN="")
        env.start()
        self.addCleanup(env.stop)

        server = ThreadingHTTPServer(("127.0.0.1", 0), ModelStub)
        self.addCleanup(server.server_close)
        self.server = server
        server.waiting = threading.Event()
        server.disconnected = threading.Event()
        threading.Thread(target=server.serve_forever, args=(.05,), daemon=True).start()
        self.addCleanup(server.shutdown)

        endpoint = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
        self.jobs = Decisions(ChatModel(endpoint, "test", True))
        self.addCleanup(self.jobs.close)

    def answer(self, key):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            result = self.jobs.result(key)
            if result["status"] != "pending":
                return result
            time.sleep(.01)
        self.fail("下一条请求仍未完成")

    def check_cancel(self, prompt):
        old = ("replies", self.jobs.start("replies", {"prompt": prompt}))
        self.assertTrue(self.server.waiting.wait(2))

        request = {"prompt": "向右转", "candidates": [{"id": "turn", "description": "右转"}]}
        new = ("decisions", self.jobs.start("decisions", request))
        self.assertTrue(self.jobs.result(new)["queued"])
        self.jobs.discard(old)

        self.assertTrue(self.server.disconnected.wait(1), "取消后旧连接仍在等待模型")
        self.assertEqual(self.answer(new), {"status": "completed", "choice": "turn"})
        with self.assertRaises(KeyError):
            self.jobs.result(old)

    def test_cancel_before_headers(self):
        self.check_cancel("等待响应头")

    def test_cancel_before_first_event(self):
        self.check_cancel("等待第一行")

    def test_provider_error_is_preserved(self):
        job = self.jobs.start("replies", {"prompt": "服务繁忙"})
        self.assertEqual(self.answer(("replies", job)), {"status": "failed", "error": "provider_busy"})

    def test_external_endpoint_keeps_the_configured_opener(self):
        endpoint = "https://example.invalid/v1/chat/completions"
        self.jobs.model.endpoint = endpoint
        reply = BytesIO(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n')
        with patch("decision_service.urlopen", return_value=reply) as send:
            job = self.jobs.start("replies", {"prompt": "测试外部连接"})
            self.assertEqual(self.answer(("replies", job)), {"status": "completed", "text": "ok"})
            self.assertEqual(send.call_args.args[0].full_url, endpoint)


if __name__ == "__main__":
    unittest.main()
