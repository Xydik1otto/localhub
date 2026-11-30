#!/usr/bin/env python3
"""Регресійні тести B6: QR-код TOTP більше не тягнеться з cdnjs.cloudflare.com.

Діагноз: сторінка /settings/2fa/setup підключала qrcode.min.js безпосередньо
з CDN — компрометація cdnjs виконувала б довільний JS в origin панелі саме
під час налаштування 2FA. Фікс: qrcodejs 1.0.0 вендорено в репо (vendor/) і
роздається власним роутом /vendor/qrcode.min.js (білий список імен,
Content-Type application/javascript, як fonts/pwa-іконки); fallback
ручного секрету (qrmanual) збережено.

Правила сюїту: session_ok/load_auth патчаться атрибутами модуля app_admin,
аудит — на tmp_path; мережевих запитів немає.
"""
import os
import sys
import tempfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import common                                # noqa: E402
import app_admin as A                        # noqa: E402
from fastapi import FastAPI                  # noqa: E402
from fastapi.testclient import TestClient    # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    monkeypatch.setattr(A, "session_ok", lambda req: True)
    monkeypatch.setattr(A, "load_auth", lambda: {
        "secret": "unit-test-secret", "totp_enabled": False,
        "totp_pending": True, "totp_secret": "unit-test-secret"})
    app = FastAPI()
    app.include_router(A.router)
    return TestClient(app, follow_redirects=False)


class TestQrLocal:
    def test_setup_page_uses_local_vendor_script(self, client):
        """Сторінка налаштування 2FA містить локальний шлях і НЕ посилання на cdnjs."""
        r = client.get("/settings/2fa/setup")
        assert r.status_code == 200
        html = r.text
        assert "/vendor/qrcode.min.js" in html, \
            "src скрипта QR має вказувати на вендорений файл"
        assert "cdnjs.cloudflare.com" not in html, \
            "зовнішній CDN не має залишитися на сторінці налаштування 2FA"
        # fallback ручного секрету лишився: блок qrmanual з otpauth-секретом
        assert "otpauth://totp/" in html
        assert "qrmanual" in html

    def test_vendor_route_serves_js(self, client):
        """Роут віддає саме вендорений файл з application/javascript."""
        r = client.get("/vendor/qrcode.min.js")
        assert r.status_code == 200
        assert r.headers.get("content-type", "").startswith("application/javascript")
        assert len(r.content) > 5000, "мінімальний розмір бібліотеки qrcodejs"
        assert b"QRCode" in r.content

    def test_vendor_route_whitelist(self, client):
        """Інші імена не віддаються — білий список, без шляхів."""
        assert client.get("/vendor/nope.js").status_code == 404
        assert client.get("/vendor/qrcode.min.js.bak").status_code == 404

    def test_vendored_file_in_repo(self):
        p = A.VENDOR_DIR / "qrcode.min.js"
        assert p.is_file() and p.stat().st_size > 5000
