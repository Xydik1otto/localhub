#!/usr/bin/env python3
"""Тести дрібних виправлень панелі: PWA-manifest і release-notes /updates/panel.

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_panel_smalls.py -q

Покриває:
- manifest.webmanifest локалізується під поточну мову (lang + name/short_name/
  description з ключів pwa.mf_*, 10 мов);
- release-notes /updates/panel рендеряться без сирого markdown (e() + <br>,
  парні ** прибрані, HTML тіла релізу екрановано);
- штамп «перевірено» пишеться локальним часом сервера, без сирого суфікса UTC;
- JS-гейт реєстрації SW на сторінці /pwa — https АБО localhost (не послаблений
  до http-LAN).

Правила сюїту: session_ok/set_ip/_start_bg патчаться атрибутами модуля,
STATE_FILE/SETTINGS_FILE/AUDIT_FILE — на tmp_path, мова — через LANG_FILE.
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

# Ізольований HOME ДО імпорту common — імпорт не чіпає справжній ~/localhub/data
_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)

import common                    # noqa: E402
import i18n                      # noqa: E402
import app_pwa as P              # noqa: E402
import app_release as R          # noqa: E402
from fastapi import FastAPI      # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

pwa_app = FastAPI()
pwa_app.include_router(P.router)

rel_app = FastAPI()
rel_app.include_router(R.router)

LANGS = i18n.SUPPORTED

# Дослівне uk-значення міграції (контракт: uk = старий hardcoded-рядок manifest)
UK_DESC = "Домашня панель керування сервером (LAN)"

# Фейкові release-notes із сирим markdown і HTML — усе не має потрапити на сторінку
FAKE_BODY = ("**Fixed** auth bug\n"
             "- item one\n"
             "- item two\n"
             "<script>alert(1)</script>\n"
             "Line with <b>bold</b> tag & ampersand")


def _set_lang(tmp_path, monkeypatch, lang):
    """Поточна мова через LANG_FILE (як у conftest, але з довільним кодом)."""
    f = tmp_path / "lang.json"
    f.write_text(json.dumps({"lang": lang}), encoding="utf-8")
    monkeypatch.setattr(i18n, "LANG_FILE", f)
    return f


@pytest.fixture
def rel_client(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "session_ok", lambda req: True)
    monkeypatch.setattr(R, "set_ip", lambda req: None)
    monkeypatch.setattr(R, "_start_bg", lambda: None)
    monkeypatch.setattr(R, "STATE_FILE", tmp_path / "release_check.json")
    monkeypatch.setattr(R, "SETTINGS_FILE", tmp_path / "release_settings.json")
    monkeypatch.setattr(common, "AUDIT_FILE", tmp_path / "audit.jsonl")
    return TestClient(rel_app)


def _write_state(tmp_path):
    st = {"repo": "example/localhub", "tag_name": "v9.9.9", "name": "Test release",
          "published_at": "2026-11-28T14:03:00Z", "body": FAKE_BODY,
          "newer": True, "ts": 1764336180, "checked": "28.11 14:03"}
    (tmp_path / "release_check.json").write_text(json.dumps(st), encoding="utf-8")


# ============================ manifest.webmanifest ============================
class TestManifest:
    def test_manifest_uk_default(self, tmp_path, monkeypatch):
        _set_lang(tmp_path, monkeypatch, "uk")
        data = TestClient(pwa_app).get("/manifest.webmanifest").json()
        assert data["lang"] == "uk"
        assert data["description"] == UK_DESC
        assert data["name"] == "LocalHub"
        assert data["short_name"] == "LocalHub"

    @pytest.mark.parametrize("lang", LANGS)
    def test_manifest_follows_current_lang(self, tmp_path, monkeypatch, lang):
        _set_lang(tmp_path, monkeypatch, lang)
        data = TestClient(pwa_app).get("/manifest.webmanifest").json()
        assert data["lang"] == lang, f"manifest.lang не дорівнює поточній мові {lang}"
        assert data["description"] == i18n.tr("pwa.mf_desc", lang)
        assert data["name"] == i18n.tr("pwa.mf_name", lang)
        assert data["short_name"] == i18n.tr("pwa.mf_short", lang)

    def test_manifest_fields_localized_not_uk_only(self, tmp_path, monkeypatch):
        # після перемикання мови description не лишається українським
        _set_lang(tmp_path, monkeypatch, "de")
        data = TestClient(pwa_app).get("/manifest.webmanifest").json()
        assert data["description"] == "Kontrollpanel für den Heimserver (LAN)"

    def test_manifest_keys_complete_in_10_langs(self):
        for k in ("pwa.mf_name", "pwa.mf_short", "pwa.mf_desc"):
            assert k in i18n.T, f"немає ключа {k}"
            assert set(i18n.T[k]) == set(LANGS), f"{k}: не всі 10 мов"
            for l in LANGS:
                assert (i18n.T[k][l] or "").strip(), f"{k}[{l}]: порожньо"

    def test_manifest_langs_lists_supported(self, tmp_path, monkeypatch):
        _set_lang(tmp_path, monkeypatch, "en")
        data = TestClient(pwa_app).get("/manifest.webmanifest").json()
        assert data["langs"] == list(LANGS)


# ============================ release-notes /updates/panel ============================
class TestReleaseNotes:
    def test_notes_helper_minimal_transform(self):
        assert R._notes_html("**Fixed**\n- item") == "Fixed<br>- item"

    def test_notes_helper_escapes_html(self):
        out = R._notes_html("a<b>c</b> & d")
        assert out == "a&lt;b&gt;c&lt;/b&gt; &amp; d"
        assert "<b>" not in out and "<script" not in out.lower()

    def test_notes_helper_empty_is_dash(self):
        assert R._notes_html("") == "—"
        assert R._notes_html(None) == "—"

    def test_page_renders_notes_without_raw_markdown(self, rel_client, tmp_path):
        _write_state(tmp_path)
        html = rel_client.get("/updates/panel").text
        assert "**" not in html, "сирий markdown (**) потрапив на сторінку"
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
        assert "&lt;b&gt;bold&lt;/b&gt;" in html
        assert "&amp;" in html
        assert "<br>" in html
        assert "Fixed auth" in html
        assert "- item one" in html and "- item two" in html

    def test_check_stamps_local_time_without_utc_literal(self, rel_client, tmp_path,
                                                         monkeypatch):
        monkeypatch.setattr(R, "_fetch_release", lambda repo: {
            "tag_name": "v9.9.9", "name": "T",
            "published_at": "2026-11-28T14:03:00Z", "body": "ok"})
        r = rel_client.post("/updates/panel/check", data={"repo": "example/localhub"},
                            follow_redirects=False)
        assert r.status_code == 303
        st = json.loads((tmp_path / "release_check.json").read_text(encoding="utf-8"))
        assert "UTC" not in st["checked"], "сирого суфікса UTC бути не повинно"
        assert re.fullmatch(r"\d{2}\.\d{2} \d{2}:\d{2}", st["checked"]), \
            f"штамп не локального формату: {st['checked']!r}"


# ============================ SW-гейт сторінки /pwa ============================
class TestServiceWorkerGate:
    def test_install_js_gate_is_https_or_localhost(self):
        js = P._INSTALL_JS
        assert "location.protocol === 'https:'" in js
        assert "location.hostname === 'localhost'" in js
        assert "location.hostname === '127.0.0.1'" in js

    def test_pwa_page_mentions_https_or_localhost(self, tmp_path, monkeypatch):
        _set_lang(tmp_path, monkeypatch, "uk")
        monkeypatch.setattr(P, "session_ok", lambda req: True)
        monkeypatch.setattr(P, "set_ip", lambda req: None)
        html = TestClient(pwa_app).get("/pwa").text
        assert "https або localhost" in html, "чесний текст SW-гейту відсутній"
        assert "Потребує https або localhost:" in html
