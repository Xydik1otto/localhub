#!/usr/bin/env python3
"""LocalHub v2 — статистика використання: снапшоти Ollama/GPU кожні 5 хв, історія 24 год."""
import json, threading, time
from datetime import datetime

import i18n as _i18n
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import DATA, audit, e, fmt_size, gpu_info, head, ollama_api, page, session_ok, set_ip

# ключі інтерфейсу модуля «Статистика» (10 мов; uk — дослівно з коду)
_i18n.register('stats', {
    "title":       {"uk": "Статистика використання", "en": "Usage statistics", "zh": "使用统计", "hi": "उपयोग आंकड़े", "es": "Estadísticas de uso", "fr": "Statistiques d'utilisation", "ar": "إحصائيات الاستخدام", "pt": "Estatísticas de uso", "de": "Nutzungsstatistik", "ja": "使用統計"},
    "sub":         {"uk": "Завантажені моделі Ollama, GPU-навантаження за 24 години (снапшот кожні 5 хв)", "en": "Loaded Ollama models, GPU load over 24 hours (snapshot every 5 min)", "zh": "已加载的 Ollama 模型，24 小时内的 GPU 负载（每 5 分钟快照）", "hi": "लोड किए गए Ollama मॉडल, 24 घंटों का GPU लोड (हर 5 मिनट स्नैपशॉट)", "es": "Modelos cargados de Ollama, carga de GPU en 24 horas (instantánea cada 5 min)", "fr": "Modèles Ollama chargés, charge GPU sur 24 heures (instantané toutes les 5 min)", "ar": "نماذج Ollama المحمّلة، حمل GPU خلال 24 ساعة (لقطة كل 5 دقائق)", "pt": "Modelos carregados do Ollama, carga de GPU em 24 horas (instantâneo a cada 5 min)", "de": "Geladene Ollama-Modelle, GPU-Last über 24 Stunden (Snapshot alle 5 Min.)", "ja": "ロード済みのOllamaモデル、24時間のGPU負荷（5分ごとにスナップショット）"},
    "reset_ok":    {"uk": "Історію скинуто.", "en": "History reset.", "zh": "历史已重置。", "hi": "इतिहास रीसेट हो गया।", "es": "Historial restablecido.", "fr": "Historique réinitialisé.", "ar": "تمت إعادة تعيين السجل.", "pt": "Histórico redefinido.", "de": "Verlauf zurückgesetzt.", "ja": "履歴をリセットしました。"},
    "loaded_now":  {"uk": "Завантажені моделі зараз", "en": "Models loaded now", "zh": "当前已加载的模型", "hi": "अभी लोड किए गए मॉडल", "es": "Modelos cargados ahora", "fr": "Modèles chargés actuellement", "ar": "النماذج المحمّلة حاليا", "pt": "Modelos carregados agora", "de": "Aktuell geladene Modelle", "ja": "現在ロード中のモデル"},
    "ollama_na":   {"uk": "Ollama недоступний.", "en": "Ollama unavailable.", "zh": "Ollama 不可用。", "hi": "Ollama अनुपलब्ध।", "es": "Ollama no disponible.", "fr": "Ollama indisponible.", "ar": "Ollama غير متاح.", "pt": "Ollama indisponível.", "de": "Ollama nicht verfügbar.", "ja": "Ollama を利用できません。"},
    "no_loaded":   {"uk": "Немає завантажених моделей.", "en": "No loaded models.", "zh": "没有已加载的模型。", "hi": "कोई लोड किए गए मॉडल नहीं।", "es": "No hay modelos cargados.", "fr": "Aucun modèle chargé.", "ar": "لا توجد نماذج محمّلة.", "pt": "Nenhum modelo carregado.", "de": "Keine geladenen Modelle.", "ja": "ロード済みのモデルはありません。"},
    "model":       {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल", "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo", "de": "Modell", "ja": "モデル"},
    "vram":        {"uk": "VRAM", "en": "VRAM", "zh": "显存", "hi": "VRAM", "es": "VRAM", "fr": "VRAM", "ar": "ذاكرة العرض", "pt": "VRAM", "de": "VRAM", "ja": "VRAM"},
    "unload":      {"uk": "Вивантаження", "en": "Unload", "zh": "卸载", "hi": "अनलोड", "es": "Descarga", "fr": "Déchargement", "ar": "إلغاء التحميل", "pt": "Descarga", "de": "Entladen", "ja": "アンロード"},
    "gpu24":       {"uk": "GPU за 24 години", "en": "GPU over 24 hours", "zh": "24 小时内的 GPU", "hi": "24 घंटों का GPU", "es": "GPU en 24 horas", "fr": "GPU sur 24 heures", "ar": "GPU خلال 24 ساعة", "pt": "GPU em 24 horas", "de": "GPU über 24 Stunden", "ja": "24時間のGPU"},
    "avg_max":     {"uk": "сер {avg}% · макс {mx}%", "en": "avg {avg}% · max {mx}%", "zh": "平均 {avg}% · 最大 {mx}%", "hi": "औसत {avg}% · अधिकतम {mx}%", "es": "med {avg}% · máx {mx}%", "fr": "moy {avg}% · max {mx}%", "ar": "متوسط {avg}% · أقصى {mx}%", "pt": "méd {avg}% · máx {mx}%", "de": "Ø {avg}% · max {mx}%", "ja": "平均 {avg}% · 最大 {mx}%"},
    "not_enough":  {"uk": "Поки недостатньо даних — снапшот робиться кожні 5 хв (24 год ≈ 288 точок).", "en": "Not enough data yet — a snapshot is taken every 5 min (24 h ≈ 288 points).", "zh": "数据还不够 — 快照每 5 分钟生成一次（24 小时 ≈ 288 个点）。", "hi": "अभी पर्याप्त डेटा नहीं — स्नैपशॉट हर 5 मिनट लिया जाता है (24 घंटे ≈ 288 बिंदु)।", "es": "Aún no hay datos suficientes — la instantánea se toma cada 5 min (24 h ≈ 288 puntos).", "fr": "Pas encore assez de données — un instantané est pris toutes les 5 min (24 h ≈ 288 points).", "ar": "لا توجد بيانات كافية بعد — تُؤخذ لقطة كل 5 دقائق (24 ساعة ≈ 288 نقطة).", "pt": "Ainda não há dados suficientes — o instantâneo é feito a cada 5 min (24 h ≈ 288 pontos).", "de": "Noch nicht genug Daten — Snapshot alle 5 Min. (24 Std. ≈ 288 Punkte).", "ja": "まだデータが不足しています — スナップショットは5分ごとに取得されます（24時間 ≈ 288点）。"},
    "gpu24h":      {"uk": "GPU за останні 24 години", "en": "GPU over the last 24 hours", "zh": "过去 24 小时的 GPU", "hi": "पिछले 24 घंटों का GPU", "es": "GPU de las últimas 24 horas", "fr": "GPU des dernières 24 heures", "ar": "GPU خلال آخر 24 ساعة", "pt": "GPU das últimas 24 horas", "de": "GPU der letzten 24 Stunden", "ja": "直近24時間のGPU"},
    "models24":    {"uk": "Моделі за 24 години", "en": "Models over 24 hours", "zh": "24 小时内的模型", "hi": "24 घंटों के मॉडल", "es": "Modelos en 24 horas", "fr": "Modèles sur 24 heures", "ar": "النماذج خلال 24 ساعة", "pt": "Modelos em 24 horas", "de": "Modelle über 24 Stunden", "ja": "24時間のモデル"},
    "time_mem":    {"uk": "Час у пам'яті", "en": "Time in memory", "zh": "驻留内存时间", "hi": "मेमोरी में समय", "es": "Tiempo en memoria", "fr": "Temps en mémoire", "ar": "الوقت في الذاكرة", "pt": "Tempo em memória", "de": "Zeit im Speicher", "ja": "メモリ滞在時間"},
    "avg_gpu":     {"uk": "Середній GPU", "en": "Average GPU", "zh": "平均 GPU", "hi": "औसत GPU", "es": "GPU promedio", "fr": "GPU moyen", "ar": "متوسط GPU", "pt": "GPU médio", "de": "Ø GPU", "ja": "平均 GPU"},
    "presence":    {"uk": "Присутність", "en": "Presence", "zh": "驻留", "hi": "उपस्थिति", "es": "Presencia", "fr": "Présence", "ar": "الحضور", "pt": "Presença", "de": "Präsenz", "ja": "存在率"},
    "presence_val":{"uk": "{a} із {b} снапшотів", "en": "{a} of {b} snapshots", "zh": "{a}/{b} 个快照", "hi": "{b} में से {a} स्नैपशॉट", "es": "{a} de {b} instantáneas", "fr": "{a} sur {b} instantanés", "ar": "{a} من {b} لقطات", "pt": "{a} de {b} instantâneos", "de": "{a} von {b} Snapshots", "ja": "{b} スナップショット中 {a}"},
    "no_data24":   {"uk": "За останні 24 год даних ще немає", "en": "No data for the last 24 h yet", "zh": "过去 24 小时还没有数据", "hi": "पिछले 24 घंटों का डेटा अभी नहीं है", "es": "Todavía no hay datos de las últimas 24 h", "fr": "Pas encore de données pour les dernières 24 h", "ar": "لا توجد بيانات بعد لآخر 24 ساعة", "pt": "Ainda não há dados das últimas 24 h", "de": "Noch keine Daten für die letzten 24 Std.", "ja": "直近24時間のデータはまだありません"},
    "mem_now":     {"uk": "Моделей у пам'яті зараз", "en": "Models in memory now", "zh": "当前驻留内存的模型", "hi": "अभी मेमोरी में मॉडल", "es": "Modelos en memoria ahora", "fr": "Modèles en mémoire actuellement", "ar": "النماذج في الذاكرة الآن", "pt": "Modelos em memória agora", "de": "Modelle im Speicher aktuell", "ja": "現在メモリにあるモデル"},
    "gpu_now":     {"uk": "GPU зараз", "en": "GPU now", "zh": "当前 GPU", "hi": "GPU अभी", "es": "GPU ahora", "fr": "GPU actuellement", "ar": "GPU الآن", "pt": "GPU agora", "de": "GPU aktuell", "ja": "現在のGPU"},
    "gpu_now_mb":  {"uk": " МБ", "en": " MB", "zh": " MB", "hi": " एमबी", "es": " MB", "fr": " Mo", "ar": " م.ب", "pt": " MB", "de": " MB", "ja": " MB"},
    "snap24":      {"uk": "Снапшотів за 24 год", "en": "Snapshots in 24 h", "zh": "24 小时内的快照", "hi": "24 घंटों के स्नैपशॉट", "es": "Instantáneas en 24 h", "fr": "Instantanés sur 24 h", "ar": "لقطات خلال 24 ساعة", "pt": "Instantâneos em 24 h", "de": "Snapshots in 24 Std.", "ja": "24時間のスナップショット"},
    "genlog_na":   {"uk": "Ollama не веде історію запитів, тому точну статистику генерацій (хто, коли, якою моделлю) тут показати неможливо. Її можна переглянути в журналі сервісу:", "en": "Ollama doesn't keep request history, so exact generation stats (who, when, which model) can't be shown here. See the service log:", "zh": "Ollama 不保存请求历史，因此这里无法显示精确的生成统计（谁、何时、哪个模型）。可在服务日志中查看：", "hi": "Ollama अनुरोध इतिहास नहीं रखता, इसलिए सटीक जनरेशन आंकड़े (कौन, कब, कौन-सा मॉडल) यहाँ दिखाना संभव नहीं। इसे सेवा लॉग में देखें:", "es": "Ollama no guarda el historial de solicitudes, por lo que no se puede mostrar aquí una estadística exacta de generaciones (quién, cuándo, con qué modelo). Se puede ver en el registro del servicio:", "fr": "Ollama ne conserve pas l'historique des requêtes, donc impossible d'afficher ici des statistiques précises de génération (qui, quand, quel modèle). Consultable dans le journal du service :", "ar": "لا يحتفظ Ollama بسجل الطلبات، لذلك لا يمكن عرض إحصاءات دقيقة للتوليد (من، متى، أي نموذج) هنا. يمكن الاطلاع عليها في سجل الخدمة:", "pt": "O Ollama não guarda o histórico de solicitações, por isso não é possível mostrar aqui estatísticas exatas de geração (quem, quando, qual modelo). Consulte o registro do serviço:", "de": "Ollama führt keine Anfragen-Historie, daher lassen sich genaue Generierungsstatistiken (wer, wann, welches Modell) hier nicht anzeigen. Ansicht im Dienst-Log:", "ja": "Ollama はリクエスト履歴を保持しないため、正確な生成統計（誰が・いつ・どのモデルで）はここでは表示できません。サービスのログで確認できます："},
    "history_h":   {"uk": "Історія", "en": "History", "zh": "历史", "hi": "इतिहास", "es": "Historial", "fr": "Historique", "ar": "السجل", "pt": "Histórico", "de": "Verlauf", "ja": "履歴"},
    "reset_btn":   {"uk": "Скинути історію", "en": "Reset history", "zh": "重置历史", "hi": "इतिहास रीसेट करें", "es": "Restablecer historial", "fr": "Réinitialiser l'historique", "ar": "إعادة تعيين السجل", "pt": "Redefinir histórico", "de": "Verlauf zurücksetzen", "ja": "履歴をリセット"},
    "reset_hint":  {"uk": "очистити stats_history.jsonl (усі снапшоти)", "en": "clears stats_history.jsonl (all snapshots)", "zh": "清空 stats_history.jsonl（所有快照）", "hi": "stats_history.jsonl साफ़ करता है (सभी स्नैपशॉट)", "es": "borra stats_history.jsonl (todas las instantáneas)", "fr": "efface stats_history.jsonl (tous les instantanés)", "ar": "يمسح stats_history.jsonl (جميع اللقطات)", "pt": "limpa stats_history.jsonl (todos os instantâneos)", "de": "leert stats_history.jsonl (alle Snapshots)", "ja": "stats_history.jsonl を消去します（すべてのスナップショット）"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

STATS_FILE = DATA / "stats_history.jsonl"
MAX_LINES = 5000
INTERVAL_S = 300
WINDOW_S = 24 * 3600

_lock = threading.Lock()
_started = [False]


# ---------- фоновий знімач ----------
def _append(rec: dict):
    with _lock:
        try:
            lines = STATS_FILE.read_text().splitlines() if STATS_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            STATS_FILE.write_text("\n".join(lines) + "\n")
        except OSError:
            pass


def _snapshot():
    ps = ollama_api("/api/ps") or {}
    models = [{"name": m.get("name", ""), "size_vram": m.get("size_vram", 0),
               "expires_at": m.get("expires_at", "")} for m in ps.get("models", [])]
    u, mu, _mt = gpu_info()
    _append({"t": int(time.time()), "models": models, "gpu_util": u, "gpu_mem": mu})


def _loop():
    while True:
        try:
            _snapshot()
        except Exception:
            pass
        time.sleep(INTERVAL_S)


def _start_thread():
    if _started[0]:
        return
    _started[0] = True
    threading.Thread(target=_loop, daemon=True, name="lh-stats").start()


_start_thread()


def _read_history():
    try:
        out = []
        for line in STATS_FILE.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except (ValueError, TypeError):
                continue
        return out
    except OSError:
        return []


# ---------- спарклайн ----------
def _sparkline(recs) -> str:
    pts = [(r["t"], r["gpu_util"]) for r in recs
           if isinstance(r.get("gpu_util"), int)]
    if len(pts) < 2:
        return f"<p class='mut'>{_i18n.tr('stats.not_enough')}</p>"
    W, H, PAD = 720, 150, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)

    def xy(t, v):
        x = PAD + (t - t0) / span * (W - 2 * PAD)
        y = H - PAD - max(0, min(100, v)) / 100 * (H - 2 * PAD)
        return x, y

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    last_x, last_y = xy(*pts[-1])
    t0_hm = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_hm = datetime.fromtimestamp(t1).strftime("%d.%m %H:%M")
    avg = round(sum(v for _, v in pts) / len(pts))
    mx = max(v for _, v in pts)
    return f"""
<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:{W}px;height:auto;display:block' role='img'
     aria-label='{e(_i18n.tr('stats.gpu24'))}'>
  <rect x='0' y='0' width='{W}' height='{H}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H - PAD}' x2='{W - PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{W - PAD}' y2='{PAD}' stroke='#1c222d' stroke-dasharray='4 4'/>
  <polyline points='{poly}' fill='none' stroke='#5b8cff' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{last_x}' cy='{last_y}' r='3.5' fill='#5b8cff'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>100%</text>
  <text x='{PAD + 4}' y='{H - PAD - 4}' fill='#8b94a6' font-size='11'>0%</text>
  <text x='{PAD + 4}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t0_hm}</text>
  <text x='{W - PAD - 90}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t1_hm}</text>
  <text x='{W - PAD}' y='{PAD + 12}' fill='#8b94a6' font-size='11' text-anchor='end'>{_i18n.tr('stats.avg_max').format(avg=avg, mx=mx)}</text>
</svg>"""


# ---------- сторінка ----------
@router.get("/stats", response_class=HTMLResponse)
def stats_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = req.url.query
    note = f"<div class='top-note ok'>{_i18n.tr('stats.reset_ok')}</div>" if "ok=1" in q else ""
    now = time.time()
    hist = [r for r in _read_history() if isinstance(r, dict)
            and isinstance(r.get("t"), (int, float))
            and r["t"] > now - WINDOW_S]

    # поточні завантажені моделі
    ps = ollama_api("/api/ps")
    if ps is None:
        cur = f"<p class='mut'>{_i18n.tr('stats.ollama_na')}</p>"
        cur_n = 0
    else:
        cur_n = len(ps.get("models", []))
        if not cur_n:
            cur = f"<p class='mut'>{_i18n.tr('stats.no_loaded')}</p>"
        else:
            rows = ""
            for m in ps.get("models", []):
                if not isinstance(m, dict): continue
                exp = ""
                raw_exp = m.get("expires_at") or ""
                try:
                    exp = datetime.fromisoformat(str(raw_exp).replace("Z", "+00:00")) \
                        .strftime("%H:%M") if raw_exp else ""
                except Exception:
                    exp = str(raw_exp)
                try:
                    size_vram = float(m.get("size_vram") or 0)
                except (TypeError, ValueError):
                    size_vram = 0
                rows += (f"<tr><td><b>{e(m.get('name', ''))}</b></td>"
                         f"<td>{fmt_size(size_vram)}</td>"
                         f"<td class='mut'>{e(exp)} UTC</td></tr>")
            cur = (f"<div class='card'><table><tr><th>{_i18n.tr('stats.model')}</th><th>{_i18n.tr('stats.vram')}</th>"
                   f"<th>{_i18n.tr('stats.unload')}</th></tr>{rows}</table></div>")

    # агрегати за 24 год: скільки снапшотів модель була в пам'яті, середній %GPU
    agg = {}
    for r in hist:
        u = r.get("gpu_util")
        models = r.get("models")
        if not isinstance(models, list): models = []
        for m in models:
            if not isinstance(m, dict): continue
            a = agg.setdefault(m.get("name", "?") or "?", {"n": 0, "gpu": []})
            a["n"] += 1
            if isinstance(u, int):
                a["gpu"].append(u)
    arows = ""
    for name, a in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
        minutes = a["n"] * INTERVAL_S // 60
        avg_gpu = f"{round(sum(a['gpu']) / len(a['gpu']))}%" if a["gpu"] else "—"
        arows += (f"<tr><td><b>{e(name)}</b></td><td>~{minutes} {_i18n.tr('time.m')}</td>"
                  f"<td>{avg_gpu}</td>"
                  f"<td class='mut'>{_i18n.tr('stats.presence_val').format(a=a['n'], b=len(hist))}</td></tr>")
    if not arows:
        arows = f"<tr><td colspan='4' class='mut'>{_i18n.tr('stats.no_data24')}</td></tr>"

    n_snap = len(hist)
    gu_now, gmu_now, gmt_now = gpu_info()
    cards = f"""
<div class='row'>
<div class='card stat'><div class='v'>{cur_n}</div><div class='l'>{_i18n.tr('stats.mem_now')}</div></div>
<div class='card stat'><div class='v'>{'—' if gu_now is None else str(gu_now) + '%'}</div>
<div class='l'>{_i18n.tr('stats.gpu_now')}{' ' + str(gmu_now) + '/' + str(gmt_now) + _i18n.tr('stats.gpu_now_mb') if gu_now is not None else ''}</div></div>
<div class='card stat'><div class='v'>{n_snap}</div><div class='l'>{_i18n.tr('stats.snap24')}</div></div>
</div>"""

    body = (head(_i18n.tr('stats.title'), _i18n.tr('stats.sub'))
            + note + cards
            + f"<h2>{_i18n.tr('stats.loaded_now')}</h2>" + cur
            + f"<h2>{_i18n.tr('stats.gpu24h')}</h2><div class='card'>{_sparkline(hist)}</div>"
            + f"<h2>{_i18n.tr('stats.models24')}</h2>"
              f"<div class='card'><table><tr><th>{_i18n.tr('stats.model')}</th><th>{_i18n.tr('stats.time_mem')}</th>"
              f"<th>{_i18n.tr('stats.avg_gpu')}</th><th>{_i18n.tr('stats.presence')}</th></tr>{arows}</table></div>"
            + f"<h2>{_i18n.tr('nav.genlog')}</h2><div class='card'>"
              f"<p class='mut'>{_i18n.tr('stats.genlog_na')}</p>"
              "<pre>journalctl -u ollama --since -24 hours</pre></div>"
            + f"<h2>{_i18n.tr('stats.history_h')}</h2><div class='card'>"
              "<form method='post' action='/stats/reset'>"
              f"<button class='danger'>{_i18n.tr('stats.reset_btn')}</button> "
              f"<span class='mut'>{_i18n.tr('stats.reset_hint')}</span></form></div>")
    return page(_i18n.tr('nav.stats'), body, "/stats")


@router.post("/stats/reset")
def stats_reset(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        STATS_FILE.unlink(missing_ok=True)
        audit("stats_reset")
    except OSError as ex:
        audit("stats_reset_fail", str(ex)[:100])
    return RedirectResponse("/stats?ok=1", 303)
