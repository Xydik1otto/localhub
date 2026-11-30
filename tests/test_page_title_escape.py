#!/usr/bin/env python3
"""Регресійний тест P1: stored-XSS через <title> у спільному page().

Діагноз: page() вставляв title СИРИМ у HTML-шаблон, тож довільний рядок
на кшталт '</title><b data-review-marker="x">' ламав структуру документу
(stored XSS: адмін-ввід, наприклад ім'я монітора в app_uptime, може
містити контент від гостей). Фікс: page() екранує title через e()
(html.escape з quote=True) — захищає всі модулі одразу.

Вимога: жоден title з '</title>', лапками, <> чи юнікодом не ламає
структуру документу; звичайні назви рендеряться неезкейпованими.
"""
import html
import re

import common


def _render(title):
    # body може бути bytes або memoryview залежно від версії starlette
    return bytes(common.page(title, "x").body).decode("utf-8")


def _title_span(out):
    m = re.search(r"<title>(.*?)</title>", out, re.S)
    assert m, "у виході немає коректного <title>"
    return m.group(1)


class TestTitleEscape:
    def test_title_breakout_is_escaped(self):
        """'</title>...' не розриває <title> і не потрапляє в DOM сирим."""
        marker = '</title><b data-review-marker="x">'
        out = _render(marker)
        assert "<b data-review-marker" not in out, "сирий тег із title потрапив у HTML"
        # у виході рівно один відкривний і один закривний <title>
        assert out.count("<title>") == 1, "title розірваний: кілька <title>"
        assert out.count("</title>") == 1, "title розірваний: кілька </title>"
        # вміст title ескейпований, а не викинутий
        expected = html.escape(marker, quote=True)
        assert expected in out, "ескейпований title не знайдено у виході"

    def test_title_quotes_escaped_for_attribute_safety(self):
        """Лапки в title ескейповані (quote=True), тож безпечно навіть
        якби title колись потрапив в атрибут."""
        out = _render('He said "hi" & left <tag>\'s')
        span = _title_span(out)
        assert span == html.escape('He said "hi" & left <tag>\'s', quote=True) + " · LocalHub", \
            "title з лапками/тегами не повністю ескейпований"
        assert "&quot;" in span, 'подвійні лапки не ескейповані'
        assert "&#x27;" in span, "одинарні лапки не ескейповані"
        assert "&amp;" in span, "амперсанд не ескейпований"
        assert "&lt;tag&gt;" in span, "кутові дужки не ескейповані"
        assert '<tag>' not in out, "сирий тег із title у HTML"
        assert out.count("<title>") == 1 and out.count("</title>") == 1

    def test_title_unicode_passes_through_unchanged(self):
        """Кирилиця, арабська (RTL), креольсько-арабська назва — без змін,
        без подвійного ескейпування (&amp;amp;)."""
        uni = "Мій монітор — مراقبة الخادم السيرفر"
        out = _render(uni)
        assert _title_span(out) == f"{uni} · LocalHub", \
            "юнікодний title пошкоджений або подвійно-ескейпований"
        # жодної зайвої екрапуючої хвилі: &amp;amp; не має з'явитись
        assert "&amp;amp;" not in out, "подвійне ескейпування юнікодного title"

    def test_title_with_ampersand_single_escaped(self):
        """'&' у title — одиночне ескейпування (браузер покаже '&')."""
        out = _render("A & B")
        assert "<title>A &amp; B · LocalHub</title>" in out
        assert "&amp;amp;" not in out, "подвійне ескейпування &"

    def test_plain_cyrillic_title_renders_unescaped(self):
        """Звичайна назва рендериться як раніше — UX не змінено."""
        out = _render("Мій монітор")
        assert "<title>Мій монітор · LocalHub</title>" in out, \
            "звичайний title несподівано ескейпований"
        assert "Мій монітор · LocalHub" in out
