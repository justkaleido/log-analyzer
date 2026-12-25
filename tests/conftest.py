import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


@pytest.fixture(autouse=True)
def no_real_ai_calls(monkeypatch, tmp_path):
    """Tests must never spend money, even on a machine with a key or a sign-in."""
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE", "ANALYZER_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")


@pytest.fixture
def fake_claude(monkeypatch):
    """A local web server that stands in for the Anthropic API.

    The real SDK runs against it, so these tests also cover building the
    request and reading the response. They cannot show how good the AI is.
    """

    class Fake:
        requests: list[dict] = []
        status = 200
        stop_reason = "end_turn"
        explanations: list[dict] = []
        raw_text: str | None = None

    fake = Fake()
    fake.requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            fake.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            text = fake.raw_text
            if text is None:
                text = json.dumps({"explanations": fake.explanations})
            body = {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-6",
                "content": [{"type": "text", "text": text}],
                "stop_reason": fake.stop_reason,
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
            if fake.status != 200:
                body = {"type": "error", "error": {"type": "api_error", "message": "fake error"}}
            payload = json.dumps(body).encode()
            self.send_response(fake.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    yield fake
    server.shutdown()
    server.server_close()
