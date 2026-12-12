"""Send DRM-free EPUB files to Kindle via SMTP (Amazon Send-to-Kindle email)."""

from __future__ import annotations

import asyncio
import re
import smtplib
from email.message import EmailMessage

from app.db import Database, get_effective_setting


def _sanitize_filename(title: str, author: str = "", fallback: str = "book.epub") -> str:
    base = f"{title} - {author}".strip(" -") if title else fallback
    base = re.sub(r"[^\w\s\-.]", "", base).strip()
    if not base:
        base = "book"
    if not base.lower().endswith(".epub"):
        base += ".epub"
    return base[:120]


def _send_email_sync(
    *,
    smtp_host: str,
    smtp_port: int,
    smtp_username: str,
    smtp_password: str,
    from_email: str,
    to_email: str,
    use_tls: bool,
    subject: str,
    filename: str,
    epub_bytes: bytes,
) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_email
    msg["To"] = to_email
    msg.set_content("Sent from FOIR (Fuck Off I'm Reading). Enjoy your book!")
    msg.add_attachment(
        epub_bytes,
        maintype="application",
        subtype="epub+zip",
        filename=filename,
    )

    if smtp_port == 465:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30) as server:
            if smtp_username:
                server.login(smtp_username, smtp_password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as server:
            if use_tls:
                server.starttls()
            if smtp_username:
                server.login(smtp_username, smtp_password)
            server.send_message(msg)


async def send_epub_to_kindle(
    db: Database,
    *,
    epub_bytes: bytes,
    title: str,
    author: str = "",
    filename: str = "",
    kindle_email_override: str = "",
) -> dict[str, str]:
    """Send an EPUB byte payload to the configured @kindle.com address."""
    to_email = (kindle_email_override or get_effective_setting(db, "kindle_email") or "").strip()
    smtp_host = (get_effective_setting(db, "smtp_host") or "").strip()
    smtp_port = int(get_effective_setting(db, "smtp_port") or 587)
    smtp_username = (get_effective_setting(db, "smtp_username") or "").strip()
    smtp_password = (get_effective_setting(db, "smtp_password") or "").strip()
    from_email = (
        get_effective_setting(db, "smtp_from_email") or smtp_username
    ).strip()
    use_tls = bool(get_effective_setting(db, "smtp_use_tls"))

    if not to_email:
        raise ValueError(
            "No Kindle email configured. Add your @kindle.com address in Settings."
        )
    if not smtp_host or not from_email:
        raise ValueError(
            "SMTP settings are not configured yet. Add your SMTP host, sender email, "
            "and password in Settings (and approve the sender address in Amazon Manage Your Content & Devices)."
        )
    if not epub_bytes:
        raise ValueError("EPUB file is empty.")

    safe_name = filename if filename.lower().endswith(".epub") else _sanitize_filename(title, author)
    await asyncio.to_thread(
        _send_email_sync,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        from_email=from_email,
        to_email=to_email,
        use_tls=use_tls,
        subject=f"FOIR: {title or safe_name}",
        filename=safe_name,
        epub_bytes=epub_bytes,
    )
    return {
        "status": "sent",
        "to": to_email,
        "filename": safe_name,
        "message": f"Sent '{safe_name}' to {to_email}. It should appear on Kindle in a minute or two.",
    }
