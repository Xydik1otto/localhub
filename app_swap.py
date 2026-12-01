#!/usr/bin/env python3
"""LocalHub v2 — swap-маршрутизатор моделей за VRAM (llama-swap-style).

Автоматично вивантажує найменш нещодавно використані Ollama-моделі, коли
вільної VRAM не вистачає для цільової, і завантажує цільову. Журнал подій у
DATA/swap_log.jsonl. Опційний OpenAI-сумісний проксі на порті 11436, який
перед кожним запитом гарантує, що модель у пам'яті.
"""
import configparser, json, os, re, threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, FastAPI, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response, StreamingResponse

from common import (DATA, HOST_IP, OLLAMA, audit, e, fmt_size, gpu_info_cached,
                    head, ollama_api, ollama_models_cached, page, read_json_compat,
                    session_ok, set_ip, tcp_up, tcp_up_cached)

import i18n as _i18n

router = APIRouter()

# ---------- i18n: ключі модуля swap (реєстрація на рівні імпорту) ----------
_i18n.register("swap", {
    "bad_name": {"uk": "некоректне ім'я моделі", "en": "invalid model name",
                 "zh": "无效的模型名称", "hi": "अमान्य मॉडल नाम",
                 "es": "nombre de modelo no válido", "fr": "nom de modèle invalide",
                 "ar": "اسم نموذج غير صالح", "pt": "nome de modelo inválido",
                 "de": "ungültiger Modellname", "ja": "無効なモデル名"},
    "already_mem": {"uk": "{model} уже в памʼяті", "en": "{model} is already in memory",
                    "zh": "{model} 已在内存中", "hi": "{model} पहले से मेमोरी में है",
                    "es": "{model} ya está en memoria", "fr": "{model} est déjà en mémoire",
                    "ar": "{model} في الذاكرة بالفعل", "pt": "{model} já está em memória",
                    "de": "{model} ist bereits im Speicher", "ja": "{model} はすでにメモリにあります"},
    "why_free": {"uk": "звільнення VRAM для {model} (потрібно ~{need} МБ, вільно {free} МБ)",
                 "en": "freeing VRAM for {model} (~{need} MB needed, {free} MB free)",
                 "zh": "为 {model} 释放显存（需要约 {need} MB，可用 {free} MB）",
                 "hi": "{model} के लिए VRAM मुक्त कर रहे हैं (लगभग {need} MB चाहिए, {free} MB खाली)",
                 "es": "liberando VRAM para {model} (se necesitan ~{need} MB, libres {free} MB)",
                 "fr": "libération de VRAM pour {model} (~{need} Mo nécessaires, {free} Mo libres)",
                 "ar": "تحرير VRAM لـ {model} (مطلوب ~{need} م.ب، المتاح {free} م.ب)",
                 "pt": "liberando VRAM para {model} (~{need} MB necessários, {free} MB livres)",
                 "de": "VRAM-Freigabe für {model} (~{need} MB benötigt, {free} MB frei)",
                 "ja": "{model} のため VRAM を解放中（約 {need} MB 必要、空き {free} MB）"},
    "why_limit": {"uk": "ліміт max_loaded={max_loaded} перед завантаженням {model}",
                  "en": "max_loaded={max_loaded} limit before loading {model}",
                  "zh": "加载 {model} 前达到 max_loaded={max_loaded} 限制",
                  "hi": "{model} लोड करने से पहले max_loaded={max_loaded} सीमा",
                  "es": "límite max_loaded={max_loaded} antes de cargar {model}",
                  "fr": "limite max_loaded={max_loaded} avant le chargement de {model}",
                  "ar": "حد max_loaded={max_loaded} قبل تحميل {model}",
                  "pt": "limite max_loaded={max_loaded} antes de carregar {model}",
                  "de": "Limit max_loaded={max_loaded} vor dem Laden von {model}",
                  "ja": "{model} の読み込み前に max_loaded={max_loaded} の上限"},
    "act_unloaded": {"uk": "вивантажено {victim} ({why})", "en": "unloaded {victim} ({why})",
                     "zh": "已卸载 {victim}（{why}）", "hi": "{victim} अनलोड किया ({why})",
                     "es": "descargado {victim} ({why})", "fr": "déchargé {victim} ({why})",
                     "ar": "تم إفراغ {victim} ({why})", "pt": "descarregado {victim} ({why})",
                     "de": "{victim} entladen ({why})", "ja": "{victim} をアンロードしました（{why}）"},
    "act_unload_fail": {"uk": "не вдалося вивантажити {victim} — стоп",
                        "en": "failed to unload {victim} — stopping",
                        "zh": "无法卸载 {victim} —— 停止",
                        "hi": "{victim} को अनलोड नहीं कर सके — रुक गए",
                        "es": "no se pudo descargar {victim} — parando",
                        "fr": "impossible de décharger {victim} — arrêt",
                        "ar": "تعذّر إفراغ {victim} — توقف",
                        "pt": "não foi possível descarregar {victim} — parando",
                        "de": "{victim} konnte nicht entladen werden — Stopp",
                        "ja": "{victim} をアンロードできません —— 停止"},
    "act_iter_limit": {"uk": "досягнуто ліміту ітерацій вивантаження",
                       "en": "unload iteration limit reached",
                       "zh": "已达卸载迭代次数上限",
                       "hi": "अनलोड पुनरावृत्ति सीमा पहुँच गई",
                       "es": "se alcanzó el límite de iteraciones de descarga",
                       "fr": "limite d'itérations de déchargement atteinte",
                       "ar": "تم بلوغ حد تكرارات الإفراغ",
                       "pt": "limite de iterações de descarregamento atingido",
                       "de": "Limit der Entlade-Iterationen erreicht",
                       "ja": "アンロードの反復上限に達しました"},
    "no_vram": {"uk": "недостатньо VRAM: потрібно ~{need} МБ, вільно {free} МБ (pinned-моделі не вивантажуються)",
                "en": "not enough VRAM: ~{need} MB needed, {free} MB free (pinned models are not unloaded)",
                "zh": "显存不足：需要约 {need} MB，可用 {free} MB（固定模型不会被卸载）",
                "hi": "VRAM अपर्याप्त: लगभग {need} MB चाहिए, {free} MB खाली (पिन किए मॉडल अनलोड नहीं होते)",
                "es": "VRAM insuficiente: se necesitan ~{need} MB, libres {free} MB (los modelos fijados no se descargan)",
                "fr": "VRAM insuffisante : ~{need} Mo nécessaires, {free} Mo libres (les modèles épinglés ne sont pas déchargés)",
                "ar": "VRAM غير كافٍ: مطلوب ~{need} م.ب، المتاح {free} م.ب (النماذج المثبتة لا تُفرَّغ)",
                "pt": "VRAM insuficiente: ~{need} MB necessários, {free} MB livres (modelos fixados não são descarregados)",
                "de": "Zu wenig VRAM: ~{need} MB benötigt, {free} MB frei (angepinnte Modelle werden nicht entladen)",
                "ja": "VRAM 不足：約 {need} MB 必要、空き {free} MB（ピン留めモデルはアンロードされません）"},
    "act_ollama_silent": {"uk": "Ollama не відповіла на запит завантаження",
                          "en": "Ollama did not respond to the load request",
                          "zh": "Ollama 未响应加载请求",
                          "hi": "Ollama ने लोड अनुरोध का जवाब नहीं दिया",
                          "es": "Ollama no respondió a la solicitud de carga",
                          "fr": "Ollama n'a pas répondu à la demande de chargement",
                          "ar": "لم يستجب Ollama لطلب التحميل",
                          "pt": "Ollama não respondeu ao pedido de carregamento",
                          "de": "Ollama antwortete nicht auf die Ladeanfrage",
                          "ja": "Ollama が読み込み要求に応答しませんでした"},
    "ollama_no_answer": {"uk": "{model}: Ollama не відповіла", "en": "{model}: Ollama did not respond",
                         "zh": "{model}: Ollama 无响应", "hi": "{model}: Ollama ने जवाब नहीं दिया",
                         "es": "{model}: Ollama no respondió", "fr": "{model} : Ollama n'a pas répondu",
                         "ar": "{model}: لم يستجب Ollama", "pt": "{model}: Ollama não respondeu",
                         "de": "{model}: Ollama hat nicht geantwortet", "ja": "{model}: Ollama が応答しません"},
    "ollama_error": {"uk": "помилка Ollama: {err}", "en": "Ollama error: {err}",
                     "zh": "Ollama 错误：{err}", "hi": "Ollama त्रुटि: {err}",
                     "es": "error de Ollama: {err}", "fr": "erreur Ollama : {err}",
                     "ar": "خطأ Ollama: {err}", "pt": "erro do Ollama: {err}",
                     "de": "Ollama-Fehler: {err}", "ja": "Ollama エラー: {err}"},
    "act_loaded": {"uk": "завантажено {model} (keep_alive 30m)", "en": "loaded {model} (keep_alive 30m)",
                   "zh": "已加载 {model}（keep_alive 30m）", "hi": "{model} लोड किया (keep_alive 30m)",
                   "es": "cargado {model} (keep_alive 30m)", "fr": "{model} chargé (keep_alive 30m)",
                   "ar": "تم تحميل {model} (keep_alive 30m)", "pt": "carregado {model} (keep_alive 30m)",
                   "de": "{model} geladen (keep_alive 30m)", "ja": "{model} を読み込みました（keep_alive 30m）"},
    "loaded_mem": {"uk": "{model} завантажено в памʼять", "en": "{model} loaded into memory",
                   "zh": "{model} 已载入内存", "hi": "{model} मेमोरी में लोड हुआ",
                   "es": "{model} cargado en memoria", "fr": "{model} chargé en mémoire",
                   "ar": "تم تحميل {model} إلى الذاكرة", "pt": "{model} carregado em memória",
                   "de": "{model} in den Speicher geladen", "ja": "{model} をメモリに読み込みました"},
    "px_running": {"uk": "проксі вже працює", "en": "proxy is already running",
                   "zh": "代理已在运行", "hi": "प्रॉक्सी पहले से चल रही है",
                   "es": "el proxy ya está en ejecución", "fr": "le proxy tourne déjà",
                   "ar": "الوكيل يعمل بالفعل", "pt": "o proxy já está em execução",
                   "de": "Proxy läuft bereits", "ja": "プロキシはすでに動作中です"},
    "px_no_uvicorn": {"uk": "uvicorn не встановлено (pip install uvicorn)",
                      "en": "uvicorn is not installed (pip install uvicorn)",
                      "zh": "未安装 uvicorn（pip install uvicorn）",
                      "hi": "uvicorn इंस्टॉल नहीं है (pip install uvicorn)",
                      "es": "uvicorn no está instalado (pip install uvicorn)",
                      "fr": "uvicorn n'est pas installé (pip install uvicorn)",
                      "ar": "uvicorn غير مثبت (pip install uvicorn)",
                      "pt": "uvicorn não está instalado (pip install uvicorn)",
                      "de": "uvicorn ist nicht installiert (pip install uvicorn)",
                      "ja": "uvicorn がインストールされていません（pip install uvicorn）"},
    "px_started": {"uk": "проксі запущено", "en": "proxy started",
                   "zh": "代理已启动", "hi": "प्रॉक्सी शुरू हुई",
                   "es": "proxy iniciado", "fr": "proxy démarré",
                   "ar": "تم تشغيل الوكيل", "pt": "proxy iniciado",
                   "de": "Proxy gestartet", "ja": "プロキシを起動しました"},
    "state_title": {"uk": "Swap-маршрутизатор", "en": "Swap router",
                    "zh": "Swap 路由器", "hi": "स्वैप राउटर",
                    "es": "Enrutador de swap", "fr": "Routeur de swap",
                    "ar": "موجّه التبديل", "pt": "Roteador de swap",
                    "de": "Swap-Router", "ja": "スワップルーター"},
    "on": {"uk": "увімкнено", "en": "enabled", "zh": "已启用", "hi": "सक्रिय",
           "es": "activado", "fr": "activé", "ar": "مُفعَّل", "pt": "ativado",
           "de": "aktiviert", "ja": "有効"},
    "off": {"uk": "вимкнено", "en": "disabled", "zh": "已停用", "hi": "निष्क्रिय",
            "es": "desactivado", "fr": "désactivé", "ar": "مُعطَّل", "pt": "desativado",
            "de": "deaktiviert", "ja": "無効"},
    "free_vram": {"uk": "Вільна VRAM", "en": "Free VRAM", "zh": "空闲显存", "hi": "खाली VRAM",
                  "es": "VRAM libre", "fr": "VRAM libre", "ar": "VRAM المتاح",
                  "pt": "VRAM livre", "de": "Freier VRAM", "ja": "空き VRAM"},
    "vram_usage_tpl": {"uk": "використано {u} · вільно {f} / усього {t}",
                       "en": "used {u} · free {f} / total {t}",
                       "zh": "已用 {u} · 空闲 {f} / 总计 {t}",
                       "hi": "उपयोग {u} · खाली {f} / कुल {t}",
                       "es": "en uso {u} · libre {f} / total {t}",
                       "fr": "utilisée {u} · libre {f} / total {t}",
                       "ar": "المستخدم {u} · المتاح {f} / الإجمالي {t}",
                       "pt": "em uso {u} · livre {f} / total {t}",
                       "de": "belegt {u} · frei {f} / gesamt {t}",
                       "ja": "使用中 {u} · 空き {f} / 合計 {t}"},
    "vram": {"uk": "VRAM", "en": "VRAM", "zh": "显存", "hi": "VRAM",
             "es": "VRAM", "fr": "VRAM", "ar": "ذاكرة الرسوميات",
             "pt": "VRAM", "de": "VRAM", "ja": "VRAM"},
    "mem_count": {"uk": "Моделей у памʼяті", "en": "Models in memory",
                  "zh": "内存中的模型数", "hi": "मेमोरी में मॉडल",
                  "es": "Modelos en memoria", "fr": "Modèles en mémoire",
                  "ar": "النماذج في الذاكرة", "pt": "Modelos em memória",
                  "de": "Modelle im Speicher", "ja": "メモリ内のモデル"},
    "reserve": {"uk": "Резерв VRAM", "en": "VRAM reserve", "zh": "显存预留", "hi": "VRAM आरक्षित",
                "es": "Reserva de VRAM", "fr": "Réserve de VRAM", "ar": "احتياطي VRAM",
                "pt": "Reserva de VRAM", "de": "VRAM-Reserve", "ja": "VRAM 予約"},
    "mb": {"uk": "МБ", "en": "MB", "zh": "MB", "hi": "एमबी",
           "es": "MB", "fr": "Mo", "ar": "م.ب", "pt": "MB",
           "de": "MB", "ja": "MB"},
    "none_loaded": {"uk": "Нічого не завантажено в памʼять.", "en": "Nothing is loaded in memory.",
                    "zh": "内存中没有已加载的模型。", "hi": "मेमोरी में कुछ भी लोड नहीं है।",
                    "es": "No hay nada cargado en memoria.", "fr": "Rien n'est chargé en mémoire.",
                    "ar": "لا شيء محمَّل في الذاكرة.", "pt": "Nada carregado em memória.",
                    "de": "Im Speicher ist nichts geladen.", "ja": "メモリには何も読み込まれていません。"},
    "px_on_port": {"uk": "працює на :{port}", "en": "running on :{port}",
                   "zh": "运行于 :{port}", "hi": ":{port} पर चल रहा है",
                   "es": "funcionando en :{port}", "fr": "fonctionne sur :{port}",
                   "ar": "يعمل على :{port}", "pt": "a funcionar em :{port}",
                   "de": "läuft auf :{port}", "ja": ":{port} で実行中"},
    "px_stopped": {"uk": "зупинено", "en": "stopped", "zh": "已停止", "hi": "बंद है",
                   "es": "detenido", "fr": "arrêté", "ar": "متوقف", "pt": "parado",
                   "de": "gestoppt", "ja": "停止中"},
    "settings": {"uk": "Налаштування", "en": "Settings", "zh": "设置", "hi": "सेटिंग्स",
                 "es": "Ajustes", "fr": "Paramètres", "ar": "الإعدادات",
                 "pt": "Definições", "de": "Einstellungen", "ja": "設定"},
    "enable_auto": {"uk": "Увімкнути автоматичний swap (вивантажувати LRU-моделі, коли VRAM не вистачає)",
                    "en": "Enable automatic swap (unload LRU models when VRAM runs short)",
                    "zh": "启用自动 swap（显存不足时卸载 LRU 模型）",
                    "hi": "स्वतः स्वैप चालू करें (VRAM कम पड़ने पर LRU मॉडल अनलोड करें)",
                    "es": "Activar swap automático (descargar modelos LRU cuando falte VRAM)",
                    "fr": "Activer le swap automatique (décharger les modèles LRU quand la VRAM manque)",
                    "ar": "تمكين التبديل التلقائي (إفراغ نماذج LRU عند نقص VRAM)",
                    "pt": "Ativar swap automático (descarregar modelos LRU quando faltar VRAM)",
                    "de": "Automatischen Swap aktivieren (LRU-Modelle entladen, wenn VRAM fehlt)",
                    "ja": "自動スワップを有効化（VRAM が足りないとき LRU モデルをアンロード）"},
    "keep_proxy": {"uk": "Тримати проксі на порті {port} (OpenAI-сумісний, зі swap перед кожним запитом)",
                   "en": "Keep the proxy on port {port} (OpenAI-compatible, with swap before each request)",
                   "zh": "在端口 {port} 保持代理运行（OpenAI 兼容，每次请求前执行 swap）",
                   "hi": "पोर्ट {port} पर प्रॉक्सी चालू रखें (OpenAI-संगत, हर अनुरोध से पहले swap)",
                   "es": "Mantener el proxy en el puerto {port} (compatible con OpenAI, con swap antes de cada solicitud)",
                   "fr": "Garder le proxy sur le port {port} (compatible OpenAI, avec swap avant chaque requête)",
                   "ar": "الإبقاء على الوكيل في المنفذ {port} (متوافق مع OpenAI، مع تبديل قبل كل طلب)",
                   "pt": "Manter o proxy na porta {port} (compatível com OpenAI, com swap antes de cada pedido)",
                   "de": "Proxy auf Port {port} laufen lassen (OpenAI-kompatibel, mit Swap vor jeder Anfrage)",
                   "ja": "ポート {port} でプロキシを維持（OpenAI 互換、各リクエスト前にスワップ）"},
    "pinned_label": {"uk": "Pinned-моделі (по одному на рядок — не вивантажуються автоматично):",
                     "en": "Pinned models (one per line — not unloaded automatically):",
                     "zh": "固定模型（每行一个——不会被自动卸载）：",
                     "hi": "पिन किए मॉडल (एक पंक्ति में एक — स्वतः अनलोड नहीं होते):",
                     "es": "Modelos fijados (uno por línea — no se descargan automáticamente):",
                     "fr": "Modèles épinglés (un par ligne — pas de déchargement automatique) :",
                     "ar": "النماذج المثبتة (واحد في كل سطر — لا تُفرَّغ تلقائيًا):",
                     "pt": "Modelos fixados (um por linha — não são descarregados automaticamente):",
                     "de": "Angepinnte Modelle (eines pro Zeile — werden nicht automatisch entladen):",
                     "ja": "ピン留めモデル（1 行に 1 つ —— 自動ではアンロードされません）:"},
    "reserve_label": {"uk": "Резерв VRAM, МБ:", "en": "VRAM reserve, MB:",
                      "zh": "显存预留，MB：", "hi": "VRAM आरक्षित, MB:",
                      "es": "Reserva de VRAM, MB:", "fr": "Réserve de VRAM, Mo :",
                      "ar": "احتياطي VRAM، م.ب:", "pt": "Reserva de VRAM, MB:",
                      "de": "VRAM-Reserve, MB:", "ja": "VRAM 予約、MB:"},
    "tip_reserve": {"uk": "Стільки VRAM лишається вільною для системи/інших задач",
                    "en": "This much VRAM stays free for the system/other tasks",
                    "zh": "这么多显存保持空闲，供系统/其他任务使用",
                    "hi": "इतनी VRAM सिस्टम/अन्य कार्यों के लिए खाली रहती है",
                    "es": "Esta cantidad de VRAM queda libre para el sistema/otras tareas",
                    "fr": "Autant de VRAM reste libre pour le système/autres tâches",
                    "ar": "بهذا القدر يبقى VRAM حرًّا للنظام/المهام الأخرى",
                    "pt": "Esta quantidade de VRAM fica livre para o sistema/outras tarefas",
                    "de": "So viel VRAM bleibt für System/andere Aufgaben frei",
                    "ja": "この量の VRAM がシステム/他のタスク用に空いたままになります"},
    "max_loaded_label": {"uk": "Макс моделей у памʼяті:", "en": "Max models in memory:",
                         "zh": "内存中最大模型数：", "hi": "मेमोरी में अधिकतम मॉडल:",
                         "es": "Máx. de modelos en memoria:", "fr": "Max de modèles en mémoire :",
                         "ar": "أقصى عدد للنماذج في الذاكرة:", "pt": "Máx. de modelos em memória:",
                         "de": "Max. Modelle im Speicher:", "ja": "メモリ内の最大モデル数:"},
    "tip_max_loaded": {"uk": "Скільки моделей одночасно може бути в памʼяті",
                       "en": "How many models can be in memory at once",
                       "zh": "同时可驻留内存的模型数量",
                       "hi": "एक साथ मेमोरी में कितने मॉडल रह सकते हैं",
                       "es": "Cuántos modelos pueden estar en memoria a la vez",
                       "fr": "Combien de modèles peuvent être en mémoire simultanément",
                       "ar": "كم عدد النماذج التي يمكن أن تكون في الذاكرة في الوقت نفسه",
                       "pt": "Quantos modelos podem estar em memória ao mesmo tempo",
                       "de": "Wie viele Modelle gleichzeitig im Speicher sein dürfen",
                       "ja": "同時にメモリに置けるモデルの数"},
    "save": {"uk": "Зберегти", "en": "Save", "zh": "保存", "hi": "सहेजें",
             "es": "Guardar", "fr": "Enregistrer", "ar": "حفظ", "pt": "Salvar",
             "de": "Speichern", "ja": "保存"},
    "px_card_title": {"uk": "Проксі-маршрутизатор :{port}", "en": "Proxy router :{port}",
                      "zh": "代理路由器 :{port}", "hi": "प्रॉक्सी राउटर :{port}",
                      "es": "Enrutador proxy :{port}", "fr": "Routeur proxy :{port}",
                      "ar": "موجّه الوكيل :{port}", "pt": "Roteador proxy :{port}",
                      "de": "Proxy-Router :{port}", "ja": "プロキシルーター :{port}"},
    "status": {"uk": "Статус", "en": "Status", "zh": "状态", "hi": "स्थिति",
               "es": "Estado", "fr": "Statut", "ar": "الحالة", "pt": "Status",
               "de": "Status", "ja": "状態"},
    "mode": {"uk": "Режим", "en": "Mode", "zh": "模式", "hi": "मोड",
             "es": "Modo", "fr": "Mode", "ar": "الوضع", "pt": "Modo",
             "de": "Modus", "ja": "モード"},
    "mode_on": {"uk": "swap увімкнено — моделі керуються автоматично",
                "en": "swap enabled — models are managed automatically",
                "zh": "swap 已启用——模型自动管理",
                "hi": "swap सक्रिय — मॉडल स्वतः प्रबंधित",
                "es": "swap activado — los modelos se gestionan automáticamente",
                "fr": "swap activé — les modèles sont gérés automatiquement",
                "ar": "التبديل مُفعَّل — تُدار النماذج تلقائيًا",
                "pt": "swap ativado — os modelos são geridos automaticamente",
                "de": "Swap aktiviert — Modelle werden automatisch verwaltet",
                "ja": "スワップ有効 —— モデルは自動管理されます"},
    "mode_off": {"uk": "swap вимкнено — проксіює напряму",
                 "en": "swap disabled — proxies straight through",
                 "zh": "swap 已停用——直接转发",
                 "hi": "swap निष्क्रिय — सीधे फॉरवर्ड करता है",
                 "es": "swap desactivado — reenvía directamente",
                 "fr": "swap désactivé — proxifie directement",
                 "ar": "التبديل مُعطَّل — يمرِّر الطلبات مباشرة",
                 "pt": "swap desativado — encaminha diretamente",
                 "de": "Swap deaktiviert — leitet direkt weiter",
                 "ja": "スワップ無効 —— 直接転送します"},
    "px_restart": {"uk": "Перезапустити проксі", "en": "Restart proxy",
                   "zh": "重启代理", "hi": "प्रॉक्सी पुनः शुरू करें",
                   "es": "Reiniciar proxy", "fr": "Redémarrer le proxy",
                   "ar": "إعادة تشغيل الوكيل", "pt": "Reiniciar proxy",
                   "de": "Proxy neu starten", "ja": "プロキシを再起動"},
    "px_start": {"uk": "Запустити проксі", "en": "Start proxy",
                 "zh": "启动代理", "hi": "प्रॉक्सी शुरू करें",
                 "es": "Iniciar proxy", "fr": "Démarrer le proxy",
                 "ar": "تشغيل الوكيل", "pt": "Iniciar proxy",
                 "de": "Proxy starten", "ja": "プロキシを起動"},
    "connect_hint": {"uk": "Підключення з IDE / клієнтів:", "en": "Connecting from IDE / clients:",
                     "zh": "从 IDE / 客户端连接：", "hi": "IDE / क्लाइंट से कनेक्शन:",
                     "es": "Conexión desde IDE / clientes:", "fr": "Connexion depuis un IDE / clients :",
                     "ar": "الاتصال من IDE / العملاء:", "pt": "Ligação a partir de IDE / clientes:",
                     "de": "Anbindung von IDE / Clients:", "ja": "IDE / クライアントからの接続:"},
    "base_url": {"uk": "Базовий URL:", "en": "Base URL:", "zh": "基础 URL：", "hi": "बेस URL:",
                 "es": "URL base:", "fr": "URL de base :", "ar": "العنوان الأساسي:",
                 "pt": "URL base:", "de": "Basis-URL:", "ja": "ベース URL:"},
    "px_how": {"uk": "Перед кожним запитом проксі викликає ensure_model_loaded:\n"
                    "якщо VRAM не вистачає — найменш нещодавно використані моделі (окрім pinned) вивантажуються,\n"
                    "цільова завантажується. Потім запит прозоро проксіюється на 127.0.0.1:11434.",
               "en": "Before each request the proxy calls ensure_model_loaded:\n"
                     "if VRAM is short, the least-recently-used models (except pinned) are unloaded\n"
                     "and the target model is loaded. The request is then transparently proxied to 127.0.0.1:11434.",
               "zh": "每次请求前代理会调用 ensure_model_loaded：\n"
                     "若显存不足，则卸载最久未使用的模型（固定模型除外），\n"
                     "并加载目标模型。随后请求透明转发到 127.0.0.1:11434。",
               "hi": "हर अनुरोध से पहले प्रॉक्सी ensure_model_loaded कॉल करती है:\n"
                     "VRAM कम पड़ने पर सबसे पुराने उपयोग वाले मॉडल (पिन किए छोड़कर) अनलोड होते हैं\n"
                     "और लक्ष्य मॉडल लोड होता है। फिर अनुरोध पारदर्शी रूप से 127.0.0.1:11434 पर फॉरवर्ड होता है।",
               "es": "Antes de cada solicitud el proxy llama a ensure_model_loaded:\n"
                     "si falta VRAM, se descargan los modelos menos usados recientemente (excepto los fijados)\n"
                     "y se carga el modelo objetivo. Luego la solicitud se reenvía de forma transparente a 127.0.0.1:11434.",
               "fr": "Avant chaque requête le proxy appelle ensure_model_loaded :\n"
                     "si la VRAM manque, les modèles les moins récemment utilisés (sauf épinglés) sont déchargés\n"
                     "et le modèle cible est chargé. La requête est ensuite proxifiée en toute transparence vers 127.0.0.1:11434.",
               "ar": "قبل كل طلب يستدعي الوكيل ensure_model_loaded:\n"
                     "إذا نقص VRAM، تُفرَّغ النماذج الأقل استخدامًا مؤخرًا (ما عدا المثبتة)\n"
                     "ويُحمَّل النموذج الهدف. ثم يُمرَّر الطلب بشفافية إلى 127.0.0.1:11434.",
               "pt": "Antes de cada pedido o proxy chama ensure_model_loaded:\n"
                     "se faltar VRAM, os modelos menos usados recentemente (exceto os fixados) são descarregados\n"
                     "e o modelo alvo é carregado. Depois o pedido é encaminhado de forma transparente para 127.0.0.1:11434.",
               "de": "Vor jeder Anfrage ruft der Proxy ensure_model_loaded auf:\n"
                     "Reicht der VRAM nicht, werden die am längsten ungenutzten Modelle (außer angepinnte) entladen\n"
                     "und das Zielmodell geladen. Danach wird die Anfrage transparent an 127.0.0.1:11434 weitergeleitet.",
               "ja": "各リクエストの前にプロキシは ensure_model_loaded を呼び出します：\nVRAM が足りない場合、最も長く使っていないモデル（ピン留めを除く）をアンロードし、\n対象モデルを読み込みます。その後リクエストは透過的に 127.0.0.1:11434 へ転送されます。"},
    "loaded_badge": {"uk": "в памʼяті", "en": "in memory", "zh": "在内存中", "hi": "मेमोरी में",
                     "es": "en memoria", "fr": "en mémoire", "ar": "في الذاكرة",
                     "pt": "em memória", "de": "im Speicher", "ja": "メモリ内"},
    "unload_btn": {"uk": "Вивільнити", "en": "Free up", "zh": "释放", "hi": "खाली करें",
                   "es": "Liberar", "fr": "Libérer", "ar": "إفراغ", "pt": "Libertar",
                   "de": "Freigeben", "ja": "解放"},
    "unload_tip": {"uk": "Вивільнити модель із памʼяті (не для pinned)",
                   "en": "Unload the model from memory (not for pinned)",
                   "zh": "从内存中卸载模型（固定模型不可用）",
                   "hi": "मॉडल को मेमोरी से खाली करें (पिन किए के लिए नहीं)",
                   "es": "Descargar el modelo de memoria (no para fijados)",
                   "fr": "Décharger le modèle de la mémoire (pas pour les épinglés)",
                   "ar": "إفراغ النموذج من الذاكرة (ليس للمثبتة)",
                   "pt": "Descarregar o modelo da memória (não para fixados)",
                   "de": "Modell aus dem Speicher entladen (nicht für angepinnte)",
                   "ja": "モデルをメモリから解放（ピン留めは対象外）"},
    "pinned_locked_tip": {"uk": "Прибери імʼя з pinned у налаштуваннях, щоб вивільняти",
                          "en": "Remove the name from pinned in settings to unload it",
                          "zh": "在设置中从固定列表移除名称后才能卸载",
                          "hi": "अनलोड करने के लिए सेटिंग्स में pinned से नाम हटाएँ",
                          "es": "Quita el nombre de pinned en los ajustes para poder descargarlo",
                          "fr": "Retire le nom des épinglés dans les paramètres pour pouvoir le décharger",
                          "ar": "أزل الاسم من المثبتة في الإعدادات كي تتمكن من إفراغه",
                          "pt": "Remove o nome de fixado nas definições para o poder descarregar",
                          "de": "Entferne den Namen aus den angepinnten in den Einstellungen, um ihn zu entladen",
                          "ja": "アンロードするには設定のピン留めから名前を外してください"},
    "load_via_swap": {"uk": "Завантажити через swap", "en": "Load via swap",
                      "zh": "通过 swap 加载", "hi": "swap से लोड करें",
                      "es": "Cargar vía swap", "fr": "Charger via le swap",
                      "ar": "تحميل عبر التبديل", "pt": "Carregar via swap",
                      "de": "Per Swap laden", "ja": "スワップ経由で読み込み"},
    "load_tip": {"uk": "ensure_model_loaded: звільнити VRAM і завантажити цю модель",
                 "en": "ensure_model_loaded: free VRAM and load this model",
                 "zh": "ensure_model_loaded：释放显存并加载该模型",
                 "hi": "ensure_model_loaded: VRAM खाली करके यह मॉडल लोड करें",
                 "es": "ensure_model_loaded: liberar VRAM y cargar este modelo",
                 "fr": "ensure_model_loaded : libérer la VRAM et charger ce modèle",
                 "ar": "ensure_model_loaded: تحرير VRAM وتحميل هذا النموذج",
                 "pt": "ensure_model_loaded: libertar VRAM e carregar este modelo",
                 "de": "ensure_model_loaded: VRAM freigeben und dieses Modell laden",
                 "ja": "ensure_model_loaded: VRAM を解放してこのモデルを読み込む"},
    "no_models": {"uk": "Моделей немає — завантаж їх у розділі «Моделі».",
                  "en": "No models — load them in the «Models» section.",
                  "zh": "没有模型——请在「模型」板块加载。",
                  "hi": "कोई मॉडल नहीं — «मॉडल» अनुभाग में लोड करें।",
                  "es": "No hay modelos — cárgalos en la sección «Modelos».",
                  "fr": "Aucun modèle — charge-les dans la section « Modèles ».",
                  "ar": "لا توجد نماذج — حمِّلها في قسم «النماذج».",
                  "pt": "Não há modelos — carrega-os na secção «Modelos».",
                  "de": "Keine Modelle — lade sie im Abschnitt «Modelle».",
                  "ja": "モデルがありません —— 「モデル」セクションで読み込んでください。"},
    "no_events": {"uk": "Подій ще не було.", "en": "No events yet.", "zh": "还没有任何事件。",
                  "hi": "अभी कोई घटना नहीं हुई।", "es": "Aún no ha habido eventos.",
                  "fr": "Aucun événement pour l'instant.", "ar": "لا أحداث بعد.",
                  "pt": "Ainda não houve eventos.", "de": "Noch keine Ereignisse.",
                  "ja": "まだイベントはありません。"},
    "sim_h2": {"uk": "Тест", "en": "Test", "zh": "测试", "hi": "टेस्ट",
               "es": "Prueba", "fr": "Test", "ar": "اختبار", "pt": "Teste",
               "de": "Test", "ja": "テスト"},
    "sim_tip": {"uk": "Модель для перевірки логіки swap", "en": "Model for testing the swap logic",
                "zh": "用于测试 swap 逻辑的模型", "hi": "swap लॉजिक जाँचने के लिए मॉडल",
                "es": "Modelo para probar la lógica de swap", "fr": "Modèle pour tester la logique de swap",
                "ar": "نموذج لاختبار منطق التبديل", "pt": "Modelo para testar a lógica de swap",
                "de": "Modell zum Testen der Swap-Logik", "ja": "スワップロジック検証用のモデル"},
    "sim_pick": {"uk": "— оберіть модель —", "en": "— pick a model —", "zh": "—— 请选择模型 ——",
                 "hi": "— मॉडल चुनें —", "es": "— elige un modelo —", "fr": "— choisis un modèle —",
                 "ar": "— اختر نموذجًا —", "pt": "— escolhe um modelo —", "de": "— Modell wählen —",
                 "ja": "— モデルを選択 —"},
    "sim_btn": {"uk": "Симулювати завантаження", "en": "Simulate loading", "zh": "模拟加载",
                "hi": "लोडिंग सिम्युलेट करें", "es": "Simular carga", "fr": "Simuler le chargement",
                "ar": "محاكاة التحميل", "pt": "Simular carregamento", "de": "Laden simulieren",
                "ja": "読み込みをシミュレート"},
    "sim_desc": {"uk": "Виконує повну логіку ensure_model_loaded\n"
                      "(перевірка /api/ps -> вивантаження LRU -> завантаження з пустим prompt, без реального запиту до LLM)\n"
                      "і показує, що саме зроблено. Події пишуться в журнал з причиною «simulate».",
                 "en": "Runs the full ensure_model_loaded logic\n"
                       "(/api/ps check -> LRU unload -> load with empty prompt, no real LLM request)\n"
                       "and shows exactly what was done. Events are written to the journal with the reason «simulate».",
                 "zh": "执行完整的 ensure_model_loaded 逻辑\n"
                       "（检查 /api/ps -> 卸载 LRU -> 以空 prompt 加载，不发起真实 LLM 请求）\n"
                       "并显示具体做了什么。事件以原因「simulate」写入日志。",
                 "hi": "पूरी ensure_model_loaded लॉजिक चलाता है\n"
                       "(/api/ps जाँच -> LRU अनलोड -> खाली prompt से लोड, असली LLM अनुरोध के बिना)\n"
                       "और दिखाता है कि ठीक क्या हुआ। घटनाएँ «simulate» कारण से जर्नल में लिखी जाती हैं।",
                 "es": "Ejecuta la lógica completa de ensure_model_loaded\n"
                       "(comprobación /api/ps -> descarga LRU -> carga con prompt vacío, sin solicitud real al LLM)\n"
                       "y muestra exactamente qué se hizo. Los eventos se escriben en el diario con el motivo «simulate».",
                 "fr": "Exécute toute la logique ensure_model_loaded\n"
                       "(vérification /api/ps -> déchargement LRU -> chargement avec prompt vide, sans vraie requête au LLM)\n"
                       "et montre exactement ce qui a été fait. Les événements sont écrits au journal avec la raison « simulate ».",
                 "ar": "ينفِّذ منطق ensure_model_loaded الكامل\n"
                       "(فحص /api/ps -> إفراغ LRU -> تحميل بـ prompt فارغ، دون طلب حقيقي إلى LLM)\n"
                       "ويُظهر ما تم فعله بالضبط. تُكتب الأحداث في السجل بسبب «simulate».",
                 "pt": "Executa toda a lógica ensure_model_loaded\n"
                       "(verificação /api/ps -> descarregamento LRU -> carregamento com prompt vazio, sem pedido real ao LLM)\n"
                       "e mostra exatamente o que foi feito. Os eventos são escritos no diário com o motivo «simulate».",
                 "de": "Führt die komplette ensure_model_loaded-Logik aus\n"
                       "(Prüfung /api/ps -> LRU-Entladung -> Laden mit leerem Prompt, ohne echte LLM-Anfrage)\n"
                       "und zeigt, was genau getan wurde. Ereignisse werden mit dem Grund «simulate» ins Journal geschrieben.",
                 "ja": "ensure_model_loaded の完全なロジックを実行し\n"
                       "（/api/ps の確認 -> LRU アンロード -> 空の prompt で読み込み、実際の LLM リクエストなし）\n"
                       "何が行われたかを表示します。イベントは理由「simulate」でジャーナルに記録されます。"},
    "title": {"uk": "Swap моделей", "en": "Model swap", "zh": "模型切换", "hi": "मॉडल स्वैप",
              "es": "Cambio de modelos", "fr": "Swap de modèles", "ar": "تبديل النماذج",
              "pt": "Troca de modelos", "de": "Modell-Swap", "ja": "モデル切替"},
    "desc": {"uk": "Автоматичне перемикання Ollama-моделей за VRAM (llama-swap-style)",
             "en": "Automatic switching of Ollama models by VRAM (llama-swap-style)",
             "zh": "按显存自动切换 Ollama 模型（llama-swap 风格）",
             "hi": "VRAM के अनुसार Ollama मॉडल की स्वतः स्विचिंग (llama-swap-शैली)",
             "es": "Conmutación automática de modelos Ollama según VRAM (estilo llama-swap)",
             "fr": "Commutation automatique des modèles Ollama selon la VRAM (style llama-swap)",
             "ar": "تبديل تلقائي لنماذج Ollama حسب VRAM (بأسلوب llama-swap)",
             "pt": "Comutação automática de modelos Ollama por VRAM (estilo llama-swap)",
             "de": "Automatisches Umschalten von Ollama-Modellen nach VRAM (llama-swap-Stil)",
             "ja": "VRAM に応じた Ollama モデルの自動切替（llama-swap 方式）"},
    "state_h2": {"uk": "Поточний стан", "en": "Current state", "zh": "当前状态", "hi": "वर्तमान स्थिति",
                 "es": "Estado actual", "fr": "État actuel", "ar": "الحالة الحالية",
                 "pt": "Estado atual", "de": "Aktueller Zustand", "ja": "現在の状態"},
    "models_h2": {"uk": "Моделі", "en": "Models", "zh": "模型", "hi": "मॉडल",
                  "es": "Modelos", "fr": "Modèles", "ar": "النماذج", "pt": "Modelos",
                  "de": "Modelle", "ja": "モデル"},
    "models_sub": {"uk": "— керування через swap", "en": "— managed via swap",
                   "zh": "—— 通过 swap 管理", "hi": "— swap के माध्यम से प्रबंधन",
                   "es": "— gestión vía swap", "fr": "— gestion via le swap",
                   "ar": "— إدارة عبر التبديل", "pt": "— gestão via swap",
                   "de": "— Verwaltung per Swap", "ja": "—— スワップ経由で管理"},
    "th_model": {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल",
                 "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo",
                 "de": "Modell", "ja": "モデル"},
    "th_size": {"uk": "Розмір на диску", "en": "Size on disk", "zh": "磁盘占用", "hi": "डिस्क पर आकार",
                "es": "Tamaño en disco", "fr": "Taille sur le disque", "ar": "الحجم على القرص",
                "pt": "Tamanho no disco", "de": "Größe auf dem Datenträger", "ja": "ディスク上のサイズ"},
    "th_actions": {"uk": "Дії", "en": "Actions", "zh": "操作", "hi": "क्रियाएँ",
                   "es": "Acciones", "fr": "Actions", "ar": "إجراءات", "pt": "Ações",
                   "de": "Aktionen", "ja": "操作"},
    "log_h2": {"uk": "Журнал swap-подій", "en": "Swap event journal", "zh": "swap 事件日志",
               "hi": "स्वैप घटना जर्नल", "es": "Diario de eventos de swap",
               "fr": "Journal des événements de swap", "ar": "سجل أحداث التبديل",
               "pt": "Diário de eventos de swap", "de": "Swap-Ereignisjournal",
               "ja": "スワップイベントジャーナル"},
    "log_sub": {"uk": "(останні 50, DATA/swap_log.jsonl)", "en": "(last 50, DATA/swap_log.jsonl)",
                "zh": "（最近 50 条，DATA/swap_log.jsonl）", "hi": "(अंतिम 50, DATA/swap_log.jsonl)",
                "es": "(últimos 50, DATA/swap_log.jsonl)", "fr": "(50 derniers, DATA/swap_log.jsonl)",
                "ar": "(آخر 50، DATA/swap_log.jsonl)", "pt": "(últimos 50, DATA/swap_log.jsonl)",
                "de": "(letzte 50, DATA/swap_log.jsonl)", "ja": "（直近 50 件、DATA/swap_log.jsonl）"},
    "th_time": {"uk": "Час (UTC)", "en": "Time (UTC)", "zh": "时间（UTC）", "hi": "समय (UTC)",
                "es": "Hora (UTC)", "fr": "Heure (UTC)", "ar": "الوقت (UTC)", "pt": "Hora (UTC)",
                "de": "Zeit (UTC)", "ja": "時刻 (UTC)"},
    "th_action": {"uk": "Дія", "en": "Action", "zh": "操作", "hi": "कार्रवाई",
                  "es": "Acción", "fr": "Action", "ar": "الإجراء", "pt": "Ação",
                  "de": "Aktion", "ja": "操作"},
    "th_reason": {"uk": "Причина", "en": "Reason", "zh": "原因", "hi": "कारण",
                  "es": "Motivo", "fr": "Motif", "ar": "السبب", "pt": "Motivo",
                  "de": "Grund", "ja": "理由"},
    "px_err": {"uk": "Проксі: {m}", "en": "Proxy: {m}", "zh": "代理：{m}", "hi": "प्रॉक्सी: {m}",
               "es": "Proxy: {m}", "fr": "Proxy : {m}", "ar": "الوكيل: {m}", "pt": "Proxy: {m}",
               "de": "Proxy: {m}", "ja": "プロキシ: {m}"},
    "saved": {"uk": "Налаштування swap збережено", "en": "Swap settings saved",
              "zh": "swap 设置已保存", "hi": "swap सेटिंग्स सहेजी गईं",
              "es": "Ajustes de swap guardados", "fr": "Paramètres de swap enregistrés",
              "ar": "تم حفظ إعدادات التبديل", "pt": "Definições de swap guardadas",
              "de": "Swap-Einstellungen gespeichert", "ja": "スワップ設定を保存しました"},
    "bad_name_ui": {"uk": "Некоректне імʼя моделі", "en": "Invalid model name",
                    "zh": "无效的模型名称", "hi": "अमान्य मॉडल नाम",
                    "es": "Nombre de modelo no válido", "fr": "Nom de modèle invalide",
                    "ar": "اسم نموذج غير صالح", "pt": "Nome de modelo inválido",
                    "de": "Ungültiger Modellname", "ja": "無効なモデル名"},
    "pinned_block": {"uk": "{model} закріплена (pinned) — спершу прибери з налаштувань",
                     "en": "{model} is pinned — remove it from settings first",
                     "zh": "{model} 已固定（pinned）—— 请先在设置中移除",
                     "hi": "{model} पिन की हुई है (pinned) — पहले सेटिंग्स से हटाएँ",
                     "es": "{model} está fijado (pinned) — quítalo primero de los ajustes",
                     "fr": "{model} est épinglé (pinned) — retire-le d'abord des paramètres",
                     "ar": "{model} مثبَّت (pinned) — أزِله من الإعدادات أولًا",
                     "pt": "{model} está fixado (pinned) — remove-o primeiro das definições",
                     "de": "{model} ist angepinnt (pinned) — zuerst aus den Einstellungen entfernen",
                     "ja": "{model} はピン留めされています（pinned）—— 先に設定から外してください"},
    "unloaded": {"uk": "{model} вивільнено", "en": "{model} freed", "zh": "{model} 已释放",
                 "hi": "{model} खाली किया गया", "es": "{model} liberado", "fr": "{model} libéré",
                 "ar": "تم إفراغ {model}", "pt": "{model} libertado", "de": "{model} freigegeben",
                 "ja": "{model} を解放しました"},
    "no_actions": {"uk": "дій не знадобилось", "en": "no actions were needed", "zh": "无需任何操作",
                   "hi": "कोई कार्रवाई ज़रूरी नहीं थी", "es": "no hicieron falta acciones",
                   "fr": "aucune action nécessaire", "ar": "لم تكن هناك حاجة لأي إجراءات",
                   "pt": "não foram necessárias ações", "de": "keine Aktionen nötig",
                   "ja": "操作は不要でした"},
    "sim_for": {"uk": "Симуляція для {model}", "en": "Simulation for {model}",
                "zh": "{model} 的模拟", "hi": "{model} के लिए सिम्युलेशन",
                "es": "Simulación para {model}", "fr": "Simulation pour {model}",
                "ar": "محاكاة لـ {model}", "pt": "Simulação para {model}",
                "de": "Simulation für {model}", "ja": "{model} のシミュレーション"},
    "px_on_11436": {"uk": "Проксі на :11436 — {m}", "en": "Proxy on :11436 — {m}",
                    "zh": "代理运行于 :11436 —— {m}", "hi": ":11436 पर प्रॉक्सी — {m}",
                    "es": "Proxy en :11436 — {m}", "fr": "Proxy sur :11436 — {m}",
                    "ar": "الوكيل على :11436 — {m}", "pt": "Proxy em :11436 — {m}",
                    "de": "Proxy auf :11436 — {m}", "ja": "プロキシ :11436 —— {m}"},
    "px_bind_label": {"uk": "Адреса прослуховування проксі", "en": "Proxy bind address",
                      "zh": "代理监听地址", "hi": "प्रॉक्सी बाइंड पता",
                      "es": "Dirección de escucha del proxy", "fr": "Adresse d'écoute du proxy",
                      "ar": "عنوان استماع الوكيل", "pt": "Endereço de escuta do proxy",
                      "de": "Bind-Adresse des Proxys", "ja": "プロキシのバインドアドレス"},
    "px_bind_hint": {"uk": "Лише локальні запити (127.0.0.1). Доступ з LAN: додайте host у секцію [swap] файлу ~/.config/localhub.cfg і перезапустіть панель.",
                     "en": "Local requests only (127.0.0.1). For LAN access: add host under [swap] in ~/.config/localhub.cfg and restart the panel.",
                     "zh": "仅本地请求（127.0.0.1）。如需局域网访问：在 ~/.config/localhub.cfg 的 [swap] 段中添加 host 并重启面板。",
                     "hi": "केवल स्थानीय अनुरोध (127.0.0.1)। LAN एक्सेस के लिए: ~/.config/localhub.cfg के [swap] अनुभाग में host जोड़ें और पैनल पुनरारंभ करें।",
                     "es": "Solo peticiones locales (127.0.0.1). Para acceso LAN: añada host en la sección [swap] de ~/.config/localhub.cfg y reinicie el panel.",
                     "fr": "Requêtes locales uniquement (127.0.0.1). Pour un accès LAN : ajoutez host dans la section [swap] de ~/.config/localhub.cfg et redémarrez le panneau.",
                     "ar": "طلبات محلية فقط (127.0.0.1). للوصول من الشبكة المحلية: أضف host في قسم [swap] داخل ~/.config/localhub.cfg وأعد تشغيل اللوحة.",
                     "pt": "Apenas pedidos locais (127.0.0.1). Para acesso LAN: adicione host na seção [swap] de ~/.config/localhub.cfg e reinicie o painel.",
                     "de": "Nur lokale Anfragen (127.0.0.1). Für LAN-Zugriff: host im Abschnitt [swap] von ~/.config/localhub.cfg ergänzen und das Panel neu starten.",
                     "ja": "ローカルリクエストのみ（127.0.0.1）。LAN から使うには ~/.config/localhub.cfg の [swap] セクションに host を追加し、パネルを再起動してください。"},
    "px_lan_warn": {"uk": "Увага: проксі слухає на {host} і доступний із LAN без автентифікації — будь-хто в мережі може завантажувати та вивантажувати моделі. Лише для довіреної мережі.",
                    "en": "Warning: the proxy listens on {host} and is reachable from the LAN without authentication — anyone on the network can load and unload models. For a trusted network only.",
                    "zh": "警告：代理监听 {host}，局域网内无需认证即可访问——网络中的任何人都可以加载和卸载模型。请仅在可信网络中使用。",
                    "hi": "चेतावनी: प्रॉक्सी {host} पर सुन रहा है और LAN से बिना प्रमाणीकरण के पहुँचा जा सकता है — नेटवर्क का कोई भी व्यक्ति मॉडल लोड और अनलोड कर सकता है। केवल विश्वसनीय नेटवर्क के लिए।",
                    "es": "Atención: el proxy escucha en {host} y es accesible desde la LAN sin autenticación; cualquiera en la red puede cargar y descargar modelos. Solo para una red de confianza.",
                    "fr": "Attention : le proxy écoute sur {host} et est accessible depuis le LAN sans authentification ; n'importe qui sur le réseau peut charger et décharger des modèles. Pour un réseau de confiance uniquement.",
                    "ar": "تحذير: الوكيل يستمع على {host} ويمكن الوصول إليه من الشبكة المحلية دون مصادقة — أي شخص في الشبكة يمكنه تحميل النماذج وإفراغها. للشبكة الموثوقة فقط.",
                    "pt": "Atenção: o proxy escuta em {host} e fica acessível pela LAN sem autenticação; qualquer pessoa na rede pode carregar e descarregar modelos. Apenas para uma rede confiável.",
                    "de": "Achtung: Der Proxy lauscht auf {host} und ist ohne Authentifizierung aus dem LAN erreichbar — jeder im Netzwerk kann Modelle laden und entladen. Nur für ein vertrauenswürdiges Netzwerk.",
                    "ja": "警告：プロキシは {host} で待ち受けしており、認証なしで LAN からアクセスできます。ネットワーク上の誰でもモデルをロード/アンロードできます。信頼できるネットワーク専用です。"},
})


NAME_RE = re.compile(r"^[\w./:-]+$")
SWAP_FILE = DATA / "swap_settings.json"
SWAP_LOG = DATA / "swap_log.jsonl"
PROXY_PORT = 11436
DEFAULTS = {"enabled": False, "pinned": [], "reserve_mb": 2000,
            "max_loaded": 2, "proxy": False}

_swap_lock = threading.Lock()   # ensure_model_loaded може кликатися з кількох потоків проксі
_proxy_thread = None
_px_app = None


# ---------- налаштування ----------
def load_settings():
    s = dict(DEFAULTS)
    try:
        if SWAP_FILE.exists():
            s.update(json.loads(read_json_compat(SWAP_FILE)))
    except Exception:
        pass
    s["pinned"] = [p for p in s.get("pinned", []) if isinstance(p, str) and p]
    s["reserve_mb"] = max(0, int(s.get("reserve_mb") or 0))
    s["max_loaded"] = max(1, int(s.get("max_loaded") or 2))
    return s


def save_settings(s):
    SWAP_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def log_event(action, model, reason):
    try:
        with SWAP_LOG.open("a") as f:
            f.write(json.dumps({"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "action": action, "model": model, "reason": reason},
                               ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_log(limit=50):
    if not SWAP_LOG.exists():
        return []
    try:
        lines = SWAP_LOG.read_text(errors="replace").strip().splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines[-limit:]):
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


# ---------- робота з іменами/розмірами ----------
def _same_model(a, b):
    """Порівняння імен з урахуванням неявного тегу :latest."""
    return a == b or a.split(":")[0] == b.split(":")[0]


def size_of_model(name):
    """Приблизний розмір моделі в МБ з /api/tags (0 — невідомо)."""
    tags = ollama_api("/api/tags") or {}
    for m in tags.get("models", []):
        if _same_model(m.get("name", ""), name):
            return int((m.get("size") or 0) / 2**20)
    return 0


def free_vram_mb():
    # кешована проба GPU: сторінка /swap викликає gpu_info двічі (тут і в swap_page)
    u, used, total = gpu_info_cached()
    if total is None or used is None:
        return None
    return total - used


def loaded_models():
    ps = ollama_api("/api/ps") or {}
    return ps.get("models", [])


def is_pinned(name, settings):
    return any(_same_model(p, name) for p in settings.get("pinned", []))


# ---------- ядро swap ----------
def _unload_victim(victim, reason):
    res = ollama_api("/api/generate", "POST", {"model": victim, "keep_alive": 0}, timeout=60)
    ok = res is not None
    log_event("unload", victim, reason + ("" if ok else " (помилка Ollama)"))
    return ok


def _pick_victim(models, target, settings):
    """Найменш нещодавно використана модель: /api/ps віддає expires_at
    (останнє використання + keep_alive), раніший expires_at = давніше використання."""
    cands = [m for m in models
             if not _same_model(m.get("name", ""), target) and not is_pinned(m.get("name", ""), settings)]
    if not cands:
        return None
    def key(m):
        exp = str(m.get("expires_at") or "")
        return (0, exp) if exp else (1, "")
    return sorted(cands, key=key)[0].get("name", "")


def ensure_model_loaded(model):
    """Гарантує, що model у пам'яті: вивантажує LRU-моделі за потреби і завантажує цільову.
    Повертає (ok, message, [дії]). Викликається і з проксі, і з панелі."""
    actions = []
    if not NAME_RE.match(model or ""):
        return False, _i18n.tr("swap.bad_name"), actions
    with _swap_lock:
        settings = load_settings()
        if any(_same_model(m.get("name", ""), model) for m in loaded_models()):
            return True, _i18n.tr("swap.already_mem").format(model=model), actions

        size_mb = size_of_model(model)
        reserve = settings["reserve_mb"]
        max_loaded = settings["max_loaded"]

        # --- фаза вивантаження, поки не звільниться достатньо VRAM ---
        for _ in range(16):  # захист від зациклення
            models = loaded_models()
            others = [m for m in models if not _same_model(m.get("name", ""), model)]
            free = free_vram_mb()
            need = (size_mb + reserve) if size_mb else None
            need_free = bool(need and free is not None and need > free)
            need_slot = len(others) >= max_loaded
            if not need_free and not need_slot:
                break
            if not others:
                break
            victim = _pick_victim(models, model, settings)
            if not victim:
                break  # усі інші — pinned
            if need_free and need is not None and free is not None:
                why = _i18n.tr("swap.why_free").format(model=model, need=need, free=free)
            else:
                why = _i18n.tr("swap.why_limit").format(max_loaded=max_loaded, model=model)
            if _unload_victim(victim, why):
                actions.append(_i18n.tr("swap.act_unloaded").format(victim=victim, why=why))
            else:
                actions.append(_i18n.tr("swap.act_unload_fail").format(victim=victim))
                break
        else:
            actions.append(_i18n.tr("swap.act_iter_limit"))

        # --- перевірка, що тепер місце є ---
        free = free_vram_mb()
        if size_mb and free is not None and size_mb + reserve > free:
            return False, (_i18n.tr("swap.no_vram")
                           .format(need=size_mb + reserve, free=free)), actions

        # --- завантаження цільової (generate з пустим prompt = тільки load) ---
        res = ollama_api("/api/generate", "POST",
                         {"model": model, "keep_alive": "30m", "prompt": ""}, timeout=600)
        if res is None:
            log_event("load", model, "помилка: Ollama не відповіла")
            actions.append(_i18n.tr("swap.act_ollama_silent"))
            return False, _i18n.tr("swap.ollama_no_answer").format(model=model), actions
        if isinstance(res, dict) and res.get("error"):
            log_event("load", model, f"помилка: {res['error']}")
            actions.append(_i18n.tr("swap.ollama_error").format(err=res["error"]))
            return False, f"{model}: {str(res['error'])}", actions
        log_event("load", model, "ensure_model_loaded")
        actions.append(_i18n.tr("swap.act_loaded").format(model=model))
        return True, _i18n.tr("swap.loaded_mem").format(model=model), actions


# ---------- OpenAI-сумісний проксі :11436 ----------
def _proxy_bind_host() -> str:
    """Bind-адреса OpenAI-проксі. Дефолт — 127.0.0.1: у проксі немає жодної
    автентифікації (без API-ключа), тож слухати на 0.0.0.0 означало, що будь-який
    LAN-пристрій може генерувати запити й примусово вантажити/вивантажувати
    моделі через _take (DoS VRAM). LAN — лише свідомий opt-in: секція [swap],
    ключ host у машинному конфізі (~/.config/localhub.cfg або $LOCALHUB_CFG),
    за патерном common._load_cfg."""
    cfg = configparser.ConfigParser()
    for cand in (Path(os.environ["LOCALHUB_CFG"]) if os.environ.get("LOCALHUB_CFG") else None,
                 Path.home() / ".config" / "localhub.cfg"):
        try:
            if cand and cand.exists():
                cfg.read(cand)
                break
        except OSError:
            continue
    host = cfg.get("swap", "host", fallback="").strip()
    return host or "127.0.0.1"


def _bind_is_lan(host: str) -> bool:
    """LAN-бінд = все, крім явного локального (0.0.0.0, LAN-IP, ім'я хоста)."""
    return host not in ("127.0.0.1", "localhost", "::1")


def _proxy_iter(req):
    try:
        with _urlopen(req, timeout=1800) as resp:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                yield chunk
    except Exception as ex:
        yield f"\n[swap-proxy error: {ex}]".encode()


def _proxy_post(path, body, media_type):
    req = _Req(OLLAMA + path, data=body, method="POST",
               headers={"Content-Type": "application/json"})
    return StreamingResponse(_proxy_iter(req), media_type=media_type)


def build_proxy_app():
    px = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    async def _take(model_hint):
        """Загальна логіка take_request: swap (у threadpool) + рішення про проксіювання."""
        settings = load_settings()
        if settings.get("enabled") and model_hint:
            await run_in_threadpool(ensure_model_loaded, model_hint)
        return settings

    @px.post("/api/generate")
    async def px_generate(request: Request):
        body = await request.body()
        model = ""
        try:
            model = (json.loads(body) or {}).get("model", "")
        except Exception:
            pass
        await _take(model)
        mt = "application/x-ndjson"
        try:
            if not (json.loads(body) or {}).get("stream", True):
                mt = "application/json"
        except Exception:
            pass
        return _proxy_post("/api/generate", body, mt)

    @px.post("/v1/chat/completions")
    async def px_chat(request: Request):
        body = await request.body()
        model = ""
        try:
            model = (json.loads(body) or {}).get("model", "")
        except Exception:
            pass
        await _take(model)
        mt = "text/event-stream"
        try:
            if not (json.loads(body) or {}).get("stream", True):
                mt = "application/json"
        except Exception:
            pass
        return _proxy_post("/v1/chat/completions", body, mt)

    @px.get("/v1/models")
    def px_models():
        try:
            with _urlopen(_Req(OLLAMA + "/v1/models"), timeout=15) as resp:
                return Response(content=resp.read(), media_type="application/json")
        except Exception as ex:
            return Response(content=json.dumps({"error": str(ex)}).encode(),
                            media_type="application/json", status_code=502)

    return px


def start_proxy():
    """Запуск uvicorn з міні-апкою на 11436 у daemon-потоці. True, якщо працює."""
    global _proxy_thread, _px_app
    if _proxy_thread is not None and _proxy_thread.is_alive():
        return True, _i18n.tr("swap.px_running")
    try:
        import uvicorn
    except ImportError:
        return False, _i18n.tr("swap.px_no_uvicorn")
    _px_app = build_proxy_app()
    host = _proxy_bind_host()
    cfg = uvicorn.Config(_px_app, host=host, port=PROXY_PORT, log_level="warning")
    server = uvicorn.Server(cfg)
    _proxy_thread = threading.Thread(target=server.run, daemon=True, name="lh-swap-proxy")
    _proxy_thread.start()
    return True, _i18n.tr("swap.px_started")


# Автозапуск проксі, якщо він був увімкнений в налаштуваннях
try:
    if load_settings().get("proxy"):
        threading.Thread(target=start_proxy, daemon=True).start()
except Exception:
    pass


# ---------- сторінка /swap ----------
def _note(msg, cls="ok"):
    """Повідомлення в шапці сторінки: msg/err прилітають із query — екрануємо."""
    if not msg:
        return ""
    return f"<div class='top-note'><span class='{cls}'>{e(msg)}</span></div>"


def _act(action, name, label, cls, tip, extra=""):
    return (f"<form class='inline' method='post' action='/swap/{action}'>"
            f"<input type='hidden' name='model' value='{e(name)}'>{extra}"
            f"<button class='{cls}' data-tip='{e(tip)}'>{e(label)}</button></form>")


@router.get("/swap", response_class=HTMLResponse)
def swap_page(req: Request, msg: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    s = load_settings()
    models = loaded_models()
    pinned = s.get("pinned", [])
    free = free_vram_mb()
    u, used, total = gpu_info_cached()

    # --- поточний стан памʼяті ---
    state = "<div class='card'>"
    state += (f"<div class='kv'><span>{_i18n.tr('swap.state_title')}</span><span>"
              f"<span class='badge {'ok' if s.get('enabled') else ''}'>"
              f"{_i18n.tr('swap.on') if s.get('enabled') else _i18n.tr('swap.off')}</span></span></div>")
    state += (f"<div class='kv'><span>{_i18n.tr('swap.free_vram')}</span><span>"
              f"{fmt_size(free * 2**20) if free is not None else '—'}</span></div>")
    if used is not None and free is not None and total is not None:
        state += (f"<div class='kv'><span>{_i18n.tr('swap.vram')}</span><span>"
                  f"{_i18n.tr('swap.vram_usage_tpl').format(u=fmt_size(used * 2**20), f=fmt_size(free * 2**20), t=fmt_size(total * 2**20))}</span></div>")
    state += (f"<div class='kv'><span>{_i18n.tr('swap.mem_count')}</span><span>{len(models)} / max_loaded {s['max_loaded']}</span></div>")
    state += (f"<div class='kv'><span>{_i18n.tr('swap.reserve')}</span><span>{s['reserve_mb']} {_i18n.tr('swap.mb')}</span></div>")
    if models:
        for m in models:
            name = m.get("name", "?")
            vram = m.get("size_vram") or 0
            pin = " <span class='badge warn'>pinned</span>" if is_pinned(name, s) else ""
            state += (f"<div class='kv'><span><b>{e(name)}</b>{pin}</span>"
                      f"<span>VRAM: {fmt_size(vram)}</span></div>")
    else:
        state += f"<p class='mut'>{_i18n.tr('swap.none_loaded')}</p>"
    state += "</div>"

    # --- налаштування ---
    pinned_val = "\n".join(pinned)
    proxy_on = bool(s.get("proxy"))
    proxy_up = tcp_up_cached(PROXY_PORT, 8, "127.0.0.1")
    proxy_status = (f"<span class='badge ok'>{_i18n.tr('swap.px_on_port').format(port=PROXY_PORT)}</span>" if proxy_up
                    else f"<span class='badge'>{_i18n.tr('swap.px_stopped')}</span>")
    settings_form = f"""
<h2>{_i18n.tr('swap.settings')}</h2>
<div class='card'>
<form method='post' action='/swap/save'>
<label style='display:block;margin-bottom:8px'><input type='checkbox' name='enabled' value='1'{' checked' if s.get('enabled') else ''} style='width:auto;margin-right:6px'>
{_i18n.tr('swap.enable_auto')}</label>
<label style='display:block;margin-bottom:8px'><input type='checkbox' name='proxy' value='1'{' checked' if proxy_on else ''} style='width:auto;margin-right:6px'>
{_i18n.tr('swap.keep_proxy').format(port=PROXY_PORT)}</label>
<div class='row'>
<span style='flex:1;min-width:220px'><span class='mut' style='font-size:12.5px'>{_i18n.tr('swap.pinned_label')}</span><br>
<textarea name='pinned' rows='4' placeholder='dagbs/qwen2.5-coder-14b'>{e(pinned_val)}</textarea></span>
<span><span class='mut' style='font-size:12.5px'>{_i18n.tr('swap.reserve_label')}</span><br>
<input name='reserve_mb' type='number' min='0' max='11000' step='100' value='{s["reserve_mb"]}' style='width:150px'
 data-tip='{e(_i18n.tr('swap.tip_reserve'))}'></span>
<span><span class='mut' style='font-size:12.5px'>{_i18n.tr('swap.max_loaded_label')}</span><br>
<input name='max_loaded' type='number' min='1' max='8' value='{s["max_loaded"]}' style='width:150px'
 data-tip='{e(_i18n.tr('swap.tip_max_loaded'))}'></span>
</div>
<br><button>{_i18n.tr('swap.save')}</button>
</form></div>"""

    # --- проксі ---
    bind_host = _proxy_bind_host()
    bind_lan = _bind_is_lan(bind_host)
    lan_badge = " <span class='badge warn'>LAN</span>" if bind_lan else ""
    px_bind_note = (f"<p class='err' style='margin:8px 0 0'>{_i18n.tr('swap.px_lan_warn').format(host=e(bind_host))}</p>"
                    if bind_lan else
                    f"<p class='mut' style='font-size:12.5px;margin:8px 0 0'>{_i18n.tr('swap.px_bind_hint')}</p>")
    proxy_card = f"""
<h2>{_i18n.tr('swap.px_card_title').format(port=PROXY_PORT)}</h2>
<div class='card'>
<div class='kv'><span>{_i18n.tr('swap.status')}</span><span>{proxy_status}</span></div>
<div class='kv'><span>{_i18n.tr('swap.mode')}</span><span>{_i18n.tr('swap.mode_on') if s.get('enabled') else _i18n.tr('swap.mode_off')}</span></div>
<div class='kv'><span>{_i18n.tr('swap.px_bind_label')}</span><span>{e(bind_host)}{lan_badge}</span></div>
<form method='post' action='/swap/proxy' style='margin-top:10px'>
<button class='{"danger" if proxy_up else "gray"}'>{_i18n.tr('swap.px_restart') if proxy_up else _i18n.tr('swap.px_start')}</button>
</form>
{px_bind_note}
<p class='mut' style='font-size:12.5px;margin-bottom:4px'>{_i18n.tr('swap.connect_hint')}</p>
<pre>{_i18n.tr('swap.base_url')}  http://{HOST_IP}:{PROXY_PORT}/v1
Open WebUI:   Settings -> Connections -> Ollama API -> http://{HOST_IP}:{PROXY_PORT}
Continue.dev: apiBase "http://{HOST_IP}:{PROXY_PORT}/v1"</pre>
<p class='mut' style='font-size:12px'>{_i18n.tr('swap.px_how')}</p>
</div>"""

    # --- список моделей ---
    rows = ""
    for m in (ollama_models_cached() or {}).get("models", []):
        name = m.get("name", "?")
        pin = " <span class='badge warn'>pinned</span>" if is_pinned(name, s) else ""
        loaded = (f" <span class='badge ok'>{_i18n.tr('swap.loaded_badge')}</span>" if any(
            _same_model(x.get("name", ""), name) for x in models) else "")
        unload_btn = (_act("unload", name, _i18n.tr("swap.unload_btn"), "gray",
                           _i18n.tr("swap.unload_tip"))
                      if not is_pinned(name, s)
                      else f"<span class='mut' data-tip='{e(_i18n.tr('swap.pinned_locked_tip'))}'>pinned</span>")
        rows += (f"<tr><td><b>{e(name)}</b>{pin}{loaded}</td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td>"
                 f"<td>{_act('load', name, _i18n.tr('swap.load_via_swap'), 'gray', _i18n.tr('swap.load_tip'))} "
                 f"{unload_btn}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='3'>{_i18n.tr('swap.no_models')}</td></tr>"

    # --- журнал ---
    log_rows = ""
    for ev in read_log(50):
        cls = "ok" if ev.get("action") == "load" else "err"
        log_rows += (f"<tr><td class='mut'>{e(str(ev.get('t', ''))[:19])}</td>"
                     f"<td><span class='{cls}'>{e(ev.get('action', ''))}</span></td>"
                     f"<td><b>{e(ev.get('model', ''))}</b></td>"
                     f"<td class='mut'>{e(ev.get('reason', ''))}</td></tr>")
    if not log_rows:
        log_rows = f"<tr><td colspan='4'>{_i18n.tr('swap.no_events')}</td></tr>"

    # --- симуляція ---
    opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                   for m in (ollama_models_cached() or {}).get("models", []))
    empty_option = "<option value=''>" + _i18n.tr('swap.sim_pick') + '</option>' if not opts else ''
    sim_card = f"""
<h2>{_i18n.tr('swap.sim_h2')}</h2>
<div class='card'>
<form method='post' action='/swap/simulate' style='display:flex;gap:10px;flex-wrap:wrap'>
<select name='model' data-tip='{e(_i18n.tr('swap.sim_tip'))}'>{empty_option}{opts}</select>
<button class='gray'>{_i18n.tr('swap.sim_btn')}</button>
</form>
<p class='mut' style='font-size:12px;margin:8px 0 0'>{_i18n.tr('swap.sim_desc')}</p>
</div>"""

    body = f"""
{head(_i18n.tr('swap.title'), _i18n.tr('swap.desc'))}
{_note(msg)}{_note(err, 'err')}
<h2>{_i18n.tr('swap.state_h2')}</h2>
{state}
{settings_form}
{proxy_card}
<h2>{_i18n.tr('swap.models_h2')} <span class='mut' style='font-size:12px'>{_i18n.tr('swap.models_sub')}</span></h2>
<div class='card' style='overflow-x:auto'><table>
<tr><th>{_i18n.tr('swap.th_model')}</th><th>{_i18n.tr('swap.th_size')}</th><th>{_i18n.tr('swap.th_actions')}</th></tr>{rows}</table></div>
{sim_card}
<h2>{_i18n.tr('swap.log_h2')} <span class='mut' style='font-size:12px'>{_i18n.tr('swap.log_sub')}</span></h2>
<div class='card' style='overflow-x:auto'><table>
<tr><th>{_i18n.tr('swap.th_time')}</th><th>{_i18n.tr('swap.th_action')}</th><th>{_i18n.tr('swap.th_model')}</th><th>{_i18n.tr('swap.th_reason')}</th></tr>{log_rows}</table></div>"""
    return page(_i18n.tr("swap.title"), body, active="/swap")


@router.post("/swap/save")
async def swap_save(req: Request, enabled: str = Form(""), proxy: str = Form(""),
                    pinned: str = Form(""), reserve_mb: int = Form(2000),
                    max_loaded: int = Form(2)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    s = load_settings()
    s["enabled"] = enabled == "1"
    s["proxy"] = proxy == "1"
    s["pinned"] = [ln.strip() for ln in pinned.splitlines() if ln.strip() and NAME_RE.match(ln.strip())]
    s["reserve_mb"] = max(0, min(11000, reserve_mb))
    s["max_loaded"] = max(1, min(8, max_loaded))
    save_settings(s)
    audit("swap_save", f"enabled={s['enabled']} pinned={len(s['pinned'])} "
                       f"reserve={s['reserve_mb']}MB max={s['max_loaded']} proxy={s['proxy']}")
    if s.get("proxy") and not tcp_up(PROXY_PORT, "127.0.0.1"):
        ok, m = start_proxy()
        audit("swap_proxy_start" if ok else "swap_proxy_fail", m)
        if not ok:
            return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.px_err').format(m=m))}", 303)
    return RedirectResponse(f"/swap?msg={quote(_i18n.tr('swap.saved'))}", 303)


@router.post("/swap/load")
async def swap_load(req: Request, model: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(model):
        return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.bad_name_ui'))}", 303)
    audit("swap_load", model)
    ok, m, _acts = ensure_model_loaded(model)
    if ok:
        audit("swap_load_ok", m)
        return RedirectResponse(f"/swap?msg={quote(m)}", 303)
    audit("swap_load_fail", m)
    return RedirectResponse(f"/swap?err={quote(m)}", 303)


@router.post("/swap/unload")
def swap_unload(req: Request, model: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(model):
        return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.bad_name_ui'))}", 303)
    s = load_settings()
    if is_pinned(model, s):
        audit("swap_unload_reject", f"{model}: pinned")
        return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.pinned_block').format(model=model))}", 303)
    res = ollama_api("/api/generate", "POST", {"model": model, "keep_alive": 0}, timeout=60)
    if res is None:
        return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.ollama_no_answer').format(model=model))}", 303)
    log_event("unload", model, "вручну з панелі")
    audit("swap_unload", model)
    return RedirectResponse(f"/swap?msg={quote(_i18n.tr('swap.unloaded').format(model=model))}", 303)


@router.post("/swap/simulate")
async def swap_simulate(req: Request, model: str = Form("")):
    """Тест: ensure_model_loaded без реального запиту до LLM (тільки load/unload логіка)."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not NAME_RE.match(model):
        return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.bad_name_ui'))}", 303)
    audit("swap_simulate", model)
    ok, m, acts = ensure_model_loaded(model)
    log_event("load" if ok else "unload", model, "simulate: " + (m if ok else m))
    # note йде через query у _note(), який екранує e() на межі рендеру: сирого
    # HTML і власного e() тут бути не повинно (подвійне екранування / XSS)
    detail = "; ".join(acts) if acts else _i18n.tr("swap.no_actions")
    note = f"{_i18n.tr('swap.sim_for').format(model=model)}: {m} ({detail})"
    return RedirectResponse(f"/swap?{'msg' if ok else 'err'}={quote(note)}", 303)


@router.post("/swap/proxy")
async def swap_proxy(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ok, m = start_proxy()
    audit("swap_proxy_start" if ok else "swap_proxy_fail", m)
    if ok:
        return RedirectResponse(f"/swap?msg={quote(_i18n.tr('swap.px_on_11436').format(m=m))}", 303)
    return RedirectResponse(f"/swap?err={quote(_i18n.tr('swap.px_err').format(m=m))}", 303)


# ---- NAV (для common.py): ----
# NAV-рядок:  ("Swap моделей", "/swap"),
# _NAV_KEYS:  "/swap": "nav.swap",
