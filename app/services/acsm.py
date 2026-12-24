"""Adobe / ByteBooks ACSM fulfillment service backed by acsm-calibre-plugin.

Wraps the vendored Calibre-free core of Leseratte10's ``acsm-calibre-plugin``
(GPLv3) in a thread-safe, per-reader service for FOIR:

- Per-reader activation storage in ``<user_db_dir>/acsm/`` (``activation.xml``,
  ``device.xml``, ``devicesalt``) — passwords are never persisted.
- Supports ByteBooks / Adobe ID sign-in, anonymous authorization, converting an
  anonymous authorization to a ByteBooks account, importing/exporting Calibre-
  compatible activation backup ZIPs, exporting account ``.der`` encryption keys,
  and deauthorization.
- Fulfills ``.acsm`` fulfillment tickets into ``.epub`` or ``.pdf`` files,
  tracks returnable library loans for early ADEPT ``/LoanReturn``, and
  integrates with FOIR's local library and BorrowBox loans.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import io
import json
import logging
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
from typing import Any, Callable, Iterator
import zipfile

from lxml import etree

from app.db import Database
from app.services.ebook_library import save_epub_to_library, saved_epub_path
from app.services.epub_covers import ensure_epub_cover
from app.services.epub_import import (
    _create_book,
    _epub_metadata,
    _find_existing_book,
    _has_usable_epub,
    _safe_shelf,
)
from app.services.epub_validation import has_adobe_drm
from app.services.metadata import clean_blurb
from app.vendor.acsm_input import (
    libadobe,
    libadobeAccount,
    libadobeFulfill,
    libadobeLoans,
    libpdf,
    prefs as acsm_prefs,
)

logger = logging.getLogger(__name__)

_ACSM_LOCK = threading.Lock()

_ADEPT_NS = "http://ns.adobe.com/adept"
_DC_NS = "http://purl.org/dc/elements/1.1/"

MAX_ACSM_BYTES = 2 * 1024 * 1024  # 2 MiB
MAX_BACKUP_ZIP_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_STORED_FULFILLMENTS = 50

_FILE_ID_RE = re.compile(r"^[a-f0-9]{16,64}$")
_ACCOUNT_FILES = ("activation.xml", "device.xml", "devicesalt")


class AcsmError(RuntimeError):
    """Base error for ACSM / ADEPT failures."""


class AcsmConfigError(AcsmError):
    """Raised for invalid input or missing ACSM authorization."""


class AcsmConflictError(AcsmError):
    """Raised when attempting to overwrite an existing activation without replace=True."""


class AcsmAuthError(AcsmError):
    """Raised when ByteBooks / Adobe rejects account credentials."""


class AcsmNotFoundError(AcsmError):
    """Raised when a fulfilled download or tracked loan cannot be found."""


def _ad(tag: str) -> str:
    return f"{{{_ADEPT_NS}}}{tag}"


def _dc(tag: str) -> str:
    return f"{{{_DC_NS}}}{tag}"


def acsm_dir_for_db(db: Database) -> Path:
    """Return the per-reader ACSM directory next to the reader's SQLite DB."""
    path = db.db_path.parent / "acsm"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _fulfilled_dir(db: Database) -> Path:
    path = acsm_dir_for_db(db) / "fulfilled"
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _loans_file(db: Database) -> Path:
    return acsm_dir_for_db(db) / "loans.json"


def _restrict_file_permissions(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


@contextmanager
def _locked_acsm(
    folder: Path,
    *,
    loan_hook: Callable[[dict[str, Any]], None] | None = None,
) -> Iterator[None]:
    """Serialize all vendored ADEPT calls because ``libadobe`` uses module globals."""
    with _ACSM_LOCK:
        libadobe.update_account_path(str(folder))
        acsm_prefs.set_loan_hook(loan_hook)
        try:
            yield
        finally:
            acsm_prefs.set_loan_hook(None)


def _safe_filename(title: str, ext: str, fallback: str = "book") -> str:
    cleaned = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', "", (title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .-_")
    base = cleaned[:140].rstrip(" .-_") or fallback
    clean_ext = ext if ext.startswith(".") else f".{ext}"
    if base.lower().endswith(clean_ext.lower()):
        base = base[: -len(clean_ext)]
    return f"{base or fallback}{clean_ext}"


def _load_loans_raw(db: Database) -> list[dict[str, Any]]:
    path = _loans_file(db)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception:
        logger.debug("Could not read ACSM loans file %s", path, exc_info=True)
    return []


def _save_loans_raw(db: Database, loans: list[dict[str, Any]]) -> None:
    path = _loans_file(db)
    payload = json.dumps(loans, indent=2, ensure_ascii=False).encode("utf-8")
    libadobe.write_file_atomically(str(path), payload)
    _restrict_file_permissions(path)


def _upsert_loan_record(db: Database, record: dict[str, Any]) -> None:
    loan_id = str(record.get("loanID") or "").strip()
    if not loan_id:
        return
    loans = _load_loans_raw(db)
    loans = [item for item in loans if str(item.get("loanID") or "").strip() != loan_id]
    loans.insert(0, dict(record))
    _save_loans_raw(db, loans)


def _inspect_activation_unlocked(folder: Path) -> dict[str, Any]:
    """Inspect activation files in ``folder`` (must be called under ``_locked_acsm``)."""
    act_path = folder / "activation.xml"
    dev_path = folder / "device.xml"
    salt_path = folder / "devicesalt"

    empty = {
        "authorized": False,
        "account_type": "",
        "username": "",
        "account_uuid": "",
        "is_anonymous": False,
        "has_bytebooks_cert": False,
        "has_adobe_cert": False,
        "client_version": "",
    }
    if not (act_path.is_file() and dev_path.is_file() and salt_path.is_file()):
        return empty
    if salt_path.stat().st_size == 0:
        return empty

    try:
        act_xml = etree.parse(str(act_path), parser=libadobe.safe_xml_parser())
        dev_xml = etree.parse(str(dev_path), parser=libadobe.safe_xml_parser())
    except Exception:
        return empty

    if act_xml.find(f"./{_ad('activationToken')}") is None:
        return empty
    user_text = (act_xml.findtext(f"./{_ad('credentials')}/{_ad('user')}") or "").strip()
    if not user_text:
        return empty

    has_bb, has_adobe = libadobeFulfill.getAvailableCertTypes()
    if not has_bb and not has_adobe:
        return empty

    username_el = act_xml.find(f"./{_ad('credentials')}/{_ad('username')}")
    username = (username_el.text or "").strip() if username_el is not None else ""
    method = (username_el.get("method") or "").strip() if username_el is not None else ""
    is_anonymous = not bool(username)

    if is_anonymous:
        account_type = "Anonymous"
    elif method in ("", "AdobeID"):
        account_type = "ByteBooks ID" if has_bb else "Adobe ID"
    else:
        account_type = method

    account_uuid = user_text[9:] if user_text.startswith("urn:uuid:") else user_text

    hobbes = ""
    for ver in dev_xml.findall(f"./{_ad('version')}"):
        if ver.get("name") == "hobbes":
            hobbes = (ver.get("value") or "").strip()
            break
    client_version = ""
    if hobbes:
        try:
            idx = libadobe.VAR_VER_HOBBES_VERSIONS.index(hobbes)
            client_version = libadobe.VAR_VER_SUPP_CONFIG_NAMES[idx]
        except ValueError:
            client_version = hobbes

    return {
        "authorized": True,
        "account_type": account_type,
        "username": username,
        "account_uuid": account_uuid,
        "is_anonymous": is_anonymous,
        "has_bytebooks_cert": bool(has_bb),
        "has_adobe_cert": bool(has_adobe),
        "client_version": client_version or libadobe.VAR_VER_SUPP_CONFIG_NAMES[0],
    }


def is_acsm_authorized(db: Database) -> bool:
    """Fast check for whether the current reader has an active ACSM authorization."""
    folder = acsm_dir_for_db(db)
    with _locked_acsm(folder):
        return bool(_inspect_activation_unlocked(folder)["authorized"])


def get_acsm_status(db: Database) -> dict[str, Any]:
    """Return full ACSM / ADEPT authorization status for the current reader."""
    folder = acsm_dir_for_db(db)
    with _locked_acsm(folder):
        info = _inspect_activation_unlocked(folder)

    loans = _load_loans_raw(db)
    active_loans = libadobeLoans.remove_overdue_books_from_list(loans)
    active_count = len(active_loans)

    if not info["authorized"]:
        detail = (
            "Not authorized — sign in with a ByteBooks ID, create an anonymous "
            "authorization, or import a Calibre ACSM backup ZIP."
        )
    elif info["is_anonymous"]:
        detail = (
            f"Authorized anonymously ({info['client_version']}) — "
            "export a backup ZIP so you can restore it later."
        )
    else:
        detail = f"Authorized as {info['username']} ({info['account_type']})"

    return {
        **info,
        "active_loan_count": active_count,
        "detail": detail,
    }


def _classify_auth_error(message: str) -> AcsmError:
    lower = (message or "").lower()
    if any(
        token in lower
        for token in (
            "invalid username",
            "refused our login",
            "e_auth_failed",
            "password reset",
            "e_adept_reset_pw_required",
        )
    ):
        return AcsmAuthError(message)
    return AcsmError(message)


def authorize_acsm_account(
    db: Database,
    *,
    mode: str = "account",
    email: str = "",
    password: str = "",
    auth_method: str = "AdobeID",
    replace: bool = False,
) -> dict[str, Any]:
    """Authorize FOIR for the reader with a ByteBooks/Adobe ID or anonymously."""
    clean_mode = (mode or "account").strip().lower()
    if clean_mode not in ("account", "anonymous"):
        raise AcsmConfigError("Authorization mode must be 'account' or 'anonymous'.")

    clean_email = (email or "").strip()
    clean_password = password or ""
    clean_method = (auth_method or "AdobeID").strip() or "AdobeID"

    if clean_mode == "account":
        if not clean_email or not clean_password:
            raise AcsmConfigError("Enter both your ByteBooks / Adobe ID email and password.")

    target_dir = acsm_dir_for_db(db)
    with _locked_acsm(target_dir):
        if not replace and _inspect_activation_unlocked(target_dir)["authorized"]:
            raise AcsmConflictError(
                "An ACSM authorization is already active. Deauthorize first or confirm replacement."
            )

        # Stage activation in a temporary directory so a failed login never
        # clobbers or leaves half-written files in the reader's ACSM folder.
        with tempfile.TemporaryDirectory(prefix="foir-acsm-auth-") as tmpdir:
            tmp_path = Path(tmpdir)
            libadobe.update_account_path(str(tmp_path))
            try:
                libadobe.createDeviceKeyFile()
                if not libadobeAccount.createDeviceFile(True, 0):
                    raise AcsmError("Could not create ADEPT device file.")

                ok, resp = libadobeAccount.createUser(0, None, None)
                if not ok:
                    raise AcsmError(f"Could not contact ByteBooks activation service: {resp}")

                if clean_mode == "anonymous":
                    ok, resp = libadobeAccount.signIn("anonymous", "", "")
                else:
                    ok, resp = libadobeAccount.signIn(clean_method, clean_email, clean_password)
                if not ok:
                    raise _classify_auth_error(str(resp))

                ok, resp = libadobeAccount.activateDevice(0, None)
                if not ok:
                    raise AcsmError(f"Could not activate device: {resp}")

                devkey_data = (tmp_path / "devicesalt").read_bytes()
                device_data = (tmp_path / "device.xml").read_bytes()
                activation_data = (tmp_path / "activation.xml").read_bytes()
            except libadobe.RequestError as exc:
                raise AcsmError(f"Could not reach ByteBooks servers: {exc}") from exc
            finally:
                libadobe.update_account_path(str(target_dir))

            libadobe.write_account_files(devkey_data, device_data, activation_data)
            for fname in _ACCOUNT_FILES:
                _restrict_file_permissions(target_dir / fname)

    return get_acsm_status(db)


def link_anonymous_acsm_account(
    db: Database,
    *,
    email: str,
    password: str,
) -> dict[str, Any]:
    """Convert the current anonymous authorization into a named ByteBooks/Adobe ID."""
    clean_email = (email or "").strip()
    clean_password = password or ""
    if not clean_email or not clean_password:
        raise AcsmConfigError("Enter both your ByteBooks / Adobe ID email and password.")

    target_dir = acsm_dir_for_db(db)
    with _locked_acsm(target_dir):
        status = _inspect_activation_unlocked(target_dir)
        if not status["authorized"]:
            raise AcsmConfigError("No active ACSM authorization found to link.")
        if not status["is_anonymous"]:
            raise AcsmConflictError(
                f"Already authorized as {status['username']} (not an anonymous authorization)."
            )
        try:
            ok, resp = libadobeAccount.convertAnonAuthToAccount(clean_email, clean_password)
        except libadobe.RequestError as exc:
            raise AcsmError(f"Could not reach ByteBooks servers: {exc}") from exc
        if not ok:
            raise _classify_auth_error(str(resp))
        _restrict_file_permissions(target_dir / "activation.xml")

    return get_acsm_status(db)


def import_acsm_activation_zip(
    db: Database,
    zip_bytes: bytes,
    *,
    replace: bool = False,
) -> dict[str, Any]:
    """Import an activation backup ZIP (from Calibre ACSM Input plugin or FOIR)."""
    if not zip_bytes:
        raise AcsmConfigError("Uploaded activation backup is empty.")
    if len(zip_bytes) > MAX_BACKUP_ZIP_BYTES:
        raise AcsmConfigError("Activation backup ZIP is too large (max 5 MiB).")
    if not zipfile.is_zipfile(io.BytesIO(zip_bytes)):
        raise AcsmConfigError("Uploaded file is not a valid ZIP archive.")

    extracted: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            normalized = info.filename.replace("\\", "/").lstrip("/")
            if not normalized or normalized.startswith("__MACOSX/"):
                continue
            basename = normalized.rsplit("/", 1)[-1]
            if basename in _ACCOUNT_FILES and basename not in extracted:
                if info.file_size > MAX_BACKUP_ZIP_BYTES:
                    raise AcsmConfigError(f"File '{basename}' in backup ZIP is unexpectedly large.")
                extracted[basename] = zf.read(info)

    missing = [name for name in _ACCOUNT_FILES if name not in extracted]
    if missing:
        raise AcsmConfigError(
            "Activation backup ZIP is missing required file(s): "
            + ", ".join(missing)
            + ". Export it from Calibre's ACSM Input plugin or FOIR."
        )

    target_dir = acsm_dir_for_db(db)
    with _locked_acsm(target_dir):
        if not replace and _inspect_activation_unlocked(target_dir)["authorized"]:
            raise AcsmConflictError(
                "An ACSM authorization is already active. Deauthorize first or confirm replacement."
            )

        # Validate the backup inside a temporary directory (XML structure + PKCS#12 decryption)
        with tempfile.TemporaryDirectory(prefix="foir-acsm-import-") as tmpdir:
            tmp_path = Path(tmpdir)
            for fname in _ACCOUNT_FILES:
                (tmp_path / fname).write_bytes(extracted[fname])
            libadobe.update_account_path(str(tmp_path))
            try:
                inspected = _inspect_activation_unlocked(tmp_path)
                if not inspected["authorized"]:
                    raise AcsmConfigError(
                        "Backup ZIP does not contain a complete, valid ADEPT activation."
                    )
                prefer_bb = bool(inspected["has_bytebooks_cert"])
                cert = libadobeFulfill.getDecryptedCert(None, prefer_bb)
                if cert is None:
                    raise AcsmConfigError(
                        "Could not decrypt the backup's certificate using its devicesalt. "
                        "Make sure all three files come from the same activation."
                    )
            finally:
                libadobe.update_account_path(str(target_dir))

        libadobe.write_account_files(
            extracted["devicesalt"],
            extracted["device.xml"],
            extracted["activation.xml"],
        )
        for fname in _ACCOUNT_FILES:
            _restrict_file_permissions(target_dir / fname)

    return get_acsm_status(db)


def export_acsm_activation_zip(db: Database) -> tuple[bytes, str]:
    """Package the reader's activation files into a Calibre-compatible backup ZIP."""
    folder = acsm_dir_for_db(db)
    with _locked_acsm(folder):
        status = _inspect_activation_unlocked(folder)
        if not status["authorized"]:
            raise AcsmConfigError("No active ACSM authorization to export.")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname in _ACCOUNT_FILES:
                zf.writestr(fname, (folder / fname).read_bytes())

        label = status["username"] or status["account_uuid"] or "anonymous"
        safe_label = re.sub(r"[^A-Za-z0-9._@-]+", "_", label).strip("_") or "account"
        filename = f"acsm_activation_{safe_label}.zip"
        return buf.getvalue(), filename


def export_acsm_encryption_key_der(db: Database) -> tuple[bytes, str]:
    """Export the reader's Adobe/ByteBooks account encryption key in DER format."""
    folder = acsm_dir_for_db(db)
    with _locked_acsm(folder):
        status = _inspect_activation_unlocked(folder)
        if not status["authorized"]:
            raise AcsmConfigError("No active ACSM authorization to export a key from.")
        key_bytes = libadobeAccount.exportAccountEncryptionKeyBytes()
        if not key_bytes:
            raise AcsmError("Could not extract the account encryption key from activation.xml.")

        label = status["username"] or "anonymous"
        safe_label = re.sub(r"[^A-Za-z0-9._@-]+", "_", label).strip("_") or "account"
        uuid_part = f"_uuid_{status['account_uuid']}" if status["account_uuid"] else ""
        filename = f"bytebooks_key_{safe_label}{uuid_part}.der"
        return bytes(key_bytes), filename


def deauthorize_acsm(db: Database) -> dict[str, Any]:
    """Remove the reader's local ACSM activation files."""
    folder = acsm_dir_for_db(db)
    with _locked_acsm(folder):
        for fname in _ACCOUNT_FILES:
            path = folder / fname
            if path.exists():
                path.unlink()
        # Reset cached device key inside libadobe
        libadobe.update_account_path(str(folder))
    return get_acsm_status(db)


def _store_fulfilled_file(
    db: Database,
    *,
    data: bytes,
    filename: str,
    fmt: str,
    title: str,
    author: str,
    has_drm: bool,
) -> str:
    """Persist a fulfilled EPUB/PDF for download and prune oldest beyond cap."""
    fdir = _fulfilled_dir(db)
    file_id = secrets.token_hex(16)
    ext = ".pdf" if fmt == "pdf" else ".epub"
    media_type = "application/pdf" if fmt == "pdf" else "application/epub+zip"

    data_path = fdir / f"{file_id}{ext}"
    meta_path = fdir / f"{file_id}.json"

    libadobe.write_file_atomically(str(data_path), data)
    _restrict_file_permissions(data_path)

    meta = {
        "file_id": file_id,
        "filename": filename,
        "format": fmt,
        "media_type": media_type,
        "ext": ext,
        "title": title,
        "author": author,
        "has_drm": has_drm,
        "size_bytes": len(data),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    libadobe.write_file_atomically(
        str(meta_path),
        json.dumps(meta, ensure_ascii=False).encode("utf-8"),
    )
    _restrict_file_permissions(meta_path)

    # Prune oldest files beyond MAX_STORED_FULFILLMENTS
    try:
        meta_files = sorted(
            fdir.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale_meta in meta_files[MAX_STORED_FULFILLMENTS:]:
            stem = stale_meta.stem
            stale_meta.unlink(missing_ok=True)
            for candidate_ext in (".epub", ".pdf"):
                (fdir / f"{stem}{candidate_ext}").unlink(missing_ok=True)
    except OSError:
        pass

    return file_id


def get_fulfilled_download(db: Database, file_id: str) -> tuple[bytes, str, str]:
    """Return ``(bytes, filename, media_type)`` for a previously fulfilled book."""
    clean_id = (file_id or "").strip().lower()
    if not _FILE_ID_RE.fullmatch(clean_id):
        raise AcsmNotFoundError("Fulfilled file not found.")

    fdir = _fulfilled_dir(db)
    meta_path = fdir / f"{clean_id}.json"
    if not meta_path.is_file():
        raise AcsmNotFoundError("Fulfilled file not found or expired.")

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise AcsmNotFoundError("Fulfilled file metadata is unreadable.") from exc

    ext = ".pdf" if meta.get("format") == "pdf" else ".epub"
    data_path = fdir / f"{clean_id}{ext}"
    if not data_path.is_file():
        raise AcsmNotFoundError("Fulfilled file is no longer on disk.")

    filename = str(meta.get("filename") or f"book{ext}")
    media_type = str(
        meta.get("media_type")
        or ("application/pdf" if ext == ".pdf" else "application/epub+zip")
    )
    return data_path.read_bytes(), filename, media_type


def _save_fulfilled_epub_to_library(
    db: Database,
    *,
    epub_bytes: bytes,
    filename: str,
    fallback_title: str,
    fallback_author: str,
    shelf: str,
) -> tuple[bool, str, int | None, str, str]:
    """Link or add a fulfilled EPUB to the reader's FOIR catalog & books folder."""
    validation, opf_title, opf_author, isbn = _epub_metadata(epub_bytes, filename)
    if not validation.valid:
        return False, "", None, fallback_title, fallback_author

    title = (opf_title or fallback_title or "Untitled").strip()
    author = (opf_author or fallback_author or "").strip()
    description = clean_blurb(validation.description)
    target_shelf = _safe_shelf(shelf)

    existing = _find_existing_book(db, title=title, author=author, isbn=isbn)
    if existing and _has_usable_epub(existing):
        # Keep the reader's existing usable DRM-free copy if they already have one,
        # unless it was the exact same book without an EPUB.
        return True, "already_present", int(existing["id"]), existing["title"], existing.get("author") or author

    if existing:
        book = existing
        if description and not (book.get("description") or "").strip():
            updated = db.update_book(book["id"], {"description": description})
            if updated:
                book = updated
        library_status = "linked"
    else:
        book = _create_book(
            db,
            title=title,
            author=author,
            isbn=isbn,
            shelf=target_shelf,
            description=description,
        )
        library_status = "imported"

    save_epub_to_library(
        db,
        book,
        epub_bytes,
        title=title or book["title"],
        author=author or book["author"],
        fallback_filename=filename,
    )
    try:
        ensure_epub_cover(db, book, epub_bytes)
    except Exception:
        pass

    return True, library_status, int(book["id"]), book["title"], book.get("author") or author


def fulfill_acsm_bytes(
    db: Database,
    acsm_bytes: bytes,
    *,
    filename: str = "URLLink.acsm",
    save_to_library: bool = True,
    shelf: str = "to-read",
    notify_server: bool = True,
) -> dict[str, Any]:
    """Fulfill an ``.acsm`` ticket into an ``.epub`` or ``.pdf`` using the reader's activation."""
    if not acsm_bytes:
        raise AcsmConfigError("Uploaded .acsm file is empty.")
    if len(acsm_bytes) > MAX_ACSM_BYTES:
        raise AcsmConfigError("Uploaded .acsm file is too large (max 2 MiB).")

    try:
        acsm_root = etree.fromstring(acsm_bytes, parser=libadobe.safe_xml_parser())
    except Exception as exc:
        raise AcsmConfigError(f"File is not a valid XML .acsm ticket: {exc}") from exc

    local_root = etree.QName(acsm_root).localname if isinstance(acsm_root.tag, str) else ""
    if local_root != "fulfillmentToken":
        raise AcsmConfigError(
            "File does not look like an Adobe .acsm fulfillment ticket (missing fulfillmentToken)."
        )

    folder = acsm_dir_for_db(db)
    captured_loans: list[dict[str, Any]] = []

    with _locked_acsm(folder, loan_hook=captured_loans.append):
        if not _inspect_activation_unlocked(folder)["authorized"]:
            raise AcsmConfigError(
                "No ACSM authorization is set up yet. Authorize with a ByteBooks ID, "
                "anonymous activation, or backup ZIP in Preferences first."
            )

        with tempfile.TemporaryDirectory(prefix="foir-acsm-fulfill-") as tmpdir:
            tmp_path = Path(tmpdir)
            acsm_path = tmp_path / "ticket.acsm"
            acsm_path.write_bytes(acsm_bytes)

            ok, reply_data = libadobeFulfill.fulfill(str(acsm_path), do_notify=notify_server)
            if not ok:
                raise AcsmError(str(reply_data or "ACSM fulfillment failed."))

            reply_xml = etree.fromstring(
                reply_data.encode("utf-8") if isinstance(reply_data, str) else reply_data,
                parser=libadobe.safe_xml_parser(),
            )
            res_info_prefix = f"./{_ad('fulfillmentResult')}/{_ad('resourceItemInfo')}"
            download_url = (reply_xml.findtext(f"{res_info_prefix}/{_ad('src')}") or "").strip()
            license_token_node = reply_xml.find(f"{res_info_prefix}/{_ad('licenseToken')}")
            if not download_url or license_token_node is None:
                raise AcsmError("Fulfillment reply did not include a download URL or license token.")

            rights_xml_str = libadobeFulfill.buildRights(license_token_node)
            if rights_xml_str is None:
                raise AcsmError(
                    "Could not build rights.xml (missing license service certificate from distributor)."
                )

            meta_title = (
                reply_xml.findtext(f"{res_info_prefix}/{_ad('metadata')}/{_dc('title')}") or ""
            ).strip()
            meta_author = (
                reply_xml.findtext(f"{res_info_prefix}/{_ad('metadata')}/{_dc('creator')}") or ""
            ).strip()
            returnable_text = (
                reply_xml.findtext(f"./{_ad('fulfillmentResult')}/{_ad('returnable')}") or ""
            ).strip().lower()
            is_returnable = returnable_text == "true"

            dl_tmp = tmp_path / "download.bin"
            status_code = libadobe.sendHTTPRequest_DL2FILE(download_url, str(dl_tmp), False)
            if status_code == libadobe.DOWNLOAD_FILE_ERROR:
                raise AcsmError("Could not save the downloaded eBook to temporary storage.")
            if status_code != 200:
                raise AcsmError(f"Distributor eBook download failed (HTTP {status_code}).")

            magic = dl_tmp.read_bytes()[:10]
            if magic.startswith(b"PK"):
                fmt = "epub"
                with zipfile.ZipFile(dl_tmp, "a") as zf:
                    if "META-INF/rights.xml" not in zf.namelist():
                        zf.writestr("META-INF/rights.xml", rights_xml_str)
                final_bytes = dl_tmp.read_bytes()
                has_drm = has_adobe_drm(final_bytes)
            elif magic.startswith(b"%PDF"):
                fmt = "pdf"
                rights_xml = etree.fromstring(
                    rights_xml_str.encode("utf-8"),
                    parser=libadobe.safe_xml_parser(),
                )
                resource = rights_xml.findtext(
                    f"./{_ad('licenseToken')}/{_ad('resource')}"
                )
                if not resource:
                    raise AcsmError("PDF license token did not contain a resource ID.")
                patched_path = tmp_path / "patched.pdf"
                patched_ok = libpdf.patch_drm_into_pdf(
                    str(dl_tmp), rights_xml_str, str(patched_path), resource
                )
                if not patched_ok or not patched_path.is_file():
                    raise AcsmError("Downloaded PDF could not be patched with ADEPT rights.")
                final_bytes = patched_path.read_bytes()
                has_drm = True
            else:
                raise AcsmError("Distributor returned an unsupported file format (expected EPUB or PDF).")

    fallback_title = meta_title or Path(filename or "book").stem
    out_filename = _safe_filename(
        f"{fallback_title} - {meta_author}".strip(" -") if meta_author else fallback_title,
        ".pdf" if fmt == "pdf" else ".epub",
        fallback="book",
    )

    file_id = _store_fulfilled_file(
        db,
        data=final_bytes,
        filename=out_filename,
        fmt=fmt,
        title=fallback_title,
        author=meta_author,
        has_drm=has_drm,
    )

    loan_id = ""
    valid_until = ""
    now_iso = datetime.now(timezone.utc).isoformat()
    for loan_rec in captured_loans:
        enriched = dict(loan_rec)
        enriched["fulfilled_at"] = now_iso
        enriched["file_id"] = file_id
        enriched["filename"] = out_filename
        enriched["format"] = fmt
        _upsert_loan_record(db, enriched)
        if not loan_id:
            loan_id = str(enriched.get("loanID") or "")
            valid_until = str(enriched.get("validUntil") or "")

    saved_to_lib = False
    library_status = ""
    book_id: int | None = None
    resolved_title = fallback_title
    resolved_author = meta_author

    if fmt == "epub" and save_to_library:
        try:
            (
                saved_to_lib,
                library_status,
                book_id,
                resolved_title,
                resolved_author,
            ) = _save_fulfilled_epub_to_library(
                db,
                epub_bytes=final_bytes,
                filename=out_filename,
                fallback_title=fallback_title,
                fallback_author=meta_author,
                shelf=shelf,
            )
        except Exception as exc:
            logger.warning("Fulfilled EPUB could not be linked to library: %s", exc)

    drm_note = (
        "Includes Adobe DRM — download to read on a ByteBooks / Adobe-authorized device."
        if has_drm
        else "DRM-free EPUB — ready to read in FOIR or download."
    )
    if fmt == "pdf":
        summary = f"Fulfilled PDF '{out_filename}'."
    elif saved_to_lib and library_status == "imported":
        summary = f"Fulfilled '{resolved_title}' and added it to your library. {drm_note}"
    elif saved_to_lib and library_status == "linked":
        summary = f"Fulfilled '{resolved_title}' and linked it to your shelf. {drm_note}"
    elif saved_to_lib and library_status == "already_present":
        summary = f"Fulfilled '{resolved_title}' (your shelf already has an EPUB copy). {drm_note}"
    else:
        summary = f"Fulfilled '{resolved_title}'. {drm_note}"

    return {
        "ok": True,
        "title": resolved_title,
        "author": resolved_author,
        "format": fmt,
        "filename": out_filename,
        "size_bytes": len(final_bytes),
        "has_drm": has_drm,
        "returnable": is_returnable,
        "loan_id": loan_id,
        "valid_until": valid_until,
        "download_id": file_id,
        "download_url": f"/api/acsm/downloads/{file_id}",
        "saved_to_library": saved_to_lib,
        "library_status": library_status,
        "book_id": book_id,
        "message": summary,
    }


def list_acsm_loans(db: Database, *, include_expired: bool = False) -> list[dict[str, Any]]:
    """List tracked returnable ADEPT loans for the current reader."""
    raw_loans = _load_loans_raw(db)
    folder = acsm_dir_for_db(db)
    results: list[dict[str, Any]] = []

    with _locked_acsm(folder):
        for rec in raw_loans:
            loan_id = str(rec.get("loanID") or "").strip()
            if not loan_id:
                continue
            remaining = libadobeLoans.get_remaining_loan_time(rec)
            is_expired = remaining is not None and remaining.total_seconds() <= 0
            if is_expired and not include_expired:
                continue
            remaining_label = (
                "Expired"
                if is_expired
                else (libadobeLoans.td_format(remaining) if remaining is not None else "")
            )
            file_id = str(rec.get("file_id") or "").strip()
            has_download = bool(
                file_id
                and _FILE_ID_RE.fullmatch(file_id)
                and (_fulfilled_dir(db) / f"{file_id}.json").is_file()
            )
            results.append(
                {
                    "loan_id": loan_id,
                    "book_name": str(rec.get("book_name") or "Untitled loan"),
                    "valid_until": str(rec.get("validUntil") or ""),
                    "remaining_label": remaining_label,
                    "is_expired": is_expired,
                    "is_mine": bool(libadobeLoans.is_loan_mine(rec)),
                    "use_bytebooks": bool(rec.get("useByteBooks")),
                    "fulfilled_at": str(rec.get("fulfilled_at") or ""),
                    "download_id": file_id if has_download else "",
                    "download_url": f"/api/acsm/downloads/{file_id}" if has_download else "",
                    "filename": str(rec.get("filename") or ""),
                    "format": str(rec.get("format") or "epub"),
                }
            )

    return results


def return_acsm_loan(db: Database, loan_id: str) -> dict[str, Any]:
    """Return a tracked returnable ADEPT loan early via the distributor's ``/LoanReturn``."""
    clean_id = (loan_id or "").strip()
    if not clean_id:
        raise AcsmConfigError("Missing loan ID.")

    loans = _load_loans_raw(db)
    target = next((r for r in loans if str(r.get("loanID") or "").strip() == clean_id), None)
    if target is None:
        raise AcsmNotFoundError("Tracked ACSM loan not found.")

    folder = acsm_dir_for_db(db)
    with _locked_acsm(folder):
        if not _inspect_activation_unlocked(folder)["authorized"]:
            raise AcsmConfigError("Authorize your ByteBooks / Adobe ID before returning a loan.")
        if not libadobeLoans.is_loan_mine(target):
            raise AcsmConfigError(
                "This loan belongs to a different Adobe / ByteBooks account than the current authorization."
            )
        ok, reply = libadobeFulfill.tryReturnBook(target)

    if not ok:
        raise AcsmError(f"Loan return failed: {reply}")

    remaining_loans = [r for r in loans if str(r.get("loanID") or "").strip() != clean_id]
    _save_loans_raw(db, remaining_loans)
    return {
        "ok": True,
        "loan_id": clean_id,
        "message": f"Returned '{target.get('book_name') or 'loan'}' to the library.",
    }


def dismiss_acsm_loan(db: Database, loan_id: str) -> dict[str, Any]:
    """Remove a tracked loan entry locally without contacting the distributor."""
    clean_id = (loan_id or "").strip()
    if not clean_id:
        raise AcsmConfigError("Missing loan ID.")

    loans = _load_loans_raw(db)
    remaining_loans = [r for r in loans if str(r.get("loanID") or "").strip() != clean_id]
    if len(remaining_loans) == len(loans):
        raise AcsmNotFoundError("Tracked ACSM loan not found.")
    _save_loans_raw(db, remaining_loans)
    return {
        "ok": True,
        "loan_id": clean_id,
        "message": "Removed loan record from list.",
    }


async def fulfill_borrowbox_loan(
    db: Database,
    loan_id: str,
    *,
    save_to_library: bool = True,
    shelf: str = "currently-reading",
) -> dict[str, Any]:
    """Fetch a BorrowBox loan's ``.acsm`` ticket and fulfill it in one step."""
    from app.services.borrowbox import download_borrowbox_acsm

    raw_acsm, acsm_filename = await download_borrowbox_acsm(db, loan_id)
    return await asyncio.to_thread(
        fulfill_acsm_bytes,
        db,
        raw_acsm,
        filename=acsm_filename,
        save_to_library=save_to_library,
        shelf=shelf,
        notify_server=True,
    )
