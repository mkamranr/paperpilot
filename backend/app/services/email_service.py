"""Outgoing email. SMTP is optional for self-hosted installs: when SMTP_HOST is unset, emails are
skipped (and logged without their links) and email verification should stay optional."""

import asyncio
import smtplib
from email.message import EmailMessage

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

log = get_logger(__name__)


class EmailService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    @property
    def enabled(self) -> bool:
        return bool(self.settings.smtp_host)

    async def send(self, to: str, subject: str, body: str) -> bool:
        if not self.enabled:
            log.info("email_skipped_smtp_not_configured", subject=subject)
            return False
        try:
            await asyncio.to_thread(self._send_sync, to, subject, body)
            return True
        except (smtplib.SMTPException, OSError):
            # Email failure must not break the request (or reveal whether an account exists).
            log.exception("email_send_failed", subject=subject)
            return False

    def _send_sync(self, to: str, subject: str, body: str) -> None:
        s = self.settings
        msg = EmailMessage()
        msg["From"] = s.smtp_from
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        assert s.smtp_host is not None
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
            if s.smtp_use_tls:
                smtp.starttls()
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(msg)

    async def send_verification(self, to: str, token: str) -> bool:
        link = f"{self.settings.app_base_url}/verify-email?token={token}"
        return await self.send(
            to,
            "Verify your PaperPilot email",
            f"Welcome to PaperPilot.\n\nConfirm your email address:\n{link}\n\n"
            f"This link expires in {self.settings.email_token_ttl_hours} hours.",
        )

    async def send_password_reset(self, to: str, token: str) -> bool:
        link = f"{self.settings.app_base_url}/reset-password?token={token}"
        return await self.send(
            to,
            "Reset your PaperPilot password",
            f"Someone asked to reset your PaperPilot password.\n\n{link}\n\n"
            f"This link expires in {self.settings.reset_token_ttl_minutes} minutes. "
            "If you did not ask for this, ignore this email.",
        )
