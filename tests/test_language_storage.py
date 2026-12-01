"""Language state belongs to a server instance, including across restarts."""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import i18n


def _http_profile(data_dir, language=None):
    script = r"""
import json, re, sys
from fastapi.testclient import TestClient
import main, common, i18n
client = TestClient(main.app)
client.get('/login')
password = (common.DATA / 'INITIAL_PASSWORD.txt').read_text(encoding='utf-8').strip()
assert client.post('/login', data={'pw':password}, follow_redirects=False).status_code == 303
if len(sys.argv) > 1:
    html = client.get('/login').text
    token = re.search(r'csrf-token" content="([a-f0-9]+)', html).group(1)
    assert client.post('/lang', data={'code':sys.argv[1]}, headers={'X-CSRF-Token':token}, follow_redirects=False).status_code == 303
response = client.get('/login')
language = re.search(r"<html[^>]*\blang=['\"]([^'\"]+)", response.text).group(1)
print(json.dumps({'language':language, 'data':str(common.DATA), 'language_data':str(i18n.DATA)}))
"""
    env = dict(os.environ, LOCALHUB_DATA_DIR=str(data_dir))
    result = subprocess.run(
        [sys.executable, "-c", script, *([language] if language else [])],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True,
        text=True, check=True, timeout=30,
    )
    return json.loads(result.stdout)


def test_two_http_instances_keep_languages_after_restart(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    assert _http_profile(first, "ar")["language"] == "ar"
    assert _http_profile(second, "de")["language"] == "de"
    for path, language in ((first, "ar"), (second, "de")):
        state = _http_profile(path)
        assert state["language"] == language
        assert Path(state["data"]) == Path(state["language_data"]) == path.resolve()


def test_legacy_preference_is_copied_without_changing_original(tmp_path, monkeypatch):
    monkeypatch.delenv("LOCALHUB_DATA_DIR", raising=False)
    legacy, target = tmp_path / "old.json", tmp_path / "new" / "lang.json"
    legacy.write_text('{"lang":"fr"}', encoding="utf-8")
    monkeypatch.setattr(i18n, "LANG_FILE", target)
    i18n._migrate_legacy_language(legacy)
    assert i18n._user_lang() == "fr"
    assert legacy.read_text(encoding="utf-8") == '{"lang":"fr"}'
    i18n.set_lang("ar")
    i18n._migrate_legacy_language(legacy)
    assert i18n._user_lang() == "ar"


def test_explicit_data_override_never_reads_checkout_preference(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALHUB_DATA_DIR", str(tmp_path))
    legacy = tmp_path / "old.json"
    legacy.write_text('{"lang":"ar"}', encoding="utf-8")
    target = tmp_path / "isolated.json"
    monkeypatch.setattr(i18n, "LANG_FILE", target)
    i18n._migrate_legacy_language(legacy)
    assert not target.exists()
    assert i18n._user_lang() == i18n.DEFAULT_LANG


def test_atomic_language_writes_and_invalid_preferences(tmp_path, monkeypatch):
    target = tmp_path / "lang.json"
    monkeypatch.setattr(i18n, "LANG_FILE", target)
    assert i18n.set_lang("unsupported") is False
    assert not target.exists()
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(i18n.set_lang, ["ar", "de", "uk", "en"] * 3))
    assert json.loads(target.read_text(encoding="utf-8"))["lang"] in i18n.SUPPORTED
    assert not list(tmp_path.glob("*.tmp"))
    target.write_text('{"lang":"<invalid>"}', encoding="utf-8")
    assert i18n._user_lang() == i18n.DEFAULT_LANG


def test_mobile_menu_exposes_language_control(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import app_menu

    monkeypatch.setattr(app_menu, "session_ok", lambda request: True)
    app = FastAPI()
    app.include_router(app_menu.router)
    html = TestClient(app).get("/menu").text
    assert "for='mobile-language'" in html
    assert "id='mobile-language' name='code'" in html
    assert "action='/lang'" in html
    assert all(f"value='{code}'" in html for code in i18n.SUPPORTED)
