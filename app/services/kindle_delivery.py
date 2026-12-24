"""Send DRM-free EPUB files to Kindle via Nightmail API or SMTP."""

from __future__ import annotations

import asyncio
import re
import smtplib
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote

import httpx

from app.db import Database, get_effective_setting
from app.services.epub_validation import has_adobe_drm

NIGHTMAIL_DEFAULT_BASE_URL = "https://nightmail.dev"
NIGHTMAIL_USER_AGENT = "FOIR/1.0 (+https://foir.maybalco.com)"
NIGHTMAIL_MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024  # 25 MiB raw upload limit


def _sanitize_filename(title: str, author: str = "", fallback: str = "book.epub") -> str:
    base = f"{title} - {author}".strip(" -") if title else fallback
    base = re.sub(r"[^\w\s\-.]", "", base).strip()
    if not base:
        base = "book"
    if not base.lower().endswith(".epub"):
        base += ".epub"
    return base[:120]


def get_kindle_sender_email(db: Database) -> str:
    """Return the effective From address for Send-to-Kindle delivery."""
    nightmail_key = str(get_effective_setting(db, "nightmail_api_key") or "").strip()
    nightmail_from = str(get_effective_setting(db, "nightmail_from_email") or "").strip()
    smtp_from = str(get_effective_setting(db, "smtp_from_email") or "").strip()
    smtp_username = str(get_effective_setting(db, "smtp_username") or "").strip()
    if nightmail_key:
        return nightmail_from or smtp_from or smtp_username
    return smtp_from or nightmail_from or smtp_username


def is_kindle_delivery_configured(db: Database) -> bool:
    """Return True when either Nightmail or SMTP is configured for Kindle delivery."""
    nightmail_key = str(get_effective_setting(db, "nightmail_api_key") or "").strip()
    from_email = get_kindle_sender_email(db)
    if nightmail_key and from_email:
        return True
    smtp_host = str(get_effective_setting(db, "smtp_host") or "").strip()
    return bool(smtp_host)


def _format_nightmail_error(resp: httpx.Response, action: str) -> str:
    try:
        payload: Any = resp.json()
    except Exception:
        payload = None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        err = payload["error"]
        code = str(err.get("code") or "").strip()
        msg = str(err.get("message") or "").strip()
        details = err.get("details")
        detail_parts: list[str] = []
        if isinstance(details, list):
            for item in details[:3]:
                if isinstance(item, dict):
                    item_msg = str(item.get("message") or item.get("code") or "").strip()
                    if item_msg:
                        detail_parts.append(item_msg)
        summary = f"{code}: {msg}" if code and msg else (msg or code or f"HTTP {resp.status_code}")
        if detail_parts:
            summary = f"{summary} ({'; '.join(detail_parts)})"
        return f"Nightmail {action} failed: {summary}"
    text = (resp.text or "").strip()[:300]
    return f"Nightmail {action} failed (HTTP {resp.status_code}): {text or 'unexpected error'}"


async def _send_via_nightmail(
    *,
    api_key: str,
    base_url: str,
    from_email: str,
    to_email: str,
    subject: str,
    filename: str,
    epub_bytes: bytes,
) -> dict[str, Any]:
    if len(epub_bytes) > NIGHTMAIL_MAX_ATTACHMENT_BYTES:
        size_mb = len(epub_bytes) / (1024 * 1024)
        raise ValueError(
            f"EPUB is {size_mb:.1f} MiB, which exceeds Nightmail's 25 MiB attachment limit."
        )

    root = (base_url or NIGHTMAIL_DEFAULT_BASE_URL).rstrip("/")
    base_headers = {
        "Authorization": f"Bearer {api_key}",
        "User-Agent": NIGHTMAIL_USER_AGENT,
    }

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0)) as client:
        # 1. Upload raw EPUB bytes (supports up to 25 MiB without base64 inflation).
        upload_resp = await client.post(
            f"{root}/v1/attachments/upload",
            content=epub_bytes,
            headers={
                **base_headers,
                "Content-Type": "application/epub+zip",
                "X-Nightmail-Filename": quote(filename, safe=""),
                "X-Nightmail-Disposition": "attachment",
            },
        )
        if upload_resp.status_code >= 400:
            raise RuntimeError(_format_nightmail_error(upload_resp, "attachment upload"))
        upload_data = upload_resp.json()
        attachment_id = str(upload_data.get("id") or "").strip()
        if not attachment_id:
            raise RuntimeError("Nightmail attachment upload did not return an attachment ID.")

        # 2. Send transactional email referencing the uploaded attachment ID.
        send_resp = await client.post(
            f"{root}/v1/emails/send",
            json={
                "from": from_email,
                "to": to_email,
                "kind": "transactional",
                "subject": subject,
                "text": "Sent from FOIR (Fuck Off I'm Reading). Enjoy your book!",
                "attachments": [attachment_id],
            },
            headers={
                **base_headers,
                "Content-Type": "application/json",
            },
        )
        if send_resp.status_code >= 400:
            raise RuntimeError(_format_nightmail_error(send_resp, "email send"))
        return send_resp.json() if send_resp.content else {}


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
    if not to_email:
        raise ValueError(
            "No Kindle email configured. Add your @kindle.com address in Settings."
        )
    if not epub_bytes:
        raise ValueError("EPUB file is empty.")
    if has_adobe_drm(epub_bytes):
        raise ValueError(
            "This EPUB is protected by Adobe DRM. Amazon Send-to-Kindle only accepts "
            "DRM-free EPUB files."
        )

    safe_name = filename if filename.lower().endswith(".epub") else _sanitize_filename(title, author)
    subject = f"FOIR: {title or safe_name}"

    nightmail_api_key = str(get_effective_setting(db, "nightmail_api_key") or "").strip()
    if nightmail_api_key:
        from_email = get_kindle_sender_email(db)
        if not from_email:
            raise ValueError(
                "Nightmail sender email is not configured yet. Set a From Email on your "
                "verified Nightmail domain in Admin Settings."
            )
        base_url = str(
            get_effective_setting(db, "nightmail_base_url") or NIGHTMAIL_DEFAULT_BASE_URL
        ).strip()
        await _send_via_nightmail(
            api_key=nightmail_api_key,
            base_url=base_url,
            from_email=from_email,
            to_email=to_email,
            subject=subject,
            filename=safe_name,
            epub_bytes=epub_bytes,
        )
        return {
            "status": "sent",
            "to": to_email,
            "filename": safe_name,
            "message": f"Sent '{safe_name}' to {to_email}. It should appear on Kindle in a minute or two.",
        }

    smtp_host = (get_effective_setting(db, "smtp_host") or "").strip()
    smtp_port = int(get_effective_setting(db, "smtp_port") or 587)
    smtp_username = (get_effective_setting(db, "smtp_username") or "").strip()
    smtp_password = (get_effective_setting(db, "smtp_password") or "").strip()
    from_email = (
        get_effective_setting(db, "smtp_from_email") or smtp_username
    ).strip()
    use_tls = bool(get_effective_setting(db, "smtp_use_tls"))

    if not smtp_host or not from_email:
        raise ValueError(
            "Email delivery is not configured yet. Configure Nightmail or SMTP settings "
            "in the Admin Console (and approve the sender address in Amazon Manage Your Content & Devices)."
        )

    await asyncio.to_thread(
        _send_email_sync,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        from_email=from_email,
        to_email=to_email,
        use_tls=use_tls,
        subject=subject,
        filename=safe_name,
        epub_bytes=epub_bytes,
    )
    return {
        "status": "sent",
        "to": to_email,
        "filename": safe_name,
        "message": f"Sent '{safe_name}' to {to_email}. It should appear on Kindle in a minute or two.",
    }
