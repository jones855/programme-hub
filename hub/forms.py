"""Dynamic application form: validation, completion and uploads."""
import os, re, uuid, zipfile
from flask import current_app
from .core import db, now, one, q, run

FIELD_TYPES = ["text", "textarea", "email", "phone", "select", "radio", "multiselect",
               "date", "file", "video", "consent"]
DOC_EXT = {"pdf", "doc", "docx", "jpg", "jpeg", "png"}
VIDEO_EXT = {"mp4", "mov", "webm", "m4v", "3gp"}


def fields_for(pid):
    return q("SELECT * FROM fields WHERE programme_id=? AND archived=0 ORDER BY position,id", pid)


def options(field):
    return [o.strip() for o in field["options"].splitlines() if o.strip()]


def answers(app_id):
    return {r["field_id"]: r["value"] for r in q("SELECT * FROM responses WHERE application_id=?", app_id)}


def files_for(app_id):
    return {r["field_id"]: r for r in q("SELECT * FROM files WHERE application_id=? ORDER BY id", app_id)}


def visible(field, values):
    if not field["show_if_field"]:
        return True
    return field["show_if_value"] in (values.get(field["show_if_field"]) or "").split("\n")


def missing(application):
    """Labels of required, visible fields that have no answer yet."""
    values, files = answers(application["id"]), files_for(application["id"])
    out, required = [], 0
    for f in fields_for(application["programme_id"]):
        if not f["required"] or not visible(f, values):
            continue
        required += 1
        has = bool(values.get(f["id"], "").strip())
        if f["type"] in ("file", "video"):
            has = has or f["id"] in files
        if not has:
            out.append(f["label"])
    percent = 100 if not required else round(100 * (required - len(out)) / required)
    return out, percent


def looks_right(stream, ext):
    head = stream.read(16)
    stream.seek(0)
    if ext == "pdf":
        return head.startswith(b"%PDF")
    if ext == "png":
        return head.startswith(b"\x89PNG")
    if ext in ("jpg", "jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == "docx":
        ok = zipfile.is_zipfile(stream)
        stream.seek(0)
        return ok
    if ext == "doc":
        return head.startswith(b"\xd0\xcf\x11\xe0")
    if ext == "webm":
        return head.startswith(b"\x1a\x45\xdf\xa3")
    return head[4:8] in (b"ftyp", b"moov", b"mdat", b"wide")  # mp4/mov/m4v/3gp


def save_file(application, field, upload):
    """Store a validated upload. Returns an error message or None."""
    name = os.path.basename(upload.filename.replace("\\", "/"))[:150]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    allowed = VIDEO_EXT if field["type"] == "video" else DOC_EXT
    if ext not in allowed:
        return f"{field['label']}: use one of these file types: {', '.join(sorted(allowed))}."
    upload.stream.seek(0, os.SEEK_END)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if not size:
        return f"{field['label']}: the file is empty."
    if size > field["max_mb"] * 1024 * 1024:
        return f"{field['label']}: the file is larger than {field['max_mb']} MB."
    if not looks_right(upload.stream, ext):
        return f"{field['label']}: the file does not look like a real .{ext} file."
    stored = f"{uuid.uuid4().hex}.{ext}"
    folder = os.path.join(current_app.config["DATA"], "uploads")
    try:
        upload.save(os.path.join(folder, stored))
    except OSError:
        return f"{field['label']}: the upload failed. Please try again."
    for old in q("SELECT * FROM files WHERE application_id=? AND field_id=?", application["id"], field["id"]):
        path = os.path.join(folder, old["stored"])
        if os.path.exists(path):
            os.remove(path)
    db().execute("DELETE FROM files WHERE application_id=? AND field_id=?", (application["id"], field["id"]))
    run("INSERT INTO files(application_id,field_id,stored,original,size,created) VALUES(?,?,?,?,?,?)",
        application["id"], field["id"], stored, name, size, now())


def save_answers(application, form, files):
    """Save whatever is valid (drafts keep progress); return errors for the rest."""
    errors, copy = [], {}
    for f in fields_for(application["programme_id"]):
        key, kind = f"f{f['id']}", f["type"]
        if kind == "multiselect":
            value = "\n".join(v for v in form.getlist(key) if v in options(f))
        elif kind == "consent":
            value = "yes" if form.get(key) else ""
        else:
            value = form.get(key, "").strip()[:10000]
        if value:
            bad = ((kind == "email" and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value)) or
                   (kind == "phone" and not re.fullmatch(r"\+?[\d\s()-]{7,20}", value)) or
                   (kind == "date" and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)) or
                   (kind in ("select", "radio") and value not in options(f)) or
                   (kind == "video" and not re.match(r"https?://", value)))
            if bad:
                errors.append(f"{f['label']}: check this answer.")
                continue
        db().execute("INSERT INTO responses VALUES(?,?,?) ON CONFLICT(application_id,field_id) DO UPDATE SET value=excluded.value",
                     (application["id"], f["id"], value))
        if f["map_to"]:
            copy[f["map_to"]] = value
        upload = files.get(key + "_file")
        if upload and upload.filename:
            error = save_file(application, f, upload)
            if error:
                errors.append(error)
    for column, value in copy.items():
        if column in ("applicant_name", "business", "email", "phone", "location", "category") and value:
            db().execute(f"UPDATE applications SET {column}=? WHERE id=?", (value, application["id"]))
    db().execute("UPDATE applications SET updated=? WHERE id=?", (now(), application["id"]))
    db().commit()
    return errors
