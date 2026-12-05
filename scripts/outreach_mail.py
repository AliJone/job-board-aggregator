#!/usr/bin/env python3
"""
Message building and SMTP sending for outreach. Sending only: Zoho's free plan has no IMAP, so
replies, bounces and unsubscribes are reported by hand with `outreach.py stop`.
"""

import os
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate


def new_message_id(address):
    domain = (address or "").rpartition("@")[2] or "localhost"
    return f"<{secrets.token_hex(12)}@{domain}>"


def build_message(inbox, to_name, to_email, subject, text, html_body, message_id, in_reply_to=None):
    msg = EmailMessage()
    msg["Message-ID"] = message_id
    msg["Date"] = formatdate(localtime=False, usegmt=True)
    msg["From"] = formataddr((inbox["display_name"], inbox["address"]))
    msg["To"] = formataddr((to_name, to_email)) if to_name else to_email
    msg["Subject"] = subject
    # no List-Unsubscribe: it makes Gmail show a mailing-list button, and one person writing does not need it
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    return msg


def smtp_connect(inbox, env, timeout=30):
    """Logged-in SMTP session for an inbox; the password comes from the .env key named in inbox.pass_env."""
    password = env.get(inbox["pass_env"]) or ""
    if not password:
        raise RuntimeError(f"{inbox['pass_env']} is not set in .env")
    context = ssl.create_default_context()
    if int(inbox["smtp_port"]) == 465:
        server = smtplib.SMTP_SSL(inbox["smtp_host"], 465, timeout=timeout, context=context)
    else:
        server = smtplib.SMTP(inbox["smtp_host"], int(inbox["smtp_port"]), timeout=timeout)
        server.starttls(context=context)
    server.login(inbox["username"], password)
    return server


def save_draft(msg, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes(msg))
    return path
