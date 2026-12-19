"""Every message is recorded. Email sends by SMTP when configured; WhatsApp is click-to-send."""
import os, re, smtplib, ssl
from email.message import EmailMessage
from urllib.parse import quote
from flask import current_app
from .core import now, one, q, run

DEFAULTS = {
    "application_received": ("We received your application for {programme}",
        "Hello {name},\n\nYour application for {programme} has been submitted successfully.\n\nYou can check its status here: {link}"),
    "draft_reminder": ("Your {programme} application is not submitted yet",
        "Hello {name},\n\nYou started an application but have not submitted it. A saved draft is not a submission.\n\nStill needed: {missing}\nCloses: {closes}\n\nFinish it here: {link}"),
    "shortlisted": ("You have been shortlisted for {programme}",
        "Congratulations {name}!\n\n{business} has been shortlisted for {programme}.\n\nPlease prepare to explain the problem you solve, your solution, what makes you different, your progress and how you will use the grant.\n\n{link}"),
    "standby": ("You are on standby for {programme}",
        "Hello {name},\n\nYou are on the standby list for {programme}. Please stay prepared in case a place becomes available."),
    "not_selected": ("Your {programme} application",
        "Hello {name},\n\nThank you for applying to {programme}. You were not selected this time. We encourage you to keep building and apply again."),
    "pitch_invite": ("Invitation to pitch: {event}",
        "Hello {name},\n\nYou are invited to pitch at {event}.\nDate: {date}\nVenue: {venue}\n\nPlease confirm whether you can attend (in person or virtually): {link}"),
    "judge_invite": ("Invitation to judge {programme}",
        "Dear {name},\n\nWe would like to invite you to serve as a judge for {programme}. Judges listen to each pitch and score it independently against a set rubric.\n\nPlease accept or decline here: {link}\n\nThis is an invitation; you are only listed as a judge once you accept."),
    "judge_reminder": ("Reminder: will you judge {programme}?",
        "Dear {name},\n\nWe have not yet received your answer to our invitation to judge {programme}. Please accept or decline here: {link}"),
    "session_invite": ("Business class: {event}",
        "Hello {name},\n\nYou are invited to {event}.\nDate: {date}\nJoin: {venue}"),
    "general": ("A message about {programme}", "Hello {name},\n\n"),
}


def template(pid, key):
    row = one("SELECT * FROM templates WHERE programme_id=? AND key=?", pid, key)
    return (row["subject"], row["body"]) if row else DEFAULTS[key]


def fill(text, values):
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), text)


def smtp_ready():
    return bool(os.environ.get("SMTP_HOST"))


def smtp_send(to, subject, body):
    msg = EmailMessage()
    msg["From"] = os.environ.get("SMTP_FROM") or os.environ["SMTP_USER"]
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
        s.starttls(context=ssl.create_default_context())
        if os.environ.get("SMTP_USER"):
            s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
        s.send_message(msg)


def send_plain(to, subject, body):
    """Account emails (verify, reset). Not stored in the message log: they contain one-time links."""
    if not smtp_ready():
        return False
    try:
        smtp_send(to, subject.replace("\n", " "), body)
        return True
    except Exception:
        current_app.logger.exception("account email failed")
        return False


def deliver(mid):
    m = one("SELECT * FROM messages WHERE id=?", mid)
    if m["channel"] != "email" or not smtp_ready():
        return
    try:
        smtp_send(m["recipient"], m["subject"], m["body"])
        run("UPDATE messages SET status='sent', sent_at=?, error='' WHERE id=?", now(), mid)
    except Exception as exc:  # recorded and shown to the administrator
        run("UPDATE messages SET status='failed', error=? WHERE id=?", str(exc)[:300], mid)


def send(programme, key, *, to_email="", phone="", name="", application_id=None, judge_id=None,
         channel="email", subject=None, body=None, **values):
    recipient = to_email if channel == "email" else phone
    if not recipient:
        return None
    default_subject, default_body = template(programme["id"], key)
    values.update(name=name or "there", programme=programme["name"])
    values.setdefault("link", current_app.config["BASE_URL"])
    mid = run("INSERT INTO messages(programme_id,application_id,judge_id,channel,recipient,subject,body,key,created) VALUES(?,?,?,?,?,?,?,?,?)",
              programme["id"], application_id, judge_id, channel, recipient,
              fill(subject or default_subject, values).replace("\n", " "), fill(body or default_body, values), key, now())
    deliver(mid)
    return mid


def send_application(programme, key, a, **kw):
    """Email if we have an address, otherwise a WhatsApp draft."""
    values = dict(business=a["business"] or "Your venture",
                  link=f"{current_app.config['BASE_URL']}/applications/{a['id']}")
    values.update(kw)
    return send(programme, key, to_email=a["email"], phone=a["phone"], name=a["applicant_name"] or a["business"],
                application_id=a["id"], channel="email" if a["email"] else "whatsapp", **values)


def whatsapp_link(m):
    digits = re.sub(r"\D", "", m["recipient"])
    if digits.startswith("0"):
        digits = "234" + digits[1:]
    return f"https://wa.me/{digits}?text={quote(m['body'])}"
