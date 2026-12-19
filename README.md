# Programme Hub

Runs a grant or pitch competition from start to finish. Built from the Fuel Your Dream 2026 record.

## Try it on your computer
1. Install Python 3.10 or newer from python.org (on Windows, tick "Add Python to PATH").
2. Open a terminal in this folder:

       pip install -r requirements.txt
       python start.py

3. Open http://127.0.0.1:5000. Only your computer can reach it this way. **Use this to practise; use
   DEPLOY.md to go online.**

## Running a new edition
1. **New programme** (keep the Fuel Your Dream template ticked).
2. **Settings:** dates, grant amount, stage = Open. Share the public page link.
3. **Messages:** press "Remind unfinished drafts" before closing day.
4. **Team:** add reviewers (they create an account first). **Applicants:** select, then "Assign reviewer".
5. **Applicants:** sort by score, set Shortlisted or Standby, then "Send decision message".
6. **Judges:** add and invite. A judge counts only after accepting.
7. **Pitch day:** create the event, invite the shortlist, mark who attended, open scoring.
8. **Results:** check warnings and ties, approve. **Awards:** record winners and payments. Then publish.
9. **Mentorship:** create classes, add people, record attendance and progress.
10. **Reports:** export PDF, Excel or CSV.

## Going online
Read **DEPLOY.md**. Online use requires HTTPS and working email; the app will not start without them.
Run `flask --app hub check-security` (or `docker compose exec app flask check-security`) before launch.

## Security summary
Passwords are hashed (10+ characters). New accounts must verify their email. Login, sign-up and reset
are rate limited. Reset links are single use and stored hashed; a password change ends all old
sessions. Pages send strict security headers (no inline scripts), forms are CSRF protected, uploads are
checked by type, content and size and are only downloadable by people allowed to see them. Judges never
see applicants' contact details. Every important action is in the audit log.

## AI marking (optional, off by default)
Claude suggests a score and reasons for each rubric line. Your team still decides.
1. Create an API key at platform.claude.com and add credit (billed separately from the Claude app).
2. Put it in `ANTHROPIC_API_KEY` (see `.env.example`) or `data/api_key.txt`.
3. Programme **Settings**: switch AI marking on or off at any time.
4. **Applicants:** select, choose "Mark with AI", Apply.

It reads written answers, PDF, .docx and images, not videos or live pitches. Names, contacts, age group
and location are not sent. Set `HUB_AI_TEXT_ONLY=1` to send typed answers only, never files. Compare its
scores with your reviewers' on a few applications first, and tell applicants it is used.

## Not included yet
- WhatsApp is tap-to-send, not automatic (needs the WhatsApp Business API and Meta approval).
- No email open/delivery tracking.
- SQLite database on one server (fine for hundreds of applicants), uploads on that server's disk.
- No two-factor login. Give administrator rights to as few people as possible.

## Tests
    pip install pytest && python -m pytest
