#!/usr/bin/env python3
"""Тести app_look.py — «Вигляд» (кастомізація теми та розкладки, 0.2.2).

Запуск:  cd G:/Projects/localhub && python -m pytest tests/test_app_look.py -q

Правила сюїту:
- session_ok патчиться атрибутом модуля (як в інших тестах проєкту);
- app_look.LOOK_FILE підміняється на tmp_path — реальний DATA/look.json не чіпається;
- app_look.audit підмінюється колектором у памʼяті — реальний audit.jsonl не чіпається;
- ізольований HOME виставляється ДО імпорту common (спільний фейк-дім тестів).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Ізольований HOME і cfg ДО імпорту common — імпорт не чіпає справжній ~/localhub/data
_FAKE_HOME = Path(tempfile.gettempdir()) / "lh_test_home"
_FAKE_HOME.mkdir(parents=True, exist_ok=True)
os.environ["HOME"] = str(_FAKE_HOME)
os.environ["USERPROFILE"] = str(_FAKE_HOME)
os.environ["LOCALHUB_CFG"] = str(_FAKE_HOME / "no-such.cfg")

import app_look as L  # noqa: E402

HTML = "<!doctype html><html><head><title>t</title><style>.x{}</style></head><body><p>привіт</p></body></html>"


# ============================ фікстури ============================
@pytest.fixture
def look_env(tmp_path, monkeypatch):
    """Ізольований look.json + аудит у памʼяті; повертає (шлях до файлу, список подій)."""
    look_file = tmp_path / "look.json"
    monkeypatch.setattr(L, "LOOK_FILE", look_file)
    calls = []
    monkeypatch.setattr(L, "audit", lambda action, detail="": calls.append((action, detail)))
    return look_file, calls


def mkclient(monkeypatch, ok=True):
    """TestClient з роутером app_look; session_ok патчиться атрибутом модуля."""
    monkeypatch.setattr(L, "session_ok", lambda req: ok)
    app = FastAPI()
    app.include_router(L.router)
    return TestClient(app)


# ============================ look_load / look_save ============================
def test_look_load_defaults(look_env):
    """Файлу немає — усі значення дефолтні (акцент/фон порожні, розкладка стандартна)."""
    look_file, _ = look_env
    assert not look_file.exists()
    assert L.look_load() == dict(L.DEFAULT_LOOK)


def test_look_save_load_roundtrip(look_env):
    """look_save → look_load повертає те саме; tmp-файл після replace не лишається."""
    look_file, _ = look_env
    d = {"accent": "#aabbcc", "bg": "#101010", "side": "#202020",
         "font_family": "mono", "font_scale": 1.15,
         "side_pos": "right", "sbar_pos": "top"}
    saved = L.look_save(d)
    assert look_file.exists()
    assert saved == d                                  # нормалізація нічого не зіпсувала
    assert L.look_load() == d                          # roundtrip
    assert not list(look_file.parent.glob("*.tmp*"))   # tmp прибрано ос.replace-ом
    on_disk = json.loads(look_file.read_text())        # файл — валідний json
    assert on_disk == d


def test_look_load_corrupt_json(look_env):
    """Битий json у файлі — look_load мовчки повертає дефолти (ValueError)."""
    look_file, _ = look_env
    look_file.write_text("{це не json")
    assert L.look_load() == dict(L.DEFAULT_LOOK)


def test_look_load_oserror(look_env):
    """LOOK_FILE — директорія (OSError при читанні) — дефолти без падіння."""
    d, _ = look_env
    d.mkdir()  # тепер «файл» — директорія, read_text дає IsADirectoryError (OSError)
    assert L.look_load() == dict(L.DEFAULT_LOOK)


def test_sanitize_validation():
    """Санітизація: тільки #rrggbb, білий список шрифтів, кламп масштабу, безпечні radio."""
    assert L._sanitize({"accent": "#AABBCC"})["accent"] == "#aabbcc"   # нижній регістр
    assert L._sanitize({"accent": "red"})["accent"] == ""              # не hex
    assert L._sanitize({"accent": "#12345"})["accent"] == ""           # 5 цифр
    assert L._sanitize({"accent": "expression(alert(1))"})["accent"] == ""  # інʼєкція відкинута
    assert L._sanitize({"bg": None})["bg"] == ""
    assert L._sanitize({"font_family": "hack"})["font_family"] == ""   # не з білого списку
    assert L._sanitize({"font_family": "mono"})["font_family"] == "mono"
    assert L._sanitize({"font_scale": "1.5"})["font_scale"] == 1.25    # кламп зверху
    assert L._sanitize({"font_scale": "0.1"})["font_scale"] == 0.85    # кламп знизу
    assert L._sanitize({"font_scale": "abc"})["font_scale"] == 1.0     # не число
    assert L._sanitize({"side_pos": "weird"})["side_pos"] == "left"
    assert L._sanitize({"side_pos": "right"})["side_pos"] == "right"
    assert L._sanitize({"sbar_pos": "weird"})["sbar_pos"] == "bottom"
    assert L._sanitize({"sbar_pos": "top"})["sbar_pos"] == "top"
    assert L._sanitize("не dict") == dict(L.DEFAULT_LOOK)              # несловникове вхідне


# ============================ inject_look ============================
def test_inject_noop_on_defaults(look_env):
    """При дефолтах (файлу немає і файл із дефолтами) html проходить без змін."""
    _, _ = look_env
    assert L.inject_look(HTML) == HTML                      # файлу немає
    L.look_save(dict(L.DEFAULT_LOOK))                       # файл із суто дефолтними значеннями
    out = L.inject_look(HTML)
    assert out == HTML
    assert "lh-look" not in out


def test_inject_inserts_style_before_head_close(look_env):
    """Кастомний акцент + сайдбар справа: тег lh-look перед </head>, --acc і row-reverse."""
    _, _ = look_env
    L.look_save({"accent": "#aabbcc", "side_pos": "right"})
    out = L.inject_look(HTML)
    assert "<style id='lh-look'>" in out
    assert "--acc:#aabbcc" in out                        # перевизначення змінної
    assert "flex-direction:row-reverse" in out           # сайдбар праворуч
    assert ".sidegrip{inset-inline-end:auto;inset-inline-start:0}" in out  # ручка на внутрішньому краї (логічні властивості, RTL-коректно)
    assert ".sbar{inset-inline-start:0;inset-inline-end:calc(var(--side-w,192px) + 1px)}" in out  # статус-бар не під сайдбаром (var-ширина)
    # тег стоїть до закриття head і після базового стилю
    assert out.index("<style id='lh-look'>") < out.index("</head>")
    assert out.index("<style id='lh-look'>") > out.index(".x{}")
    # вставилось рівно один тег, решта html недоторкана
    assert out.count("lh-look") == 1
    assert len(out) == (len(HTML) + len("<style id='lh-look'>")
                        + len(L._look_css(L.look_load())) + len("</style>"))


def test_inject_font_scale_and_sbar_top(look_env):
    """Шрифт і масштаб + статус-бар зверху: стек, html%, body px, зсув сайдбара вниз."""
    _, _ = look_env
    L.look_save({"font_family": "mono", "font_scale": 1.2, "sbar_pos": "top"})
    css = L._look_css(L.look_load())
    assert "font-family:'JetBrains Mono'" in css
    assert "html{font-size:calc(15px * 1.2)}" in css     # 15px * масштаб (rem-база, без body-перевизначення)
    assert "font-size:18px" not in css                   # px-масштаб прибрано на користь rem
    assert ".sbar{top:0;bottom:auto" in css
    assert ".side{top:31px;height:calc(100vh - 31px)}" in css
    assert "main{padding-top:53px}" in css
    assert "@media(min-width:821px){" in css             # розкладка — тільки десктоп


def test_inject_only_colors_no_media(look_env):
    """Тільки кольори — без медіа-блоку розкладки."""
    _, _ = look_env
    L.look_save({"bg": "#0a0a0a"})
    css = L._look_css(L.look_load())
    assert css == ":root{--bg:#0a0a0a}"


def test_inject_tolerates_non_str(look_env):
    """inject_look приймає HTMLResponse/bytes, а не тільки str."""
    from fastapi.responses import HTMLResponse
    _, _ = look_env
    assert L.inject_look(HTMLResponse(HTML)) == HTML
    assert L.inject_look(HTML.encode()) == HTML


# ============================ сторінка /look ============================
def test_page_render(look_env, monkeypatch):
    """GET /look з валідною сесією: 200, форма з усіма контролами, укр. тексти, JS превʼю."""
    client = mkclient(monkeypatch, ok=True)
    r = client.get("/look")
    assert r.status_code == 200
    body = r.text
    for fragment in ("Вигляд", "Кольори", "Шрифт", "Розкладка", "Превʼю",
                     "type='color'", "l-accent", "l-bg", "l-side",
                     "id='l-font'", "Моноспейс", "Системний",
                     "type='range'", "min='0.85'", "max='1.25'",
                     "name='side_pos'", "value='right'", "Зліва", "Справа",
                     "name='sbar_pos'", "Знизу", "Зверху",
                     "Зберегти", "Скинути до стандартних", "/look/save", "/look/reset"):
        assert fragment in body, f"немає фрагмента: {fragment}"
    assert "function apply()" in body                    # живе превʼю присутнє
    assert body.count("action='/look/save'") == 1
    # активний пункт меню підсвічений на /look
    assert "href='/look'" in body


def test_page_denied_without_session(look_env, monkeypatch):
    """Без сесії — редірект на /login (303), тіла сторінки немає."""
    client = mkclient(monkeypatch, ok=False)
    r = client.get("/look", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"


def test_save_via_post(look_env, monkeypatch):
    """POST /look/save зберігає форму; look_load повертає збережене; аудит записаний."""
    _, calls = look_env
    client = mkclient(monkeypatch, ok=True)
    r = client.post("/look/save", data={
        "accent": "#123456", "bg": "#0b0b0b", "side": "#1a1a1a",
        "font_family": "system", "font_scale": "1.1",
        "side_pos": "right", "sbar_pos": "top"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/look?msg=")
    d = L.look_load()
    assert d == {"accent": "#123456", "bg": "#0b0b0b", "side": "#1a1a1a",
                 "font_family": "system", "font_scale": 1.1,
                 "side_pos": "right", "sbar_pos": "top"}
    assert any(a == "look_save" for a, _ in calls)      # аудит діі записаний


def test_save_sanitizes_bad_input(look_env, monkeypatch):
    """POST /look/save з брудом: інʼєкції відкинуті, шрифт — дефолт, масштаб — 1.0."""
    _, _ = look_env
    client = mkclient(monkeypatch, ok=True)
    client.post("/look/save", data={
        "accent": "</style><script>x</script>", "bg": "nothex",
        "font_family": "hack", "font_scale": "abc",
        "side_pos": "middle", "sbar_pos": "sideways"})
    d = L.look_load()
    assert d == dict(L.DEFAULT_LOOK)                     # все відкинуто → чисті дефолти
    # і в inject нічого не підставилось
    assert L.inject_look(HTML) == HTML


def test_save_requires_session(look_env, monkeypatch):
    """POST /look/save без сесії — 303 на /login, файл не створений, аудиту немає."""
    look_file, calls = look_env
    client = mkclient(monkeypatch, ok=False)
    r = client.post("/look/save", data={"accent": "#123456"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login"
    assert not look_file.exists()
    assert calls == []


def test_reset_via_post(look_env, monkeypatch):
    """POST /look/reset видаляє look.json — look_load знову дефолти; аудит look_reset."""
    look_file, calls = look_env
    client = mkclient(monkeypatch, ok=True)
    L.look_save({"accent": "#ff0000", "side_pos": "right"})
    assert look_file.exists()
    r = client.post("/look/reset", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/look?msg=")
    assert not look_file.exists()                        # файл прибрано
    assert L.look_load() == dict(L.DEFAULT_LOOK)
    actions = [a for a, _ in calls]
    assert "look_reset" in actions


def test_reset_when_no_file(look_env, monkeypatch):
    """Reset за відсутності файлу — не падає (OSError проковтнуто)."""
    _, calls = look_env
    client = mkclient(monkeypatch, ok=True)
    r = client.post("/look/reset", follow_redirects=False)
    assert r.status_code == 303
    assert "look_reset" in [a for a, _ in calls]
