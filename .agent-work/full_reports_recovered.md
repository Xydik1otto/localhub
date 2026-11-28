# TASK 0 (completed)

Ревю завершено. Читав увесь файл (поточна версія, 1072 рядки, з урахуванням оновлення `_hf_search(fmt/dtype)`), `common.py`, парсер `dataset_examples` у `app_models.py`, і перевірив ключові припущення емпірично: на сервері **Python 3.14.4** (`filter="data"` у tarfile підтримується), `shutil.rmtree(".")` на сервері видаляє весь вміст каталогу до того, як кине `OSError` (перевірено в `/tmp`), HF tree API повертає **max 1000 елементів на сторінку** з `Link: rel="next"`, datasets-server `/rows` має жорсткий ліміт `length ≤ 100`. Нічого не редагував, git не чіпав.

# Знахідки

**1. [КРИТИЧНО] `/datasets/delete` з `name="."` стирає ВЕСЬ каталог датасетів** — ряд. 1057. Перевірено на сервері: `rmtree(".")` спершу видаляє всі файли, і лише потім падає з `OSError`, який гаситься `except OSError: pass`. Перевірка пропускає `.` і `..`-подібні варіанти для одного рівня.
```python
# old (ряд. 1057):
    if not name or "/" in name or ".." in name:
# new:
    if not name or name in (".", "..") or "/" in name or "\\" in name or ".." in name:
```
Ту саму перевірку варто продублювати в `/datasets/view` (ряд. 942) та `/datasets/flatten` (ряд. 996): там `.` лише перелічує/копіює корінь (не критично, але дивно для юзера).

**2. [важливо] XSS у `_jobs_area_js`: `j.label/j.file/j.msg` вставляються в `innerHTML` без екранування** — ряд. 459–462. `label` будуєlasticся з сирих даних: `f"Файл {url[:60]}"` (ряд. 930), `f"GitHub {url.split('github.com/')[-1]}"` (ряд. 909, до валідації в `_gh_worker`), `f"Зразок {repo} ({cfg}/{split})"` (ряд. 870, `cfg_split` — довільний Form). `j.file` — це `rel` з HF, `j.msg` — текст виключення з URL усередині. Отже, URL виду `https://evil/…"><img src=x onerror=…>` рендериться як HTML на `/datasets` ~30 хв. Виправлення на стороні рендера (закриває всі три джерела одразу):
```python
# old (ряд. 454–455):
    const box = document.getElementById('dsjobs');
    let html = '';
# new:
    const box = document.getElementById('dsjobs');
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    let html = '';
# old (ряд. 459):        <b>${j.label}</b>
# new:                   <b>${esc(j.label)}</b>
# old (ряд. 460):        ${j.file?`<span class='mut'>${j.file}</span>`:''}
# new:                   ${j.file?`<span class='mut'>${esc(j.file)}</span>`:''}
# old (ряд. 462): style='font-size:12px'>${j.msg||''}
# new:                   style='font-size:12px'>${esc(j.msg||'')}
```
`${id}` — hex, безпечно.

**3. [важливо] `_url_worker` видаляє щойно скачаний великий файл** — ряд. 354. `dest.read_text()` тягне весь файл у памʼять (дефолтний cap 20 ГБ) → `MemoryError` → `except Exception` → `dest.unlink()` у ряд. 365 = втрата завантаженого. Дані прикладів треба рахувати з префікса:
```python
# old (ряд. 352–356):
        if dest.suffix == ".jsonl":
            try:
                n = len(dataset_examples(dest.read_text(errors="replace")))
            except Exception:
                pass
# new:
        if dest.suffix == ".jsonl":
            try:
                with dest.open("r", encoding="utf-8", errors="replace") as fh:
                    n = len(dataset_examples(fh.read(4 * 2**20)))
            except Exception:
                pass
```

**4. [важливо] Ті самі неограничені `read_text()` на сторінках** — OOM при відкритті великого .jsonl/каталогу:
```python
# old (ряд. 974, /datasets/view):
        text = target.read_text(errors="replace")
# new:
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(4 * 2**20)
# old (ряд. 115–126, _entry_examples):
    if entry["kind"] == "file":
        try:
            n = len(dataset_examples(entry["path"].read_text(errors="replace")))
        except Exception:
            n = 0
    else:
        n = 0
        for f in list(entry["path"].rglob("*.jsonl"))[:50]:
            try:
                n += len(dataset_examples(f.read_text(errors="replace")))
            except Exception:
                pass
# new:
    if entry["kind"] == "file":
        try:
            with entry["path"].open("r", encoding="utf-8", errors="replace") as fh:
                n = len(dataset_examples(fh.read(4 * 2**20)))
        except Exception:
            n = 0
    else:
        n = 0
        for f in list(entry["path"].rglob("*.jsonl"))[:50]:
            try:
                with f.open("r", encoding="utf-8", errors="replace") as fh:
                    n += len(dataset_examples(fh.read(2 * 2**20)))
            except Exception:
                pass
```
(лічильник стає «приклади у перших N МБ» — прийнятний трейдоф проти OOM; мета кешує значення.)

**5. [важливо] Гонка в `datasets_jobs`: ітерація `ds_jobs.items()` без `lockа`** — ряд. 482–483. Якщо в цей момент стартує `_job_new` (вставка ключа), GET `/datasets/jobs` падає з `RuntimeError: dictionary changed size during iteration` → 500 у політачі. (Мутації значень через `_job_progress` безпечні, але вставки — ні.)
```python
# old (ряд. 481–490):
    cutoff = time.time() - 1800
    stale = [k for k, j in ds_jobs.items()
             if j["status"] in ("done", "error", "cancelled") and j["t0"] < cutoff]
    for k in stale:
        with _jobs_lock:
            ds_jobs.pop(k, None)
    with _jobs_lock:
        jobs = {k: {kk: vv for kk, vv in j.items() if kk != "cancel"}
                for k, j in ds_jobs.items()}
# new:
    cutoff = time.time() - 1800
    with _jobs_lock:
        stale = [k for k, j in ds_jobs.items()
                 if j["status"] in ("done", "error", "cancelled") and j["t0"] < cutoff]
        for k in stale:
            ds_jobs.pop(k, None)
        jobs = {k: {kk: vv for kk, vv in j.items() if kk != "cancel"}
                for k, j in ds_jobs.items()}
```

**6. [важливо] Гонка + неатомарний запис `datasets_meta.json`** — `_meta_update` (ряд. 131–135) — це read-modify-write без блокування, його викликають і воркери, і запити паралельно; `save_meta` (ряд. 90–91) пише на місці: частино-записаний JSON при `kill`/крах → `load_meta()` повертає `{}` → наступний `_meta_update` зберігає порожній словник, уся мета втрачається.
```python
# old (ряд. 31): _jobs_lock = threading.Lock()
# new:           _jobs_lock = threading.Lock()
#                _meta_lock = threading.Lock()
# old (ряд. 131–135):
def _meta_update(name, patch):
    m = load_meta()
    row = m.setdefault(name, {})
    row.update(patch)
    save_meta(m)
# new:
def _meta_update(name, patch):
    with _meta_lock:
        m = load_meta()
        row = m.setdefault(name, {})
        row.update(patch)
        save_meta(m)
# old (ряд. 90–91):
def save_meta(m):
    META_FILE.write_text(json.dumps(m, ensure_ascii=False, indent=1))
# new:
def save_meta(m):
    tmp = META_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1))
    tmp.replace(META_FILE)
# old (ряд. 1066–1068, delete — той самий read-modify-write):
        m = load_meta()
        m.pop(name, None)
        save_meta(m)
# new:
        with _meta_lock:
            m = load_meta()
            m.pop(name, None)
            save_meta(m)
```

**7. [важливо] `_hf_all_rels` тихо обрізає дерево до перших 1000 файлів** — ряд. 284–301. HF tree API пагінований (перевірено: 1000 елементів + `Link: rel="next"` з курсором), тому «Завантажити ВЕСЬ репозиторій» та маска мовчки пропускають все після першої сторінки (fineweb тощо).
```python
# old (ряд. 284–301) — вся функція:
def _hf_all_rels(repo, cap):
    """Рекурсивний обхід дерева репо; повертає [(шлях, розмір), ...]."""
    rels = []
    url = f"{HF}/api/datasets/{repo}/tree/main?recursive=true&expand=false"
    items = _http_json(url, timeout=60)
    if not isinstance(items, list):
        raise ValueError("неочікувана відповідь дерева HF")
    for it in items:
        if it.get("type") != "file":
            continue
        rel = it.get("path", "")
        size = int(it.get("size") or 0)
        if cap and size > cap:
            continue
        if _safe_rel(rel) is None:
            continue
        rels.append((rel, size))
    return rels
# new:
def _hf_all_rels(repo, cap):
    """Рекурсивний обхід дерева репо з пагінацією (Link-заголовок); [(шлях, розмір), ...]."""
    rels = []
    cursor = ""
    while True:
        url = (f"{HF}/api/datasets/{repo}/tree/main?recursive=true&expand=false&limit=1000"
               + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        req = _Req(url, headers=UA)
        with _urlopen(req, timeout=60) as r:
            items = json.loads(r.read().decode("utf-8", "replace"))
            link = r.headers.get("Link") or ""
        if not isinstance(items, list):
            raise ValueError("неочікувана відповідь дерева HF")
        for it in items:
            if it.get("type") != "file":
                continue
            rel = it.get("path", "")
            size = int(it.get("size") or 0)
            if cap and size > cap:
                continue
            if _safe_rel(rel) is None:
                continue
            rels.append((rel, size))
        m = re.search(r"[?&]cursor=([^&>]+)", link)
        if not m or len(rels) > 20000:
            break
        cursor = urllib.parse.unquote(m.group(1))
    return rels
```

**8. [дрібно] Збій HF → 500 замість редиректа** — `_hf_all_rels` у `/datasets/hf-start` викликається поза try (ряд. 876 та 888): упале мережа → JSON 500 замість сторінки.
```python
# old (ряд. 875–876):
    if mode == "all":
        rels = [r for r, _s in _hf_all_rels(repo, cap)]
# new:
    if mode == "all":
        try:
            rels = [r for r, _s in _hf_all_rels(repo, cap)]
        except Exception as ex:
            audit("dataset_all_err", f"{repo}: {str(ex)[:150]}")
            return RedirectResponse("/datasets?err=net", 303)
# old (ряд. 886–888):
    if pattern.strip():
        pat = re.compile("^" + re.escape(pattern.strip()).replace(r"\*", ".*").replace(r"\?", ".") + "$")
        rels = [r for r, s in _hf_all_rels(repo, None) if pat.match(r) and s <= cap]
# new:
    if pattern.strip():
        pat = re.compile("^" + re.escape(pattern.strip()).replace(r"\*", ".*").replace(r"\?", ".") + "$")
        try:
            rels = [r for r, s in _hf_all_rels(repo, None) if pat.match(r) and s <= cap]
        except Exception as ex:
            audit("dataset_files_err", f"{repo}: {str(ex)[:150]}")
            return RedirectResponse("/datasets?err=net", 303)
# + у err_note (ряд. ~586) додати ключ:
# old: "name": "<span class='err'>Некоректне імʼя.</span>"}.get(err, "")
# new: "name": "<span class='err'>Некоректне імʼя.</span>",
#      "net": "<span class='err'>Мережа/HF недоступні — спробуй пізніше.</span>"}.get(err, "")
```

**9. [дрібно] `d["error"][:300]` падає, якщо error — не рядок** (ряд. 213; `datasets-server` іноді повертає структуру): `raise ValueError(str(d["error"])[:300])`.

**10. [дрібно] `limit` у `hf-start` не обмежений** — UI дає 10–50000, але POST приймає будь-що: 999999 → майже нескінченні запити до datasets-server, відʼємне значення → порожній .jsonl у списку. Після ряд. 868 додати:
```python
# old (ряд. 866–869):
    if mode == "sample":
        cfg, _, split = cfg_split.partition("|")
        cfg, split = cfg or "default", split or "train"
# new:
    if mode == "sample":
        cfg, _, split = cfg_split.partition("|")
        cfg, split = cfg or "default", split or "train"
        limit = min(max(int(limit), 10), 100000)
```

**11. [дрібно] Кнопка «Завантажити за маскою» ігнорує свій `cap_gb`** — обидві кнопки в одній формі, а ряд. 856 бере `cap_gb2` для `mode=="files"`, тож маска завжди отримує cap із другого поля (дефолт 20). Виправлення через `which`:
```python
# old (ряд. 847–850): ... cap_gb2: int = Form(20), f: list[str] = Form([])):
# new:                ... cap_gb2: int = Form(20), f: list[str] = Form([]), which: str = Form("")):
# old (ряд. 856):     gb = cap_gb2 if mode == "files" else cap_gb
# new:                gb = cap_gb if (mode != "files" or which == "mask") else cap_gb2
# old (ряд. 821): <button class='gray'>Завантажити за маскою</button>
# new:            <button class='gray' name='which' value='mask'>Завантажити за маскою</button>
# old (ряд. 824–825): <button>Завантажити вибране</button></div></form>"""
# new:                <button name='which' value='sel'>Завантажити вибране</button></div></form>"""
```

**12. [дрібно] `_safe_rel` приймає `C:`-префікс** — ряд. 73–76. На Linux-сервері безпечно (перевірено логіку розщеплення: UNC/`..`/абсолютні шляхи відсіюються), але на Windows `DATASETS_DIR / Path("C:","x")` → `C:x` (перевірено: `WindowsPath('C:evil')`) — виходить за межі бази. Захист на випадок запуску панелі не на Linux:
```python
# old (ряд. 75–76):
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p not in ("", ".", "..")]
    return Path(*parts) if parts else None
# new:
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p not in ("", ".", "..")]
    if not parts or re.fullmatch(r"[A-Za-z]:", parts[0]):
        return None
    return Path(*parts)
```

**13. [дрібно] `url-start` перейменовує ЛЮБИЙ файл на `.jsonl`** — ряд. 925–929: `backup.tar.gz` → `backup_tar.jsonl` (підказка в UI обіцяє «будь-який файл», виходить фейковий jsonl; завантажений `.csv` взагалі не зʼявиться у списку, бо `_entries` показує лише `.jsonl`).
```python
# old (ряд. 926–929):
    if not Path(fname).suffix:
        fname += ".jsonl"
    if not FLAT_RE.match(fname):
        fname = _safe_stem(Path(fname).stem) + ".jsonl"
# new:
    if Path(fname).suffix.lower() not in (".jsonl", ".json", ".csv", ".txt", ".parquet", ".tar", ".gz", ".tgz", ".zip"):
        fname = _safe_stem(Path(fname).stem) + ".jsonl"
# і в _entries (ряд. 104):
# old:         if p.is_file() and p.suffix == ".jsonl":
# new:         if p.is_file() and p.suffix in (".jsonl", ".json", ".csv", ".txt", ".parquet"):
```

**14. [дрібно] Redirect із `flatten` без urlencode** — ряд. 1003: `f="/datasets/view?f={folder}"` — `folder` з `&` ламає query. → `f"/datasets/view?f={urllib.parse.quote(folder)}"`.

**15. [дрібно] Прогрес у багатофайловому завантаженні стрибає** — `_download_to` пише per-file `got/total` (ряд. 194), перезатираючи агрегат воркера (ряд. 261).
```python
# old (ряд. 177): def _download_to(url, dest, jid, cap, known_total=None):
# new:            def _download_to(url, dest, jid, cap, known_total=None, base=0, total_known=None):
# old (ряд. 194):             _job_progress(jid, got, total, dest.name)
# new:                        _job_progress(jid, base + got, total_known if total_known is not None else total, dest.name)
# old (ряд. 259):             got = _download_to(url, dest, jid, cap, known_total=size)
# new:                        got = _download_to(url, dest, jid, cap, known_total=size, base=done, total_known=total_known)
```

**16. [дрібно] Скасування/помилка `_hf_files_worker` лишає часткові файли без мета** — ряд. 267–271: каталог видно у списку як «завантажений». Мінімум — чесне повідомлення (часткові файли залишаються навмисно, чистити юзерські дані на cancel не варто):
```python
# old (ряд. 267–271):
    except InterruptedError as ex:
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        audit("dataset_files_err", f"{repo}: {str(ex)[:200]}")
        _job_finish(jid, "error", str(ex)[:300])
# new:
    except InterruptedError as ex:
        _job_finish(jid, "cancelled", f"{str(ex)} (часткові файли у {base_dir.name}/)")
    except Exception as ex:
        audit("dataset_files_err", f"{repo}: {str(ex)[:200]}")
        _job_finish(jid, "error", f"{str(ex)[:280]} (часткові файли у {base_dir.name}/)")
```

**17. [дрібно] Мертві/оманливі змінні** — ряд. 768: `sub = f"&recursive=false" if path else ""` ніде не використовується (рекурсія завжди true) — видалити рядок; ряд. 956: `rows = ""` у `datasets_view` — те саме.

**18. [дрібно] Гонка stat() у `datasets_page`** — ряд. 489–491: якщо запис зникне між `_entries()` і `stat()` → 500 усієї сторінки:
```python
# old (ряд. 489–491):
        size = en["path"].stat().st_size if en["kind"] == "file" else _dir_size(en["path"])
        view.append({"en": en, "meta": m, "size": size,
                     "mtime": en["path"].stat().st_mtime,
# new:
        try:
            mtime = en["path"].stat().st_mtime
            size = en["path"].stat().st_size if en["kind"] == "file" else _dir_size(en["path"])
        except OSError:
            continue
        view.append({"en": en, "meta": m, "size": size,
                     "mtime": mtime,
```

**19. [дрібно] `text` у `/datasets/upload` без ліміту** — ряд. 1036–1037: вставлений текст не проходить `MAX_UPLOAD`:
```python
# old (ряд. 1036–1037):
    if text.strip():
        data = text.strip().encode()
# new:
    if text.strip():
        data = text.strip().encode()
        if len(data) > MAX_UPLOAD:
            audit("dataset_upload_reject", "text >50 МБ")
            return RedirectResponse("/datasets?err=size", 303)
```

# Перевірено — все гаразд (без виправлень)

- **path traversal**: `_safe_rel` розщеплює за `[\\/]+` і викидає `.`/`..`/порожні — UNC/абсолютні/`..` не проходять (Linux); `flatten` має коректний `resolve().parents` гвард (симлінк-втеча неможлива); `view`/`delete`/`meta` відкидають `/` та `..`; tar-екстракт з `filter="data"` блокує вихід за межі (сервер: Py 3.14.4 — підтримується).
- **SSRF/redirects**: cap рахує байти тіла, редиректи ламати його не можуть (тіла редиректів мізерні; `file://` urlopen не піде), скасування перевіряється кожні 256 КБ до запису.
- **логіка hf-start**: глоб `*`/`?` → regex коректний (крапка лишається літеральною, перевірено), список `f` через `list[str] = Form([])` працює на Py 3.14/FastAPI, послідовність маска→галочки та cap-фільтри узгоджені (після пункту 11).
- **datasets-server**: `page_len=100` — точно максимальний ліміт (перевірено: 101 → 422), `offset` нарощується на `len(rows)`, порожня сторінка коректно завершує цикл.
- **fmt/dtype**: інʼєкцій нема — `fmt` проходить білий список `DS_FORMATS`, `dtype` для `type=` — білий список `_ds_type_labels`, для `filter=task_categories:` — `quote()`; у `_keep()` все через `urlencode` (жоден HTML-символ не пролазить у href); у `fmt_bar/type_bar/task_bar` в тексті рендеряться лише константи, а значення з HF (`r['fmt']`, tasks, id, desc) екрановані `e()`; некоректний `fmt/dtype` з URL просто ігнорується.
- **e()-покриття**: усі мережеві значення (id, описи, теги, шляхи, source-лінки) проходять `e()`; `dataset_examples` повертає лише str — превʼю типобезпечне.


# TASK 1 (completed)

Готово. Фінальний звіт:

## Результат
**`tests/test_app_datasets.py` — 121 тест, усі проходять** (1.9 с):
```
cd G:/Projects/localhub && python -m pytest tests/test_app_datasets.py -q
```
121 passed, 0 failed/warnings. Мережа не викликається ніколи: `_urlopen`/`_http_json` у просторі `app_datasets` мокаються на кожному шляху; `session_ok` патчиться як атрибут модуля; `common.DATA/DATASETS_DIR/AUDIT_FILE` + їх копії в `app_models`/`app_datasets` (+`META_FILE`) → tmp_path; `threading.Thread` замінений синхронним fake у тестах старту job-ів. `app_datasets.py`, `common.py`, `main.py` не редагував (їх зміни 19:31 — ваші, mobile-nav).

## Покриття (функція → тестів)
- `_safe_stem` 4 · `_safe_rel` 3 · `_fmt_gb` 2 · `_dir_size`/`_safe_walk` 3 · `load/save/meta_for/_meta_update` 4 · `_entries` 1 · `_entry_examples` 5 (кеш, kind-mismatch, папки, биті файли)
- `_job_new/_finish/_progress/_cancelled` 3 · `/datasets/jobs` 4 (401, список без `cancel`, чищення stale, running не чіпається) · `/job-cancel` 3
- `_download_to` 5 (успіх, Content-Length, cap, cancel, HTTPError) · `_rows_sample_worker` 4 (2 сторінки+пагінація+meta, "error", cancel, порожньо)
- `_hf_files_worker` 3 · `_hf_size` 2 · `_hf_all_rels` 2 (фільтри type/розмір/bad-rel, не-list → ValueError)
- `_gh_worker` 4 (справжній tar.gz у памʼяті, default_branch з API, поганий URL, існуючий каталог) · `_url_worker` 4
- `_hf_search` 7 + `_gh_search` 1 — **включно з вашими 6 пунктами**: `&format=parquet`, `&type=benchmark`, `&filter=task_categories:text-generation`, URL без фільтрів (fmt=bogus/порожній dtype теж), розбір `fmt/tasks/gated` (з тегів, max 3 tasks, private→gated), сторінка з барами «Формат:»/«Тип:»/«Завдання:» з активним `csv ✕`/`Benchmark ✕` і передачею параметрів у `_hf_search`
- Сторінки: GET `/datasets` 10 (q по назві/тегу/нотатці, tag-фільр AND, чіпи з лічильниками, сорти name/size/date/examples ±, err-нотатки, 303 на login) · POST `/meta` 3 · GET `/search` 8 (пресети new/trend/top, титули, GitHub-картки, помилки мережі) · GET `/hf` 5 · POST `/hf-start` 9 (sample/files-pattern/files-галочки/all, існуючий каталог, порожній вибір → redirect, валідація, login) · `/gh-start` 3 · `/url-start` 3 · view 4 · flatten 4 (успіх + traversal-reject) · upload 5 (файл/текст/теги/err=size/empty) · delete 4 (файл/каталог/meta чиститься/траверс)

## BUGS FOUND (в app_datasets.py не редагував)
1. **Рядок ~542, сорт «examples» інвертований**: `view.sort(key=..., reverse=not rev)` — на відміну від всіх інших колонок, `d=asc` показує **найбільші** першими, а стрілка ▲ у заголовці обіцяє зростання. Фікс: `reverse=rev`. (Тест зафіксував поведінку as-coded з коментарем.)
2. **Рядок ~778, `/datasets/hf`**: `err = err or f"Дерево файлів недоступне…"` — якщо впало і info, і дерево, друга помилка глотается (користувач бачить лише «Репозиторій недоступний» і не знає, що й дерево недоступне). Фікс: накопичувати обидві, напр. `err = "; ".join(x for x in (err, tree_err) if x)`.
3. **Рядок ~482, `/datasets/jobs`**: stale-чищення стосується лише завершених job-ів; «running» job, чий воркер помер без `_job_finish` (наприклад, вбито процес), залишається назавжди з прогрес-баром у UI. Фікс: чистити also `running` за `t0` (напр. > 2 год).

Дрібниці (не баги, для рев'ю): у `_rows_sample_worker` при `limit` меншому за сторінку зайвий рядок із першої сторінки все одно записується? — ні, перевірено: `saved >= limit` ламає цикл коректно; `dataset=own/rep` в URL не кодує `/` (quote за замовчуванням safe='/') — HF API це приймає; кома в href чіпів не закодована — браузери tolerant.
