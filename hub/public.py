"""Accounts, programme pages and the applicant journey."""
import os, re
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from . import forms, messaging
from .core import (MIN_PASSWORD, audit, db, is_open, login_required, make_token, now, one, peek_token, q, roles, run,
                   too_many, use_token)

bp = Blueprint("public", __name__)
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
NO_ACCOUNT = generate_password_hash("no-such-account")  # keeps login timing the same for unknown emails


def safe_next():
    target = request.args.get("next", "")
    ok = target.startswith("/") and not target.startswith("//") and "\\" not in target and target.isprintable()
    return target if ok else url_for("public.home")


def sign_in(uid):
    user = one("SELECT * FROM users WHERE id=?", uid)
    session.clear()
    session["uid"] = uid
    session["sv"] = user["password"][-12:]
    session.permanent = True


def create_user(name, email, password, phone="", is_super=0, verified=None):
    if verified is None:  # with email set up, new people must prove their address
        verified = 1 if (is_super or not messaging.smtp_ready()) else 0
    return run("INSERT INTO users(name,email,phone,password,is_super,created,verified) VALUES(?,?,?,?,?,?,?)",
               name.strip(), email.strip().lower(), phone.strip(), generate_password_hash(password), is_super, now(), verified)


def send_verification(user):
    link = f"{current_app.config['BASE_URL']}/verify/{make_token(user['id'], 'verify', 48)}"
    messaging.send_plain(user["email"], "Confirm your email address",
                         f"Hello {user['name']},\n\nConfirm your email address to finish creating your account:\n{link}\n\n"
                         "The link works for 48 hours. If you did not sign up, ignore this email.")


@bp.route("/")
def home():
    programmes = q("SELECT p.*, o.name org FROM programmes p JOIN organisations o ON o.id=p.org_id WHERE p.status!='draft' ORDER BY p.id DESC")
    mine, staff = [], []
    if g.user:
        mine = q("SELECT a.*, p.name programme FROM applications a JOIN programmes p ON p.id=a.programme_id WHERE a.user_id=?", g.user["id"])
        sql = "SELECT p.* FROM programmes p"
        staff = q(sql) if g.user["is_super"] else q(sql + " WHERE p.id IN (SELECT programme_id FROM members WHERE user_id=?)", g.user["id"])
    judging = q("SELECT j.*, p.name programme FROM judges j JOIN programmes p ON p.id=j.programme_id WHERE j.user_id=? AND j.status='accepted'", g.user["id"]) if g.user else []
    return render_template("home.html", programmes=programmes, mine=mine, staff=staff, judging=judging)


@bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        email = f.get("email", "").strip().lower()
        if too_many(f"register:{request.remote_addr}", 10, 3600):
            flash("Too many sign-ups from this connection. Try again later.")
        elif not f.get("name", "").strip() or not EMAIL.fullmatch(email) or len(email) > 200:
            flash("Enter your name and a valid email address.")
        elif len(f.get("password", "")) < MIN_PASSWORD:
            flash(f"Your password needs at least {MIN_PASSWORD} characters.")
        elif one("SELECT 1 FROM users WHERE email=?", email):
            flash("That email already has an account. Log in instead.")
        else:
            uid = create_user(f["name"][:100], email, f["password"], f.get("phone", "")[:30])
            user = one("SELECT * FROM users WHERE id=?", uid)
            if user["verified"]:
                sign_in(uid)
                return redirect(safe_next())
            send_verification(user)
            flash("Account created. We emailed you a link: open it to confirm your address, then log in.")
            return redirect(url_for("public.login"))
    return render_template("auth.html", mode="register", verify=False)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:200]
        user = one("SELECT * FROM users WHERE email=?", email)
        password = request.form.get("password", "")[:200]
        if too_many(f"login:{request.remote_addr}:{email}") or too_many(f"loginmail:{email}", 25, 900):
            flash("Too many attempts. Wait a few minutes and try again.")
        elif user and check_password_hash(user["password"], password):
            if not user["verified"]:
                flash("Please confirm your email first, using the link we sent you. You can ask for a new link below.")
            else:
                sign_in(user["id"])
                return redirect(safe_next())
        else:
            if not user:
                check_password_hash(NO_ACCOUNT, password)
            current_app.logger.warning("failed login for %s from %s", email, request.remote_addr)
            flash("Wrong email or password.")
    return render_template("auth.html", mode="login", verify=messaging.smtp_ready())


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("public.home"))


@bp.route("/verify/<token>")
def verify(token):
    row = use_token(token, "verify")
    if row:
        run("UPDATE users SET verified=1 WHERE id=?", row["user_id"])
        flash("Email confirmed. You can log in now.")
    else:
        flash("That link is invalid or has expired. Ask for a new one below.")
    return redirect(url_for("public.login"))


@bp.post("/verify/resend")
def resend():
    user = one("SELECT * FROM users WHERE email=?", request.form.get("email", "").strip().lower())
    if user and not user["verified"] and not too_many(f"resend:{request.remote_addr}", 5, 3600):
        send_verification(user)
    flash("If that account still needs confirming, a new link is on its way.")
    return redirect(url_for("public.login"))


def reset_link(uid):
    return f"{current_app.config['BASE_URL']}/reset/{make_token(uid, 'reset', 2)}"


@bp.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        user = one("SELECT * FROM users WHERE email=?", request.form.get("email", "").strip().lower())
        if user and messaging.smtp_ready() and not too_many(f"forgot:{user['id']}", 3, 3600) \
                and not too_many(f"forgotip:{request.remote_addr}", 10, 3600):
            messaging.send_plain(user["email"], "Reset your password", f"Use this link within 2 hours:\n{reset_link(user['id'])}\n\nIf you did not ask for this, ignore it.")
        flash("If that account exists and email is set up, a reset link is on its way. Otherwise contact the programme team.")
        return redirect(url_for("public.login"))
    return render_template("auth.html", mode="forgot", verify=False)


@bp.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    row = peek_token(token, "reset") or abort(404)
    if request.method == "POST":
        if len(request.form.get("password", "")) < MIN_PASSWORD:
            flash(f"Your password needs at least {MIN_PASSWORD} characters.")
        else:
            use_token(token, "reset")
            run("UPDATE users SET password=?, verified=1 WHERE id=?", generate_password_hash(request.form["password"]), row["user_id"])
            flash("Password changed. Log in.")
            return redirect(url_for("public.login"))
    return render_template("auth.html", mode="reset", verify=False)


@bp.route("/p/<slug>")
def programme(slug):
    p = one("SELECT * FROM programmes WHERE slug=?", slug) or abort(404)
    if p["status"] == "draft" and not roles(p["id"]):
        abort(404)
    fields = forms.fields_for(p["id"])
    winners = q("SELECT w.title,w.amount,a.business,a.applicant_name FROM awards w JOIN applications a ON a.id=w.application_id WHERE w.programme_id=?", p["id"]) if p["results_published"] else []
    return render_template("programme.html", p=p, fields=fields, winners=winners)


@bp.post("/p/<slug>/apply")
@login_required
def apply(slug):
    p = one("SELECT * FROM programmes WHERE slug=?", slug) or abort(404)
    a = one("SELECT * FROM applications WHERE programme_id=? AND user_id=?", p["id"], g.user["id"])
    if not a:
        if not is_open(p):
            flash("Applications are not open.")
            return redirect(url_for("public.programme", slug=slug))
        aid = run("INSERT INTO applications(programme_id,user_id,applicant_name,email,phone,created,updated) VALUES(?,?,?,?,?,?,?)",
                  p["id"], g.user["id"], g.user["name"], g.user["email"], g.user["phone"], now(), now())
        for f in forms.fields_for(p["id"]):
            prefill = {"applicant_name": g.user["name"], "email": g.user["email"], "phone": g.user["phone"]}.get(f["map_to"])
            if prefill:
                run("INSERT INTO responses VALUES(?,?,?)", aid, f["id"], prefill)
    else:
        aid = a["id"]
    return redirect(url_for("public.application", aid=aid))


def own_application(aid):
    a = one("SELECT * FROM applications WHERE id=?", aid) or abort(404)
    if a["user_id"] != g.user["id"]:
        abort(403)
    return a


@bp.route("/applications/<int:aid>", methods=["GET", "POST"])
@login_required
def application(aid):
    a = one("SELECT * FROM applications WHERE id=?", aid) or abort(404)
    if a["user_id"] != g.user["id"]:
        if roles(a["programme_id"]) & {"admin", "lead", "member"}:
            return redirect(url_for("admin.applicant", pid=a["programme_id"], aid=aid))
        abort(403)
    p = one("SELECT * FROM programmes WHERE id=?", a["programme_id"])
    editable = a["status"] == "draft" and is_open(p)
    if request.method == "POST":
        if not editable:
            flash("This application can no longer be edited.")
            return redirect(url_for("public.application", aid=aid))
        errors = forms.save_answers(a, request.form, request.files)
        a = own_application(aid)
        still, _ = forms.missing(a)
        for e in errors:
            flash(e)
        if request.form.get("action") == "submit":
            if errors or still:
                flash("Not submitted. Fix the items listed, then press Submit again.")
            else:
                run("UPDATE applications SET status='submitted', submitted_at=? WHERE id=?", now(), aid)
                audit(p["id"], "application submitted", aid)
                messaging.send_application(p, "application_received", own_application(aid))
                flash("Submitted. Your application has been received.")
        else:
            flash("Draft saved. It is NOT submitted yet.")
        return redirect(url_for("public.application", aid=aid))
    still, percent = forms.missing(a)
    pitches = q("SELECT pi.*, e.name event, e.starts_at, e.venue FROM pitches pi JOIN events e ON e.id=pi.event_id WHERE pi.application_id=?", aid)
    awards = q("SELECT * FROM awards WHERE application_id=?", aid) if p["results_published"] else []
    classes = q("SELECT s.* FROM sessions_ s JOIN session_people sp ON sp.session_id=s.id WHERE sp.application_id=?", aid)
    return render_template("application.html", a=a, p=p, editable=editable, fields=forms.fields_for(p["id"]),
                           values=forms.answers(aid), files=forms.files_for(aid), missing=still, percent=percent,
                           options=forms.options, pitches=pitches, awards=awards, classes=classes)


@bp.post("/pitches/<int:pitch_id>/respond")
@login_required
def respond(pitch_id):
    pitch = one("SELECT * FROM pitches WHERE id=?", pitch_id) or abort(404)
    own_application(pitch["application_id"])
    answer, mode = request.form.get("answer"), request.form.get("mode")
    if pitch["status"] in ("invited", "confirmed", "declined") and answer in ("confirmed", "declined") and mode in ("physical", "virtual"):
        run("UPDATE pitches SET status=?, mode=?, travel_note=? WHERE id=?", answer, mode, request.form.get("travel_note", "")[:500], pitch_id)
        flash("Thank you, your answer has been recorded.")
    return redirect(url_for("public.application", aid=pitch["application_id"]))


@bp.post("/awards/<int:award_id>/confirm")
@login_required
def confirm_award(award_id):
    w = one("SELECT * FROM awards WHERE id=?", award_id) or abort(404)
    own_application(w["application_id"])
    if w["status"] == "paid":
        run("UPDATE awards SET confirmed=1 WHERE id=?", award_id)
        audit(w["programme_id"], "beneficiary confirmed receipt", award_id)
    return redirect(url_for("public.application", aid=w["application_id"]))


@bp.route("/files/<int:fid>")
@login_required
def download(fid):
    f = one("SELECT f.*, a.user_id, a.programme_id FROM files f JOIN applications a ON a.id=f.application_id WHERE f.id=?", fid) or abort(404)
    allowed = f["user_id"] == g.user["id"] or roles(f["programme_id"]) & {"admin", "lead", "member"}
    if not allowed:  # assigned reviewers, and accepted judges for pitching ventures
        allowed = one("SELECT 1 FROM review_assignments WHERE application_id=? AND user_id=?", f["application_id"], g.user["id"]) or \
            one("SELECT 1 FROM pitches pi JOIN events e ON e.id=pi.event_id JOIN judges j ON j.programme_id=e.programme_id WHERE pi.application_id=? AND j.user_id=? AND j.status='accepted'",
                f["application_id"], g.user["id"])
    if not allowed:
        abort(403)
    return send_from_directory(os.path.join(current_app.config["DATA"], "uploads"), f["stored"],
                               as_attachment=True, download_name=f["original"])
