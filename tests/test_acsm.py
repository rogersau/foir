"""Tests for Adobe / ByteBooks ACSM fulfillment (acsm-calibre-plugin integration)."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
from lxml import etree
import pytest

import app.main as main_module
from app.config import settings
from app.db import Database
from app.services import acsm as acsm_service
from app.services.ebook_library import save_epub_to_library
from app.services.epub_reader import parse_epub_for_reader
from app.services.epub_validation import has_adobe_drm, validate_epub
from app.services.kindle_delivery import send_epub_to_kindle
from app.services.users import create_reader_user, get_user_db
from app.vendor.acsm_input import libadobe

# Deterministic 1024-bit RSA test PKCS#12 encrypted with base64(TEST_DEVICE_SALT)
TEST_DEVICE_SALT = b"0123456789abcdef"
TEST_P12_B64 = (
    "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"
    "HmW4sw=="
)
TEST_CERT_B64 = (
    "MIIBnDCCAQWgAwIBAgIBATANBgkqhkiG9w0BAQsFADAUMRIwEAYDVQQDDAlGT0lSIFRlc3QwHhcNMjYx"
    "MjIzMTIwNDU5WhcNMzYxMjIxMTIwNDU5WjAUMRIwEAYDVQQDDAlGT0lSIFRlc3QwggEiMA0GCSqGSIb3"
    "DQEBAQUAA4IBDwAwggEKAoGBAMss2rxUXS6uviXnlfylFvlcTf5bcaxRt3mOyb5L32wxatP3pPa5zBSt"
    "kvM3pcB7cofv5Qd41t9P8RPYumbKVeuZBN4k7X2nqYNDcH1yWsA3EHWkT8Aw8RI45j+Z2cABkWHfiNRG"
    "ZIoqPwjACznKqAvIW5DnLbikGczjDCucR2bfAgMBAAEwDQYJKoZIhvcNAQELBQADgYEAH6JFrdd/eanX"
    "j9MXaIJXBcHB073gqSVShkWE5L8FO2dS2AbRVSd2cNxwbxHlXjR4/AcRa5FN3xfVjhm7bkK/JIZQAmxg"
    "J3v11AoyRPfY3icbTxm5i5PMfZZfzpRNFgEeDTj0w+9XKVQoxSA8muRGo7B5s46tpflfR+1wTRHv5s0="
)
# Exact cert matching TEST_P12_B64 (with valid SubjectPublicKeyInfo for RSA encryption)
TEST_AUTH_CERT_B64 = (
    "MIIBnDCCAQWgAwIBAgIBATANBgkqhkiG9w0BAQsFADAUMRIwEAYDVQQDDAlGT0lSIFRlc3QwHhcNMjYx"
    "MjIzMTIwNDU5WhcNMzYxMjIxMTIwNDU5WjAUMRIwEAYDVQQDDAlGT0lSIFRlc3QwgZ8wDQYJKoZIhvcN"
    "AQEBBQADgY0AMIGJAoGBAMss2rxUXS6uviXnlfylFvlcTf5bcaxRt3mOyb5L32wxatP3pPa5zBStkvM3"
    "pcB7cofv5Qd41t9P8RPYumbKVeuZBN4k7X2nqYNDcH1yWsA3EHWkT8Aw8RI45j+Z2cABkWHfiNRGZIoq"
    "PwjACznKqAvIW5DnLbikGczjDCucR2bfAgMBAAEwDQYJKoZIhvcNAQELBQADgYEAH6JFrdd/eanXj9MX"
    "aIJXBcHB073gqSVShkWE5L8FO2dS2AbRVSd2cNxwbxHlXjR4/AcRa5FN3xfVjhm7bkK/JIZQAmxgJ3v1"
    "1AoyRPfY3icbTxm5i5PMfZZfzpRNFgEeDTj0w+9XKVQoxSA8muRGo7B5s46tpflfR+1wTRHv5s0="
)
TEST_PRIV_PKCS8_B64 = (
    "MIICeAIBADANBgkqhkiG9w0BAQEFAASCAmIwggJeAgEAAoGBAMss2rxUXS6uviXnlfylFvlcTf5bcaxR"
    "t3mOyb5L32wxatP3pPa5zBStkvM3pcB7cofv5Qd41t9P8RPYumbKVeuZBN4k7X2nqYNDcH1yWsA3EHWk"
    "T8Aw8RI45j+Z2cABkWHfiNRGZIoqPwjACznKqAvIW5DnLbikGczjDCucR2bfAgMBAAECgYEAgKdPfu/A"
    "7Z2TJHdn30o+qPoNHSKUcXRxRNTo5MowmNcV+VEYMW9nTjS3F7HGEINa+78pfLjE/zUkx9d1+T7odh1Y"
    "LRYXKkFLq/G6/VehAYiazmp6+vwZRMDo1g7x8c4HqKuc+W4j1pRNiGTdT+/KUpsr2bVSkrUpxcgof0KA"
    "GMECQQDoFueHWnYhCMx+rXSgYTgcMgACu22ylB0JDYYz+cXm1jeV/jQCuOSWbxSayAUmGFDcuBpe4doQ"
    "yTK51L0cspe/AkEA4BtekJGjp+1z3xQWD5SjuaVvTNkgXYGjdH7rLoQQI72r7GT7zYRyFdm1XoE9lK/9"
    "m8rp059D/IJC9X0923H44QJADafLV5tq9+acoZdzFTyjIIWQmpiMi8VLMA0rqEM58asI+jpKtR5L1M4U"
    "WEcMhoFHwLTUWGDRg8tSwLxTpCyd4QJBAMW+AKPpjhEniT1GOO0Ih6rQWbPiRhebwwGQ162Uo7UVsDSH"
    "KlO+UPgMwGch/JdM7qbf1ZCAEHom6jQ4jTMrjqECQQDBntm99hmy6q3BJVR5qk+DjcamvxGVup67gyV6"
    "5s+R7HS1wu6+H+vkFb/wYK5MZsRUNPGzOhi+WQ7jceYoAUrq"
)

TEST_USER_UUID = "urn:uuid:11111111-2222-3333-4444-555555555555"
TEST_DEVICE_UUID = "urn:uuid:aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _make_epub(
    *,
    title: str = "Piranesi",
    author: str = "Susanna Clarke",
    encryption_xml: str | None = None,
) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>""",
        )
        zf.writestr(
            "OEBPS/content.opf",
            f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    <dc:creator>{author}</dc:creator>
    <dc:language>en</dc:language>
    <dc:identifier>urn:isbn:9781635575637</dc:identifier>
  </metadata>
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
  </spine>
</package>""",
        )
        zf.writestr(
            "OEBPS/ch1.xhtml",
            "<html><body><h1>Chapter 1</h1><p>The Beauty of the House is immeasurable.</p></body></html>",
        )
        if encryption_xml is not None:
            zf.writestr("META-INF/encryption.xml", encryption_xml)
    return buf.getvalue()


def _adept_encryption_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
            xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/ch1.xhtml"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>"""


def _font_obfuscation_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"
            xmlns:enc="http://www.w3.org/2001/04/xmlenc#">
  <enc:EncryptedData>
    <enc:EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>
    <enc:CipherData><enc:CipherReference URI="OEBPS/fonts/serif.otf"/></enc:CipherData>
  </enc:EncryptedData>
</encryption>"""


def _make_acsm_bytes(
    *,
    operator_url: str = "https://acs.example.org/fulfillment",
    title: str = "Piranesi",
    author: str = "Susanna Clarke",
    mime: str = "application/epub+zip",
) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<fulfillmentToken fulfillmentType="loan" auth="user" xmlns="http://ns.adobe.com/adept">
  <distributor>urn:uuid:00000000-0000-0000-0000-000000000001</distributor>
  <operatorURL>{operator_url}</operatorURL>
  <transaction>tx-12345</transaction>
  <resourceItemInfo>
    <resource>urn:uuid:99999999-8888-7777-6666-555555555555</resource>
    <resourceItem>0</resourceItem>
    <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
      <dc:title>{title}</dc:title>
      <dc:creator>{author}</dc:creator>
      <dc:format>{mime}</dc:format>
    </metadata>
    <src>https://cdn.example.org/books/piranesi.epub</src>
  </resourceItemInfo>
  <hmac>dGVzdGhtYWM=</hmac>
</fulfillmentToken>""".encode("utf-8")


def _make_activation_zip(*, username: str | None = "reader@example.com") -> bytes:
    username_xml = (
        f'<adept:username method="AdobeID">{username}</adept:username>\n'
        if username
        else ""
    )
    activation_xml = f"""<?xml version="1.0"?>
<activationInfo xmlns="http://ns.adobe.com/adept">
  <adept:activationServiceInfo xmlns:adept="http://ns.adobe.com/adept">
    <adept:authURL>https://activate.dtsbytebooks.com/adept</adept:authURL>
    <adept:userInfoURL>https://activate.dtsbytebooks.com/adept</adept:userInfoURL>
    <adept:activationURL>https://activate.dtsbytebooks.com/adept</adept:activationURL>
    <adept:certificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</adept:certificate>
    <adept:authenticationCertificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</adept:authenticationCertificate>
  </adept:activationServiceInfo>
  <adept:credentials xmlns:adept="http://ns.adobe.com/adept">
    <adept:user>{TEST_USER_UUID}</adept:user>
    {username_xml}<adept:pkcs12 ofByteBooks="true">{TEST_P12_B64}</adept:pkcs12>
    <adept:licenseCertificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</adept:licenseCertificate>
    <adept:privateLicenseKey>{TEST_PRIV_PKCS8_B64}</adept:privateLicenseKey>
    <adept:authenticationCertificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</adept:authenticationCertificate>
  </adept:credentials>
  <adept:activationToken xmlns:adept="http://ns.adobe.com/adept">
    <adept:user>{TEST_USER_UUID}</adept:user>
    <adept:device>{TEST_DEVICE_UUID}</adept:device>
    <adept:deviceType>standalone</adept:deviceType>
    <adept:fingerprint>ZmFrZWZpbmdlcnByaW50</adept:fingerprint>
    <adept:activationURL>https://activate.dtsbytebooks.com/adept</adept:activationURL>
  </adept:activationToken>
</activationInfo>""".encode("utf-8")

    device_xml = b"""<?xml version="1.0"?>
<adept:deviceInfo xmlns:adept="http://ns.adobe.com/adept">
  <adept:deviceType>standalone</adept:deviceType>
  <adept:deviceClass>Desktop</adept:deviceClass>
  <adept:deviceSerial>deadbeef0123456789</adept:deviceSerial>
  <adept:deviceName>foir-test</adept:deviceName>
  <adept:version name="hobbes" value="12.5.4.HOBBES_VERSION_BUILD_NUMBER_X"/>
  <adept:version name="clientOS" value="Windows 8"/>
  <adept:version name="clientLocale" value="en"/>
  <adept:fingerprint>ZmFrZWZpbmdlcnByaW50</adept:fingerprint>
</adept:deviceInfo>"""

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("activation.xml", activation_xml)
        zf.writestr("device.xml", device_xml)
        zf.writestr("devicesalt", TEST_DEVICE_SALT)
    return buf.getvalue()


@pytest.fixture()
def acsm_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "data" / "foir.db"
    books_dir = tmp_path / "books"
    books_dir.mkdir(parents=True, exist_ok=True)
    db = Database(db_path=db_path)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(main_module, "db", db)
    client = TestClient(main_module.app)
    return db, client, books_dir


def test_adobe_drm_detection_and_guards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = Database(db_path=tmp_path / "foir.db")
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")

    plain_epub = _make_epub()
    font_epub = _make_epub(encryption_xml=_font_obfuscation_xml())
    drm_epub = _make_epub(encryption_xml=_adept_encryption_xml())

    assert has_adobe_drm(plain_epub) is False
    assert has_adobe_drm(font_epub) is False
    assert has_adobe_drm(drm_epub) is True

    assert validate_epub(plain_epub).has_drm is False
    assert validate_epub(drm_epub).has_drm is True

    # Browser reader rejects Adobe-DRMed EPUB with a clear explanation
    with pytest.raises(ValueError, match="Adobe DRM"):
        parse_epub_for_reader(drm_epub)

    # Send-to-Kindle rejects Adobe-DRMed EPUB cleanly
    db.set_settings_overrides({"kindle_email": "reader@kindle.com"})
    import asyncio

    with pytest.raises(ValueError, match="Adobe DRM"):
        asyncio.run(
            send_epub_to_kindle(
                db, epub_bytes=drm_epub, title="Piranesi", author="Susanna Clarke"
            )
        )

    # Saving an Adobe-DRMed EPUB keeps it on the reader's shelf WITHOUT exposing
    # it in shared_epubs or running ciphertext word/quality analysis.
    book, _ = db.upsert_book({"title": "Piranesi", "author": "Susanna Clarke", "shelf": "to-read"})
    saved = save_epub_to_library(
        db, book, drm_epub, title="Piranesi", author="Susanna Clarke"
    )
    assert saved["has_drm"] is True
    assert db.central_db.count_shared_epubs() == 0
    assert db.get_book_word_stats(book["id"]) is None
    assert db.get_book_epub_quality(book["id"]) is None


def test_backup_import_export_key_and_deauthorize(acsm_env) -> None:
    _db, client, _books_dir = acsm_env

    # Initially unauthorized
    r = client.get("/api/acsm/status")
    assert r.status_code == 200
    assert r.json()["authorized"] is False
    assert client.get("/api/settings").json()["acsm_authorized"] is False

    # Reject a backup ZIP missing required files
    bad_buf = io.BytesIO()
    with zipfile.ZipFile(bad_buf, "w") as zf:
        zf.writestr("only.txt", b"nope")
    r_bad = client.post(
        "/api/acsm/import-backup",
        files={"file": ("bad.zip", bad_buf.getvalue(), "application/zip")},
    )
    assert r_bad.status_code == 400
    assert "missing required" in r_bad.json()["detail"].lower()

    # Reject a backup ZIP whose devicesalt cannot decrypt its pkcs12
    good_zip = _make_activation_zip(username="alice@example.com")
    corrupt_buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good_zip)) as src, zipfile.ZipFile(corrupt_buf, "w") as dst:
        for name in src.namelist():
            dst.writestr(name, b"wrong-salt-12345" if name == "devicesalt" else src.read(name))
    r_corrupt = client.post(
        "/api/acsm/import-backup",
        files={"file": ("corrupt.zip", corrupt_buf.getvalue(), "application/zip")},
    )
    assert r_corrupt.status_code == 400
    assert "decrypt" in r_corrupt.json()["detail"].lower()

    # Import valid backup ZIP
    r_imp = client.post(
        "/api/acsm/import-backup",
        files={"file": ("backup.zip", good_zip, "application/zip")},
    )
    assert r_imp.status_code == 200
    status = r_imp.json()
    assert status["authorized"] is True
    assert status["username"] == "alice@example.com"
    assert status["account_type"] == "ByteBooks ID"
    assert status["has_bytebooks_cert"] is True
    assert status["account_uuid"] == "11111111-2222-3333-4444-555555555555"
    assert client.get("/api/settings").json()["acsm_authorized"] is True

    # Importing again without replace=true returns 409 Conflict
    r_dup = client.post(
        "/api/acsm/import-backup",
        files={"file": ("backup.zip", good_zip, "application/zip")},
    )
    assert r_dup.status_code == 409

    # Export backup ZIP round-trip
    r_exp = client.get("/api/acsm/export-backup")
    assert r_exp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_exp.content)) as zf:
        assert set(zf.namelist()) == {"activation.xml", "device.xml", "devicesalt"}

    # Export DER encryption key matches privateLicenseKey[26:]
    r_key = client.get("/api/acsm/export-key")
    assert r_key.status_code == 200
    assert r_key.content == base64.b64decode(TEST_PRIV_PKCS8_B64)[26:]

    # Deauthorize clears activation
    r_del = client.delete("/api/acsm/authorization")
    assert r_del.status_code == 200
    assert r_del.json()["authorized"] is False
    assert client.get("/api/settings").json()["acsm_authorized"] is False


def test_authorize_bytebooks_account_and_anonymous_flow(
    acsm_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _db, client, _books_dir = acsm_env

    # Force deterministic device key so TEST_P12_B64 decrypts with base64(TEST_DEVICE_SALT)
    # without breaking RSA.generate()'s randomness.
    def fake_create_device_key_file() -> None:
        libadobe.devkey_bytes = TEST_DEVICE_SALT
        libadobe.write_file_atomically(libadobe.get_devkey_path(), TEST_DEVICE_SALT)

    monkeypatch.setattr(libadobe, "createDeviceKeyFile", fake_create_device_key_file)

    def fake_send_adept(url: str, document: str | None, validate_tls: bool, allow_no_content: bool = False):
        if "/ActivationServiceInfo" in url:
            xml = f"""<activationServiceInfo xmlns="http://ns.adobe.com/adept">
                <authURL>https://activate.dtsbytebooks.com/adept</authURL>
                <userInfoURL>https://activate.dtsbytebooks.com/adept</userInfoURL>
                <certificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</certificate>
            </activationServiceInfo>"""
            return etree.fromstring(xml.encode("utf-8"))
        if "/AuthenticationServiceInfo" in url:
            xml = f"""<authenticationServiceInfo xmlns="http://ns.adobe.com/adept">
                <certificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</certificate>
            </authenticationServiceInfo>"""
            return etree.fromstring(xml.encode("utf-8"))
        if "/SignInDirect" in url:
            req = etree.fromstring(document.encode("utf-8"))
            method = req.get("method")
            enc_priv = req.findtext("{http://ns.adobe.com/adept}encryptedPrivateLicenseKey")
            user_tag = "" if method == "anonymous" else '<username method="AdobeID">bob@example.com</username>'
            xml = f"""<credentials xmlns="http://ns.adobe.com/adept">
                <user>{TEST_USER_UUID}</user>
                {user_tag}
                <pkcs12 ofByteBooks="true">{TEST_P12_B64}</pkcs12>
                <licenseCertificate ofByteBooks="true">{TEST_AUTH_CERT_B64}</licenseCertificate>
                <encryptedPrivateLicenseKey>{enc_priv}</encryptedPrivateLicenseKey>
            </credentials>"""
            return etree.fromstring(xml.encode("utf-8"))
        if "/Activate" in url:
            xml = f"""<activationToken xmlns="http://ns.adobe.com/adept">
                <user>{TEST_USER_UUID}</user>
                <device>{TEST_DEVICE_UUID}</device>
                <deviceType>standalone</deviceType>
                <fingerprint>ZmFrZWZpbmdlcnByaW50</fingerprint>
                <activationURL>https://activate.dtsbytebooks.com/adept</activationURL>
            </activationToken>"""
            return etree.fromstring(xml.encode("utf-8"))
        if "/AddSignInDirect" in url:
            return etree.fromstring(b'<success xmlns="http://ns.adobe.com/adept"/>')
        raise AssertionError(f"Unexpected ADEPT URL: {url}")

    monkeypatch.setattr(libadobe, "send_adept", fake_send_adept)
    monkeypatch.setattr(acsm_service.libadobeAccount, "send_adept", fake_send_adept)

    # 1. Anonymous authorization
    r_anon = client.post("/api/acsm/authorize", json={"mode": "anonymous"})
    assert r_anon.status_code == 200
    assert r_anon.json()["authorized"] is True
    assert r_anon.json()["is_anonymous"] is True
    assert r_anon.json()["account_type"] == "Anonymous"

    # 2. Link anonymous authorization to a ByteBooks account
    r_link = client.post(
        "/api/acsm/link-account",
        json={"email": "bob@example.com", "password": "secret-password"},
    )
    assert r_link.status_code == 200
    assert r_link.json()["is_anonymous"] is False
    assert r_link.json()["username"] == "bob@example.com"

    # 3. Replace with direct ByteBooks ID login
    r_named = client.post(
        "/api/acsm/authorize",
        json={
            "mode": "account",
            "email": "bob@example.com",
            "password": "secret-password",
            "replace": True,
        },
    )
    assert r_named.status_code == 200
    assert r_named.json()["authorized"] is True
    assert r_named.json()["username"] == "bob@example.com"


def test_fulfill_acsm_drm_free_drm_loan_return_and_borrowbox(
    acsm_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, client, _books_dir = acsm_env

    # Activate via backup ZIP
    r_imp = client.post(
        "/api/acsm/import-backup",
        files={"file": ("backup.zip", _make_activation_zip(), "application/zip")},
    )
    assert r_imp.status_code == 200

    future_until = (datetime.now(timezone.utc) + timedelta(days=14)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    returned_loans: list[str] = []
    current_epub = {"bytes": _make_epub(title="The Starless Sea", author="Erin Morgenstern")}
    current_returnable = {"flag": False}

    def fake_send_adept(url: str, document: str | None, validate_tls: bool, allow_no_content: bool = False):
        if url.endswith("/Auth") or "/Auth?" in url:
            return etree.fromstring(b'<success xmlns="http://ns.adobe.com/adept"/>')
        if "/InitLicenseService" in url:
            return etree.fromstring(b'<success xmlns="http://ns.adobe.com/adept"/>')
        if "/LicenseServiceInfo" in url:
            xml = f"""<licenseServiceInfo xmlns="http://ns.adobe.com/adept">
                <licenseURL>https://acs.example.org/license</licenseURL>
                <certificate>{TEST_AUTH_CERT_B64}</certificate>
            </licenseServiceInfo>"""
            return etree.fromstring(xml.encode("utf-8"))
        if "/Fulfill" in url:
            ret_str = "true" if current_returnable["flag"] else "false"
            notify_block = (
                """<notify critical="yes">
                    <notifyURL>https://acs.example.org/notify</notifyURL>
                    <body><fulfillment>urn:uuid:loan-abc-123</fulfillment></body>
                </notify>"""
                if current_returnable["flag"]
                else ""
            )
            xml = f"""<envelope xmlns="http://ns.adobe.com/adept">
              <fulfillmentResult>
                <returnable>{ret_str}</returnable>
                <resourceItemInfo>
                  <resource>urn:uuid:res-1</resource>
                  <src>https://cdn.example.org/book.epub</src>
                  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
                    <dc:title>The Starless Sea</dc:title>
                    <dc:creator>Erin Morgenstern</dc:creator>
                  </metadata>
                  <licenseToken>
                    <resource>urn:uuid:res-1</resource>
                    <fulfillment>urn:uuid:loan-abc-123</fulfillment>
                    <user>{TEST_USER_UUID}</user>
                    <device>{TEST_DEVICE_UUID}</device>
                    <operatorURL>https://acs.example.org/fulfillment</operatorURL>
                    <licenseURL>https://acs.example.org/license</licenseURL>
                    <permissions>
                      <display><until>{future_until}</until></display>
                    </permissions>
                  </licenseToken>
                </resourceItemInfo>
                {notify_block}
              </fulfillmentResult>
            </envelope>"""
            return etree.fromstring(xml.encode("utf-8"))
        if "/notify" in url:
            return etree.fromstring(b'<success xmlns="http://ns.adobe.com/adept"/>')
        if "/LoanReturn" in url:
            returned_loans.append(document or "")
            return etree.fromstring(b'<envelope xmlns="http://ns.adobe.com/adept"/>')
        raise AssertionError(f"Unexpected ADEPT URL: {url}")

    def fake_download(url: str, outputfile: str, validate_tls: bool = True) -> int:
        Path(outputfile).write_bytes(current_epub["bytes"])
        return 200

    monkeypatch.setattr(libadobe, "send_adept", fake_send_adept)
    monkeypatch.setattr(acsm_service.libadobeFulfill, "send_adept", fake_send_adept)
    monkeypatch.setattr(libadobe, "sendHTTPRequest_DL2FILE", fake_download)

    # 1. Fulfill DRM-free EPUB
    r1 = client.post(
        "/api/acsm/fulfill",
        files={"file": ("starless.acsm", _make_acsm_bytes(title="The Starless Sea", author="Erin Morgenstern"), "application/vnd.adobe.adept+xml")},
        data={"shelf": "to-read", "save_to_library": "true"},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["format"] == "epub"
    assert d1["has_drm"] is False
    assert d1["saved_to_library"] is True
    assert d1["book_id"] is not None
    assert db.central_db.count_shared_epubs() == 1

    # Download fulfilled EPUB and confirm META-INF/rights.xml was injected
    r_dl = client.get(d1["download_url"])
    assert r_dl.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_dl.content)) as zf:
        assert "META-INF/rights.xml" in zf.namelist()

    # 2. Fulfill Adobe-DRMed returnable library loan
    current_epub["bytes"] = _make_epub(
        title="BorrowBox Mystery",
        author="Jane Harper",
        encryption_xml=_adept_encryption_xml(),
    )
    current_returnable["flag"] = True

    r2 = client.post(
        "/api/acsm/fulfill",
        files={"file": ("loan.acsm", _make_acsm_bytes(title="BorrowBox Mystery", author="Jane Harper"), "application/vnd.adobe.adept+xml")},
        data={"shelf": "currently-reading", "save_to_library": "true"},
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["has_drm"] is True
    assert d2["returnable"] is True
    assert d2["loan_id"] == "urn:uuid:loan-abc-123"
    # Shared EPUB count must stay 1 (Adobe-DRMed book stays private!)
    assert db.central_db.count_shared_epubs() == 1

    # Loan appears in /api/acsm/loans
    loans_resp = client.get("/api/acsm/loans")
    assert loans_resp.status_code == 200
    loans = loans_resp.json()["loans"]
    assert len(loans) == 1
    assert loans[0]["loan_id"] == "urn:uuid:loan-abc-123"
    assert loans[0]["is_mine"] is True
    assert loans[0]["download_url"] == d2["download_url"]

    # Return loan early
    r_ret = client.post("/api/acsm/loans/return", json={"loan_id": "urn:uuid:loan-abc-123"})
    assert r_ret.status_code == 200
    assert len(returned_loans) == 1
    assert client.get("/api/acsm/loans").json()["loans"] == []

    # 3. One-click BorrowBox fulfill endpoint
    async def fake_download_bb_acsm(_udb, loan_id: str):
        assert loan_id == "bb-loan-99"
        return _make_acsm_bytes(title="BorrowBox Mystery", author="Jane Harper"), "BorrowBox Mystery.acsm"

    monkeypatch.setattr("app.services.borrowbox.download_borrowbox_acsm", fake_download_bb_acsm)
    r_bb = client.post("/api/borrowbox/loans/bb-loan-99/fulfill")
    assert r_bb.status_code == 200, r_bb.text
    assert r_bb.json()["ok"] is True
    assert r_bb.json()["download_url"].startswith("/api/acsm/downloads/")

    # Dismiss tracked loan locally without calling /LoanReturn again
    r_dis = client.delete("/api/acsm/loans", params={"loan_id": "urn:uuid:loan-abc-123"})
    assert r_dis.status_code == 200
    assert len(returned_loans) == 1


def test_multiuser_acsm_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    central = Database(db_path=tmp_path / "foir.db")
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")
    primary_db = central
    second_user = create_reader_user(central, display_name="Sam")
    second_db = get_user_db(central, int(second_user["id"]))

    acsm_service.import_acsm_activation_zip(
        primary_db, _make_activation_zip(username="primary@example.com")
    )

    assert acsm_service.is_acsm_authorized(primary_db) is True
    assert acsm_service.is_acsm_authorized(second_db) is False
    assert acsm_service.get_acsm_status(primary_db)["username"] == "primary@example.com"
    assert acsm_service.get_acsm_status(second_db)["authorized"] is False
