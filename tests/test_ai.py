"""AI marking: the switch, privacy and bad replies. Uses a local stand-in, not the real service."""
import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from hub import create_app, presets
from hub.core import one, q, run
from hub.public import create_user
from test_journey import Person


@pytest.fixture
def stub(monkeypatch):
    seen, mode = [], {"score": 5}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            prompt = body["messages"][0]["content"][-1]["text"]
            ids = [int(line.split(":")[0][3:]) for line in prompt.splitlines() if line.startswith("id ")]
            answer = {"criteria": [{"id": i, "score": mode["score"], "reason": "ok"} for i in ids], "summary": "Fine", "flags": []}
            reply = json.dumps({"id": "m", "type": "message", "role": "assistant", "model": body["model"],
                                "content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": "end_turn",
                                "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield seen, mode
    server.shutdown()


def test_switch_privacy_and_validation(tmp_path, stub):
    seen, mode = stub
    app = create_app({"DATA": str(tmp_path), "TESTING": True, "SECRET_KEY": "t", "AI_SYNC": True})
    with app.app_context():
        create_user("Admin", "admin@x.org", "password123", is_super=1)
    admin = Person(app).login("admin@x.org")
    admin.post("/programmes/new", {"org": "LSC", "name": "AI test", "preset": "1"})
    with app.app_context():
        aid = run("INSERT INTO applications(programme_id,applicant_name,email,status,created,updated) VALUES(1,'Secret Person','secret@x.org','submitted','t','t')")
        for f in q("SELECT * FROM fields"):
            value = {"Full name": "Secret Person", "Email address": "secret@x.org"}.get(f["label"], "An answer")
            run("INSERT INTO responses VALUES(?,?,?)", aid, f["id"], value)

    mark = lambda: admin.post(f"/manage/1/applications/{aid}/ai")
    mark()  # off by default
    assert not seen
    admin.post("/manage/1/ai", {"ai": "on"})
    mark()
    sent = json.dumps(seen[0])
    assert "Secret Person" not in sent and "secret@x.org" not in sent and "What problem" in sent
    with app.app_context():
        assert one("SELECT status,total FROM ai_reviews")["total"] == 35
        assert one("SELECT status FROM applications")["status"] == "submitted"  # AI never decides
    assert b"AI suggestion" in admin.get(f"/manage/1/applications/{aid}").data
    assert admin.get("/manage/1/applications?sort=ai").status_code == 200

    mode["score"] = 999
    mark()
    with app.app_context():
        assert one("SELECT status FROM ai_reviews")["status"] == "failed"

    admin.post("/manage/1/ai", {"ai": "off"})
    calls = len(seen)
    mark()
    assert len(seen) == calls
    assert b"AI suggestion" not in admin.get(f"/manage/1/applications/{aid}").data
