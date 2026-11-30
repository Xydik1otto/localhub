#!/usr/bin/env python3
"""LocalHub v2 — вбудований uptime-моніторинг сервісів (Uptime Kuma-style):
http/tcp/docker-монітори, фон-цикл 30с, історія JSONL, спарклайни, алерти."""
import json, re, secrets, socket, threading, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from common import (DATA, HOST_IP, audit, e, get_services, head, page,
                    run_cmd, session_ok, set_ip, tcp_up)

import i18n as _i18n

router = APIRouter()

# ---------- i18n: ключі модуля uptime (реєстрація на рівні імпорту) ----------
_i18n.register("uptime", {
    "sub": {"uk": "Статус домашніх сервісів: http / tcp / docker, історія та сповіщення",
            "en": "Status of home services: http / tcp / docker, history and alerts",
            "zh": "家庭服务状态：http / tcp / docker、历史记录与通知",
            "hi": "घरेलू सेवाओं की स्थिति: http / tcp / docker, इतिहास और अलर्ट",
            "es": "Estado de los servicios domésticos: http / tcp / docker, historial y alertas",
            "fr": "État des services domestiques : http / tcp / docker, historique et alertes",
            "ar": "حالة خدمات المنزل: http / tcp / docker، السجل والتنبيهات",
            "pt": "Estado dos serviços de casa: http / tcp / docker, histórico e alertas",
            "de": "Status der Heimdienste: http / tcp / docker, Verlauf und Benachrichtigungen",
            "ja": "ホームサービスの状態：http / tcp / docker、履歴と通知"},
    "check_now": {"uk": "Перевірити все зараз", "en": "Check all now", "zh": "立即检查全部",
                  "hi": "सभी को अभी जाँचें", "es": "Comprobar todo ahora",
                  "fr": "Tout vérifier maintenant", "ar": "فحص الكل الآن",
                  "pt": "Verificar tudo agora", "de": "Alle jetzt prüfen", "ja": "すべて今すぐ確認"},
    "check_started": {"uk": "Перевірку запущено, стан оновиться",
                      "en": "Check started, the status will refresh",
                      "zh": "检查已启动，状态即将更新",
                      "hi": "जाँच शुरू हुई, स्थिति अपडेट होगी",
                      "es": "Comprobación iniciada, el estado se actualizará",
                      "fr": "Vérification lancée, l'état va se mettre à jour",
                      "ar": "بدأ الفحص، وستُحدَّث الحالة",
                      "pt": "Verificação iniciada, o estado será atualizado",
                      "de": "Prüfung gestartet, der Status wird aktualisiert",
                      "ja": "チェック開始、状態はまもなく更新されます"},
    "mons_h2": {"uk": "Монітори ({n})", "en": "Monitors ({n})", "zh": "监控项（{n}）",
                "hi": "मॉनिटर ({n})", "es": "Monitores ({n})", "fr": "Moniteurs ({n})",
                "ar": "المراقِبات ({n})", "pt": "Monitores ({n})", "de": "Monitore ({n})",
                "ja": "モニター（{n}）"},
    "trans_h2": {"uk": "Останні переходи up/down", "en": "Recent up/down transitions",
                 "zh": "最近的 up/down 切换", "hi": "हाल के up/down बदलाव",
                 "es": "Últimas transiciones up/down", "fr": "Dernières bascules up/down",
                 "ar": "أحدث انتقالات up/down", "pt": "Últimas transições up/down",
                 "de": "Letzte Up/Down-Wechsel", "ja": "最近のup/down遷移"},
    "th_time": {"uk": "Час", "en": "Time", "zh": "时间", "hi": "समय", "es": "Hora",
                "fr": "Heure", "ar": "الوقت", "pt": "Hora", "de": "Zeit", "ja": "時刻"},
    "th_monitor": {"uk": "Монітор", "en": "Monitor", "zh": "监控项", "hi": "मॉनिटर",
                   "es": "Monitor", "fr": "Moniteur", "ar": "المراقِب", "pt": "Monitor",
                   "de": "Monitor", "ja": "モニター"},
    "th_event": {"uk": "Подія", "en": "Event", "zh": "事件", "hi": "घटना", "es": "Evento",
                 "fr": "Événement", "ar": "الحدث", "pt": "Evento", "de": "Ereignis",
                 "ja": "イベント"},
    "add_h2": {"uk": "Додати монітор", "en": "Add a monitor", "zh": "添加监控项",
               "hi": "मॉनिटर जोड़ें", "es": "Añadir monitor", "fr": "Ajouter un moniteur",
               "ar": "إضافة مراقِب", "pt": "Adicionar monitor", "de": "Monitor hinzufügen",
               "ja": "モニターを追加"},
    "ph_name": {"uk": "Назва (напр. Jellyfin)", "en": "Name (e.g. Jellyfin)",
                "zh": "名称（如 Jellyfin）", "hi": "नाम (जैसे Jellyfin)",
                "es": "Nombre (p. ej. Jellyfin)", "fr": "Nom (p. ex. Jellyfin)",
                "ar": "الاسم (مثل Jellyfin)", "pt": "Nome (ex.: Jellyfin)",
                "de": "Name (z. B. Jellyfin)", "ja": "名前（例：Jellyfin）"},
    "ph_target": {"uk": "http://… або host:port або імʼя контейнера",
                  "en": "http://… or host:port or container name",
                  "zh": "http://… 或 host:port 或容器名",
                  "hi": "http://… या host:port या कंटेनर नाम",
                  "es": "http://… o host:port o nombre del contenedor",
                  "fr": "http://… ou hôte:port ou nom du conteneur",
                  "ar": "http://… أو مضيف:منفذ أو اسم الحاوية",
                  "pt": "http://… ou host:port ou nome do contentor",
                  "de": "http://… oder Host:Port oder Containername",
                  "ja": "http://… または host:port またはコンテナ名"},
    "empty": {"uk": "Моніторів ще немає — додайте перший нижче.",
              "en": "No monitors yet — add the first one below.",
              "zh": "还没有监控项——请在下方添加第一个。",
              "hi": "अभी कोई मॉनिटर नहीं — पहला नीचे जोड़ें।",
              "es": "Aún no hay monitores — añade el primero abajo.",
              "fr": "Aucun moniteur pour l'instant — ajoutez le premier ci-dessous.",
              "ar": "لا توجد مراقِبات بعد — أضِف الأول أدناه.",
              "pt": "Ainda não há monitores — adicione o primeiro abaixo.",
              "de": "Noch keine Monitore — füge den ersten unten hinzu.",
              "ja": "モニターはまだありません — 下で最初の1つを追加してください。"},
    "ev_up": {"uk": "знову в мережі (up)", "en": "back online (up)", "zh": "重新上线（up）",
              "hi": "फिर ऑनलाइन (up)", "es": "de nuevo en línea (up)",
              "fr": "de nouveau en ligne (up)", "ar": "عاد للعمل (up)",
              "pt": "de novo online (up)", "de": "wieder online (up)", "ja": "再びオンライン（up）"},
    "ev_down": {"uk": "став недоступним (down)", "en": "became unreachable (down)",
                "zh": "变为不可达（down）", "hi": "अनुपलब्ध हो गया (down)",
                "es": "pasó a no disponible (down)", "fr": "est devenu inaccessible (down)",
                "ar": "أصبح غير متاح (down)", "pt": "ficou inacessível (down)",
                "de": "nicht mehr erreichbar (down)", "ja": "到達不能になりました（down）"},
    "no_transitions": {"uk": "переходів ще не було", "en": "no transitions yet",
                       "zh": "还没有切换记录", "hi": "अभी कोई बदलाव नहीं हुआ",
                       "es": "aún no ha habido transiciones", "fr": "aucune bascule pour l'instant",
                       "ar": "لا انتقالات بعد", "pt": "ainda não houve transições",
                       "de": "noch keine Wechsel", "ja": "まだ遷移はありません"},
    "no_transitions_short": {"uk": "переходів не було", "en": "no transitions",
                             "zh": "没有切换记录", "hi": "कोई बदलाव नहीं हुआ",
                             "es": "no hubo transiciones", "fr": "aucune bascule",
                             "ar": "لا انتقالات", "pt": "não houve transições",
                             "de": "keine Wechsel", "ja": "遷移はありません"},
    "history_empty": {"uk": "історія порожня", "en": "history is empty", "zh": "历史为空",
                      "hi": "इतिहास खाली है", "es": "el historial está vacío",
                      "fr": "l'historique est vide", "ar": "السجل فارغ",
                      "pt": "o histórico está vazio", "de": "Verlauf ist leer",
                      "ja": "履歴は空です"},
    "no_data": {"uk": "немає даних", "en": "no data", "zh": "无数据", "hi": "कोई डेटा नहीं",
                "es": "sin datos", "fr": "aucune donnée", "ar": "لا بيانات", "pt": "sem dados",
                "de": "keine Daten", "ja": "データなし"},
    "no_data_24h": {"uk": "немає даних за 24 год", "en": "no data for 24 h",
                    "zh": "24 小时内无数据", "hi": "24 घंटे का कोई डेटा नहीं",
                    "es": "sin datos en 24 h", "fr": "aucune donnée sur 24 h",
                    "ar": "لا بيانات خلال 24 ساعة", "pt": "sem dados nas últimas 24 h",
                    "de": "keine Daten für 24 Std.", "ja": "24時間のデータなし"},
    "uptime_24h": {"uk": "Аптайм 24 год", "en": "Uptime 24 h", "zh": "24 小时在线率",
                   "hi": "24 घंटे का अपटाइम", "es": "Disponibilidad 24 h",
                   "fr": "Disponibilité 24 h", "ar": "وقت التشغيل 24 ساعة",
                   "pt": "Uptime 24 h", "de": "Uptime 24 Std.", "ja": "稼働率 24時間"},
    "last_check": {"uk": "Остання перевірка", "en": "Last check", "zh": "上次检查",
                   "hi": "अंतिम जाँच", "es": "Última comprobación",
                   "fr": "Dernière vérification", "ar": "آخر فحص",
                   "pt": "Última verificação", "de": "Letzte Prüfung", "ja": "最終チェック"},
    "disabled_short": {"uk": "викл", "en": "off", "zh": "停用", "hi": "बंद", "es": "apag.",
                       "fr": "désact.", "ar": "متوقف", "pt": "desat.", "de": "aus",
                       "ja": "停止"},
    "when_tpl": {"uk": "{ts} ({dur} тому)", "en": "{ts} ({dur} ago)",
                 "zh": "{ts}（{dur}前）", "hi": "{ts} ({dur} पहले)",
                 "es": "{ts} (hace {dur})", "fr": "{ts} (il y a {dur})",
                 "ar": "{ts} ({dur} مضت)", "pt": "{ts} (há {dur})",
                 "de": "{ts} (vor {dur})", "ja": "{ts}（{dur}前）"},
    "confirm_delete": {"uk": "Видалити монітор «{name}»?", "en": "Delete monitor «{name}»?",
                       "zh": "删除监控项「{name}」？", "hi": "मॉनिटर «{name}» हटाएँ?",
                       "es": "¿Eliminar el monitor «{name}»?",
                       "fr": "Supprimer le moniteur « {name} » ?",
                       "ar": "حذف المراقِب «{name}»؟", "pt": "Eliminar o monitor «{name}»?",
                       "de": "Monitor «{name}» löschen?", "ja": "モニター「{name}」を削除しますか？"},
    "btn_delete": {"uk": "видалити", "en": "delete", "zh": "删除", "hi": "हटाएँ",
                   "es": "eliminar", "fr": "supprimer", "ar": "حذف", "pt": "eliminar",
                   "de": "löschen", "ja": "削除"},
    "monitor_tpl": {"uk": "Монітор: {name}", "en": "Monitor: {name}", "zh": "监控项：{name}",
                    "hi": "मॉनिटर: {name}", "es": "Monitor: {name}",
                    "fr": "Moniteur : {name}", "ar": "المراقِب: {name}",
                    "pt": "Monitor: {name}", "de": "Monitor: {name}", "ja": "モニター：{name}"},
    "detail_sub_tpl": {"uk": "{type} · {target} · інтервал {interval} с · аптайм 24 год: {pct}",
                       "en": "{type} · {target} · interval {interval} s · 24 h uptime: {pct}",
                       "zh": "{type} · {target} · 间隔 {interval} 秒 · 24 小时在线率：{pct}",
                       "hi": "{type} · {target} · अंतराल {interval} से · 24 घंटे का अपटाइम: {pct}",
                       "es": "{type} · {target} · intervalo {interval} s · disponibilidad 24 h: {pct}",
                       "fr": "{type} · {target} · intervalle {interval} s · disponibilité 24 h : {pct}",
                       "ar": "{type} · {target} · الفاصل {interval} ث · وقت التشغيل 24 ساعة: {pct}",
                       "pt": "{type} · {target} · intervalo {interval} s · uptime 24 h: {pct}",
                       "de": "{type} · {target} · Intervall {interval} Sek. · Uptime 24 Std.: {pct}",
                       "ja": "{type} · {target} · 間隔 {interval} 秒 · 稼働率 24時間：{pct}"},
    "detail_avg_tpl": {"uk": " · середній час відповіді: {avg} ms",
                       "en": " · average response time: {avg} ms",
                       "zh": " · 平均响应时间：{avg} ms",
                       "hi": " · औसत प्रतिक्रिया समय: {avg} ms",
                       "es": " · tiempo de respuesta medio: {avg} ms",
                       "fr": " · temps de réponse moyen : {avg} ms",
                       "ar": " · متوسط زمن الاستجابة: {avg} ms",
                       "pt": " · tempo médio de resposta: {avg} ms",
                       "de": " · mittlere Antwortzeit: {avg} ms",
                       "ja": " · 平均応答時間：{avg} ms"},
    "back_to_list": {"uk": "до списку моніторів", "en": "back to the monitor list",
                     "zh": "返回监控项列表", "hi": "मॉनिटर सूची पर वापस",
                     "es": "volver a la lista de monitores",
                     "fr": "retour à la liste des moniteurs",
                     "ar": "العودة إلى قائمة المراقِبات", "pt": "voltar à lista de monitores",
                     "de": "zurück zur Monitorliste", "ja": "モニター一覧に戻る"},
    "ms_h2": {"uk": "Час відповіді (останні {n} точок)",
              "en": "Response time (last {n} points)", "zh": "响应时间（最近 {n} 个点）",
              "hi": "प्रतिक्रिया समय (अंतिम {n} बिंदु)",
              "es": "Tiempo de respuesta (últimos {n} puntos)",
              "fr": "Temps de réponse ({n} derniers points)",
              "ar": "زمن الاستجابة (آخر {n} نقطة)",
              "pt": "Tempo de resposta (últimos {n} pontos)",
              "de": "Antwortzeit (letzte {n} Punkte)", "ja": "応答時間（最新 {n} 点）"},
    "events_h2": {"uk": "Події", "en": "Events", "zh": "事件", "hi": "घटनाएँ",
                  "es": "Eventos", "fr": "Événements", "ar": "الأحداث", "pt": "Eventos",
                  "de": "Ereignisse", "ja": "イベント"},
    "th_transition": {"uk": "Переход", "en": "Change", "zh": "切换", "hi": "बदलाव",
                      "es": "Cambio", "fr": "Bascule", "ar": "الانتقال", "pt": "Mudança",
                      "de": "Wechsel", "ja": "遷移"},
    "history_h2": {"uk": "Історія ({n} точок)", "en": "History ({n} points)",
                   "zh": "历史（{n} 个点）", "hi": "इतिहास ({n} बिंदु)",
                   "es": "Historial ({n} puntos)", "fr": "Historique ({n} points)",
                   "ar": "السجل ({n} نقطة)", "pt": "Histórico ({n} pontos)",
                   "de": "Verlauf ({n} Punkte)", "ja": "履歴（{n} 点）"},
    "th_ms": {"uk": "Час відповіді", "en": "Response time", "zh": "响应时间",
              "hi": "प्रतिक्रिया समय", "es": "Tiempo de respuesta",
              "fr": "Temps de réponse", "ar": "زمن الاستجابة", "pt": "Tempo de resposta",
              "de": "Antwortzeit", "ja": "応答時間"},
    "note_checked": {"uk": "Перевірку всіх моніторів виконано", "en": "All monitors checked",
                     "zh": "已检查所有监控项", "hi": "सभी मॉनिटर जाँचे गए",
                     "es": "Se comprobaron todos los monitores",
                     "fr": "Tous les moniteurs ont été vérifiés",
                     "ar": "تم فحص جميع المراقِبات", "pt": "Todos os monitores verificados",
                     "de": "Alle Monitore geprüft", "ja": "すべてのモニターを確認しました"},
    "note_added": {"uk": "Монітор додано", "en": "Monitor added", "zh": "监控项已添加",
                   "hi": "मॉनिटर जोड़ा गया", "es": "Monitor añadido", "fr": "Moniteur ajouté",
                   "ar": "تمت إضافة المراقِب", "pt": "Monitor adicionado",
                   "de": "Monitor hinzugefügt", "ja": "モニターを追加しました"},
    "note_toggled": {"uk": "Статус монітора змінено", "en": "Monitor status changed",
                     "zh": "监控项状态已更改", "hi": "मॉनिटर स्थिति बदली गई",
                     "es": "Estado del monitor cambiado", "fr": "Statut du moniteur modifié",
                     "ar": "تم تغيير حالة المراقِب", "pt": "Estado do monitor alterado",
                     "de": "Monitorstatus geändert", "ja": "モニターの状態を変更しました"},
    "note_deleted": {"uk": "Монітор видалено", "en": "Monitor deleted", "zh": "监控项已删除",
                     "hi": "मॉनिटर हटाया गया", "es": "Monitor eliminado",
                     "fr": "Moniteur supprimé", "ar": "تم حذف المراقِب",
                     "pt": "Monitor eliminado", "de": "Monitor gelöscht",
                     "ja": "モニターを削除しました"},
    "note_err_add": {"uk": "Невірні дані форми", "en": "Invalid form data",
                     "zh": "表单数据无效", "hi": "फ़ॉर्म डेटा अमान्य",
                     "es": "Datos del formulario no válidos",
                     "fr": "Données du formulaire invalides",
                     "ar": "بيانات النموذج غير صالحة", "pt": "Dados do formulário inválidos",
                     "de": "Ungültige Formulardaten", "ja": "フォームデータが無効です"},
    "note_err_notfound": {"uk": "Монітор не знайдено", "en": "Monitor not found",
                          "zh": "未找到监控项", "hi": "मॉनिटर नहीं मिला",
                          "es": "Monitor no encontrado", "fr": "Moniteur introuvable",
                          "ar": "المراقِب غير موجود", "pt": "Monitor não encontrado",
                          "de": "Monitor nicht gefunden", "ja": "モニターが見つかりません"},
    "spark_ms_empty": {"uk": "Поки недостатньо даних — перевірка йде кожні {sec} с.",
                       "en": "Not enough data yet — checks run every {sec} s.",
                       "zh": "数据还不够——每 {sec} 秒检查一次。",
                       "hi": "अभी पर्याप्त डेटा नहीं — जाँच हर {sec} सेकंड में होती है।",
                       "es": "Aún no hay suficientes datos — la comprobación va cada {sec} s.",
                       "fr": "Pas assez de données pour l'instant — la vérification a lieu toutes les {sec} s.",
                       "ar": "لا توجد بيانات كافية بعد — الفحص كل {sec} ثانية.",
                       "pt": "Ainda não há dados suficientes — a verificação ocorre a cada {sec} s.",
                       "de": "Noch nicht genug Daten — die Prüfung läuft alle {sec} Sek.",
                       "ja": "まだデータが足りません — {sec} 秒ごとにチェックしています。"},
    "ms_range_tpl": {"uk": "{t0_s} -> {t1_s} · сер {avg} ms",
                     "en": "{t0_s} -> {t1_s} · avg {avg} ms",
                     "zh": "{t0_s} -> {t1_s} · 平均 {avg} ms",
                     "hi": "{t0_s} -> {t1_s} · औसत {avg} ms",
                     "es": "{t0_s} -> {t1_s} · media {avg} ms",
                     "fr": "{t0_s} -> {t1_s} · moy. {avg} ms",
                     "ar": "{t0_s} -> {t1_s} · متوسط {avg} ms",
                     "pt": "{t0_s} -> {t1_s} · média {avg} ms",
                     "de": "{t0_s} -> {t1_s} · Ø {avg} ms",
                     "ja": "{t0_s} -> {t1_s} · 平均 {avg} ms"},
    "unit_d": {"uk": "дн", "en": "d", "zh": "天", "hi": "दिन", "es": "d", "fr": "j",
               "ar": "يوم", "pt": "d", "de": "T", "ja": "日"},
    "alert_up_tpl": {"uk": "LocalHub: «{name}» знову в мережі ({target})",
                     "en": "LocalHub: «{name}» is back online ({target})",
                     "zh": "LocalHub：「{name}」重新上线（{target}）",
                     "hi": "LocalHub: «{name}» फिर ऑनलाइन है ({target})",
                     "es": "LocalHub: «{name}» volvió a estar en línea ({target})",
                     "fr": "LocalHub : « {name} » est de nouveau en ligne ({target})",
                     "ar": "LocalHub: «{name}» عاد للعمل ({target})",
                     "pt": "LocalHub: «{name}» voltou a estar online ({target})",
                     "de": "LocalHub: «{name}» ist wieder online ({target})",
                     "ja": "LocalHub：「{name}」が再びオンラインになりました（{target}）"},
    "alert_down_tpl": {"uk": "LocalHub: «{name}» НЕДОСТУПНИЙ ({target})",
                       "en": "LocalHub: «{name}» is DOWN ({target})",
                       "zh": "LocalHub：「{name}」不可用（{target}）",
                       "hi": "LocalHub: «{name}» अनुपलब्ध है ({target})",
                       "es": "LocalHub: «{name}» NO DISPONIBLE ({target})",
                       "fr": "LocalHub : « {name} » INDISPONIBLE ({target})",
                       "ar": "LocalHub: «{name}» غير متاح ({target})",
                       "pt": "LocalHub: «{name}» INDISPONÍVEL ({target})",
                       "de": "LocalHub: «{name}» NICHT ERREICHBAR ({target})",
                       "ja": "LocalHub：「{name}」がダウンしています（{target}）"},
    "ntfy_up": {"uk": "відновлено", "en": "recovered", "zh": "已恢复", "hi": "पुनर्प्राप्त",
                "es": "restablecido", "fr": "rétabli", "ar": "تم الاستعادة",
                "pt": "restaurado", "de": "wiederhergestellt", "ja": "復旧"},
    "ntfy_down": {"uk": "СЕРВІС ВПАВ", "en": "SERVICE DOWN", "zh": "服务宕机",
                  "hi": "सेवा डाउन", "es": "SERVICIO CAÍDO", "fr": "SERVICE HORS LIGNE",
                  "ar": "الخدمة متوقفة", "pt": "SERVIÇO FORA DO AR",
                  "de": "DIENST AUSGEFALLEN", "ja": "サービスダウン"},
})

MONITORS_FILE = DATA / "uptime_monitors.json"
HISTORY_FILE = DATA / "uptime_history.jsonl"
ALERT_STATE_FILE = DATA / "uptime_alert_state.json"

HISTORY_MAX = 20000
LOOP_SEC = 30
HTTP_TIMEOUT = 5
DEDUP_SEC = 30 * 60          # сповіщення про монітор не частіше ніж раз на 30 хв
WINDOW_24H = 24 * 3600
INTERVALS = (30, 60, 300)
TYPES = ("http", "tcp", "docker")
NAME_RE = re.compile(r"^.{1,60}$", re.S)
DOCKER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$")

_LOCK = threading.Lock()     # монітори-файл + стан алертів
_HLOCK = threading.Lock()    # history-файл
_CHECKALL_LOCK = threading.Lock()  # single-flight для force-перевірки з кнопки

# ---------- дані ----------

def _mk_monitor(mid, name, mtype, target, interval=60, expected=200, enabled=True):
    return {"id": mid, "name": name, "type": mtype, "target": target,
            "interval_sec": interval, "enabled": bool(enabled),
            "expected_status": int(expected)}


def _default_monitors():
    out, used = [], set()
    nid = 1
    for s in get_services():
        name = str(s.get("name") or "").strip()
        if not name or name.lower() in used:
            continue
        used.add(name.lower())
        if s.get("url"):
            out.append(_mk_monitor(nid, name, "http", str(s["url"])))
        elif s.get("port"):
            out.append(_mk_monitor(nid, name, "tcp", str(s["port"])))
        else:
            continue
        nid += 1
    return out


def load_monitors():
    try:
        lst = json.loads(MONITORS_FILE.read_text())
        assert isinstance(lst, list)
    except Exception:
        lst = _default_monitors()
        _save_monitors(lst)
    out = []
    for m in lst:
        if not isinstance(m, dict) or "id" not in m:
            continue
        m.setdefault("name", "монітор")
        m.setdefault("type", "http")
        m.setdefault("target", "")
        m.setdefault("interval_sec", 60)
        m.setdefault("enabled", True)
        m.setdefault("expected_status", 200)
        if m["interval_sec"] not in INTERVALS:
            m["interval_sec"] = 60
        if m["type"] not in TYPES:
            m["type"] = "http"
        out.append(m)
    return out


def _save_monitors(lst):
    MONITORS_FILE.write_text(json.dumps(lst, ensure_ascii=False, indent=1))


def _next_id(lst):
    return max([m["id"] for m in lst if isinstance(m.get("id"), int)], default=0) + 1


def load_alert_state():
    try:
        d = json.loads(ALERT_STATE_FILE.read_text())
    except Exception:
        d = {}
    d.setdefault("prev", {})   # id -> bool (остання відома status для детекції переходу)
    d.setdefault("sent", {})   # id -> epoch останнього сповіщення
    return d


def save_alert_state(d):
    ALERT_STATE_FILE.write_text(json.dumps(d))


# ---------- перевірки ----------

def check_http(url, expected=200):
    t0 = time.monotonic()
    try:
        req = _Req(url, headers={"User-Agent": "LocalHub-uptime/1.0"})
        with _urlopen(req, timeout=HTTP_TIMEOUT) as r:
            r.read(16)
            ms = int((time.monotonic() - t0) * 1000)
            ok = getattr(r, "status", 0) == expected
            return ok, ms, "" if ok else f"HTTP {getattr(r, 'status', '?')} != {expected}"
    except Exception as ex:
        return False, int((time.monotonic() - t0) * 1000), str(ex)[:120]


def check_tcp(target):
    t0 = time.monotonic()
    try:
        if ":" in target:
            host, port = target.rsplit(":", 1)
            port = int(port)
        else:
            host, port = None, int(target)
    except ValueError:
        return False, 0, f"невірний формат host:port: {target[:80]}"
    ok = tcp_up(port, host or None)
    ms = int((time.monotonic() - t0) * 1000)
    return ok, ms, "" if ok else f"порт {port} не відповідає"


def check_docker(name):
    t0 = time.monotonic()
    out = run_cmd(["docker", "inspect", "--format", "{{.State.Status}}", name], timeout=10).strip()
    ms = int((time.monotonic() - t0) * 1000)
    ok = out == "running"
    return ok, ms, "" if ok else (out or "docker inspect: порожня відповідь")


def check_one(m):
    if m["type"] == "http":
        return check_http(m["target"], m.get("expected_status", 200))
    if m["type"] == "tcp":
        return check_tcp(m["target"])
    return check_docker(m["target"])


# ---------- алерти ----------

def _maybe_alert(m, ok):
    """Повідомлення при переході up->down і down->up, дедуп 30 хв на монітор."""
    try:
        from app_alerts import load_alerts, send_all, active_targets
    except Exception:
        return
    try:
        cfg = load_alerts()
        if not cfg.get("enabled") or not active_targets(cfg):
            return
        mid = str(m["id"])
        now = time.time()
        with _LOCK:
            st = load_alert_state()
            if now - float(st["sent"].get(mid, 0)) < DEDUP_SEC:
                return
            st["sent"][mid] = now       # слот резервуємо до відправки
            save_alert_state(st)
        if ok:
            text = _i18n.tr("uptime.alert_up_tpl").format(name=m['name'], target=m['target'])
        else:
            text = _i18n.tr("uptime.alert_down_tpl").format(name=m['name'], target=m['target'])
        send_all(cfg, text)
        try:
            from app_notify import send_notify
            send_notify("LocalHub: " + (_i18n.tr("uptime.ntfy_up") if ok
                                        else _i18n.tr("uptime.ntfy_down")),
                        text)
        except Exception:
            pass
    except Exception:
        pass


# ---------- історія ----------

def _append_history(rec):
    with _HLOCK:
        with HISTORY_FILE.open("a") as f:
            f.write(json.dumps(rec) + "\n")
        try:
            lines = HISTORY_FILE.read_text().splitlines()
        except OSError:
            return
        if len(lines) > HISTORY_MAX:
            HISTORY_FILE.write_text("\n".join(lines[-HISTORY_MAX:]) + "\n")


def read_history(cutoff=0.0, mid=None):
    try:
        lines = HISTORY_FILE.read_text().splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            d = json.loads(ln)
        except Exception:
            continue
        if d.get("t", 0) < cutoff:
            continue
        if mid is not None and d.get("id") != mid:
            continue
        out.append(d)
    return out


# ---------- головний цикл ----------

def check_all(force=False):
    """Один цикл перевірок. Повертає [(monitor, ok, ms, err), ...]."""
    with _LOCK:
        st = load_alert_state()
        mons = [m for m in load_monitors() if m.get("enabled") or force]
        now = time.time()
        todo = [m for m in mons
                if force or now - float(st.get("last_run", {}).get(str(m["id"]), 0)) >= m["interval_sec"]]
    results = []
    for m in todo:
        ok, ms, err = check_one(m)          # мережеві перевірки поза блокуванням
        results.append((m, ok, ms, err))
    with _LOCK:
        st = load_alert_state()             # злиття з можливими паралельними змінами
        now = time.time()
        for m, ok, ms, err in results:
            mid = str(m["id"])
            st.setdefault("last_run", {})[mid] = now
            prev = st["prev"].get(mid)
            _append_history({"t": int(now), "id": m["id"], "ok": bool(ok),
                             "ms": int(ms), "err": str(err)[:120]})
            if prev is not None and bool(prev) != bool(ok):
                _maybe_alert(m, ok)
            st["prev"][mid] = bool(ok)
        save_alert_state(st)
    return results


def _check_all_bg():
    """Force-перевірка всіх моніторів у daemon-потоці (single-flight).

    Синхронний виклик у хендлері блокував однопоточний сервер: http-монітор,
    що цілить саму панель, не отримував відповіді до HTTP_TIMEOUT і ставав
    хибним down. Перевірка йде у фоні, хендлер одразу редиректить назад.
    """
    if not _CHECKALL_LOCK.acquire(blocking=False):
        return                  # перевірка вже йде, другий запуск не потрібен
    try:
        results = check_all(force=True)
        up = sum(1 for _, ok, _, _ in results if ok)
        audit("uptime_check_now", f"{up}/{len(results)} up")
    except Exception:
        pass
    finally:
        _CHECKALL_LOCK.release()


def _loop():
    while True:
        try:
            check_all()
        except Exception:
            pass
        time.sleep(LOOP_SEC)


_t = threading.Thread(target=_loop, daemon=True, name="uptime-monitor")
_t.start()


# ---------- аналітика ----------

def _series(recs):
    """Хронологічний список (t, ok) для одного монітора."""
    return sorted((r["t"], bool(r.get("ok"))) for r in recs)


def transitions(recs, mons_by_id):
    """Останні переходи up<->down по всіх моніторах, новіші спочатку."""
    by_mid = {}
    for r in recs:
        by_mid.setdefault(str(r.get("id")), []).append(r)
    evs = []
    for mid, lst in by_mid.items():
        m = mons_by_id.get(mid)
        if not m:
            continue
        prev = None
        for t, ok in _series(lst):
            if prev is not None and prev != ok:
                evs.append((t, m["name"], ok))
            prev = ok
    evs.sort(key=lambda x: x[0])
    return evs[-50:][::-1]


def uptime_pct(recs):
    if not recs:
        return None
    ok = sum(1 for r in recs if r.get("ok"))
    return ok / len(recs) * 100


def _spark_uptime(recs, W=200, H=40):
    """Міні-спарклайн аптайм-% за 24 год (24 годинні бакети)."""
    now = time.time()
    t0 = now - WINDOW_24H
    buckets = [None] * 24
    for r in recs:
        if r["t"] < t0:
            continue
        b = min(int((r["t"] - t0) / 3600), 23)
        if buckets[b] is None:
            buckets[b] = [0, 0]
        buckets[b][0] += 1
        if r.get("ok"):
            buckets[b][1] += 1
    pts = []
    for i, b in enumerate(buckets):
        if not b:
            continue
        pts.append(((i + 0.5) / 24 * (W - 8) + 4, H - 5 - b[1] / b[0] * (H - 10)))
    if len(pts) < 2:
        return (f"<span class='mut' style='font-size:11px'>"
                f"{_i18n.tr('uptime.no_data_24h')}</span>")
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    return (f"<svg viewBox='0 0 {W} {H}' style='width:100%;height:{H}px;display:block'>"
            f"<rect width='{W}' height='{H}' fill='#12151c'/>"
            f"<line x1='4' y1='{H - 5}' x2='{W - 4}' y2='{H - 5}' stroke='#262c38'/>"
            f"<polyline points='{poly}' fill='none' stroke='#3fb950' stroke-width='2' "
            f"stroke-linejoin='round'/></svg>")


def _spark_ms(recs, W=720, H=120):
    """Спарклайн часу відповіді (ms) по точках, як _sparkline в app_stats."""
    pts = sorted((r["t"], int(r["ms"])) for r in recs if r.get("ok"))
    if len(pts) < 2:
        return (f"<p class='mut'>"
                f"{_i18n.tr('uptime.spark_ms_empty').format(sec=LOOP_SEC)}</p>")
    W2, H2, PAD = W, H, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    mx = max(v for _, v in pts) or 1

    def xy(t, v):
        return PAD + (t - t0) / span * (W2 - 2 * PAD), H2 - PAD - v / mx * (H2 - 2 * PAD)

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    lx, ly = xy(*pts[-1])
    t0_s = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_s = datetime.fromtimestamp(t1).strftime("%H:%M")
    avg = sum(v for _, v in pts) // len(pts)
    return f"""
<svg viewBox='0 0 {W2} {H2}' style='width:100%;max-width:{W2}px;height:auto;display:block' role='img'>
  <rect x='0' y='0' width='{W2}' height='{H2}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H2 - PAD}' x2='{W2 - PAD}' y2='{H2 - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H2 - PAD}' stroke='#262c38'/>
  <polyline points='{poly}' fill='none' stroke='#5b8cff' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{lx:.1f}' cy='{ly:.1f}' r='3.5' fill='#5b8cff'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>{mx} ms</text>
  <text x='{PAD + 4}' y='{H2 - PAD - 4}' fill='#8b94a6' font-size='11'>0 ms</text>
  <text x='{W2 - PAD}' y='{PAD + 12}' text-anchor='end' fill='#8b94a6' font-size='11'>
    {_i18n.tr('uptime.ms_range_tpl').format(t0_s=t0_s, t1_s=t1_s, avg=avg)}</text>
</svg>"""


def _fmt_ts(t):
    return datetime.fromtimestamp(t).strftime("%d.%m %H:%M:%S")


def _fmt_dur(sec):
    sec = int(sec)
    if sec < 90: return f"{sec} {_i18n.tr('time.sec')}"
    if sec < 5400: return f"{sec // 60} {_i18n.tr('time.m')}"
    if sec < 172800: return (f"{sec // 3600} {_i18n.tr('time.h')} "
                             f"{sec % 3600 // 60} {_i18n.tr('time.m')}")
    return (f"{sec // 86400} {_i18n.tr('uptime.unit_d')} "
            f"{sec % 86400 // 3600} {_i18n.tr('time.h')}")


# ---------- сторінки ----------

# коди flash -> ключі tr (текст береться мовою користувача під час рендера)
_NOTE_OK = {"started": "uptime.check_started", "checked": "uptime.note_checked",
            "added": "uptime.note_added",
            "toggled": "uptime.note_toggled", "deleted": "uptime.note_deleted"}
_NOTE_ERR = {"add": "uptime.note_err_add", "notfound": "uptime.note_err_notfound"}

# wrap-правила карток моніторів: без них довгий err-статус при font_scale 1.25
# і 4 картках у ряд виходить за межі картки (kv-рядки не переносяться, кнопки
# «пливуть» по висоті). Скоуп id=upgrid — спільний CSS у common.py не чіпаємо.
_UP_CARD_CSS = ("<style>"
                "#upgrid .card{display:flex;flex-direction:column;min-width:0}"
                "#upgrid .kv{flex-wrap:wrap}"
                "#upgrid .kv span:last-child{min-width:0;overflow-wrap:anywhere;text-align:end}"
                "#upgrid .upbtns{margin-top:auto;padding-top:8px}"
                "</style>")


def _note(ok="", err=""):
    if ok:
        return f"<div class='top-note ok'>{e(_i18n.tr(_NOTE_OK.get(ok.split(':', 1)[0], ok)))}</div>"
    if err:
        return f"<div class='top-note err'>{e(_i18n.tr(_NOTE_ERR.get(err, err)))}</div>"
    return ""


@router.get("/uptime")
def uptime_page(req: Request, ok: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    mons = load_monitors()
    by_id = {str(m["id"]): m for m in mons}
    recs = read_history(cutoff=time.time() - WINDOW_24H)
    by_mid = {}
    for r in recs:
        by_mid.setdefault(str(r.get("id")), []).append(r)
    evs = transitions(recs, by_id)

    cards = ""
    for m in mons:
        mid = str(m["id"])
        h = by_mid.get(mid, [])
        pct = uptime_pct(h)
        last = max(h, key=lambda r: r["t"]) if h else None
        dot = "up" if (last and last.get("ok")) else "down"
        if not last:
            dot = "down"
            status = f"<span class='mut'>{_i18n.tr('uptime.no_data')}</span>"
        else:
            status = (f"<span class='ok'>up · {last['ms']} ms</span>" if last.get("ok")
                      else f"<span class='err'>down · {e(str(last.get('err'))[:40])}</span>")
        when = (_i18n.tr("uptime.when_tpl").format(ts=_fmt_ts(last["t"]),
                                                   dur=_fmt_dur(time.time() - last["t"]))
                if last else "—")
        pct_s = f"{pct:.1f} %" if pct is not None else "—"
        en = ("" if m.get("enabled")
              else f" <span class='badge warn'>{_i18n.tr('uptime.disabled_short')}</span>")
        # текст підтвердження формуємо окремо: e() один раз навколо всього (імені теж)
        cfd = e(_i18n.tr("uptime.confirm_delete").format(name=m['name']))
        cards += f"""
<div class='card' style='display:flex;flex-direction:column;min-width:0'>
  <div style='display:flex;justify-content:space-between;align-items:center;gap:8px'>
    <b><span class='dot {dot}'></span>{e(m['name'])}</b>
    <span class='badge'>{e(m['type'])}{en}</span>
  </div>
  <div class='mut' style='font-size:12px;word-break:break-all'>{e(m['target'])}</div>
  <div class='kv'><span>{_i18n.tr('ui.status')}</span><span>{status}</span></div>
  <div class='kv'><span>{_i18n.tr('uptime.uptime_24h')}</span><span>{pct_s}</span></div>
  <div class='kv'><span>{_i18n.tr('uptime.last_check')}</span><span>{e(when)}</span></div>
  {_spark_uptime(h)}
  <div style='margin-top:8px;display:flex;gap:6px;flex-wrap:wrap'>
    <a class='badge' href='/uptime/detail?id={m['id']}'>{_i18n.tr('ui.details')}</a>
    <form class='inline' method='post' action='/uptime/toggle'>
      <input type='hidden' name='id' value='{m['id']}'>
      <button class='gray' type='submit'>{_i18n.tr('ui.on') if not m.get('enabled') else _i18n.tr('ui.off')}</button></form>
    <form class='inline' method='post' action='/uptime/delete'
          onsubmit="return confirm('{cfd}')">
      <input type='hidden' name='id' value='{m['id']}'>
      <button class='danger' type='submit'>{_i18n.tr('uptime.btn_delete')}</button></form>
  </div>
</div>"""
    if not cards:
        cards = f"<p class='mut'>{_i18n.tr('uptime.empty')}</p>"

    ev_up_lbl = f"<span class=ok>{_i18n.tr('uptime.ev_up')}</span>"
    ev_down_lbl = f"<span class=err>{_i18n.tr('uptime.ev_down')}</span>"
    ev_rows = "".join(
        f"<tr><td>{e(_fmt_ts(t))}</td><td>{e(name)}</td>"
        f"<td>{ev_up_lbl if ok is True else ev_down_lbl}</td></tr>"
        for t, name, ok in evs
    ) or f"<tr><td colspan='3' class='mut'>{_i18n.tr('uptime.no_transitions')}</td></tr>"

    iv_opts = "".join(f"<option value='{s}'>{s} {_i18n.tr('time.sec')}</option>" for s in INTERVALS)
    tp_opts = "".join(f"<option value='{t}'>{t}</option>" for t in TYPES)
    body = head(_i18n.tr("nav.uptime"), _i18n.tr("uptime.sub")) + _note(ok=ok, err=err) + f"""
<div class='row' style='margin:12px 0'>
  <form class='inline' method='post' action='/uptime/check-now'>
    <button type='submit'>{_i18n.tr('uptime.check_now')}</button></form>
</div>
<h2>{_i18n.tr('uptime.mons_h2').format(n=len(mons))}</h2>
<div class='grid'>{cards}</div>
<h2>{_i18n.tr('uptime.trans_h2')}</h2>
<div class='card'><table>
<tr><th>{_i18n.tr('uptime.th_time')}</th><th>{_i18n.tr('uptime.th_monitor')}</th><th>{_i18n.tr('uptime.th_event')}</th></tr>
{ev_rows}
</table></div>
<h2>{_i18n.tr('uptime.add_h2')}</h2>
<div class='card'>
<form method='post' action='/uptime/add'>
  <div class='row'>
    <input name='name' placeholder='{e(_i18n.tr('uptime.ph_name'))}' required maxlength='60' style='flex:1;min-width:180px'>
    <select name='type'>{tp_opts}</select>
    <input name='target' placeholder='{e(_i18n.tr('uptime.ph_target'))}' required maxlength='300' style='flex:2;min-width:240px'>
    <select name='interval'>{iv_opts}</select>
    <button type='submit'>{_i18n.tr('ui.add')}</button>
  </div>
</form>
</div>"""
    return page(_i18n.tr("nav.uptime"), body, active="/uptime")


@router.get("/uptime/detail")
def uptime_detail(req: Request, id: int = 0):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    m = next((x for x in load_monitors() if x["id"] == id), None)
    if not m:
        return RedirectResponse("/uptime?err=notfound", 303)
    mid = m["id"]
    recs = read_history(cutoff=time.time() - WINDOW_24H, mid=mid)
    pts = recs[-200:]
    pct = uptime_pct(recs)
    avg = (sum(r["ms"] for r in pts if r.get("ok")) // max(1, sum(1 for r in pts if r.get("ok")))
           ) if pts else None
    evs = transitions(recs, {str(mid): m})[::-1]

    rows = "".join(
        f"<tr><td>{e(_fmt_ts(r['t']))}</td>"
        f"<td>{'<span class=ok>up</span>' if r.get('ok') else '<span class=err>down</span>'}</td>"
        f"<td>{r['ms']} ms</td><td class='mut'>{e(str(r.get('err'))[:80])}</td></tr>"
        for r in reversed(pts)
    ) or f"<tr><td colspan='4' class='mut'>{_i18n.tr('uptime.history_empty')}</td></tr>"
    ev_rows = "".join(
        f"<tr><td>{e(_fmt_ts(t))}</td>"
        f"<td>{'<span class=ok>up</span>' if ok is True else '<span class=err>down</span>'}</td></tr>"
        for t, _, ok in evs
    ) or f"<tr><td colspan='2' class='mut'>{_i18n.tr('uptime.no_transitions_short')}</td></tr>"

    pct_s = f"{pct:.1f} %" if pct is not None else "—"
    sub = _i18n.tr("uptime.detail_sub_tpl").format(type=e(m['type']), target=e(m['target']),
                                                   interval=m['interval_sec'], pct=pct_s)
    if avg is not None:
        sub += _i18n.tr("uptime.detail_avg_tpl").format(avg=avg)
    body = head(_i18n.tr("uptime.monitor_tpl").format(name=e(m['name'])), sub) + f"""
<p><a href='/uptime'>{_i18n.tr('uptime.back_to_list')}</a></p>
<h2>{_i18n.tr('uptime.ms_h2').format(n=len(pts))}</h2>
<div class='card'>{_spark_ms(pts)}</div>
<h2>{_i18n.tr('uptime.events_h2')}</h2>
<div class='card'><table><tr><th>{_i18n.tr('uptime.th_time')}</th><th>{_i18n.tr('uptime.th_transition')}</th></tr>{ev_rows}</table></div>
<h2>{_i18n.tr('uptime.history_h2').format(n=len(pts))}</h2>
<div class='card' style='max-height:480px;overflow-y:auto'><table>
<tr><th>{_i18n.tr('uptime.th_time')}</th><th>{_i18n.tr('ui.status')}</th><th>{_i18n.tr('uptime.th_ms')}</th><th>{_i18n.tr('ui.error')}</th></tr>
{rows}
</table></div>"""
    return page(_i18n.tr("uptime.monitor_tpl").format(name=m['name']), body, active="/uptime")


# ---------- дії ----------

@router.post("/uptime/add")
async def uptime_add(req: Request, name: str = Form(""), type: str = Form(""),
                     target: str = Form(""), interval: int = Form(0)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name, type_, target = name.strip(), type.strip(), target.strip()
    valid = (bool(NAME_RE.match(name)) and type_ in TYPES and 0 < len(target) <= 300
             and interval in INTERVALS)
    if valid and type_ == "http" and not re.match(r"^https?://", target):
        valid = False
    if valid and type_ == "tcp":
        try:
            if ":" in target:
                int(target.rsplit(":", 1)[1])
            else:
                int(target)
        except ValueError:
            valid = False
    if valid and type_ == "docker" and not DOCKER_RE.match(target):
        valid = False
    if not valid:
        audit("uptime_add", "відхилено: невірні дані")
        return RedirectResponse("/uptime?err=add", 303)
    with _LOCK:
        lst = load_monitors()
        m = _mk_monitor(_next_id(lst), name, type_, target, interval=interval)
        lst.append(m)
        _save_monitors(lst)
    audit("uptime_add", f"{name} [{type_}] {target[:80]}")
    return RedirectResponse("/uptime?ok=added", 303)


@router.post("/uptime/delete")
async def uptime_delete(req: Request, id: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _LOCK:
        lst = load_monitors()
        m = next((x for x in lst if x["id"] == id), None)
        if not m:
            return RedirectResponse("/uptime?err=notfound", 303)
        lst = [x for x in lst if x["id"] != id]
        _save_monitors(lst)
    audit("uptime_delete", f"id={id} {m['name'][:40]}")
    return RedirectResponse("/uptime?ok=deleted", 303)


@router.post("/uptime/toggle")
async def uptime_toggle(req: Request, id: int = Form(-1)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _LOCK:
        lst = load_monitors()
        m = next((x for x in lst if x["id"] == id), None)
        if not m:
            return RedirectResponse("/uptime?err=notfound", 303)
        m["enabled"] = not m.get("enabled", True)
        _save_monitors(lst)
    audit("uptime_toggle", f"id={id} {m['name'][:40]} -> {m['enabled']}")
    return RedirectResponse("/uptime?ok=toggled", 303)


@router.post("/uptime/check-now")
async def uptime_check_now(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    # перевірка йде у фоні: синхронний виклик блокував однопоточний сервер,
    # self-запит монітора на панель чекав HTTP_TIMEOUT і давав хибний down
    threading.Thread(target=_check_all_bg, daemon=True,
                     name="uptime-check-now").start()
    return RedirectResponse("/uptime?ok=started", 303)
