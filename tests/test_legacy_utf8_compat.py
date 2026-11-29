"""Регресії Codex-review: legacy cp1251 JSON (Windows-запис до фікса UTF-8).

Наратив: до правки `encoding='utf-8'` на Windows `json.dumps(..., ensure_ascii=False)`
міг записати кирилицю в cp1251. Читання строго-utf-8 + `except Exception: default`
мовчки ховало такі дані, а наступний save затирав їх оригінал.
Фікс: common.read_json_compat — строгий utf-8, у разі UnicodeDecodeError строгий
cp1251 (єдина legacy-гіпотеза, без вгадувань/замін). Реальні файли користувача
не чіпаються — усе на tmp_path.
"""
import json

import pytest

from common import read_json_compat
import app_chat
import app_datasets


def test_read_json_compat_accepts_utf8_and_legacy_cp1251(tmp_path):
    data = {"title": "Привіт — український текст", "tags": ["укр", "kiyv"], "n": 1}
    # нові записи: строгий UTF-8
    f = tmp_path / "new.json"
    f.write_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"))
    assert json.loads(read_json_compat(f)) == data
    # legacy: cp1251-байти зі звичайною кирилицею (без U+02BC — cp1251 його не кодує)
    g = tmp_path / "legacy.json"
    g.write_bytes(json.dumps(data, ensure_ascii=False).encode("cp1251"))
    assert json.loads(read_json_compat(g)) == data


def test_read_json_compat_no_guessing_no_replacement(tmp_path):
    # 0x98 не визначений у cp1251: строга помилка, жодних замін символів
    f = tmp_path / "bad.json"
    f.write_bytes(b'{"a": "\x98x"}')
    with pytest.raises(UnicodeDecodeError):
        read_json_compat(f)
    # валідний UTF-8, але невалідний JSON: декод без помилки, а парсинг
    # ламається з JSONDecodeError — БЕЗ cp1251-реінтерпретації (mojibake)
    g = tmp_path / "broken.json"
    g.write_bytes('{"a": "Привіт"} trailing'.encode("utf-8"))
    assert read_json_compat(g).startswith('{"a": "Привіт"}')  # декод не зачепив дані
    with pytest.raises(json.JSONDecodeError):
        json.loads(read_json_compat(g))


def test_datasets_meta_legacy_roundtrip_no_loss(tmp_path, monkeypatch):
    m = {"Мій датасет": {"notes": "Кириличні нотатки", "tags": ["укр"]}}
    f = tmp_path / "meta.json"
    f.write_bytes(json.dumps(m, ensure_ascii=False, indent=1).encode("cp1251"))
    monkeypatch.setattr(app_datasets, "META_FILE", f)
    # legacy прочитано повністю (не дефолт {}!)
    assert app_datasets.load_meta() == m
    # наступний save мігрує файл у строгий UTF-8 (CRLF — детермінований newline=""),
    # дані не втрачені; strict utf-8 декод = доведення, що це НЕ cp1251
    app_datasets.save_meta(m)
    raw = f.read_bytes()
    assert raw.decode("utf-8").replace("\r\n", "\n") == json.dumps(m, ensure_ascii=False, indent=1)
    assert app_datasets.load_meta() == m


def test_datasets_meta_new_write_strict_utf8(tmp_path, monkeypatch):
    m = {"ds": {"notes": "U+02BC теж ок: ʼ"}}
    f = tmp_path / "meta.json"
    monkeypatch.setattr(app_datasets, "META_FILE", f)
    app_datasets.save_meta(m)
    raw = f.read_bytes()
    assert raw.decode("utf-8").replace("\r\n", "\n") == json.dumps(m, ensure_ascii=False, indent=1)  # строгий utf-8
    assert "ʼ".encode("utf-8") in raw


def test_chat_presets_legacy_roundtrip_no_loss(tmp_path, monkeypatch):
    legacy = [{"id": "coder", "name": "Кодер", "model": "llama3", "temp": 0.2,
               "system": "Системний промпт українською"}]
    f = tmp_path / "chat_presets.json"
    f.write_bytes(json.dumps(legacy, ensure_ascii=False, indent=1).encode("cp1251"))
    monkeypatch.setattr(app_chat, "PRESETS_FILE", f)
    out = app_chat.load_presets()
    # legacy-дані, а не підміна дефолтами
    assert [p["id"] for p in out] == ["coder"]
    assert out[0]["system"] == "Системний промпт українською"
    # save -> файл вже UTF-8 (CRLF від newline=""), strict utf-8 декод
    app_chat._save_presets(out)
    assert f.read_bytes().decode("utf-8").replace("\r\n", "\n") == json.dumps(out, ensure_ascii=False, indent=1)
    again = app_chat.load_presets()
    assert again[0]["name"] == "Кодер" and again[0]["system"] == "Системний промпт українською"


def test_chat_history_legacy_roundtrip_no_loss(tmp_path, monkeypatch):
    h = [{"id": "c1", "title": "Розмова", "model": "", "preset": "",
          "created": "2026-11-29T10:00:00",
          "msgs": [{"role": "user", "content": "Привіт, як справи?"}]}]
    f = tmp_path / "chat_history.json"
    f.write_bytes(json.dumps(h, ensure_ascii=False).encode("cp1251"))
    monkeypatch.setattr(app_chat, "HISTORY_FILE", f)
    out = app_chat.load_history()
    assert len(out) == 1
    # жодного мовчазного обнулення: вміст повідомлення і заголовок живі
    dumped = json.dumps(out, ensure_ascii=False)
    assert "Привіт, як справи?" in dumped and "Розмова" in dumped
    app_chat._save_history(out)
    raw = f.read_bytes()
    raw.decode("utf-8")  # валідний UTF-8 після міграції
    assert app_chat.load_history()[0]["msgs"][0]["content"] == "Привіт, як справи?"
