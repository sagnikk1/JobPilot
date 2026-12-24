"""Send the digest over SMTP. Gmail: use an App Password, not your login."""
from __future__ import annotations

import logging
import os
import smtplib
import time
from dataclasses import dataclass
from email.message import EmailMessage

from .log import get_logger, log_event

logger = get_logger("jobhunt.mailer")


@dataclass
class MailResult:
    accepted_by_smtp: bool
    recipient: str
    smtp_host: str
    smtp_port: int
    duration_s: float
    note: str


def send(subject: str, html_body: str) -> MailResult:
    """Transmit the digest via SMTP STARTTLS.

    Note: `accepted_by_smtp=True` confirms the SMTP relay accepted the message
    for transmission; it does not guarantee final inbox delivery.
    """
    t0 = time.perf_counter()
    host = os.getenv("SMTP_HOST", "smtp.gmail.com")
    port = int(os.getenv("SMTP_PORT", "587"))
    user = os.environ["SMTP_USER"]
    password = os.environ["SMTP_PASS"]
    to_addr = os.getenv("MAIL_TO", user)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = user
    msg["To"] = to_addr
    msg.set_content("This digest is HTML. Open it in an HTML-capable client.")
    msg.add_alternative(html_body, subtype="html")

    try:
        with smtplib.SMTP(host, port, timeout=30) as s:
            s.starttls()
            s.login(user, password)
            refused = s.send_message(msg)
    except Exception as e:
        duration = time.perf_counter() - t0
        log_event(
            logger,
            logging.ERROR,
            "smtp delivery failed",
            host=host,
            port=port,
            recipient=to_addr,
            error=type(e).__name__,
            duration_s=round(duration, 3),
        )
        raise

    duration = time.perf_counter() - t0
    if refused:
        raise smtplib.SMTPRecipientsRefused(refused)

    log_event(
        logger,
        logging.INFO,
        "smtp relay accepted message",
        host=host,
        port=port,
        recipient=to_addr,
        duration_s=round(duration, 3),
    )
    print(f"  mailed (accepted by SMTP relay) -> {to_addr}")
    return MailResult(
        accepted_by_smtp=True,
        recipient=to_addr,
        smtp_host=host,
        smtp_port=port,
        duration_s=duration,
        note="Accepted by SMTP server; inbox delivery depends on recipient mail server.",
    )
