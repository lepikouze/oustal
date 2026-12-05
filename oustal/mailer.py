"""E-mail through the SMTP server set in Settings (decision 23)."""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr


class MailError(Exception):
    """Carries an i18n key."""


def configured(conf: dict) -> bool:
    return bool(conf.get("host") and conf.get("from_addr"))


def send(conf: dict, to: str, subject: str, text: str):
    if not configured(conf):
        raise MailError("mail.err.not_configured")
    msg = EmailMessage()
    msg["From"] = formataddr((conf.get("from_name") or "Oustal", conf["from_addr"]))
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    port = int(conf.get("port") or 587)
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(conf["host"], port, timeout=15, context=ssl.create_default_context())
        else:
            server = smtplib.SMTP(conf["host"], port, timeout=15)
            if conf.get("starttls"):
                server.starttls(context=ssl.create_default_context())
        with server:
            if conf.get("username"):
                server.login(conf["username"], conf.get("password") or "")
            server.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        raise MailError("mail.err.send") from exc
