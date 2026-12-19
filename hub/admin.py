"""Programme setup, form builder, applicants, review and shortlisting."""
import csv, io, re
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from . import ai, forms, messaging, presets
from .core import (APP_STATUSES, STAFF, audit, db, login_required, now, number, one, programme_or_404, q,
                   read_scores, roles, run)

bp = Blueprint("admin", __name__)


def back(endpoint, **kw):
    return redirect(url_for(endpoint, **kw))


@bp.route("/programmes/new", methods=["GET", "POST"])
@login_required
def new_programme():
    if not g.user["is_super"]:
        abort(403)
    if request.method == "POST":
        name, org = request.form.get("name", "").strip(), request.form.get("org", "").strip()
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        if not slug or not org:
            flash("Enter the organisation and programme name.")
        elif one("SELECT 1 FROM programmes WHERE slug=?", slug):
            flash("A programme with that name already exists.")
        else:
            db().execute("INSERT OR IGNORE INTO organisations(name) VALUES(?)", (org,))
            oid = one("SELECT id FROM organisations WHERE name=?", org)["id"]
            pid = run("INSERT INTO programmes(org_id,name,slug) VALUES(?,?,?)", oid, name, slug)
            run("INSERT INTO members VALUES(?,?,'admin')", pid, g.user["id"])
            if request.form.get("preset"):
                presets.apply(pid)
            audit(pid, "programme created", name)
            return back("admin.settings", pid=pid)
    return render_template("new_programme.html")


@bp.route("/manage/<int:pid>")
@login_required
def dashboard(pid):
    p = programme_or_404(pid, *STAFF)
    counts = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM applications WHERE programme_id=? AND followup=0 GROUP BY status", pid)}
    total, drafts = sum(counts.values()), counts.get("draft", 0)
    if p["recorded_started"]:  # past edition: use the figures on record, not the partial import
        total, drafts = p["recorded_started"], p["recorded_started"] - p["recorded_submitted"]
    todo = {
        "Messages waiting to be sent": one("SELECT COUNT(*) n FROM messages WHERE programme_id=? AND status IN('queued','failed')", pid)["n"],
        "Judge invitations unanswered": one("SELECT COUNT(*) n FROM judges WHERE programme_id=? AND status='sent'", pid)["n"],
        "Reviews pending": one("SELECT COUNT(*) n FROM review_assignments r JOIN applications a ON a.id=r.application_id WHERE a.programme_id=? AND r.submitted_at IS NULL", pid)["n"],
        "Pitch confirmations awaited": one("SELECT COUNT(*) n FROM pitches pi JOIN events e ON e.id=pi.event_id WHERE e.programme_id=? AND pi.status='invited'", pid)["n"],
        "Open team tasks": one("SELECT COUNT(*) n FROM tasks WHERE programme_id=? AND status!='done'", pid)["n"],
    }
    return render_template("dashboard.html", p=p, counts=counts, total=total, drafts=drafts, submitted=total - drafts,
                           rate=round(100 * (total - drafts) / total, 1) if total else 0, todo=todo)


@bp.route("/manage/<int:pid>/settings", methods=["GET", "POST"])
@login_required
def settings(pid):
    p = programme_or_404(pid, "admin")
    if request.method == "POST":
        f = request.form
        status = f.get("status") if f.get("status") in ("draft", "open", "closed", "completed") else p["status"]
        if status == "open" and not forms.fields_for(pid):
            flash("Add application form fields before opening.")
        elif f.get("opens_at") and f.get("closes_at") and f["closes_at"] <= f["opens_at"]:
            flash("The closing date must be after the opening date.")
        else:
            run("UPDATE programmes SET name=?,description=?,objectives=?,eligibility=?,grant_amount=?,opens_at=?,closes_at=?,status=? WHERE id=?",
                f.get("name", "").strip() or p["name"], f.get("description", ""), f.get("objectives", ""), f.get("eligibility", ""),
                number(f.get("grant_amount", 0)), f.get("opens_at", ""), f.get("closes_at", ""), status, pid)
            audit(pid, "settings changed", f"status={status}")
            flash("Saved.")
        return back("admin.settings", pid=pid)
    return render_template("settings.html", p=p, has_key=bool(ai.api_key()))


@bp.post("/manage/<int:pid>/ai")
@login_required
def ai_switch(pid):
    programme_or_404(pid, "admin")
    on = 1 if request.form.get("ai") == "on" else 0
    run("UPDATE programmes SET ai_enabled=? WHERE id=?", on, pid)
    audit(pid, "AI marking switched " + ("on" if on else "off"))
    flash("AI marking is " + ("ON." if on else "OFF."))
    return back("admin.settings", pid=pid)


def mark_with_ai(p, ids):
    if not p["ai_enabled"]:
        flash("AI marking is switched off.")
    elif not ai.api_key():
        flash("AI marking needs an API key first (see Settings).")
    elif not one("SELECT 1 FROM criteria WHERE programme_id=? AND stage='review'", p["id"]):
        flash("Add review criteria under Rubrics first.")
    elif ids:
        audit(p["id"], "AI marking requested", f"{len(ids)} application(s)")
        ai.queue(ids)
        flash(f"AI is marking {len(ids)} application(s). Refresh in a minute to see the results.")
    else:
        flash("Select at least one submitted application.")


@bp.route("/manage/<int:pid>/form", methods=["GET", "POST"])
@login_required
def builder(pid):
    p = programme_or_404(pid, "admin")
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        fid = number(f.get("id"))
        if action == "archive":
            run("UPDATE fields SET archived=1 WHERE id=? AND programme_id=?", fid, pid)
            run("UPDATE fields SET show_if_field=NULL WHERE show_if_field=? AND programme_id=?", fid, pid)
        elif f.get("label", "").strip() and f.get("type") in forms.FIELD_TYPES:
            parent = number(f.get("show_if_field")) or None
            if parent and (parent == fid or not one("SELECT 1 FROM fields WHERE id=? AND programme_id=?", parent, pid)):
                parent = None
            map_to = f.get("map_to") if f.get("map_to") in ("applicant_name", "business", "email", "phone", "location", "category") else ""
            row = (f["label"].strip(), f["type"], 1 if f.get("required") else 0, f.get("help", ""), f.get("options", "").replace("\r", ""),
                   min(max(number(f.get("max_mb"), 10), 1), 250), number(f.get("position")), parent, f.get("show_if_value", "").strip(), map_to)
            if f["type"] in ("select", "radio", "multiselect") and not row[4].strip():
                flash("Add at least one choice.")
                return back("admin.builder", pid=pid)
            if fid:
                run("UPDATE fields SET label=?,type=?,required=?,help=?,options=?,max_mb=?,position=?,show_if_field=?,show_if_value=?,map_to=? WHERE id=? AND programme_id=?", *row, fid, pid)
            else:
                run("INSERT INTO fields(label,type,required,help,options,max_mb,position,show_if_field,show_if_value,map_to,programme_id) VALUES(?,?,?,?,?,?,?,?,?,?,?)", *row, pid)
        audit(pid, "form changed", action or fid)
        return back("admin.builder", pid=pid)
    return render_template("builder.html", p=p, fields=forms.fields_for(pid), types=forms.FIELD_TYPES)


@bp.route("/manage/<int:pid>/criteria", methods=["GET", "POST"])
@login_required
def criteria(pid):
    p = programme_or_404(pid, "admin")
    if request.method == "POST":
        f = request.form
        stage = f.get("stage") if f.get("stage") in ("review", "pitch") else "review"
        table = "review_scores" if stage == "review" else "pitch_scores"
        used = one(f"SELECT 1 FROM {table} s JOIN criteria c ON c.id=s.criterion_id WHERE c.programme_id=?", pid)
        if used:
            flash("Scoring has started for this stage, so the rubric is locked.")
        elif f.get("action") == "delete":
            run("DELETE FROM criteria WHERE id=? AND programme_id=?", number(f.get("id")), pid)
        elif f.get("name", "").strip() and number(f.get("max_score")) > 0:
            run("INSERT INTO criteria(programme_id,stage,name,max_score,guidance,position) VALUES(?,?,?,?,?,?)",
                pid, stage, f["name"].strip(), number(f["max_score"]), f.get("guidance", ""), number(f.get("position"), 99))
        audit(pid, "rubric changed", stage)
        return back("admin.criteria", pid=pid)
    rows = q("SELECT * FROM criteria WHERE programme_id=? ORDER BY stage,position,id", pid)
    return render_template("criteria.html", p=p, stages={s: [r for r in rows if r["stage"] == s] for s in ("review", "pitch")})


def review_totals(pid):
    """Average of completed reviews per application."""
    return {r["application_id"]: (round(r["avg"], 2), r["n"]) for r in q("""
        SELECT application_id, AVG(total) avg, COUNT(*) n FROM (
          SELECT s.application_id, s.user_id, SUM(s.score) total FROM review_scores s
          JOIN review_assignments r ON r.application_id=s.application_id AND r.user_id=s.user_id AND r.submitted_at IS NOT NULL
          JOIN applications a ON a.id=s.application_id WHERE a.programme_id=? GROUP BY s.application_id, s.user_id)
        GROUP BY application_id""", pid)}


@bp.route("/manage/<int:pid>/applications", methods=["GET", "POST"])
@login_required
def applications(pid):
    p = programme_or_404(pid, *STAFF)
    if request.method == "POST":
        programme_or_404(pid, "admin")
        ids = [number(i) for i in request.form.getlist("ids")]
        action, value = request.form.get("action"), request.form.get("value")
        if action == "ai":
            rows = [one("SELECT id FROM applications WHERE id=? AND programme_id=? AND status!='draft' AND imported=0", i, pid) for i in ids]
            mark_with_ai(p, [r["id"] for r in rows if r])
            return back("admin.applications", pid=pid)
        done = skipped = 0
        for aid in ids:
            a = one("SELECT * FROM applications WHERE id=? AND programme_id=?", aid, pid)
            if not a or a["status"] == "draft":  # a draft is never a completed application
                skipped += 1
                continue
            if action == "status" and value in APP_STATUSES and value != "draft":
                run("UPDATE applications SET status=?, updated=? WHERE id=?", value, now(), aid)
                audit(pid, "status changed", f"#{aid} {a['status']} -> {value}")
            elif action == "assign" and one("SELECT 1 FROM members WHERE programme_id=? AND user_id=?", pid, number(value)):
                run("INSERT OR IGNORE INTO review_assignments(application_id,user_id) VALUES(?,?)", aid, number(value))
                if a["status"] == "submitted":
                    run("UPDATE applications SET status='under_review' WHERE id=?", aid)
            elif action == "notify" and a["status"] in ("shortlisted", "standby", "not_selected"):
                messaging.send_application(p, a["status"], a)
            else:
                skipped += 1
                continue
            done += 1
        flash(f"{done} updated." + (f" {skipped} skipped (drafts or not applicable)." if skipped else ""))
        return back("admin.applications", pid=pid)
    status, search, sort = request.args.get("status", ""), request.args.get("q", "").strip(), request.args.get("sort", "")
    sql, args = "SELECT * FROM applications WHERE programme_id=?", [pid]
    if status == "followup":
        sql += " AND followup=1"
    elif status in APP_STATUSES:
        sql += " AND status=? AND followup=0"
        args.append(status)
    if search:
        sql += " AND (applicant_name LIKE ? OR business LIKE ? OR email LIKE ? OR location LIKE ?)"
        args += [f"%{search}%"] * 4
    rows = q(sql + " ORDER BY id", *args)
    totals = review_totals(pid)
    if sort == "score":
        rows = sorted(rows, key=lambda r: -totals.get(r["id"], (-1, 0))[0])
    marks = ai.results(pid) if p["ai_enabled"] else {}
    if sort == "ai":
        rows = sorted(rows, key=lambda r: -(marks.get(r["id"], {}).get("total") if marks.get(r["id"], {}).get("total") is not None else -1))
    percents = {r["id"]: forms.missing(r)[1] for r in rows if r["status"] == "draft" and not r["imported"]}
    reviewers = q("SELECT DISTINCT u.id,u.name FROM members m JOIN users u ON u.id=m.user_id WHERE m.programme_id=?", pid)
    return render_template("applications.html", p=p, rows=rows, totals=totals, percents=percents,
                           reviewers=reviewers, statuses=APP_STATUSES, status=status, search=search, sort=sort, marks=marks)


@bp.route("/manage/<int:pid>/applications/<int:aid>", methods=["GET", "POST"])
@login_required
def applicant(pid, aid):
    p = programme_or_404(pid, *STAFF)
    a = one("SELECT * FROM applications WHERE id=? AND programme_id=?", aid, pid) or abort(404)
    if request.method == "POST":
        f = request.form
        run("UPDATE applications SET admin_note=?, email=?, phone=?, location=? WHERE id=?",
            f.get("admin_note", ""), f.get("email", "").strip(), f.get("phone", "").strip(), f.get("location", "").strip(), aid)
        audit(pid, "applicant record edited", aid)
        flash("Saved.")
        return back("admin.applicant", pid=pid, aid=aid)
    reviews = q("""SELECT u.name, r.submitted_at, r.comment, SUM(s.score) total FROM review_assignments r
                   JOIN users u ON u.id=r.user_id LEFT JOIN review_scores s ON s.application_id=r.application_id AND s.user_id=r.user_id
                   WHERE r.application_id=? GROUP BY r.user_id""", aid)
    return render_template("applicant.html", p=p, a=a, fields=forms.fields_for(pid), values=forms.answers(aid),
                           files=forms.files_for(aid), reviews=reviews,
                           mark=ai.results(pid).get(aid) if p["ai_enabled"] else None,
                           messages=q("SELECT * FROM messages WHERE application_id=? ORDER BY id DESC", aid))


@bp.post("/manage/<int:pid>/applications/<int:aid>/ai")
@login_required
def ai_one(pid, aid):
    p = programme_or_404(pid, "admin")
    a = one("SELECT * FROM applications WHERE id=? AND programme_id=?", aid, pid) or abort(404)
    mark_with_ai(p, [aid] if a["status"] != "draft" and not a["imported"] else [])
    return back("admin.applicant", pid=pid, aid=aid)


@bp.post("/manage/<int:pid>/import")
@login_required
def import_csv(pid):
    programme_or_404(pid, "admin")
    upload = request.files.get("csv")
    try:
        rows = list(csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig"))))
    except (AttributeError, UnicodeDecodeError, csv.Error):
        flash("Choose a UTF-8 CSV file.")
        return back("admin.applications", pid=pid)
    added = 0
    for row in rows:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if k}
        if not (row.get("name") or row.get("business")):
            continue
        status = row.get("status", "submitted").lower().replace(" ", "_")
        status = status if status in APP_STATUSES else "submitted"
        db().execute("INSERT INTO applications(programme_id,applicant_name,business,email,phone,location,category,status,created,updated,imported) VALUES(?,?,?,?,?,?,?,?,?,?,1)",
                     (pid, row.get("name", ""), row.get("business", ""), row.get("email", ""), row.get("phone", ""),
                      row.get("location", ""), row.get("category", ""), status, now(), now()))
        added += 1
    db().commit()
    audit(pid, "CSV import", added)
    flash(f"Imported {added} records.")
    return back("admin.applications", pid=pid)


@bp.route("/reviews")
@login_required
def my_reviews():
    rows = q("""SELECT a.id, a.business, a.applicant_name, p.name programme, r.submitted_at FROM review_assignments r
                JOIN applications a ON a.id=r.application_id JOIN programmes p ON p.id=a.programme_id WHERE r.user_id=?""", g.user["id"])
    return render_template("reviews.html", rows=rows)


@bp.route("/reviews/<int:aid>", methods=["GET", "POST"])
@login_required
def review(aid):
    mine = one("SELECT * FROM review_assignments WHERE application_id=? AND user_id=?", aid, g.user["id"]) or abort(403)
    a = one("SELECT * FROM applications WHERE id=?", aid)
    crit = q("SELECT * FROM criteria WHERE programme_id=? AND stage='review' ORDER BY position,id", a["programme_id"])
    if not roles(a["programme_id"]):
        abort(403)
    if request.method == "POST":
        scores, errors = read_scores(request.form, crit)
        for e in errors:
            flash(e)
        if not errors:
            for cid, value in scores.items():
                db().execute("INSERT OR REPLACE INTO review_scores VALUES(?,?,?,?)", (aid, g.user["id"], cid, value))
            run("UPDATE review_assignments SET submitted_at=?, comment=? WHERE application_id=? AND user_id=?",
                now(), request.form.get("comment", ""), aid, g.user["id"])
            audit(a["programme_id"], "review submitted", aid)
            flash("Review saved.")
            return back("admin.my_reviews")
    saved = {r["criterion_id"]: r["score"] for r in q("SELECT * FROM review_scores WHERE application_id=? AND user_id=?", aid, g.user["id"])}
    return render_template("score.html", title=f"Review: {a['business'] or a['applicant_name']}", a=a, criteria=crit, saved=saved,
                           comment=mine["comment"], fields=forms.fields_for(a["programme_id"]), values=forms.answers(aid),
                           files=forms.files_for(aid), locked=False)
