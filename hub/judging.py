"""Judge invitations, pitch events, scoring and ranking."""
import secrets
from werkzeug.security import generate_password_hash
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from . import forms, messaging
from .core import (MIN_PASSWORD, PITCH_STATUSES, STAFF, audit, db, login_required, now, number, one, programme_or_404, q,
                   read_scores, run, too_many)

bp = Blueprint("judging", __name__)


def invite_link(judge):
    return f"{current_app.config['BASE_URL']}/invite/{judge['token']}"


@bp.route("/manage/<int:pid>/judges", methods=["GET", "POST"])
@login_required
def judges(pid):
    p = programme_or_404(pid, *STAFF)
    if request.method == "POST":
        programme_or_404(pid, "admin", "lead")
        f, action = request.form, request.form.get("action")
        if action == "add":
            name, email = f.get("name", "").strip(), f.get("email", "").strip().lower()
            if not name or "@" not in email:
                flash("Enter the judge's name and email.")
            elif one("SELECT 1 FROM judges WHERE programme_id=? AND email=?", pid, email):
                flash("That judge is already on the list.")
            else:
                run("INSERT INTO judges(programme_id,name,email,token) VALUES(?,?,?,?)", pid, name, email, secrets.token_urlsafe(24))
        else:
            j = one("SELECT * FROM judges WHERE id=? AND programme_id=?", number(f.get("id")), pid) or abort(404)
            if action == "invite" and j["status"] in ("not_sent", "sent"):
                reminder = j["status"] == "sent"
                messaging.send(p, "judge_reminder" if reminder else "judge_invite", to_email=j["email"], name=j["name"],
                               judge_id=j["id"], link=invite_link(j))
                run("UPDATE judges SET status='sent', sent_at=COALESCE(sent_at,?), reminders=reminders+? WHERE id=?",
                    now(), int(reminder), j["id"])
                flash("Invitation recorded in Messages. It is not accepted until the judge accepts.")
            elif action == "remove":
                run("UPDATE judges SET status='removed' WHERE id=?", j["id"])
        audit(pid, f"judge {action}", f.get("email") or f.get("id"))
        return redirect(url_for("judging.judges", pid=pid))
    rows = q("SELECT * FROM judges WHERE programme_id=? ORDER BY id", pid)
    return render_template("judges.html", p=p, rows=rows, link=invite_link)


@bp.route("/invite/<token>", methods=["GET", "POST"])
def invite(token):
    if too_many(f"invite:{request.remote_addr}", 60, 3600):
        abort(429)
    j = one("SELECT * FROM judges WHERE token=? AND status!='removed'", token) or abort(404)
    p = one("SELECT * FROM programmes WHERE id=?", j["programme_id"])
    account = one("SELECT * FROM users WHERE email=?", j["email"])
    signed_in = bool(g.user and g.user["email"].lower() == j["email"].lower())
    # An unverified account for this email was made by someone who never proved they own it.
    # The emailed invitation does prove it, so the invited judge takes that account over.
    takeover = bool(account and not account["verified"])
    needs_password = not signed_in and (not account or takeover)
    if request.method == "POST" and j["status"] in ("not_sent", "sent", "declined"):
        if request.form.get("answer") == "declined":
            run("UPDATE judges SET status='declined', responded_at=? WHERE id=?", now(), j["id"])
            flash("Recorded. Thank you for letting us know.")
        elif account and not takeover and not signed_in:
            return redirect(url_for("public.login", next=request.path))
        else:
            from .public import create_user, sign_in
            password = request.form.get("password", "")
            if needs_password and len(password) < MIN_PASSWORD:
                flash(f"Choose a password of at least {MIN_PASSWORD} characters.")
                return redirect(url_for("judging.invite", token=token))
            if signed_in:
                uid = g.user["id"]
            elif takeover:
                uid = account["id"]
                run("UPDATE users SET password=?, verified=1 WHERE id=?", generate_password_hash(password), uid)
                run("DELETE FROM tokens WHERE user_id=?", uid)
                sign_in(uid)
            else:
                uid = create_user(j["name"], j["email"], password, verified=1)
                sign_in(uid)
            run("UPDATE judges SET status='accepted', responded_at=?, user_id=? WHERE id=?", now(), uid, j["id"])
            flash("You are confirmed as a judge.")
        return redirect(url_for("judging.invite", token=token))
    return render_template("invite.html", j=j, p=p, account=account, signed_in=signed_in, needs_password=needs_password)


@bp.route("/manage/<int:pid>/pitch", methods=["GET", "POST"])
@login_required
def events(pid):
    p = programme_or_404(pid, *STAFF)
    if request.method == "POST":
        programme_or_404(pid, "admin", "lead")
        f, action = request.form, request.form.get("action")
        if action == "event" and f.get("name", "").strip():
            run("INSERT INTO events(programme_id,name,starts_at,venue,minutes_per_pitch) VALUES(?,?,?,?,?)",
                pid, f["name"].strip(), f.get("starts_at", ""), f.get("venue", ""), number(f.get("minutes"), 5))
        else:
            e = one("SELECT * FROM events WHERE id=? AND programme_id=?", number(f.get("event_id")), pid) or abort(404)
            if action == "add_shortlist":
                added = 0
                for a in q("SELECT * FROM applications WHERE programme_id=? AND status='shortlisted'", pid):
                    if not one("SELECT 1 FROM pitches WHERE event_id=? AND application_id=?", e["id"], a["id"]):
                        run("INSERT INTO pitches(event_id,application_id) VALUES(?,?)", e["id"], a["id"])
                        messaging.send_application(p, "pitch_invite", a, event=e["name"], date=e["starts_at"].replace("T", " "), venue=e["venue"])
                        added += 1
                flash(f"{added} shortlisted ventures invited.")
            elif action == "add_one":
                a = one("SELECT * FROM applications WHERE id=? AND programme_id=? AND status IN('shortlisted','standby')", number(f.get("application_id")), pid)
                if a:
                    run("INSERT OR IGNORE INTO pitches(event_id,application_id) VALUES(?,?)", e["id"], a["id"])
                    messaging.send_application(p, "pitch_invite", a, event=e["name"], date=e["starts_at"].replace("T", " "), venue=e["venue"])
            elif action == "pitch":
                status, mode = f.get("status"), f.get("mode")
                if status in PITCH_STATUSES and mode in ("physical", "virtual"):
                    run("UPDATE pitches SET status=?, mode=?, slot=?, travel_note=? WHERE id=? AND event_id=?",
                        status, mode, f.get("slot", ""), f.get("travel_note", ""), number(f.get("pitch_id")), e["id"])
            elif action == "toggle_scoring":
                run("UPDATE events SET scoring_open=1-scoring_open WHERE id=?", e["id"])
        audit(pid, f"pitch {action}", f.get("event_id") or f.get("name"))
        return redirect(url_for("judging.events", pid=pid))
    events_ = q("SELECT * FROM events WHERE programme_id=? ORDER BY id", pid)
    entries = {e["id"]: q("SELECT pi.*, a.business, a.applicant_name, a.location FROM pitches pi JOIN applications a ON a.id=pi.application_id WHERE pi.event_id=? ORDER BY pi.slot, pi.id", e["id"]) for e in events_}
    pool = q("SELECT * FROM applications WHERE programme_id=? AND status IN('shortlisted','standby')", pid)
    return render_template("events.html", p=p, events=events_, entries=entries, pool=pool, statuses=PITCH_STATUSES)


def my_seat(event):
    return one("SELECT * FROM judges WHERE programme_id=? AND user_id=? AND status='accepted'", event["programme_id"], g.user["id"]) or abort(403)


@bp.route("/judge/<int:pid>")
@login_required
def desk(pid):
    j = my_seat({"programme_id": pid})
    p = one("SELECT * FROM programmes WHERE id=?", pid)
    rows = q("""SELECT pi.id, pi.status, pi.slot, a.business, a.applicant_name, e.name event, e.scoring_open, s.submitted_at
                FROM pitches pi JOIN events e ON e.id=pi.event_id JOIN applications a ON a.id=pi.application_id
                LEFT JOIN pitch_sheets s ON s.pitch_id=pi.id AND s.judge_id=? WHERE e.programme_id=? AND pi.status!='declined'
                ORDER BY e.id, pi.slot, pi.id""", j["id"], pid)
    return render_template("desk.html", p=p, rows=rows)


@bp.route("/score/<int:pitch_id>", methods=["GET", "POST"])
@login_required
def score(pitch_id):
    pitch = one("SELECT pi.*, e.programme_id, e.scoring_open FROM pitches pi JOIN events e ON e.id=pi.event_id WHERE pi.id=?", pitch_id) or abort(404)
    j = my_seat(pitch)
    p = one("SELECT * FROM programmes WHERE id=?", pitch["programme_id"])
    a = one("SELECT * FROM applications WHERE id=?", pitch["application_id"])
    crit = q("SELECT * FROM criteria WHERE programme_id=? AND stage='pitch' ORDER BY position,id", p["id"])
    locked = not pitch["scoring_open"] or bool(p["results_approved_at"]) or pitch["status"] not in ("attended", "pitched")
    sheet = one("SELECT * FROM pitch_sheets WHERE pitch_id=? AND judge_id=?", pitch_id, j["id"])
    if request.method == "POST":
        if locked:
            flash("Scoring is closed for this pitch.")
        else:
            scores, errors = read_scores(request.form, crit)
            for e in errors:
                flash(e)
            if not errors:
                for cid, value in scores.items():
                    db().execute("INSERT OR REPLACE INTO pitch_scores VALUES(?,?,?,?)", (pitch_id, j["id"], cid, value))
                run("INSERT OR REPLACE INTO pitch_sheets VALUES(?,?,?,?)", pitch_id, j["id"], now(), request.form.get("comment", ""))
                audit(p["id"], "pitch scored", f"pitch {pitch_id} judge {j['id']} total {sum(scores.values())}")
                flash("Score submitted.")
                return redirect(url_for("judging.desk", pid=p["id"]))
    saved = {r["criterion_id"]: r["score"] for r in q("SELECT * FROM pitch_scores WHERE pitch_id=? AND judge_id=?", pitch_id, j["id"])}
    return render_template("score.html", title=f"Score: {a['business'] or a['applicant_name']}", a=a, criteria=crit, saved=saved,
                           comment=sheet["comment"] if sheet else "", fields=forms.fields_for(p["id"]), values=forms.answers(a["id"]),
                           files=forms.files_for(a["id"]), locked=locked, hide_contacts=True)


def ranking(event_id):
    """Average of submitted sheets from accepted judges, for ventures that pitched. Ties share a rank."""
    rows = q("""SELECT pi.id pitch_id, pi.application_id, a.business, a.applicant_name, COUNT(t.judge_id) judges, AVG(t.total) average
                FROM pitches pi JOIN applications a ON a.id=pi.application_id
                LEFT JOIN (SELECT sc.pitch_id, sc.judge_id, SUM(sc.score) total FROM pitch_scores sc
                           JOIN pitch_sheets sh ON sh.pitch_id=sc.pitch_id AND sh.judge_id=sc.judge_id
                           JOIN judges j ON j.id=sc.judge_id AND j.status='accepted'
                           GROUP BY sc.pitch_id, sc.judge_id) t ON t.pitch_id=pi.id
                WHERE pi.event_id=? AND pi.status='pitched' GROUP BY pi.id""", event_id)
    out = [dict(r, average=None if r["average"] is None else round(r["average"], 2)) for r in rows]
    out.sort(key=lambda r: -(r["average"] if r["average"] is not None else -1))
    for i, r in enumerate(out):
        if r["average"] is None:
            r["rank"], r["tie"] = None, False
            continue
        r["rank"] = 1 + sum(1 for o in out if o["average"] is not None and o["average"] > r["average"])
        r["tie"] = sum(1 for o in out if o["average"] == r["average"]) > 1
    return out


def warnings_for(pid, event_id, rows):
    seats = one("SELECT COUNT(*) n FROM judges WHERE programme_id=? AND status='accepted'", pid)["n"]
    out = []
    if not rows:
        out.append("No venture is marked as pitched yet.")
    for r in rows:
        if r["judges"] < seats or not r["judges"]:
            out.append(f"{r['business'] or r['applicant_name']}: {r['judges']} of {seats} judges have scored.")
    if any(r["tie"] for r in rows):
        out.append("There is a tie. Record how it was broken before approving.")
    return out


@bp.route("/manage/<int:pid>/results", methods=["GET", "POST"])
@login_required
def results(pid):
    p = programme_or_404(pid, *STAFF)
    events_ = q("SELECT * FROM events WHERE programme_id=?", pid)
    tables = [(e, ranking(e["id"])) for e in events_]
    warnings = [w for e, rows in tables for w in warnings_for(pid, e["id"], rows)]
    if request.method == "POST":
        programme_or_404(pid, "admin")
        action, note = request.form.get("action"), request.form.get("note", "").strip()
        if action == "approve":
            if not any(r["average"] is not None for _, rows in tables for r in rows):
                flash("There are no scores to approve.")
            elif warnings and not note:
                flash("Add a note explaining why you are approving despite the warnings.")
            else:
                run("UPDATE programmes SET results_approved_at=? WHERE id=?", now(), pid)
                run("UPDATE events SET scoring_open=0 WHERE programme_id=?", pid)
                audit(pid, "results approved", note)
        elif action == "reopen":
            run("UPDATE programmes SET results_approved_at=NULL, results_published=0 WHERE id=?", pid)
            audit(pid, "results reopened", note)
        elif action == "publish" and p["results_approved_at"]:
            run("UPDATE programmes SET results_published=1 WHERE id=?", pid)
            audit(pid, "results published")
        return redirect(url_for("judging.results", pid=pid))
    sheets = q("""SELECT sc.pitch_id, j.name, SUM(sc.score) total, sh.comment FROM pitch_scores sc JOIN judges j ON j.id=sc.judge_id
                  JOIN pitch_sheets sh ON sh.pitch_id=sc.pitch_id AND sh.judge_id=sc.judge_id WHERE j.programme_id=? GROUP BY sc.pitch_id, sc.judge_id""", pid)
    return render_template("results.html", p=p, tables=tables, warnings=warnings, sheets=sheets)
