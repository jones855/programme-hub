"""Safety rules for a site on the open internet."""
import pathlib, re, smtplib
import pytest
from hub import create_app
from hub.core import make_token, one, q
from hub.public import create_user
from test_journey import Person


@pytest.fixture
def app(tmp_path):
    return create_app({"DATA": str(tmp_path), "TESTING": True, "SECRET_KEY": "t"})


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def starttls(self, context=None): pass
        def login(self, *a): pass
        def send_message(self, m): sent.append(m)

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("SMTP_FROM", "noreply@test.org")
    return sent


def test_headers_and_no_inline_script(app):
    r = app.test_client().get("/login")
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self';" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff" and "no-store" in r.headers["Cache-Control"]
    for page in pathlib.Path("hub/templates").glob("*.html"):
        text = page.read_text()
        assert "onclick=" not in text and not re.search(r"<script(?![^>]*\bsrc=)", text), page.name


def test_bad_requests_are_refused(app):
    anon = Person(app)
    anon.c.get("/login")
    assert anon.post("/login", {"email": "a@b.co", "password": "x" * 300_000}).status_code == 413
    assert app.test_client().post("/login", data={"csrf": "é"}).status_code == 400  # non-ASCII token must not crash
    assert Person(app).get("/files/1").status_code == 302  # not logged in
    assert Person(app).get("/manage/1").status_code == 302


def test_redirects_and_output_escaping(app):
    with app.app_context():
        create_user("Eve", "eve@x.org", "password123")
    r = Person(app).post("/login?next=//evil.example", {"email": "eve@x.org", "password": "password123"})
    assert r.status_code == 302 and "evil" not in r.headers["Location"]
    p = Person(app)
    p.post("/register", {"name": "<img src=x onerror=alert(1)>", "email": "x@x.org", "password": "password123"})
    page = p.get("/").data
    assert b"<img src=x" not in page and b"&lt;img" in page


def test_login_is_throttled(app):
    with app.app_context():
        create_user("Bo", "bo@x.org", "password123")
    p = Person(app)
    for _ in range(9):
        r = p.post("/login", {"email": "bo@x.org", "password": "wrong-password"}, follow_redirects=True)
    assert b"Too many attempts" in r.data
    assert b"Too many attempts" in p.post("/login", {"email": "bo@x.org", "password": "password123"}).data


def test_reset_ends_old_sessions_and_tokens_are_hashed(app):
    with app.app_context():
        uid = create_user("Al", "al@x.org", "password123")
    old = Person(app).login("al@x.org")
    assert b"Log out" in old.get("/").data
    with app.app_context():
        token = make_token(uid, "reset", 2)
        assert not q("SELECT * FROM tokens WHERE hash=?", token)  # only a hash is stored
    assert Person(app).post(f"/reset/{token}", {"password": "a-brand-new-pass"}).status_code == 302
    assert b"Log out" not in old.get("/").data  # old session is dead
    assert Person(app).get(f"/reset/{token}").status_code == 404  # single use
    Person(app).post("/login", {"email": "al@x.org", "password": "a-brand-new-pass"})


def test_email_must_be_verified(app, outbox):
    u = Person(app)
    u.post("/register", {"name": "New", "email": "new@x.org", "password": "password123"})
    assert u.post("/login", {"email": "new@x.org", "password": "password123"}).status_code == 200  # refused
    link = re.search(r"/verify/(\S+)", outbox[-1].get_content()).group(1)
    assert Person(app).get("/verify/" + link).status_code == 302
    assert u.post("/login", {"email": "new@x.org", "password": "password123"}).status_code == 302


def test_judge_seat_cannot_be_hijacked(app, outbox):
    with app.app_context():
        create_user("Admin", "admin@x.org", "password123", is_super=1)
    admin = Person(app).login("admin@x.org")
    admin.post("/programmes/new", {"org": "O", "name": "P"})
    attacker = Person(app)
    attacker.post("/register", {"name": "Mallory", "email": "judge@x.org", "password": "attacker-pass-1"})  # pre-registers the judge's email
    admin.post("/manage/1/judges", {"action": "add", "name": "Judy", "email": "judge@x.org"})
    admin.post("/manage/1/judges", {"action": "invite", "id": "1"})
    with app.app_context():
        token = one("SELECT token FROM judges")["token"]
    judge = Person(app)
    judge.post(f"/invite/{token}", {"answer": "accepted", "password": "judges-own-pass"})
    assert Person(app).post("/login", {"email": "judge@x.org", "password": "attacker-pass-1"}).status_code == 200
    assert Person(app).post("/login", {"email": "judge@x.org", "password": "judges-own-pass"}).status_code == 302
    with app.app_context():
        assert one("SELECT status FROM judges")["status"] == "accepted"


def test_production_refuses_unsafe_setup(tmp_path, monkeypatch):
    for name in ("SMTP_HOST", "HUB_ALLOW_NO_EMAIL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HUB_HTTPS", "1")
    monkeypatch.setenv("HUB_URL", "http://x.org")
    cfg = {"DATA": str(tmp_path), "SECRET_KEY": "t"}
    with pytest.raises(RuntimeError):
        create_app(cfg)
    monkeypatch.setenv("HUB_URL", "https://x.org")
    with pytest.raises(RuntimeError):
        create_app(cfg)  # no email
    monkeypatch.setenv("HUB_ALLOW_NO_EMAIL", "1")
    assert create_app(cfg).config["SESSION_COOKIE_SECURE"]
