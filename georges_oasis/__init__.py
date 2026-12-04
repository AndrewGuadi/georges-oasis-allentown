from flask import Flask
from pathlib import Path
import os
import re
import secrets
from flask_wtf.csrf import CSRFProtect
from flask_migrate import Migrate
from .models import db
from .external_links import EXTERNAL_LINKS
from datetime import timedelta


def create_app(test_config=None):
    """Create and configure the George's Oasis website application."""
    app = Flask(__name__, template_folder="../templates", static_folder="../static")
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    secret_file = Path(app.instance_path) / "session-key"
    if not secret_file.exists():
        secret_file.write_text(secrets.token_hex(32))
        secret_file.chmod(0o600)
    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY") or secret_file.read_text(),
        SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", "sqlite:///oasis.sqlite"),
        PRODUCTION=os.environ.get("OASIS_ENV") == "production",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        SESSION_REFRESH_EACH_REQUEST=False,
        TRUSTED_HOSTS=[h.strip() for h in os.environ.get("TRUSTED_HOSTS", "").split(",") if h.strip()] or None,
        EXTERNAL_LINKS=EXTERNAL_LINKS.copy(),
        MAX_CONTENT_LENGTH=5 * 1024 * 1024,
        STAFF_IDLE_SECONDS=1800,
        ABUSE_KEY=os.environ.get('ABUSE_KEY'),
        STAFF_BASE_URL=os.environ.get('STAFF_BASE_URL', ''),
        INQUIRY_RECIPIENT=os.environ.get("INQUIRY_RECIPIENT"),
        INQUIRY_SENDER=os.environ.get("INQUIRY_SENDER"),
        GA4_MEASUREMENT_ID=os.environ.get("GA4_MEASUREMENT_ID", "").strip(),
        TURNSTILE_SITE_KEY=os.environ.get("TURNSTILE_SITE_KEY", "").strip(),
        TURNSTILE_SECRET_KEY=os.environ.get("TURNSTILE_SECRET_KEY", "").strip(),
        SMTP_HOST=os.environ.get("SMTP_HOST", "localhost"),
        SMTP_PORT=int(os.environ.get("SMTP_PORT", "587")),
        SMTP_TLS=os.environ.get("SMTP_TLS", "true").lower() == "true",
        SMTP_SSL=os.environ.get('SMTP_SSL', str(os.environ.get('SMTP_PORT', '587') == '465')).lower() == 'true',
        SMTP_USERNAME=os.environ.get("SMTP_USERNAME"),
        SMTP_PASSWORD=os.environ.get("SMTP_PASSWORD"),
        OWNER_USERNAME=os.environ.get("OWNER_USERNAME", "username"),
        OWNER_PASSWORD_HASH=os.environ.get("OWNER_PASSWORD_HASH"),
        SESSION_COOKIE_SECURE=os.environ.get("OASIS_ENV") == "production",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
    )

    if test_config:
        app.config.update(test_config)
    measurement_id = app.config["GA4_MEASUREMENT_ID"]
    if measurement_id and not re.fullmatch(r"G-[A-Z0-9]+", measurement_id):
        raise RuntimeError("GA4_MEASUREMENT_ID must be a GA4 web stream measurement ID.")
    if bool(app.config["TURNSTILE_SITE_KEY"]) != bool(app.config["TURNSTILE_SECRET_KEY"]):
        raise RuntimeError("Set both Turnstile keys to enable inquiry verification.")
    from .oasis_images import init_oasis_images
    init_oasis_images(app)
    if app.config["PRODUCTION"]:
        app.config["SESSION_COOKIE_SECURE"] = True
        if not app.config.get("OWNER_PASSWORD_HASH") or app.config["OWNER_USERNAME"] == "username":
            raise RuntimeError("Production requires OWNER_USERNAME and OWNER_PASSWORD_HASH.")
        if not app.config.get("TRUSTED_HOSTS"):
            raise RuntimeError("Production requires TRUSTED_HOSTS (comma-separated public host names).")
        from werkzeug.security import check_password_hash
        if check_password_hash(app.config["OWNER_PASSWORD_HASH"], "password"):
            raise RuntimeError("The demo password cannot be used in production.")

    @app.cli.command("check-content")
    def check_content():
        import click
        from .content import load_content, validate_content
        from .services.catalog import apply_catalog
        issues = validate_content(apply_catalog(load_content(), include_drafts=True))
        if issues:
            raise click.ClickException("\n".join(issues))
        click.echo("Content structure is valid. Draft records remain unpublished.")

    @app.context_processor
    def inject_external_links():
        return {"external_links": app.config["EXTERNAL_LINKS"]}

    @app.template_filter("optimized_image")
    def optimized_image(filename):
        return Path(filename).stem + ".webp"

    db.init_app(app)
    from sqlalchemy import event
    with app.app_context():
        if db.engine.dialect.name == 'sqlite':
            @event.listens_for(db.engine, 'connect')
            def sqlite_foreign_keys(connection, record):
                connection.execute('PRAGMA foreign_keys=ON')
    Migrate(app, db)
    @app.before_request
    def bounded_public_forms():
        from flask import request
        if request.method == 'POST' and request.path in ('/gatherings', '/'):
            request.max_content_length = 32 * 1024
        elif request.method == 'POST' and request.path == '/admin/login':
            request.max_content_length = 16 * 1024
    CSRFProtect(app)

    from .public import public_bp

    app.register_blueprint(public_bp)
    from .admin import admin_bp
    app.register_blueprint(admin_bp)
    from .backend import backend_bp
    app.register_blueprint(backend_bp)
    from .commands import register_commands
    register_commands(app)
    from .services.auth import configure_auth
    configure_auth(app)
    from .security import configure_security
    configure_security(app)
    return app
