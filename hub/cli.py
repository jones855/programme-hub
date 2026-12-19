import os, sqlite3, stat, sys
import click
from flask import current_app
from .core import db, now, one, q, run
from . import presets

SHORTLIST = ["FEnergy Gas Services", "Mediva Healthcare", "TheraPack", "EduPREP", "IY TRENDZ", "Omnia Technology",
             "Bissicent", "Instant Woqman Limited", "Market Padi", "Copysole"]
# Names as recorded on pitch day, matched to shortlist spellings.
PITCHED = ["FEnergy Gas Services", "Bissicent", "TheraPack", "IY TRENDZ", "Copysole"]
FOLLOWUP = ["Helen Eseoghene Idudu", "Othuke Oreva", "Ebikeyen Faustina", "Ituru Eloho", "Odeje Destiny",
            "Deborah Ikhenoba", "Adeniyi Ajiri"]
NOTE = ("Imported from the written project record. YouPitch dashboard: 61 applications, 21 submitted, 40 drafts. "
        "Only the shortlist, pitch participants, awards and follow-up names are stored individually. "
        "No judge scores or contact details were in the record. Pitch-day names 'BIS' and 'TY Trendz' are "
        "assumed to be Bissicent and IY TRENDZ (please confirm).")


def seed_2026():
    if one("SELECT 1 FROM programmes WHERE slug='fuel-your-dream-2026'"):
        return False
    db().execute("INSERT OR IGNORE INTO organisations(name) VALUES('Light and Skills Community')")
    oid = one("SELECT id FROM organisations WHERE name='Light and Skills Community'")["id"]
    pid = run("""INSERT INTO programmes(org_id,name,slug,description,grant_amount,opens_at,closes_at,status,results_approved_at,results_published,historical_note)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?)""", oid, "Fuel Your Dream 2026", "fuel-your-dream-2026",
              "Entrepreneurship and empowerment programme of the Made2Shine Conference 2026, Warri, Delta State.",
              200000, "2026-08-11T00:00", "2026-08-31T23:59", "completed", now(), 0, NOTE)
    run("UPDATE programmes SET recorded_started=61, recorded_submitted=21 WHERE id=?", pid)
    presets.apply(pid)
    ids = {}
    for name in SHORTLIST:
        ids[name] = run("INSERT INTO applications(programme_id,business,status,created,updated,imported) VALUES(?,?,'shortlisted',?,?,1)", pid, name, now(), now())
    for name in FOLLOWUP:
        run("INSERT INTO applications(programme_id,applicant_name,status,created,updated,imported,followup) VALUES(?,?,'submitted',?,?,1,1)", pid, name, now(), now())
    eid = run("INSERT INTO events(programme_id,name,venue) VALUES(?,?,?)", pid, "Made2Shine live pitch", "Warri, Delta State")
    for name in SHORTLIST:
        run("INSERT INTO pitches(event_id,application_id,status) VALUES(?,?,?)", eid, ids[name], "pitched" if name in PITCHED else "absent")
    for name, title, amount in (("FEnergy Gas Services", "Fuel Your Dream main grant", 200000), ("IY TRENDZ", "Additional award", 50000)):
        run("INSERT INTO awards(programme_id,application_id,title,amount,status) VALUES(?,?,?,?,'approved')", pid, ids[name], title, amount)
    return True


def register(app):
    @app.cli.command("create-admin")
    @click.option("--name", prompt=True)
    @click.option("--email", prompt=True)
    @click.password_option()
    def create_admin(name, email, password):
        """Create the first super administrator."""
        from .public import create_user
        if len(password) < 10:
            raise click.ClickException("Use at least 10 characters.")
        if one("SELECT 1 FROM users WHERE email=?", email.strip()):
            run("UPDATE users SET is_super=1 WHERE email=?", email.strip())
            click.echo("Existing account is now a super administrator (password unchanged).")
        else:
            create_user(name, email, password, is_super=1)
            click.echo("Administrator created.")

    @app.cli.command("check-security")
    def check_security():
        """Go / no-go list to run before real people use the site."""
        from . import ai, messaging
        data = current_app.config["DATA"]

        def private(path):
            return not os.path.exists(path) or os.name == "nt" or stat.S_IMODE(os.stat(path).st_mode) & 0o077 == 0
        checks = [
            ("Site address (HUB_URL) starts with https://", current_app.config["BASE_URL"].startswith("https://")),
            ("Secure cookies on (HUB_HTTPS=1)", bool(current_app.config["SESSION_COOKIE_SECURE"])),
            ("Email is set up, so accounts are verified (SMTP_HOST)", messaging.smtp_ready()),
            ("Running behind the HTTPS proxy (HUB_PROXY=1)", os.environ.get("HUB_PROXY") == "1"),
            ("Data folder is private", private(data)),
            ("Secret key file is private", private(os.path.join(data, "secret.key"))),
            ("AI key file is private (if you use one)", private(os.path.join(data, "api_key.txt"))),
            ("Debug mode is off", not current_app.debug),
            ("An administrator account exists", bool(one("SELECT 1 FROM users WHERE is_super=1"))),
        ]
        bad = 0
        for label, ok in checks:
            click.echo(("PASS  " if ok else "FAIL  ") + label)
            bad += not ok
        click.echo("\nAll good." if not bad else f"\n{bad} item(s) to fix before launch.")
        sys.exit(1 if bad else 0)

    @app.cli.command("seed-2026")
    def seed():
        """Load the Fuel Your Dream 2026 record."""
        click.echo("Loaded." if seed_2026() else "Already loaded.")

    @app.cli.command("send-reminders")
    def reminders():
        """Run daily from cron: remind people with unfinished drafts."""
        from .ops import draft_reminders
        for p in q("SELECT * FROM programmes WHERE status='open'"):
            click.echo(f"{p['name']}: {draft_reminders(p)} reminders")

    @app.cli.command("backup")
    @click.argument("target")
    def backup(target):
        """Safe copy of the database (copy the uploads folder too)."""
        out = sqlite3.connect(target)
        db().backup(out)
        out.close()
        click.echo(f"Saved {target}")
