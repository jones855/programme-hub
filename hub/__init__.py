import os, secrets
from datetime import timedelta
from flask import Flask, render_template
from werkzeug.middleware.proxy_fix import ProxyFix
from . import core


def create_app(config=None):
    if os.environ.get("HUB_HTTPS") == "1":  # production: refuse to start in an unsafe setup
        if not os.environ.get("HUB_URL", "").startswith("https://"):
            raise RuntimeError("HUB_HTTPS=1 needs HUB_URL to start with https://")
        if not os.environ.get("SMTP_HOST") and os.environ.get("HUB_ALLOW_NO_EMAIL") != "1":
            raise RuntimeError("Online use needs email (SMTP_HOST...) so accounts can be verified. "
                               "Set HUB_ALLOW_NO_EMAIL=1 only if you accept unverified sign-ups.")
    app = Flask(__name__)
    if os.environ.get("HUB_PROXY") == "1":  # behind Caddy/Nginx: trust one proxy hop for client IP and https
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0, x_prefix=0)
    data = os.environ.get("HUB_DATA", os.path.join(os.path.dirname(app.root_path), "data"))
    app.config.update(DATA=data, SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=timedelta(hours=12), SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("HUB_HTTPS") == "1",
                      MAX_CONTENT_LENGTH=260 * 1024 * 1024,
                      BASE_URL=os.environ.get("HUB_URL", "http://127.0.0.1:5000").rstrip("/"))
    app.config.update(config or {})
    os.makedirs(os.path.join(app.config["DATA"], "uploads"), mode=0o700, exist_ok=True)
    if not app.config.get("SECRET_KEY"):
        path = os.path.join(app.config["DATA"], "secret.key")
        if not os.path.exists(path):
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                f.write(secrets.token_hex(32))
        app.config["SECRET_KEY"] = os.environ.get("HUB_SECRET") or open(path).read()
    core.init_app(app)

    from . import public, admin, judging, ops, cli
    for module in (public, admin, judging, ops):
        app.register_blueprint(module.bp)
    cli.register(app)

    for code, text in ((400, "That request could not be processed. Reload the page and try again."),
                       (403, "You do not have permission to open this page."),
                       (404, "We could not find that page."),
                       (429, "Too many requests. Please wait a while and try again."),
                       (500, "Something went wrong on our side. Please try again later."),
                       (413, "That upload is too large. Use a smaller file or paste a video link instead.")):
        app.register_error_handler(code, lambda e, c=code, t=text: (render_template("error.html", message=t), c))
    return app
