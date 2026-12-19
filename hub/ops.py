"""Messages, awards, mentorship, team, tasks, reports and audit."""
import csv, io
from datetime import datetime, timedelta
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for
from openpyxl import Workbook
from openpyxl.styles import Font
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape
from . import forms, messaging
from .core import (STAFF, TZ, audit, db, is_open, login_required, now, number, one, programme_or_404, q, roles, run)

bp = Blueprint("ops", __name__)


def draft_reminders(p, min_gap_hours=48):
    """Remind draft owners, at most once per gap. Only while applications are open."""
    if not is_open(p):
        return 0
    cutoff = (datetime.now(TZ) - timedelta(hours=min_gap_hours)).strftime("%Y-%m-%dT%H:%M:%S")
    sent = 0
    for a in q("SELECT * FROM applications WHERE programme_id=? AND status='draft' AND imported=0", p["id"]):
        if one("SELECT 1 FROM messages WHERE application_id=? AND key='draft_reminder' AND created>?", a["id"], cutoff):
            continue
        still, _ = forms.missing(a)
        if messaging.send_application(p, "draft_reminder", a, missing=", ".join(still) or "just press Submit",
                                      closes=p["closes_at"].replace("T", " ") or "soon"):
            sent += 1
    return sent


@bp.route("/manage/<int:pid>/messages", methods=["GET", "POST"])
@login_required
def messages(pid):
    p = programme_or_404(pid, *STAFF)
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        if action == "reminders":
            flash(f"{draft_reminders(p)} draft reminders created.")
        elif action == "bulk":
            group = f.get("group")
            where = {"all": "status!='draft' AND followup=0", "shortlisted": "status='shortlisted'", "standby": "status='standby'",
                     "followup": "followup=1", "drafts": "status='draft'"}.get(group)
            if where and f.get("subject", "").strip() and f.get("body", "").strip():
                n = 0
                for a in q(f"SELECT * FROM applications WHERE programme_id=? AND {where}", pid):
                    n += bool(messaging.send(p, "general", to_email=a["email"], phone=a["phone"], name=a["applicant_name"] or a["business"],
                                             application_id=a["id"], channel="whatsapp" if f.get("channel") == "whatsapp" else "email",
                                             subject=f["subject"], body=f["body"], business=a["business"]))
                flash(f"{n} messages created (records without a contact were skipped).")
            else:
                flash("Choose who to message and write a subject and message.")
        elif action == "template" and f.get("key") in messaging.DEFAULTS:
            programme_or_404(pid, "admin")
            run("INSERT INTO templates(programme_id,key,subject,body) VALUES(?,?,?,?) ON CONFLICT(programme_id,key) DO UPDATE SET subject=excluded.subject, body=excluded.body",
                pid, f["key"], f.get("subject", ""), f.get("body", "").replace("\r", ""))
            flash("Template saved.")
        else:
            m = one("SELECT * FROM messages WHERE id=? AND programme_id=?", number(f.get("id")), pid) or abort(404)
            if action == "mark_sent":
                run("UPDATE messages SET status='sent', sent_at=? WHERE id=?", now(), m["id"])
            elif action == "retry":
                messaging.deliver(m["id"])
            elif action == "response":
                run("UPDATE messages SET response=? WHERE id=?", f.get("response", "")[:500], m["id"])
        audit(pid, f"message {action}", f.get("id") or f.get("group") or f.get("key") or "")
        return redirect(url_for("ops.messages", pid=pid))
    rows = q("SELECT * FROM messages WHERE programme_id=? ORDER BY id DESC LIMIT 500", pid)
    templates = {k: messaging.template(pid, k) for k in messaging.DEFAULTS}
    return render_template("messages.html", p=p, rows=rows, templates=templates, wa=messaging.whatsapp_link, smtp=messaging.smtp_ready())


@bp.route("/manage/<int:pid>/awards", methods=["GET", "POST"])
@login_required
def awards(pid):
    p = programme_or_404(pid, *STAFF)
    if request.method == "POST":
        programme_or_404(pid, "admin")
        f = request.form
        if f.get("action") == "add":
            a = one("SELECT * FROM applications WHERE id=? AND programme_id=? AND status!='draft'", number(f.get("application_id")), pid)
            if a and f.get("title", "").strip() and number(f.get("amount")) >= 0:
                run("INSERT INTO awards(programme_id,application_id,title,amount) VALUES(?,?,?,?)", pid, a["id"], f["title"].strip(), number(f.get("amount")))
                audit(pid, "award recorded", f"{f['title']} {f.get('amount')} to #{a['id']}")
        else:
            w = one("SELECT * FROM awards WHERE id=? AND programme_id=?", number(f.get("id")), pid) or abort(404)
            status = f.get("status") if f.get("status") in ("pending", "approved", "paid") else w["status"]
            if status == "paid" and not f.get("payment_ref", "").strip():
                flash("Enter the payment reference before marking it paid.")
            else:
                run("UPDATE awards SET status=?, payment_ref=?, paid_on=?, confirmed=? WHERE id=?", status,
                    f.get("payment_ref", "").strip(), f.get("paid_on", ""), 1 if f.get("confirmed") else 0, w["id"])
                audit(pid, "award updated", f"#{w['id']} {status}")
        return redirect(url_for("ops.awards", pid=pid))
    rows = q("SELECT w.*, a.business, a.applicant_name FROM awards w JOIN applications a ON a.id=w.application_id WHERE w.programme_id=?", pid)
    pool = q("SELECT * FROM applications WHERE programme_id=? AND status!='draft' ORDER BY business", pid)
    return render_template("awards.html", p=p, rows=rows, pool=pool)


@bp.route("/manage/<int:pid>/mentorship", methods=["GET", "POST"])
@login_required
def mentorship(pid):
    p = programme_or_404(pid, *STAFF, "mentor")
    staff = bool(roles(pid) & set(STAFF))
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        if action == "create":
            programme_or_404(pid, "admin", "lead")
            mentor = number(f.get("mentor_id")) or None
            if mentor and not one("SELECT 1 FROM members WHERE programme_id=? AND user_id=? AND role='mentor'", pid, mentor):
                mentor = None
            if f.get("title", "").strip():
                run("INSERT INTO sessions_(programme_id,title,starts_at,link,mentor_id) VALUES(?,?,?,?,?)", pid, f["title"].strip(), f.get("starts_at", ""), f.get("link", ""), mentor)
        else:
            s = one("SELECT * FROM sessions_ WHERE id=? AND programme_id=?", number(f.get("session_id")), pid) or abort(404)
            if not staff and s["mentor_id"] != g.user["id"]:
                abort(403)
            if action == "enrol":
                programme_or_404(pid, "admin", "lead")
                group = {"shortlisted": "status='shortlisted'", "followup": "followup=1", "winners": "id IN (SELECT application_id FROM awards)"}.get(f.get("group"))
                if group:
                    for a in q(f"SELECT * FROM applications WHERE programme_id=? AND {group}", pid):
                        if not one("SELECT 1 FROM session_people WHERE session_id=? AND application_id=?", s["id"], a["id"]):
                            run("INSERT INTO session_people(session_id,application_id) VALUES(?,?)", s["id"], a["id"])
                            messaging.send_application(p, "session_invite", a, event=s["title"], date=s["starts_at"].replace("T", " "), venue=s["link"])
            elif action == "record":
                run("UPDATE session_people SET attended=?, progress=? WHERE session_id=? AND application_id=?",
                    f.get("attended", ""), f.get("progress", ""), s["id"], number(f.get("application_id")))
            elif action == "notes":
                run("UPDATE sessions_ SET notes=? WHERE id=?", f.get("notes", ""), s["id"])
        audit(pid, f"mentorship {action}", f.get("session_id") or f.get("title"))
        return redirect(url_for("ops.mentorship", pid=pid))
    rows = q("SELECT s.*, u.name mentor FROM sessions_ s LEFT JOIN users u ON u.id=s.mentor_id WHERE s.programme_id=?", pid)
    if not staff:  # mentors see only their own sessions
        rows = [r for r in rows if r["mentor_id"] == g.user["id"]]
    people = {s["id"]: q("SELECT sp.*, a.business, a.applicant_name FROM session_people sp JOIN applications a ON a.id=sp.application_id WHERE sp.session_id=?", s["id"]) for s in rows}
    mentors = q("SELECT u.id,u.name FROM members m JOIN users u ON u.id=m.user_id WHERE m.programme_id=? AND m.role='mentor'", pid)
    return render_template("mentorship.html", p=p, rows=rows, people=people, mentors=mentors, staff=staff)


@bp.route("/manage/<int:pid>/team", methods=["GET", "POST"])
@login_required
def team(pid):
    p = programme_or_404(pid, *STAFF)
    if request.method == "POST":
        f, action = request.form, request.form.get("action")
        if action in ("add_member", "remove_member", "reset"):
            programme_or_404(pid, "admin")
        if action == "add_member" and f.get("role") in ("admin", "lead", "member", "mentor"):
            user = one("SELECT * FROM users WHERE email=?", f.get("email", "").strip())
            if user:
                run("INSERT OR IGNORE INTO members VALUES(?,?,?)", pid, user["id"], f["role"])
                flash("Added.")
            else:
                flash("Ask them to create an account first, then add their email here.")
        elif action == "remove_member":
            uid = number(f.get("user_id"))
            if uid == g.user["id"] and f.get("role") == "admin":
                flash("You cannot remove your own administrator role.")
            else:
                run("DELETE FROM members WHERE programme_id=? AND user_id=? AND role=?", pid, uid, f.get("role"))
        elif action == "reset":
            # Super administrators only: a reset link gives access to the whole account.
            user = one("SELECT * FROM users WHERE email=?", f.get("email", "").strip())
            if not g.user["is_super"]:
                abort(403)
            if user:
                from .public import reset_link
                flash(f"Send this link privately (valid 2 hours): {reset_link(user['id'])}")
        elif action == "task" and f.get("title", "").strip():
            assignee = number(f.get("assignee_id")) or None
            if assignee and not one("SELECT 1 FROM members WHERE programme_id=? AND user_id=?", pid, assignee):
                assignee = None
            run("INSERT INTO tasks(programme_id,title,assignee_id,due) VALUES(?,?,?,?)", pid, f["title"].strip(), assignee, f.get("due", ""))
        elif action == "task_status" and f.get("status") in ("todo", "doing", "done"):
            run("UPDATE tasks SET status=? WHERE id=? AND programme_id=?", f["status"], number(f.get("id")), pid)
        audit(pid, f"team {action}", f.get("email") or f.get("title") or f.get("id") or "")
        return redirect(url_for("ops.team", pid=pid))
    members = q("SELECT m.role, u.id, u.name, u.email FROM members m JOIN users u ON u.id=m.user_id WHERE m.programme_id=? ORDER BY u.name", pid)
    tasks = q("SELECT t.*, u.name assignee FROM tasks t LEFT JOIN users u ON u.id=t.assignee_id WHERE t.programme_id=? ORDER BY t.status='done', t.due", pid)
    return render_template("team.html", p=p, members=members, tasks=tasks)


def report_sections(pid):
    def group(col):
        return [[r[0] or "Not given", r[1]] for r in q(f"SELECT {col}, COUNT(*) FROM applications WHERE programme_id=? AND status!='draft' AND followup=0 GROUP BY {col}", pid)]
    total = one("SELECT COUNT(*) n, SUM(status='draft') d FROM applications WHERE programme_id=? AND followup=0", pid)
    n, d = total["n"], total["d"] or 0
    from .judging import ranking
    p = one("SELECT * FROM programmes WHERE id=?", pid)
    if p["recorded_started"]:
        n, d = p["recorded_started"], p["recorded_started"] - p["recorded_submitted"]
    sections = [
        ("Summary", ["Measure", "Value"], [["Applications started", n], ["Drafts", d], ["Submitted", n - d],
                                          ["Completion rate %", round(100 * (n - d) / n, 1) if n else 0]]),
        ("By location", ["Location", "Submitted"], group("location")),
        ("By category", ["Category", "Submitted"], group("category")),
        ("Applications", ["ID", "Name", "Business", "Email", "Phone", "Location", "Category", "Status", "Follow-up", "Review average"], None),
        ("Pitch attendance", ["Event", "Business", "Status", "Mode"],
         [list(r) for r in q("SELECT e.name, COALESCE(NULLIF(a.business,''),a.applicant_name), pi.status, pi.mode FROM pitches pi JOIN events e ON e.id=pi.event_id JOIN applications a ON a.id=pi.application_id WHERE e.programme_id=?", pid)]),
        ("Pitch ranking", ["Event", "Rank", "Business", "Average", "Judges"],
         [[e["name"], r["rank"], r["business"] or r["applicant_name"], r["average"], r["judges"]] for e in q("SELECT * FROM events WHERE programme_id=?", pid) for r in ranking(e["id"])]),
        ("Awards", ["Award", "Business", "Amount (NGN)", "Status", "Reference", "Confirmed"],
         [list(r) for r in q("SELECT w.title, COALESCE(NULLIF(a.business,''),a.applicant_name), w.amount, w.status, w.payment_ref, CASE w.confirmed WHEN 1 THEN 'Yes' ELSE 'No' END FROM awards w JOIN applications a ON a.id=w.application_id WHERE w.programme_id=?", pid)]),
        ("Mentorship", ["Session", "Business", "Attended", "Progress"],
         [list(r) for r in q("SELECT s.title, COALESCE(NULLIF(a.business,''),a.applicant_name), sp.attended, sp.progress FROM session_people sp JOIN sessions_ s ON s.id=sp.session_id JOIN applications a ON a.id=sp.application_id WHERE s.programme_id=?", pid)]),
        ("Communication", ["Type", "Messages", "Sent", "With response"],
         [list(r) for r in q("SELECT key, COUNT(*), SUM(status='sent'), SUM(response!='') FROM messages WHERE programme_id=? GROUP BY key", pid)]),
    ]
    from .admin import review_totals
    totals = review_totals(pid)
    apps = [[a["id"], a["applicant_name"], a["business"], a["email"], a["phone"], a["location"], a["category"], a["status"],
             "Yes" if a["followup"] else "", totals.get(a["id"], ("", 0))[0]]
            for a in q("SELECT * FROM applications WHERE programme_id=? ORDER BY id", pid)]
    return [(t, h, apps if t == "Applications" else r) for t, h, r in sections]


def safe(v):
    """Stop spreadsheet programs treating user text as a formula."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return "" if v is None else v


@bp.route("/manage/<int:pid>/reports")
@login_required
def reports(pid):
    p = programme_or_404(pid, *STAFF)
    fmt = request.args.get("format")
    sections = report_sections(pid)
    if not fmt:
        return render_template("reports.html", p=p, sections=sections)
    audit(pid, "report exported", fmt)
    name = f"{p['slug']}-report.{fmt}"
    out = io.BytesIO()
    if fmt == "csv":
        text = io.StringIO()
        w = csv.writer(text)
        _, header, rows = next(s for s in sections if s[0] == "Applications")
        w.writerow(header)
        w.writerows([[safe(v) for v in r] for r in rows])
        data, mime = text.getvalue().encode("utf-8-sig"), "text/csv"
    elif fmt == "xlsx":
        wb = Workbook()
        wb.remove(wb.active)
        for title, header, rows in sections:
            ws = wb.create_sheet(title)
            ws.append(header)
            for r in rows:
                ws.append([safe(v) for v in r])
            for cell in ws[1]:
                cell.font = Font(bold=True)
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(max(len(str(c.value or "")) for c in col) + 3, 45)
        wb.save(out)
        data, mime = out.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "pdf":
        styles = getSampleStyleSheet()
        story = [Paragraph(escape(p["name"]) + " report", styles["Title"])]
        if p["historical_note"]:
            story.append(Paragraph(escape(p["historical_note"]), styles["Normal"]))
        for title, header, rows in sections:
            if title == "Applications" or not rows:
                continue
            story += [Spacer(1, 10), Paragraph(title, styles["Heading2"])]
            cells = [[Paragraph(escape("" if v is None else str(v)), styles["BodyText"]) for v in r] for r in [header] + rows]
            table = Table(cells, repeatRows=1, colWidths=[450 / len(header)] * len(header))
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .4, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story.append(table)
        SimpleDocTemplate(out, title=p["name"]).build(story)
        data, mime = out.getvalue(), "application/pdf"
    else:
        abort(404)
    return Response(data, mimetype=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@bp.route("/manage/<int:pid>/audit")
@login_required
def audit_log(pid):
    p = programme_or_404(pid, "admin", "lead")
    rows = q("SELECT l.*, u.name FROM audit l LEFT JOIN users u ON u.id=l.user_id WHERE l.programme_id=? ORDER BY l.id DESC LIMIT 500", pid)
    return render_template("audit.html", p=p, rows=rows)
