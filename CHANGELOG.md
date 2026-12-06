# Changes

## 0.7.2 — Запуск із Сховища (2026-12-06)

- `/models`: новий розділ «GGUF з Сховища» — усі `.gguf` з коренів
  Сховища (демон/пошуковик) крім `DATA/gguf`, з кнопкою «Імпорт» прямо
  на місці: Ollama копіює ваги у власне сховище, 36 ГБ не дублюються;
- `/models/import-gguf-raw` прийме `path` (файл у будь-якому корені
  Сховища; поза коренями — `err=gguf_path` з нотаткою), `filename`
  (DATA/gguf) працює як раніше;
- 4 нові ключі локалізації × 10 мов; тестів 7 нових (`test_wave072.py`).

## 0.7.1 — Агент (2026-12-06)

- `app_agent.py` перенесено з сервера в репо (drift-модуль: сторінка
  `/agent` — керування llama-server і Hermes Gateway — жила лише на сервері);
- реєстрація роутера в `main.py` + пункт «Агент (Hermes)» у группі
  «Чат і API» сайдбару;
- повна локалізація сторінки (26 ключів × 10 мов) за гейтом 0.2.21;
- шляхи пошуку GGUF робляться портативними: `/home/<user>/qwen4-lab`,
  `/media/<user>/DATA_HUB/llm-gguf`, `DATA/gguf` (без конкретних імен);
- `autoscan` тепер базується і на каталогах пошуку агента — ваги з
  DATA_HUB автоматично стають коренями сховища.

## 0.7.0 — Розгром-закриття (2026-12-06)

Закриття аудиту (`.agent-work/audit-2026-12-06/REPORT.md`):

- навігація: ШІ-група «14 пунктів» розбита на три — «Моделі та дані»,
  «Лабораторія», «Чат і API» (5+5+4);
- сайдбар: фільтр розділів (input + ванильний JS, без зовнішніх залежностей);
- увімкнено `/docs` (Swagger UI по всіх маршрутах) + `/openapi.json`
  + пункт «API-специфікація» в групі «Панель»;
- `/docker`: TTL-кеш (15 с) на виклики docker CLI та інвалідація після дій
  (сторінка раніше робила 6+ subprocess-викликів за запит, ~1.2 с);
- `/chat`: картка «Open WebUI — повний чат», коли контейнер живий
  (хост-порт береться з `docker ps`);
- `/settings`: картка «Віддалений доступ» (Tailscale, Cloudflare Tunnel,
  LAN-реверс-проксі через /proxy);
- корекції аудиту: «дублі /login» — це пари GET+POST одного модуля
  (не дублі); ротація бекапів (зберігати N днів, 5..90) уже реалізована
  у `app_backup.py` (вбудований worker + cron).

## 0.6.0 — Провідник (2026-12-06)

- `storage_core.py`: спільний реєстр коренів з диска (`kind`: weights,
  datasets, uncensor, user, auto), категорії зберігання per-kind;
- Rust-демон `lh-explorer` (std-only, без зовнішніх crate): `/list`,
  `/models`, `/search`, `/tree`, `/size`, `/refresh`, `/scan`; Python-фолбек
  тієї самої JSON-форми, якщо демона немає;
- двопанельний провідник `/storage`: дерево з breadcrumbs, force-rescan,
  «Зробити коренем», Категорії;
- `/models`: агрегат «Всі ваги на диску» (`SC.models_scan()`).

## 0.5.0 — Сховище (2026-12-05)

- пошук на HF (site-квері + hf.co API) на `/storage`;
- завантаження з датасетів/моделей у jobs-потоках з прогресом.

## 0.4.0 — Коваль (2026-12-04)

- `/forge`: створення GGUF-моделі з HF-бази (Modelfile, PARAMETER,
  кванти, ім'я);
- `/models`: завантаження GGUF (DL_JOBS, стрім чанками, `.part` +
  атомарний `replace`).

## 0.3.0-beta.1

- Server-independent defaults, empty service/restart lists and configurable
  Ollama, stacks, disks and credential reset targets.
- Authenticated first-run wizard; existing installations retain configuration.
- Session-bound CSRF, host/origin checks, guest administration restrictions,
  fail-closed guest revocation, atomic authentication saves and audit IP isolation.
- Authenticated credential encryption with non-destructive legacy migration.
- Journaled update staging, code/config snapshots, startup verification,
  automatic failure/interruption recovery and explicit code rollback.
- Ollama capability-based chat model selection and stale history validation.
- Regression tests, cross-platform CI definition and beta/security documentation.
