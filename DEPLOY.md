# Putting Programme Hub online safely

Do these in order. The setup uses a small rented server (a "VPS"), Docker, and Caddy, which gets a free
HTTPS certificate for you automatically. Cost is roughly the price of a small VPS plus your domain name.

> The Docker files were checked for syntax but **not run end to end** by the person who wrote them.
> Do the dry run in step 9 with a throwaway domain before real applicants arrive.

## 1. What you need
- A domain name (e.g. `apply.yourorg.org`).
- A small Linux VPS (Ubuntu, 1 GB RAM is enough to start, 20 GB+ disk; videos take space).
- An email account that can send by SMTP (your email provider's SMTP details).

## 2. Point the domain at the server
In your domain settings add an **A record**: `apply` → the server's IP address. Wait until it resolves.

## 3. Lock down the server
- Log in with an SSH **key**, not a password. Turn off password login.
- Firewall: allow only ports 22, 80 and 443 (`ufw allow 22,80,443/tcp && ufw enable`).
- Turn on automatic security updates (`apt install unattended-upgrades`).
- Install Docker (docs.docker.com/engine/install/ubuntu).

## 4. Upload the project
Copy this folder to the server (for example `scp -r programme-hub you@SERVER:~/`).
Do **not** upload your own `data` folder or `.env` from your computer.

## 5. Configure
    cd programme-hub
    cp .env.example .env
    nano .env        # set HUB_DOMAIN, HUB_URL, SMTP_*, and ANTHROPIC_API_KEY if you use AI marking
    chmod 600 .env

## 6. Start
    docker compose up -d --build
    docker compose exec app flask create-admin
    docker compose exec app flask seed-2026      # optional: loads the 2026 record
    docker compose exec app flask check-security

`check-security` must say **All good**. The app also refuses to start online without an https address
and working email.

## 7. Schedule jobs (server cron, `crontab -e`)
    0 7 * * *  cd ~/programme-hub && docker compose exec -T app flask send-reminders
    30 2 * * * cd ~/programme-hub && ./deploy/backup.sh

Then **copy `backups/` somewhere else** (another server, cloud drive). A backup on the same disk is not a backup.
Practise restoring one before you need it.

## 8. Updating
Replace the project files (keep `.env`), then `docker compose up -d --build`. Your data lives in a Docker
volume and survives rebuilds.

## 9. Dry run before launch
1. Create a test programme, open it, and apply from your phone on mobile data.
2. Confirm the verification email arrives (check spam), including with a Gmail and a Yahoo address.
3. Upload a real 100+ MB video. If it fails, check your host's upload limits.
4. Run the whole journey with two teammates acting as reviewer and judge.
5. Delete the test programme's applicants, or use a fresh server for launch.

## What protects you, and what does not
Protected by the app: password hashing, email verification, login and sign-up throttling, one-time
reset links, sessions that end on password change, CSRF protection, strict browser security headers,
file-type and size checks, private file downloads, per-role access, an audit log.

Still your job: keeping the server updated, keeping `.env` and backups private, strong admin passwords
(use a password manager), removing team members who leave, a privacy notice for applicants, and your
duties under the Nigeria Data Protection Act. The app stores names, phone numbers, emails, videos and
documents, so treat a leak seriously: restrict who is made an administrator.
