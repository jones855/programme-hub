"""Database, authentication, permissions and shared rules."""
import hashlib, os, secrets, sqlite3, time
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import abort, current_app, g, redirect, request, session, url_for

TZ = timezone(timedelta(hours=1))  # Africa/Lagos, no daylight saving

APP_STATUSES = ["draft", "submitted", "under_review", "eligible", "ineligible",
                "shortlisted", "standby", "not_selected"]
PITCH_STATUSES = ["invited", "confirmed", "declined", "attended", "pitched", "absent"]
STAFF = ("admin", "lead", "member")
MIN_PASSWORD = 10
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")


def now():
    return datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S")


def db():
    if "db" not in g:
        g.db = sqlite3.connect(os.path.join(current_app.config["DATA"], "hub.db"), timeout=15)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


def q(sql, *args):
    return db().execute(sql, args).fetchall()


def one(sql, *args):
    return db().execute(sql, args).fetchone()


def run(sql, *args):
    """Execute and commit; returns the new row id."""
    cur = db().execute(sql, args)
    db().commit()
    return cur.lastrowid


def audit(pid, action, detail=""):
    uid = g.user["id"] if g.get("user") else None
    run("INSERT INTO audit(programme_id,user_id,action,detail,created) VALUES(?,?,?,?,?)",
        pid, uid, action, str(detail), now())


def is_open(p):
    t = now()[:16]
    return (p["status"] == "open" and (not p["opens_at"] or p["opens_at"] <= t)
            and (not p["closes_at"] or t <= p["closes_at"]))


def roles(pid):
    if not g.user:
        return set()
    found = {r["role"] for r in q("SELECT role FROM members WHERE programme_id=? AND user_id=?", pid, g.user["id"])}
    if g.user["is_super"]:
        found.add("admin")
    return found


def programme_or_404(pid, *allowed):
    """Load a programme and require one of the given roles."""
    p = one("SELECT * FROM programmes WHERE id=?", pid) or abort(404)
    if allowed and not roles(pid) & set(allowed):
        abort(403)
    return p


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not g.user:
            return redirect(url_for("public.login", next=request.path))
        return view(*a, **kw)
    return wrapped


_attempts = {}


def too_many(key, limit=8, window=300):
    """In-memory throttle (the app runs as one process). True once the limit is exceeded."""
    t = time.time()
    if len(_attempts) > 5000:
        for k in [k for k, v in _attempts.items() if not v or t - v[-1] > 3600]:
            del _attempts[k]
    hits = [x for x in _attempts.get(key, []) if t - x < window]
    hits.append(t)
    _attempts[key] = hits
    return len(hits) > limit


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


def _digest(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def make_token(uid, kind, hours):
    """One-time link token. Only a hash is stored, so a database leak does not expose live links."""
    raw = secrets.token_urlsafe(32)
    run("DELETE FROM tokens WHERE user_id=? AND kind=?", uid, kind)
    run("INSERT INTO tokens VALUES(?,?,?,?)", _digest(raw), uid, kind,
        (datetime.now(TZ) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S"))
    return raw


def peek_token(raw, kind):
    if not raw or len(raw) > 100:
        return None
    return one("SELECT * FROM tokens WHERE hash=? AND kind=? AND expires>?", _digest(raw), kind, now())


def use_token(raw, kind):
    row = peek_token(raw, kind)
    if row:
        run("DELETE FROM tokens WHERE hash=?", row["hash"])
    return row


def number(value, default=0):
    try:
        return int(str(value).replace(",", "").strip())
    except ValueError:
        return default


def read_scores(form, criteria):
    """Every criterion must be scored, within 0..max. Returns (scores, errors)."""
    scores, errors = {}, []
    for c in criteria:
        raw = form.get(f"c{c['id']}", "").strip()
        try:
            value = float(raw)
        except ValueError:
            errors.append(f"Enter a score for {c['name']}.")
            continue
        if not 0 <= value <= c["max_score"]:  # also rejects nan
            errors.append(f"{c['name']} must be between 0 and {c['max_score']}.")
        else:
            scores[c["id"]] = value
    if not criteria:
        errors.append("No scoring criteria have been set up.")
    return scores, errors


def init_app(app):
    _attempts.clear()
    try:
        os.chmod(app.config["DATA"], 0o700)
    except OSError:
        pass
    with app.app_context():
        with app.open_resource("schema.sql") as f:
            db().executescript(f.read().decode())
        db().execute("PRAGMA journal_mode=WAL")
        for table, column, ddl in (("programmes", "ai_enabled", "INTEGER DEFAULT 0"),
                                   ("users", "verified", "INTEGER NOT NULL DEFAULT 1")):  # upgrade older data
            if column not in [c["name"] for c in q(f"PRAGMA table_info({table})")]:
                run(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")

    @app.teardown_appcontext
    def close(_):
        conn = g.pop("db", None)
        if conn:
            conn.close()

    @app.before_request
    def load():
        g.user = None
        if "uid" in session:
            user = one("SELECT * FROM users WHERE id=?", session["uid"])
            # a password change or reset ends every older session
            if user and user["verified"] and session.get("sv") == user["password"][-12:]:
                g.user = user
            else:
                session.clear()
        if request.endpoint != "static":  # small bodies for everyone except logged-in application uploads
            uploading = g.user and request.path.startswith("/applications/")
            request.max_content_length = app.config["MAX_CONTENT_LENGTH"] if uploading else (5 * 1024 * 1024 if g.user else 256 * 1024)
        if request.method == "POST":
            sent = request.form.get("csrf", "").encode()
            if not secrets.compare_digest(sent, session.get("csrf", "-").encode()):
                abort(400)

    @app.after_request
    def headers(resp):
        h = resp.headers
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "same-origin"
        h["Content-Security-Policy"] = CSP
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if app.config["SESSION_COOKIE_SECURE"]:
            h["Strict-Transport-Security"] = "max-age=31536000"
        if request.endpoint != "static":
            h["Cache-Control"] = "no-store"
            if g.get("user"):
                h["X-Robots-Tag"] = "noindex"
        return resp

    app.jinja_env.globals.update(csrf_token=csrf_token, roles=roles, is_open=is_open,
                                 has_reviews=lambda: one("SELECT 1 FROM review_assignments WHERE user_id=?", g.user["id"]))
    app.jinja_env.filters["naira"] = lambda n: f"₦{int(n or 0):,}"
    app.jinja_env.filters["nice"] = lambda s: (s or "").replace("_", " ").capitalize()
    app.jinja_env.filters["when"] = lambda s: (s or "").replace("T", " ")[:16]
