"""A complete competition from first application to follow-up, plus the safety rules."""
import io, re
import pytest
from hub import create_app
from hub.core import one, q, run
from hub.cli import seed_2026
from hub.public import create_user


@pytest.fixture
def app(tmp_path):
    return create_app({"DATA": str(tmp_path), "TESTING": True, "SECRET_KEY": "test"})


class Person:
    def __init__(self, app):
        self.c = app.test_client()

    def post(self, url, data=None, **kw):
        self.c.get("/login")  # ensures a csrf token exists
        with self.c.session_transaction() as s:
            token = s.setdefault("csrf", "t")
        data = dict(data or {}, csrf=token)
        return self.c.post(url, data=data, **kw)

    def get(self, url):
        return self.c.get(url)

    def login(self, email):
        r = self.post("/login", {"email": email, "password": "password123"})
        assert r.status_code == 302
        return self


def test_full_journey(app):
    with app.app_context():
        for n in ("Admin", "Temi", "Mentor"):
            create_user(n, f"{n.lower()}@x.org", "password123", is_super=int(n == "Admin"))
    admin = Person(app).login("admin@x.org")
    assert admin.post("/programmes/new", {"org": "LSC", "name": "FYD 2027", "preset": "1"}).status_code == 302
    assert admin.post("/manage/1/settings", {"name": "FYD 2027", "status": "open", "grant_amount": "200000"}).status_code == 302
    for email, role in (("temi@x.org", "member"), ("mentor@x.org", "mentor")):
        admin.post("/manage/1/team", {"action": "add_member", "email": email, "role": role})

    with app.app_context():
        fields = {f["label"]: f["id"] for f in q("SELECT * FROM fields")}

    def answers(name, business, email):
        a = {"Full name": name, "Business or project name": business, "WhatsApp number": "08012345678",
             "Email address": email, "Age group": "25-34", "Location (town and state)": "Warri, Delta",
             "Application category": "Existing business", "Can you attend the live pitch in person?": "Yes",
             "What problem does your venture solve?": "Costly gas", "What is your solution or what do you do?": "Refills",
             "What makes it different?": "Delivery", "Who are your customers or beneficiaries?": "Homes",
             "What progress have you made so far?": "20 customers",
             "Pitch video (3-5 minutes)": "https://example.com/v", "Support you need": ["Mentorship", "Marketing"],
             "I confirm this information is true and I consent to its use for this programme": "yes",
             "Signature (type your full name)": name}
        return {f"f{fields[k]}": v for k, v in a.items()}

    def doc_key():
        return f"f{fields['How would the grant help? (document)']}_file"

    people = []
    for i, biz in enumerate(("Alpha Gas", "Beta Health", "Gamma Draft"), 1):
        u = Person(app)
        u.post("/register", {"name": f"User {i}", "email": f"u{i}@x.org", "password": "password123"})
        r = u.post("/p/fyd-2027/apply")
        url = r.headers["Location"]
        people.append((u, url))
        data = answers(f"User {i}", biz, f"u{i}@x.org")
        # no document yet, so submitting must be refused but progress kept
        u.post(url, dict(data, action="submit"), content_type="multipart/form-data")
        with app.app_context():
            assert one("SELECT status,business FROM applications WHERE id=?", i)["status"] == "draft"
        if i == 3:
            continue
        # a fake PDF is rejected
        r = u.post(url, dict(data, action="submit", **{doc_key(): (io.BytesIO(b"hello"), "plan.pdf")}),
                   content_type="multipart/form-data", follow_redirects=True)
        assert b"does not look like" in r.data
        u.post(url, dict(data, action="submit", **{doc_key(): (io.BytesIO(b"%PDF-1.4 plan"), "plan.pdf")}),
               content_type="multipart/form-data")
        with app.app_context():
            assert one("SELECT status FROM applications WHERE id=?", i)["status"] == "submitted"

    # privacy: another applicant cannot see or download
    stranger = people[2][0]
    assert stranger.get("/applications/1").status_code == 403
    assert stranger.get("/files/1").status_code == 403
    served = admin.get("/files/1")
    assert "attachment" in served.headers["Content-Disposition"] and served.headers["X-Content-Type-Options"] == "nosniff"
    assert stranger.get("/manage/1").status_code == 403
    assert admin.c.post("/manage/1/settings", data={}).status_code == 400  # CSRF

    # drafts get reminded once, and cannot be shortlisted
    admin.post("/manage/1/messages", {"action": "reminders"})
    admin.post("/manage/1/messages", {"action": "reminders"})
    admin.post("/manage/1/applications", {"ids": ["3"], "action": "status", "value": "shortlisted"})
    with app.app_context():
        assert one("SELECT COUNT(*) n FROM messages WHERE key='draft_reminder'")["n"] == 1
        assert one("SELECT status FROM applications WHERE id=3")["status"] == "draft"
        temi = one("SELECT id FROM users WHERE email='temi@x.org'")["id"]
        review = [c["id"] for c in q("SELECT * FROM criteria WHERE stage='review' ORDER BY position")]
        pitch = [dict(c) for c in q("SELECT * FROM criteria WHERE stage='pitch' ORDER BY position")]

    admin.post("/manage/1/applications", {"ids": ["1", "2"], "action": "assign", "value": str(temi)})
    reviewer = Person(app).login("temi@x.org")
    reviewer.post("/reviews/1", {f"c{c}": "10" for c in review[:-1]})  # incomplete
    with app.app_context():
        assert one("SELECT COUNT(*) n FROM review_scores")["n"] == 0
    for aid in (1, 2):
        reviewer.post(f"/reviews/{aid}", {f"c{c}": "8" for c in review})
    admin.post("/manage/1/applications", {"ids": ["1", "2"], "action": "status", "value": "shortlisted"})
    admin.post("/manage/1/applications", {"ids": ["1", "2"], "action": "notify"})

    # judges: invited is not appointed
    judges = []
    for n in (1, 2):
        admin.post("/manage/1/judges", {"action": "add", "name": f"Judge {n}", "email": f"j{n}@x.org"})
        admin.post("/manage/1/judges", {"action": "invite", "id": str(n)})
    with app.app_context():
        tokens = [j["token"] for j in q("SELECT * FROM judges ORDER BY id")]
        assert q("SELECT DISTINCT status FROM judges")[0]["status"] == "sent"
    for t in tokens:
        j = Person(app)
        j.post(f"/invite/{t}", {"answer": "accepted", "password": "password123"})
        judges.append(j)

    admin.post("/manage/1/pitch", {"action": "event", "name": "Pitch night", "starts_at": "2027-09-24T10:00", "venue": "Warri"})
    admin.post("/manage/1/pitch", {"action": "add_shortlist", "event_id": "1"})
    assert people[0][0].post("/pitches/1/respond", {"answer": "confirmed", "mode": "virtual"}).status_code == 302
    assert people[0][0].post("/pitches/2/respond", {"answer": "declined", "mode": "physical"}).status_code == 403
    admin.post("/manage/1/pitch", {"action": "toggle_scoring", "event_id": "1"})
    for pid_ in (1, 2):
        admin.post("/manage/1/pitch", {"action": "pitch", "event_id": "1", "pitch_id": str(pid_), "status": "pitched", "mode": "physical"})

    def sheet(share):
        return {f"c{c['id']}": str(c["max_score"] * share) for c in pitch}

    over = sheet(1)
    over[f"c{pitch[0]['id']}"] = "21"
    judges[0].post("/score/1", over)
    with app.app_context():
        assert one("SELECT COUNT(*) n FROM pitch_scores")["n"] == 0
    judges[0].post("/score/1", sheet(0.9))
    judges[1].post("/score/1", sheet(0.7))
    judges[0].post("/score/2", sheet(0.5))
    # one sheet missing: approval needs a note
    admin.post("/manage/1/results", {"action": "approve"})
    with app.app_context():
        assert not one("SELECT results_approved_at x FROM programmes")["x"]
    judges[1].post("/score/2", sheet(0.6))
    admin.post("/manage/1/results", {"action": "approve"})
    page = admin.get("/manage/1/results").data.decode()
    assert "80.0" in page and "55.0" in page and "Approved" in page
    judges[0].post("/score/1", sheet(0.1))  # locked
    with app.app_context():
        assert one("SELECT SUM(score) t FROM pitch_scores WHERE pitch_id=1 AND judge_id=1")["t"] == 90

    admin.post("/manage/1/awards", {"action": "add", "application_id": "1", "title": "Main grant", "amount": "200000"})
    admin.post("/manage/1/awards", {"action": "update", "id": "1", "status": "paid"})  # no reference
    with app.app_context():
        assert one("SELECT status FROM awards")["status"] == "pending"
    admin.post("/manage/1/awards", {"action": "update", "id": "1", "status": "paid", "payment_ref": "TRX1"})
    admin.post("/manage/1/results", {"action": "publish"})
    assert b"Main grant" in Person(app).get("/p/fyd-2027").data
    people[0][0].post("/awards/1/confirm")

    with app.app_context():
        mentor = one("SELECT id FROM users WHERE email='mentor@x.org'")["id"]
    admin.post("/manage/1/mentorship", {"action": "create", "title": "Business class", "mentor_id": str(mentor)})
    admin.post("/manage/1/mentorship", {"action": "enrol", "session_id": "1", "group": "shortlisted"})
    m = Person(app).login("mentor@x.org")
    m.post("/manage/1/mentorship", {"action": "record", "session_id": "1", "application_id": "1", "attended": "Yes", "progress": "Good"})
    assert m.get("/manage/1/applications").status_code == 403

    # every screen renders, and exports work
    for url in ["", "/settings", "/form", "/criteria", "/applications", "/applications/1", "/judges", "/pitch", "/results",
                "/awards", "/mentorship", "/messages", "/team", "/reports", "/audit"]:
        assert admin.get("/manage/1" + url).status_code == 200, url
    assert admin.get("/manage/1/applications?sort=score&status=shortlisted").status_code == 200
    for fmt, head in (("pdf", b"%PDF"), ("xlsx", b"PK"), ("csv", b"\xef\xbb\xbfID")):
        assert admin.get(f"/manage/1/reports?format={fmt}").data.startswith(head)
    for url in ("/", "/applications/1", "/applications/2"):
        assert people[0 if url != "/applications/2" else 1][0].get(url).status_code == 200
    assert judges[0].get("/judge/1").status_code == 200
    assert judges[0].get("/score/1").status_code == 200


def test_2026_record(app):
    with app.app_context():
        assert seed_2026() and not seed_2026()
        count = lambda sql: one(sql)["n"]
        assert count("SELECT COUNT(*) n FROM applications WHERE followup=0") == 10
        assert count("SELECT COUNT(*) n FROM applications WHERE followup=1") == 7
        assert count("SELECT COUNT(*) n FROM pitches WHERE status='pitched'") == 5
        assert count("SELECT SUM(amount) n FROM awards") == 250000
        from hub.ops import report_sections
        with app.test_request_context():
            assert report_sections(1)[0][2][:3] == [["Applications started", 61], ["Drafts", 40], ["Submitted", 21]]
