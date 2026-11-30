"""app_genlog.py — Журнал генерацій: витяг історії генерацій з журналу
ollama (journalctl) у структурований вигляд: хто, коли, яка модель,
скільки токенів і з якою швидкістю.

Ollama сам не зберігає історію запитів, тому джерело — systemd-journal
сервісу ollama. Розбираємо рядки [GIN] (час | статус | тривалість | IP |
метод | шлях) і блоки timings (prompt eval count/rate, eval count/rate),
склеюємо їх у записи генерації, пишемо в data/genlog.jsonl інкрементально
(запамʼятаовуємо останню оброблену мітку часу — повторних дублів немає).

Історичні обмеження честно описані на сторінці: точність залежить від
рядків логу; якщо ollama пише у файл, а не в journald — можна вказати
файл логу вручну.
"""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, IS_WINDOWS, audit, e, head, page, read_json_compat,
                    run_cmd, session_ok, set_ip)

router = APIRouter()
GENLOG_FILE = DATA / "genlog.jsonl"
STATE_FILE = DATA / "genlog_state.json"
RECORDS_CAP = 8000

_GIN_RE = re.compile(
    r"\[GIN\]\s+(\d{4}/\d{2}/\d{2})\s+-\s+(\d{2}:\d{2}:\d{2})"
    r"\s+\|\s+(\d{3})\s+\|\s+(\S+)\s+\|\s+(\S+)\s+\|\s+(\w+)\s+\"([^\"]+)\"")
_TIMINGS_RE = re.compile(
    r"timings:.*?prompt eval count=(\d+).*?prompt eval rate=([\d.]+)"
    r".*?eval count=(\d+).*?eval rate=([\d.]+)", re.S)
_MODEL_RE = re.compile(r"model=(?:\"|\x27)?([\w./:+-]+)")

INTERESTING_PATHS = ("/api/chat", "/api/generate", "/api/embeddings", "/api/embed")

# Ключі інтерфейсу модуля — реєстрація в i18n на рівні імпорту (10 мов).
# hint — підказка для платформ без journalctl (Windows, macOS без journald)
_i18n.register("genlog", {
    "hint": {"uk": "Журнал генерацій через journalctl доступний на Linux; на цій платформі журналювання залежить від налаштування сервісу. Якщо ollama пише лог у файл — вкажи шлях у блоці «Джерело» нижче.",
             "en": "The generation log via journalctl is available on Linux; on this platform logging depends on the service configuration. If ollama writes the log to a file — specify the path in the “Source” block below.",
             "zh": "通过 journalctl 的生成日志在 Linux 上可用；在此平台上，日志记录取决于服务的配置。如果 ollama 将日志写入文件——请在下方「来源」区块中指定路径。",
             "hi": "journalctl के ज़रिए जनरेशन लॉग Linux पर उपलब्ध है; इस प्लेटफ़ॉर्म पर लॉगिंग सेवा की सेटिंग पर निर्भर करती है। यदि ollama लॉग फ़ाइल में लिखता है — नीचे “स्रोत” ब्लॉक में पथ दर्ज करें।",
             "es": "El registro de generaciones vía journalctl está disponible en Linux; en esta plataforma el registro depende de la configuración del servicio. Si ollama escribe el log en un archivo — indica la ruta en el bloque «Fuente» de abajo.",
             "fr": "Le journal des générations via journalctl est disponible sous Linux ; sur cette plateforme, la journalisation dépend de la configuration du service. Si ollama écrit le log dans un fichier — indiquez le chemin dans le bloc « Source » ci-dessous.",
             "ar": "سجل التوليد عبر journalctl متاح على Linux؛ على هذه المنصة يعتمد التسجيل على إعداد الخدمة. إذا كان ollama يكتب السجل في ملف — حدد المسار في كتلة «المصدر» أدناه.",
             "pt": "O registro de gerações via journalctl está disponível no Linux; nesta plataforma o registro depende da configuração do serviço. Se o ollama grava o log em um arquivo — indique o caminho no bloco «Origem» abaixo.",
             "de": "Das Generierungsprotokoll über journalctl ist unter Linux verfügbar; auf dieser Plattform hängt die Protokollierung von der Konfiguration des Dienstes ab. Schreibt ollama das Log in eine Datei — gib den Pfad im Block „Quelle“ unten an.",
             "ja": "journalctl による生成ログは Linux で利用できます。このプラットフォームではログ収集はサービスの設定によります。ollama がファイルにログを書いている場合は、下の「ソース」ブロックでパスを指定してください。"},
    "err_logfile": {"uk": "файл логу недоступний: {ex}", "en": "log file unavailable: {ex}", "zh": "日志文件不可用：{ex}", "hi": "लॉग फ़ाइल अनुपलब्ध: {ex}", "es": "archivo de log no disponible: {ex}", "fr": "fichier de log indisponible : {ex}", "ar": "ملف السجل غير متاح: {ex}", "pt": "arquivo de log indisponível: {ex}", "de": "Logdatei nicht verfügbar: {ex}", "ja": "ログファイルを利用できません：{ex}"},
    "err_journal": {"uk": "журнал недоступний: {ex}", "en": "journal unavailable: {ex}", "zh": "日志不可用：{ex}", "hi": "जर्नल अनुपलब्ध: {ex}", "es": "diario no disponible: {ex}", "fr": "journal indisponible : {ex}", "ar": "السجل غير متاح: {ex}", "pt": "diário indisponível: {ex}", "de": "Journal nicht verfügbar: {ex}", "ja": "ジャーナルを利用できません：{ex}"},
    # множинна сім'я «додано {n} запис(ів)»: uk one/few/many, ar zero..other, решта one/other
    "added_one":   {"uk": "додано {n} запис", "en": "added {n} record", "zh": "新增 {n} 条记录", "hi": "{n} रिकॉर्ड जोड़ा गया", "es": "añadido {n} registro", "fr": "{n} enregistrement ajouté", "ar": "أُضيف {n} سجل", "pt": "adicionado {n} registro", "de": "{n} Eintrag hinzugefügt", "ja": "{n} 件のレコードを追加"},
    "added_few":   {"uk": "додано {n} записи", "en": "added {n} records", "zh": "新增 {n} 条记录", "hi": "{n} रिकॉर्ड जोड़े गए", "es": "añadidos {n} registros", "fr": "{n} enregistrements ajoutés", "ar": "أُضيف {n} سجلات", "pt": "adicionados {n} registros", "de": "{n} Einträge hinzugefügt", "ja": "{n} 件のレコードを追加"},
    "added_many":  {"uk": "додано {n} записів", "en": "added {n} records", "zh": "新增 {n} 条记录", "hi": "{n} रिकॉर्ड जोड़े गए", "es": "añadidos {n} registros", "fr": "{n} enregistrements ajoutés", "ar": "أُضيف {n} سجلًا", "pt": "adicionados {n} registros", "de": "{n} Einträge hinzugefügt", "ja": "{n} 件のレコードを追加"},
    "added_other": {"uk": "додано {n} записів", "en": "added {n} records", "zh": "新增 {n} 条记录", "hi": "{n} रिकॉर्ड जोड़े गए", "es": "añadidos {n} registros", "fr": "{n} enregistrements ajoutés", "ar": "أُضيف {n} سجل", "pt": "adicionados {n} registros", "de": "{n} Einträge hinzugefügt", "ja": "{n} 件のレコードを追加"},
    "added_zero":  {"uk": "додано {n} записів", "en": "added {n} records", "zh": "新增 {n} 条记录", "hi": "{n} रिकॉर्ड जोड़े गए", "es": "añadidos {n} registros", "fr": "{n} enregistrements ajoutés", "ar": "أُضيف {n} سجل", "pt": "adicionados {n} registros", "de": "{n} Einträge hinzugefügt", "ja": "{n} 件のレコードを追加"},
    "added_two":   {"uk": "додано {n} записів", "en": "added {n} records", "zh": "新增 {n} 条记录", "hi": "{n} रिकॉर्ड जोड़े गए", "es": "añadidos {n} registros", "fr": "{n} enregistrements ajoutés", "ar": "أُضيف {n} سجلين", "pt": "adicionados {n} registros", "de": "{n} Einträge hinzugefügt", "ja": "{n} 件のレコードを追加"},
    "no_new": {"uk": "нових генерацій немає", "en": "no new generations", "zh": "没有新的生成", "hi": "कोई नई जनरेशन नहीं", "es": "no hay generaciones nuevas", "fr": "aucune nouvelle génération", "ar": "لا توليدات جديدة", "pt": "sem novas gerações", "de": "keine neuen Generationen", "ja": "新しい生成はありません"},
    "manual_cmd": {"uk": "Команда вручну:", "en": "Manual command:", "zh": "手动命令：", "hi": "मैन्युअल कमांड:", "es": "Comando manual:", "fr": "Commande manuelle :", "ar": "أمر يدوي:", "pt": "Comando manual:", "de": "Manueller Befehl:", "ja": "手動コマンド："},
    "panel_data": {"uk": "Дані панелі:", "en": "Panel data:", "zh": "面板数据：", "hi": "पैनल डेटा:", "es": "Datos del panel:", "fr": "Données du panneau :", "ar": "بيانات اللوحة:", "pt": "Dados do painel:", "de": "Panel-Daten:", "ja": "パネルのデータ："},
    "cap_note": {"uk": "(до {n} записів, інкрементально)", "en": "(up to {n} records, incremental)", "zh": "（最多 {n} 条记录，增量写入）", "hi": "(अधिकतम {n} रिकॉर्ड, इंक्रीमेंटल)", "es": "(hasta {n} registros, incremental)", "fr": "(jusqu'à {n} enregistrements, incrémental)", "ar": "(حتى {n} سجل، تزايدي)", "pt": "(até {n} registros, incremental)", "de": "(bis zu {n} Einträge, inkrementell)", "ja": "（最大 {n} 件、増分記録）"},
    "stat_gens": {"uk": "генерацій у журналі даних", "en": "generations in the data log", "zh": "数据日志中的生成次数", "hi": "डेटा लॉग में जनरेशन", "es": "generaciones en el registro de datos", "fr": "générations dans le journal de données", "ar": "توليدات في سجل البيانات", "pt": "gerações no registro de dados", "de": "Generationen im Datenprotokoll", "ja": "データログ内の生成回数"},
    "stat_tokens": {"uk": "згенерованих токенів", "en": "generated tokens", "zh": "已生成的令牌", "hi": "जनरेट किए गए टोकन", "es": "tokens generados", "fr": "jetons générés", "ar": "رموز مُولَّدة", "pt": "tokens gerados", "de": "generierte Tokens", "ja": "生成されたトークン"},
    "stat_rate": {"uk": "сер. tok/s", "en": "avg tok/s", "zh": "平均 tok/s", "hi": "औसत tok/s", "es": "tok/s promedio", "fr": "moy. tok/s", "ar": "متوسط tok/s", "pt": "méd. tok/s", "de": "durchschn. tok/s", "ja": "平均 tok/s"},
    "stat_models": {"uk": "моделей у записах", "en": "models in records", "zh": "记录中的模型", "hi": "रिकॉर्ड में मॉडल", "es": "modelos en los registros", "fr": "modèles dans les enregistrements", "ar": "النماذج في السجلات", "pt": "modelos nos registros", "de": "Modelle in den Einträgen", "ja": "記録内のモデル"},
    "top_models": {"uk": "Топ моделей", "en": "Top models", "zh": "热门模型", "hi": "टॉप मॉडल", "es": "Modelos principales", "fr": "Modèles principaux", "ar": "أفضل النماذج", "pt": "Modelos principais", "de": "Top-Modelle", "ja": "上位モデル"},
    "top_clients": {"uk": "Топ клієнтів (IP)", "en": "Top clients (IP)", "zh": "热门客户端（IP）", "hi": "टॉप क्लाइंट (IP)", "es": "Clientes principales (IP)", "fr": "Clients principaux (IP)", "ar": "أفضل العملاء (IP)", "pt": "Clientes principais (IP)", "de": "Top-Clients (IP)", "ja": "上位クライアント（IP）"},
    "all_models": {"uk": "всі моделі", "en": "all models", "zh": "全部模型", "hi": "सभी मॉडल", "es": "todos los modelos", "fr": "tous les modèles", "ar": "جميع النماذج", "pt": "todos os modelos", "de": "alle Modelle", "ja": "すべてのモデル"},
    "all_time": {"uk": "весь час", "en": "all time", "zh": "全部时间", "hi": "पूरा समय", "es": "todo el tiempo", "fr": "toute la période", "ar": "كل الوقت", "pt": "todo o período", "de": "gesamter Zeitraum", "ja": "全期間"},
    "h24": {"uk": "24 год", "en": "24 h", "zh": "24 小时", "hi": "24 घंटे", "es": "24 h", "fr": "24 h", "ar": "24 ساعة", "pt": "24 h", "de": "24 Std.", "ja": "24時間"},
    "d7": {"uk": "7 днів", "en": "7 days", "zh": "7 天", "hi": "7 दिन", "es": "7 días", "fr": "7 jours", "ar": "7 أيام", "pt": "7 dias", "de": "7 Tage", "ja": "7日"},
    "filter": {"uk": "Фільтрувати", "en": "Filter", "zh": "筛选", "hi": "फ़िल्टर करें", "es": "Filtrar", "fr": "Filtrer", "ar": "تصفية", "pt": "Filtrar", "de": "Filtern", "ja": "絞り込み"},
    "auto_stop": {"uk": "Стоп авто", "en": "Stop auto", "zh": "停止自动", "hi": "ऑटो रोकें", "es": "Detener auto", "fr": "Arrêt auto", "ar": "إيقاف التلقائي", "pt": "Parar auto", "de": "Auto-Stop", "ja": "自動停止"},
    "auto_on": {"uk": "Авто 30с", "en": "Auto 30s", "zh": "自动 30秒", "hi": "ऑटो 30सेकंड", "es": "Auto 30s", "fr": "Auto 30s", "ar": "تلقائي 30 ثانية", "pt": "Auto 30s", "de": "Auto 30 Sek.", "ja": "自動 30秒"},
    "read_more": {"uk": "Дочитати журнал", "en": "Re-read journal", "zh": "补读日志", "hi": "जर्नल दोबारा पढ़ें", "es": "Releer el diario", "fr": "Relire le journal", "ar": "قراءة السجل من جديد", "pt": "Reler o diário", "de": "Journal nachlesen", "ja": "ログを追加読み込み"},
    "service_label": {"uk": "Сервіс:", "en": "Service:", "zh": "服务：", "hi": "सेवा:", "es": "Servicio:", "fr": "Service :", "ar": "الخدمة:", "pt": "Serviço:", "de": "Dienst:", "ja": "サービス："},
    "h_gens": {"uk": "Генерації", "en": "Generations", "zh": "生成记录", "hi": "जनरेशन", "es": "Generaciones", "fr": "Générations", "ar": "التوليدات", "pt": "Gerações", "de": "Generationen", "ja": "生成記録"},
    "last120": {"uk": "(останні 120)", "en": "(last 120)", "zh": "（最近 120）", "hi": "(अंतिम 120)", "es": "(últimas 120)", "fr": "(120 dernières)", "ar": "(آخر 120)", "pt": "(últimas 120)", "de": "(letzte 120)", "ja": "（直近120件）"},
    "th_time": {"uk": "Час", "en": "Time", "zh": "时间", "hi": "समय", "es": "Hora", "fr": "Heure", "ar": "الوقت", "pt": "Hora", "de": "Zeit", "ja": "時刻"},
    "th_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल", "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo", "de": "Modell", "ja": "モデル"},
    "th_client": {"uk": "Клієнт", "en": "Client", "zh": "客户端", "hi": "क्लाइंट", "es": "Cliente", "fr": "Client", "ar": "العميل", "pt": "Cliente", "de": "Client", "ja": "クライアント"},
    "th_endpoint": {"uk": "Endpoint", "en": "Endpoint", "zh": "Endpoint", "hi": "Endpoint", "es": "Endpoint", "fr": "Endpoint", "ar": "Endpoint", "pt": "Endpoint", "de": "Endpoint", "ja": "Endpoint"},
    "th_ptok": {"uk": "Prompt tok", "en": "Prompt tok", "zh": "Prompt tok", "hi": "Prompt tok", "es": "Prompt tok", "fr": "Prompt tok", "ar": "Prompt tok", "pt": "Prompt tok", "de": "Prompt tok", "ja": "Prompt tok"},
    "th_gtok": {"uk": "Gen tok", "en": "Gen tok", "zh": "Gen tok", "hi": "Gen tok", "es": "Gen tok", "fr": "Gen tok", "ar": "Gen tok", "pt": "Gen tok", "de": "Gen tok", "ja": "Gen tok"},
    "th_rate": {"uk": "tok/s", "en": "tok/s", "zh": "tok/s", "hi": "tok/s", "es": "tok/s", "fr": "tok/s", "ar": "tok/s", "pt": "tok/s", "de": "tok/s", "ja": "tok/s"},
    "th_dur": {"uk": "Тривалість", "en": "Duration", "zh": "耗时", "hi": "अवधि", "es": "Duración", "fr": "Durée", "ar": "المدة", "pt": "Duração", "de": "Dauer", "ja": "所要時間"},
    "th_http": {"uk": "HTTP", "en": "HTTP", "zh": "HTTP", "hi": "HTTP", "es": "HTTP", "fr": "HTTP", "ar": "HTTP", "pt": "HTTP", "de": "HTTP", "ja": "HTTP"},
    "h_source": {"uk": "Джерело", "en": "Source", "zh": "来源", "hi": "स्रोत", "es": "Fuente", "fr": "Source", "ar": "المصدر", "pt": "Origem", "de": "Quelle", "ja": "ソース"},
    "ph_service": {"uk": "імʼя systemd-сервісу (ollama)", "en": "systemd service name (ollama)", "zh": "systemd 服务名（ollama）", "hi": "systemd सेवा का नाम (ollama)", "es": "nombre del servicio systemd (ollama)", "fr": "nom du service systemd (ollama)", "ar": "اسم خدمة systemd (ollama)", "pt": "nome do serviço systemd (ollama)", "de": "Name des systemd-Dienstes (ollama)", "ja": "systemdサービス名（ollama）"},
    "ph_logfile": {"uk": "(опційно) шлях до файлу логу, якщо не journald", "en": "(optional) path to a log file if not journald", "zh": "（可选）非 journald 时日志文件的路径", "hi": "(वैकल्पिक) journald न होने पर लॉग फ़ाइल का पथ", "es": "(opcional) ruta al archivo de log si no es journald", "fr": "(facultatif) chemin du fichier de log si ce n'est pas journald", "ar": "(اختياري) مسار ملف السجل إذا لم يكن journald", "pt": "(opcional) caminho para o arquivo de log se não for journald", "de": "(optional) Pfad zur Logdatei, falls nicht journald", "ja": "（任意）journald 以外の場合のログファイルのパス"},
    "empty": {"uk": "Записів немає — генерації ще не було, або журнал недоступний (перевір імʼя сервісу нижче).",
              "en": "No records — no generations yet, or the journal is unavailable (check the service name below).",
              "zh": "暂无记录——还没有生成，或日志不可用（请检查下方的服务名）。",
              "hi": "कोई रिकॉर्ड नहीं — अभी तक कोई जनरेशन नहीं, या जर्नल अनुपलब्ध है (नीचे सेवा का नाम जाँचें)।",
              "es": "Sin registros — aún no ha habido generaciones, o el diario no está disponible (comprueba el nombre del servicio abajo).",
              "fr": "Aucun enregistrement — aucune génération pour l'instant, ou le journal est indisponible (vérifiez le nom du service ci-dessous).",
              "ar": "لا سجلات — لم تكن هناك توليدات بعد، أو السجل غير متاح (تحقق من اسم الخدمة أدناه).",
              "pt": "Sem registros — ainda não houve gerações, ou o diário está indisponível (verifique o nome do serviço abaixo).",
              "de": "Keine Einträge — noch keine Generationen, oder das Journal ist nicht verfügbar (Dienstnamen unten prüfen).",
              "ja": "記録がありません — まだ生成がないか、ジャーナルを利用できません（下のサービス名を確認してください）。"},
})


def _state() -> dict:
    try:
        return json.loads(read_json_compat(STATE_FILE))
    except (OSError, ValueError):
        return {"service": "ollama", "last_ts": "", "log_file": ""}


def _save_state(st: dict):
    STATE_FILE.write_text(json.dumps(st), encoding="utf-8")


def _dur_s(tok: str) -> float:
    """'5.21s' / '1.2m30s' / '850ms' / '120µs' -> секунди."""
    m = re.match(r"^([\d.]+)(ns|µs|ms|s|m|h)?$", tok.strip())
    if not m:
        return 0.0
    val, unit = float(m.group(1)), m.group(2) or "s"
    return val * {"ns": 1e-9, "µs": 1e-6, "ms": 1e-3, "s": 1, "m": 60, "h": 3600}[unit]


def parse_journal(text: str) -> list:
    """Рядки журналу -> записи генерацій. timings прикріплюємо до останнього
    GIN-запиту; модель беремо з останнього model=... у логу."""
    records = []
    cur = None
    model = "—"
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        m = _MODEL_RE.search(ln)
        if m:
            model = m.group(1)
        gm = _GIN_RE.search(ln)
        if gm:
            date, tm, status, dur, ip, method, path = gm.groups()
            if path.split("?")[0] in INTERESTING_PATHS:
                cur = {"ts": f"{date} {tm}", "status": int(status),
                       "dur_s": _dur_s(dur), "ip": ip, "method": method,
                       "path": path.split("?")[0], "model": model,
                       "ptok": 0, "prate": 0.0, "gtok": 0, "grate": 0.0}
            continue
        tm_ = _TIMINGS_RE.search(ln)
        if tm_ and cur is not None:
            cur["ptok"], cur["prate"], cur["gtok"], cur["grate"] = (
                int(tm_.group(1)), float(tm_.group(2)),
                int(tm_.group(3)), float(tm_.group(4)))
            records.append(cur)
            cur = None
    return records


def _read_records() -> list:
    try:
        out = []
        for line in read_json_compat(GENLOG_FILE).splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
    except OSError:
        return []


def _append_records(recs: list) -> int:
    if not recs:
        return 0
    old = _read_records()
    merged = old + recs
    # дедуплікація за ts+path+gtok (логи можуть перечитуватися)
    seen, uniq = set(), []
    for r in merged:
        key = (r["ts"], r["path"], r.get("gtok", 0), r.get("ip", ""))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    uniq.sort(key=lambda r: r["ts"])
    if len(uniq) > RECORDS_CAP:
        uniq = uniq[-RECORDS_CAP:]
    GENLOG_FILE.write_text("".join(json.dumps(r) + "\n" for r in uniq), encoding="utf-8")
    return len(recs)


def refresh(force: bool = False) -> tuple[int, int, str]:
    """Дочитує журнал з останньої мітки часу. -> (додано, всього, повідомлення)"""
    st = _state()
    svc = st.get("service") or "ollama"
    text = ""
    log_file = str(st.get("log_file") or "").strip()
    if log_file:
        # файл логу — універсальне джерело, працює на будь-якій платформі
        try:
            data = Path(log_file).expanduser().read_text(errors="replace")
            text = data[-2_000_000:]  # хвіст до ~2 МБ — достатньо для дедуплікації
        except OSError as ex:
            return 0, len(_read_records()), _i18n.tr("genlog.err_logfile").format(ex=ex)
    elif IS_WINDOWS or not shutil.which("journalctl"):
        # Windows / macOS без journald: не падаємо, а показуємо підказку
        return 0, len(_read_records()), _i18n.tr("genlog.hint")
    else:
        since = []
        if st.get("last_ts") and not force:
            # --since розуміє 'YYYY-MM-DD HH:MM:SS'
            since = ["--since", st["last_ts"]]
        else:
            since = ["--since", "-7days"]
        args = ["journalctl", "-u", svc, "-o", "cat", "--no-pager"] + since
        try:
            r = subprocess.run(args, capture_output=True, text=True, timeout=60,
                               errors="replace")
            text = r.stdout or ""
        except Exception as ex:
            return 0, len(_read_records()), _i18n.tr("genlog.err_journal").format(ex=ex)
    recs = parse_journal(text)
    # оновлюємо last_ts на останній GIN-мітці у тексті
    for ln in reversed(text.splitlines()):
        gm = _GIN_RE.search(ln)
        if gm:
            st["last_ts"] = f"{gm.group(1)} {gm.group(2)}"
            break
    _save_state(st)
    added = _append_records(recs)
    return added, len(_read_records()), (
        _i18n.plural(added, "genlog.added").format(n=added) if recs
        else _i18n.tr("genlog.no_new"))


@router.get("/genlog", response_class=HTMLResponse)
def genlog_page(req: Request, model: str = "", hours: int = 0, auto: int = 0,
               refresh_act: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    st = _state()
    added, total, msg = "", "", ""
    # авто-дочитування, якщо дані старші за 5 хв
    try:
        stale = not GENLOG_FILE.exists() or (time.time() - GENLOG_FILE.stat().st_mtime) > 300
    except OSError:
        stale = True
    if stale or refresh_act:
        _n, _t, msg = refresh(force=bool(refresh_act))
        added, total = _n, _t
    recs = _read_records()
    models = sorted({r["model"] for r in recs})
    if model:
        recs = [r for r in recs if r["model"] == model]
    if hours:
        import datetime as _dt
        cutoff = (time.strftime("%Y/%m/%d %H:%M:%S",
                                time.gmtime(time.time() - hours * 3600)))
        # ts у логу — локальний час хоста; порівнюємо лексично лише коли той самий формат
        recs = [r for r in recs if r["ts"] >= cutoff]

    # агрегати (по відфільтрованих)
    n = len(recs)
    gtok = sum(r.get("gtok", 0) for r in recs)
    rates = [r["grate"] for r in recs if r.get("grate")]
    avg_rate = sum(rates) / len(rates) if rates else 0.0
    top_models = {}
    top_clients = {}
    for r in recs:
        top_models[r["model"]] = top_models.get(r["model"], 0) + 1
        top_clients[r["ip"]] = top_clients.get(r["ip"], 0) + 1
    _tm = sorted(top_models.items(), key=lambda kv: -kv[1])[:5]
    _tc = sorted(top_clients.items(), key=lambda kv: -kv[1])[:5]

    rows = ""
    for r in reversed(recs[-120:]):
        rows += (f"<tr><td class='mut'>{e(r['ts'][5:16])}</td>"
                 f"<td><code>{e(r['model'])}</code></td>"
                 f"<td>{e(r['ip'])}</td>"
                 f"<td><code>{e(r['path'].replace('/api/', ''))}</code></td>"
                 f"<td>{r.get('ptok', 0)}</td><td>{r.get('gtok', 0)}</td>"
                 f"<td>{r.get('grate', 0):.1f}</td>"
                 f"<td>{r.get('dur_s', 0):.1f}{_i18n.tr('time.sec')}</td>"
                 f"<td>{r.get('status', 0)}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='9' class='mut'>{e(_i18n.tr('genlog.empty'))}</td></tr>"
    mopts = "".join(f"<option value='{e(mm)}'{' selected' if mm == model else ''}>{e(mm)}</option>"
                    for mm in models)
    auto_meta = ("<meta http-equiv='refresh' content='30'>" if auto else "")
    note = f"<div class='top-note'>{e(msg)}</div>" if msg else ""
    # journalctl є лише на Linux — на інших платформах команду не показуємо
    cap_txt = _i18n.tr("genlog.cap_note").format(n=RECORDS_CAP)
    manual_hint = (f"<p class='mut'>{e(_i18n.tr('genlog.manual_cmd'))} <code>journalctl -u {e(st.get('service'))} --since -24 hours</code>."
                   f"{e(_i18n.tr('genlog.panel_data'))} <code>data/genlog.jsonl</code> {cap_txt}.</p>"
                   if not IS_WINDOWS and shutil.which("journalctl") else
                   f"<p class='mut'>{e(_i18n.tr('genlog.panel_data'))} <code>data/genlog.jsonl</code> {cap_txt}.</p>")
    body = f"""{auto_meta}{head(_i18n.tr('page.genlog_title'), _i18n.tr('page.genlog_sub'))}{note}
<div class='row'>
<div class='card stat'><div class='v'>{n}</div><div class='l'>{e(_i18n.tr('genlog.stat_gens'))}</div></div>
<div class='card stat'><div class='v'>{gtok}</div><div class='l'>{e(_i18n.tr('genlog.stat_tokens'))}</div></div>
<div class='card stat'><div class='v'>{avg_rate:.1f}</div><div class='l'>{e(_i18n.tr('genlog.stat_rate'))}</div></div>
<div class='card stat'><div class='v'>{len(models)}</div><div class='l'>{e(_i18n.tr('genlog.stat_models'))}</div></div>
</div>
<div class='card'><div class='kv'><span>{e(_i18n.tr('genlog.top_models'))}</span><span>{e(', '.join(f'{mm} ({cnt})' for mm, cnt in _tm) or '—')}</span></div>
<div class='kv'><span>{e(_i18n.tr('genlog.top_clients'))}</span><span>{e(', '.join(f'{ip} ({cnt})' for ip, cnt in _tc) or '—')}</span></div></div>
<div class='card'><form class='inline' method='get' action='/genlog'>
<select name='model' style='min-width:180px'><option value=''>{e(_i18n.tr('genlog.all_models'))}</option>{mopts}</select>
<select name='hours' style='min-width:140px'>
<option value='0'{' selected' if not hours else ''}>{e(_i18n.tr('genlog.all_time'))}</option>
<option value='24'{' selected' if hours == 24 else ''}>{e(_i18n.tr('genlog.h24'))}</option>
<option value='168'{' selected' if hours == 168 else ''}>{e(_i18n.tr('genlog.d7'))}</option>
</select>
<button class='gray'>{e(_i18n.tr('genlog.filter'))}</button>
<a class='gray' style='display:inline-block;padding:8px 12px;border:1px solid #3a424f;border-radius:9px;text-decoration:none' href='/genlog?auto={0 if auto else 1}'>{e(_i18n.tr('genlog.auto_stop')) if auto else e(_i18n.tr('genlog.auto_on'))}</a>
</form>
<form class='inline' method='post' action='/genlog/refresh'><button>{e(_i18n.tr('genlog.read_more'))}</button></form>
<span class='mut' style='margin-left:10px'>{e(_i18n.tr('genlog.service_label'))} <code>{e(st.get('service'))}</code></span></div>
<h2>{e(_i18n.tr('genlog.h_gens'))} <span class='mut' style='font-size:12px'>{e(_i18n.tr('genlog.last120'))}</span></h2>
<div class='card'><table>
<tr><th>{e(_i18n.tr('genlog.th_time'))}</th><th>{e(_i18n.tr('genlog.th_model'))}</th><th>{e(_i18n.tr('genlog.th_client'))}</th><th>{e(_i18n.tr('genlog.th_endpoint'))}</th><th>{e(_i18n.tr('genlog.th_ptok'))}</th><th>{e(_i18n.tr('genlog.th_gtok'))}</th><th>{e(_i18n.tr('genlog.th_rate'))}</th><th>{e(_i18n.tr('genlog.th_dur'))}</th><th>{e(_i18n.tr('genlog.th_http'))}</th></tr>
{rows}</table></div>
<h2>{e(_i18n.tr('genlog.h_source'))}</h2>
<div class='card'><form method='post' action='/genlog/settings'>
<div class='row'>
<input name='service' value='{e(st.get('service'))}' maxlength='60' style='flex:1;min-width:180px' placeholder='{e(_i18n.tr('genlog.ph_service'))}'>
<input name='log_file' value='{e(st.get('log_file'))}' maxlength='200' style='flex:2;min-width:220px' placeholder='{e(_i18n.tr('genlog.ph_logfile'))}'>
<button>{e(_i18n.tr('ui.save'))}</button></div></form>
<p class='mut'>{manual_hint}</p></div>"""
    return page(_i18n.tr('page.genlog'), body, "/genlog")


@router.post("/genlog/refresh")
def genlog_refresh(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    _n, _t, msg = refresh(force=True)
    audit("genlog_refresh", msg[:80])
    from urllib.parse import quote
    return RedirectResponse("/genlog?refresh_act=1", 303)


@router.post("/genlog/settings")
def genlog_settings(req: Request, service: str = Form(""), log_file: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    if not re.match(r"^[A-Za-z0-9_.@-]{1,60}$", service or ""):
        return RedirectResponse("/genlog", 303)
    st = _state()
    st["service"] = service
    st["log_file"] = log_file[:200]
    st["last_ts"] = ""  # перечитаємо з початку
    _save_state(st)
    audit("genlog_settings", service)
    return RedirectResponse("/genlog?refresh_act=1", 303)
