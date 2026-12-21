"""Explicit setup, recovery, queue and maintenance commands."""
from datetime import timedelta
from pathlib import Path
import json
import click
from flask import current_app
from werkzeug.security import generate_password_hash
from .models import (db, StaffUser, AuditEvent, InquiryAttempt, LoginAttempt,
                     RateBucket, utcnow, MediaAsset)


def register_commands(app):
    @app.cli.command('santa-report')
    def santa_report():
        """Summarize December 19 website requests, including archived records."""
        from collections import Counter
        from .inquiries import SANTA_OCCASION
        from .models import Inquiry
        from .public.routes import SANTA_DATE

        breakfast = 'Breakfast with Santa & Mrs. Claus'
        # December 4 agency form check and December 11 reservation test.
        tests = {'GO-6B5DC9E8ECDB', 'GO-9056E03B7B1E'}
        rows = db.session.scalars(db.select(Inquiry).where(
            Inquiry.preferred_date == SANTA_DATE,
            Inquiry.occasion.in_([breakfast, SANTA_OCCASION]),
            Inquiry.source_route == '/',
        )).all()
        requests = [row for row in rows if row.reference not in tests]
        click.echo(f'{SANTA_DATE} | Saved: {len(rows)} | Tests excluded: {len(rows) - len(requests)}')
        click.echo('Includes archived records. Counts represent requests, not attendance.')
        for occasion in (SANTA_OCCASION, breakfast):
            group = [row for row in requests if row.occasion == occasion]
            click.echo(f'{occasion}: {len(group)}')
            for state in sorted({row.staff_state for row in group}):
                subset = [row for row in group if row.staff_state == state]
                guests = sum(row.guest_count or 0 for row in subset)
                missing = sum(row.guest_count is None for row in subset)
                click.echo(f'  {state}: {len(subset)} requests, {guests} known guests, {missing} missing sizes')
            notifications = Counter(row.notification_state for row in group)
            for state, count in sorted(notifications.items()):
                click.echo(f'  Staff notification {state}: {count}')
        contacts = Counter(row.contact_normalized for row in requests
                           if row.contact_normalized and row.staff_state not in ('spam', 'cancelled'))
        click.echo(f'Repeated active contacts to review: {sum(n > 1 for n in contacts.values())}')

    @app.cli.command('test-email')
    def test_email():
        """Send one labeled test email to the configured staff recipient."""
        from .inquiries import send_staff_email
        import smtplib
        try:
            send_staff_email('George’s Oasis — email delivery test',
                'This is a requested test of the George’s Oasis website email settings.\n\n'
                'No customer request or booking was created.\n\n'
                'If you received this message, the configured SMTP server accepted the test and delivered it to this mailbox.')
        except Exception as exc:
            code = getattr(exc, 'smtp_code', None)
            detail = f' (SMTP {code})' if isinstance(code, int) else ''
            hint = ' Verify the SMTP username and provider app password.' if isinstance(exc, smtplib.SMTPAuthenticationError) else ' Check the mail configuration and provider connection.'
            raise click.ClickException(f'Email test failed: {type(exc).__name__}{detail}.{hint} No delivery confirmed.') from None
        click.echo('SMTP server accepted the test email. Check the configured recipient inbox and spam folder to confirm delivery.')

    @app.cli.command('import-catalog')
    @click.option('--dry-run', is_flag=True)
    def import_catalog_command(dry_run):
        from .content import load_content, validate_content
        from .services.catalog import import_catalog
        data = load_content()
        issues = validate_content(data)
        if issues:
            raise click.ClickException('\n'.join(issues))
        try:
            result = import_catalog(data, dry_run)
        except ValueError as exc:
            db.session.rollback()
            raise click.ClickException(str(exc)) from exc
        click.echo(f"{'Would import' if dry_run else 'Imported'} {result['created']} records; {result['items']} menu items. Price visibility preserved.")

    @app.cli.command('staff-user')
    @click.argument('username')
    @click.option('--role', type=click.Choice(['owner', 'editor', 'inquiry']), default='owner')
    @click.option('--name', default='')
    @click.password_option(confirmation_prompt=True)
    def staff_user(username, role, name, password):
        username = username.strip().casefold()
        if not username or len(username) > 80 or len(name) > 100 or not 15 <= len(password) <= 256:
            raise click.ClickException('Use a username up to 80 characters and passphrase between 15 and 256 characters.')
        if app.config['PRODUCTION'] and (username == 'username' or password == 'password'):
            raise click.ClickException('Demo credentials are prohibited in production.')
        user = db.session.scalar(db.select(StaffUser).where(StaffUser.username == username))
        if user:
            user.session_version += 1
        else:
            user = StaffUser(username=username, display_name=name or username)
            db.session.add(user)
        user.password_hash, user.role, user.active = generate_password_hash(password), role, True
        if name:
            user.display_name = name
        db.session.add(AuditEvent(actor='operator-cli', action='staff.provision', entity=username, summary=role))
        db.session.commit()
        click.echo('Named staff account saved. Previous sessions were revoked.')

    @app.cli.command('process-notifications')
    @click.option('--limit', default=25, type=click.IntRange(1, 100))
    @click.option('--watch', is_flag=True, help='Poll once a second; run under a process supervisor.')
    def notifications(limit, watch):
        from .services.notifications import drain
        import time
        while True:
            processed = drain(limit)
            if processed or not watch:
                click.echo(f'Processed {processed} notification jobs.')
            if not watch:
                break
            time.sleep(1)

    @app.cli.command('backend-cleanup')
    def cleanup():
        import time
        cutoff = utcnow() - timedelta(days=1)
        for model in (InquiryAttempt, LoginAttempt):
            db.session.execute(db.delete(model).where(model.attempted_at < cutoff))
        db.session.execute(db.delete(RateBucket).where(RateBucket.window < int(time.time()) // 900 - 96))
        known = {item for asset in db.session.scalars(db.select(MediaAsset)) for item in (v['filename'] for v in asset.variants.values())}
        folder = Path(app.instance_path) / 'media'
        if folder.exists():
            for path in folder.glob('*.webp'):
                if path.name not in known and path.stat().st_mtime < time.time() - 86400:
                    path.unlink()
        db.session.commit()
        click.echo('Expired abuse counters and abandoned media cleaned. Inquiry records were preserved.')
