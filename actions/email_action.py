from __future__ import annotations

from typing import Tuple
"""
Email Action — send email via SMTP and read inbox via IMAP.

Credentials from environment variables:
  EMAIL_ADDRESS  — your email address
  EMAIL_PASSWORD — app password (NOT your main password)

For Gmail: enable 2FA → myaccount.google.com → Security → App Passwords

FIX #2: Added email address validation before SMTP call.
FIX #2: Body and subject length limits to prevent TTS/API overload.
FIX #2: count clamped to 1–20 range.
FIX: Email credentials read at call-time (not module import time) so
     they pick up .env values loaded after the module is imported.
"""

import os
import re
import smtplib
import imaplib
import email
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.header import decode_header

from actions.base import ActionModule
from utils.logger import get_logger
from utils.config import cfg

log = get_logger(__name__)

MAX_BODY_CHARS    = 4000    # sane limit for a voice-dictated email
MAX_SUBJECT_CHARS = 200
MAX_READ_COUNT    = 20
# Simple RFC-5321 compliant regex (good enough; not RFC-5322 full parser)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _get_creds() -> Tuple[str, str]:
    """Read credentials at call-time so .env loads before they're used."""
    return os.getenv("EMAIL_ADDRESS", ""), os.getenv("EMAIL_PASSWORD", "")


class EmailAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "email_send":
            return self._send(
                to=params.get("to", ""),
                subject=params.get("subject", ""),
                body=params.get("body", ""),
            )
        elif action == "email_read":
            count = max(1, min(int(params.get("count", 5)), MAX_READ_COUNT))
            return self._read(count=count)
        return ""

    # ------------------------------------------------------------------
    # Send
    # ------------------------------------------------------------------

    def _send(self, to: str, subject: str, body: str) -> str:
        addr, pwd = _get_creds()
        if not addr or not pwd:
            return "Email credentials not configured. Set EMAIL_ADDRESS and EMAIL_PASSWORD in your .env file."

        # FIX #2 — validate recipient address
        to = to.strip()
        if not _EMAIL_RE.match(to):
            return f"'{to}' doesn't look like a valid email address. Please check and try again."

        # FIX #2 — length guards
        subject = subject[:MAX_SUBJECT_CHARS]
        body    = body[:MAX_BODY_CHARS]

        if not subject:
            subject = "(no subject)"

        msg = MIMEMultipart()
        msg["From"]    = addr
        msg["To"]      = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        host = cfg["email"]["smtp_host"]
        port = cfg["email"]["smtp_port"]
        try:
            with smtplib.SMTP(host, port, timeout=10) as server:
                server.ehlo()
                server.starttls()
                server.login(addr, pwd)
                server.sendmail(addr, to, msg.as_string())
            log.info(f"Email sent to {to}: {subject!r}")
            return f"Email sent to {to}."
        except smtplib.SMTPAuthenticationError:
            return "Email authentication failed. Check your EMAIL_PASSWORD — use an App Password, not your main password."
        except smtplib.SMTPRecipientsRefused:
            return f"The email server rejected the recipient address {to}."
        except TimeoutError:
            return "Email server timed out. Check your internet connection."
        except Exception as e:
            log.error(f"SMTP error: {e}")
            return f"Couldn't send email: {e}"

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def _read(self, count: int = 5) -> str:
        addr, pwd = _get_creds()
        if not addr or not pwd:
            return "Email credentials not configured."

        host = cfg["email"]["imap_host"]
        port = cfg["email"]["imap_port"]
        try:
            mail = imaplib.IMAP4_SSL(host, port, timeout=10)
            mail.login(addr, pwd)
            mail.select("inbox")

            _, data = mail.search(None, "UNSEEN")
            ids = data[0].split()
            if not ids:
                mail.logout()
                return "No unread emails."

            ids_to_fetch = ids[-count:]
            summaries = []
            for uid in reversed(ids_to_fetch):
                _, msg_data = mail.fetch(uid, "(RFC822)")
                # Guard: msg_data can be None or malformed
                if not msg_data or not msg_data[0]:
                    continue
                raw_bytes = msg_data[0][1]
                if not isinstance(raw_bytes, bytes):
                    continue
                msg     = email.message_from_bytes(raw_bytes)
                subject = _safe_decode_header(msg.get("Subject", "(no subject)"))
                sender  = _safe_decode_header(msg.get("From", "unknown"))
                # Trim long sender strings for TTS
                sender = sender[:60]
                subject = subject[:80]
                summaries.append(f"From {sender}: {subject}")

            mail.logout()
            if not summaries:
                return "Couldn't read the emails — they may be in an unsupported format."

            total = len(ids)
            shown = len(summaries)
            intro = f"You have {total} unread email{'s' if total != 1 else ''}. "
            intro += f"Latest {shown}: "
            return intro + ". ".join(summaries) + "."

        except imaplib.IMAP4.error as e:
            err = str(e).lower()
            if "authentication" in err or "login" in err:
                return "Email login failed. Check your EMAIL_ADDRESS and EMAIL_PASSWORD."
            log.error(f"IMAP error: {e}")
            return f"Couldn't read emails: {e}"
        except TimeoutError:
            return "Email server timed out. Check your internet connection."
        except Exception as e:
            log.error(f"IMAP error: {e}")
            return f"Couldn't read emails: {e}"


def _safe_decode_header(raw: str) -> str:
    """Safely decode MIME-encoded email header strings."""
    try:
        parts = decode_header(raw)
        decoded = []
        for part, enc in parts:
            if isinstance(part, bytes):
                decoded.append(part.decode(enc or "utf-8", errors="replace"))
            else:
                decoded.append(str(part))
        return "".join(decoded)
    except Exception:
        return str(raw)
