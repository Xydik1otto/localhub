#!/usr/bin/env python3
"""LocalHub v2 — трекінг використання: запити, токени, енергія GPU.

Снапшоти (daemon-thread кожні 15 хв + при відкритті сторінки з дедупом 5 хв)
пишуться в DATA/usage_history.jsonl: {t, gpu_power_w, gpu_util, models_loaded}.
Енергія — інтеграція power.draw по часу (трапеція) -> кВт·год за 24 год / 7 днів.
Запити — з apigw_log.jsonl, swap-події — з swap_log.jsonl.
Токени — через record_usage(model, pt, et) з інших модулів (usage_tokens.jsonl).
"""
import json, threading, time
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import (DATA, audit, e, gpu_info, head, ollama_api, page,
                    read_json_compat, run_cmd, session_ok, set_ip)

import i18n as _i18n

# Ключі сторінки «Використання» (реєстрація модуля; uk-значення дослівні)
_i18n.register("usage", {
    "subtitle": {"uk": "Запити API-шлюзу, токени, енергія GPU — снапшот кожні 15 хв та при відкритті сторінки (раз на 5 хв)",
                 "en": "API gateway requests, tokens, GPU energy — snapshot every 15 min and when the page is opened (once per 5 min)",
                 "zh": "API 网关请求、token、GPU 能耗——每 15 分钟及打开页面时生成快照（最多每 5 分钟一次）",
                 "hi": "API गेटवे अनुरोध, टोकन, GPU ऊर्जा — हर 15 मिनट और पेज खोलने पर स्नैपशॉट (अधिकतम 5 मिनट में एक बार)",
                 "es": "Solicitudes del gateway API, tokens, energía de la GPU — instantánea cada 15 min y al abrir la página (una vez cada 5 min)",
                 "fr": "Requêtes de la passerelle API, tokens, énergie GPU — instantané toutes les 15 min et à l'ouverture de la page (une fois toutes les 5 min)",
                 "ar": "طلبات بوابة API والرموز وطاقة GPU — لقطة كل 15 دقيقة وعند فتح الصفحة (مرة واحدة كحد أقصى كل 5 دقائق)",
                 "pt": "Pedidos do gateway API, tokens, energia da GPU — instantâneo a cada 15 min e ao abrir a página (no máximo uma vez a cada 5 min)",
                 "de": "API-Gateway-Anfragen, Token, GPU-Energie — Snapshot alle 15 Min. und beim Öffnen der Seite (höchstens alle 5 Min.)",
                 "ja": "APIゲートウェイのリクエスト、トークン、GPUエネルギー — 15分ごととページを開いたときにスナップショット（最短5分間隔）"},
    "spark_empty": {"uk": "Поки недостатньо даних — снапшот робиться кожні 15 хв (і при відкритті цієї сторінки, максимум раз на 5 хв).",
                    "en": "Not enough data yet — a snapshot is taken every 15 min (and when this page is opened, at most once per 5 min).",
                    "zh": "数据尚不足——每 15 分钟生成一次快照（打开此页面时也会生成，最多每 5 分钟一次）。",
                    "hi": "अभी पर्याप्त डेटा नहीं है — स्नैपशॉट हर 15 मिनट में लिया जाता है (इस पेज को खोलने पर भी, अधिकतम 5 मिनट में एक बार)।",
                    "es": "Aún no hay suficientes datos — la instantánea se toma cada 15 min (y al abrir esta página, como máximo una vez cada 5 min).",
                    "fr": "Pas encore assez de données — un instantané est pris toutes les 15 min (et à l'ouverture de cette page, au plus une fois toutes les 5 min).",
                    "ar": "لا توجد بيانات كافية بعد — تُؤخذ اللقطة كل 15 دقيقة (وأيضًا عند فتح هذه الصفحة، مرة واحدة كحد أقصى كل 5 دقائق).",
                    "pt": "Ainda não há dados suficientes — o instantâneo é feito a cada 15 min (e ao abrir esta página, no máximo uma vez a cada 5 min).",
                    "de": "Noch nicht genug Daten — ein Snapshot wird alle 15 Min. erstellt (auch beim Öffnen dieser Seite, höchstens alle 5 Min.).",
                    "ja": "まだデータが足りません — スナップショットは15分ごとに作成されます（このページを開いたときも、最短5分間隔）。"},
    "w_tpl": {"uk": "{x} Вт", "en": "{x} W", "zh": "{x} 瓦", "hi": "{x} W",
              "es": "{x} W", "fr": "{x} W", "ar": "{x} واط", "pt": "{x} W",
              "de": "{x} W", "ja": "{x} W"},
    "h_power24": {"uk": "Потужність GPU за 24 години", "en": "GPU power over 24 hours",
                  "zh": "24 小时 GPU 功耗", "hi": "24 घंटे में GPU शक्ति",
                  "es": "Potencia de la GPU en 24 horas", "fr": "Puissance GPU sur 24 heures",
                  "ar": "استطاعة GPU خلال 24 ساعة", "pt": "Potência da GPU em 24 horas",
                  "de": "GPU-Leistung über 24 Stunden", "ja": "24時間のGPU消費電力"},
    "svg_zero": {"uk": "0 Вт", "en": "0 W", "zh": "0 瓦", "hi": "0 W",
                 "es": "0 W", "fr": "0 W", "ar": "0 واط", "pt": "0 W",
                 "de": "0 W", "ja": "0 W"},
    "svg_avgmax": {"uk": "сер {x} Вт · макс {y} Вт", "en": "avg {x} W · max {y} W",
                   "zh": "平均 {x} 瓦 · 峰值 {y} 瓦", "hi": "औसत {x} W · अधिकतम {y} W",
                   "es": "media {x} W · máx {y} W", "fr": "moy. {x} W · max {y} W",
                   "ar": "متوسط {x} واط · الحد الأقصى {y} واط", "pt": "média {x} W · máx {y} W",
                   "de": "Ø {x} W · max {y} W", "ja": "平均 {x} W · 最大 {y} W"},
    "bars_empty": {"uk": "Даних ще немає.", "en": "No data yet.",
                   "zh": "暂无数据。", "hi": "अभी कोई डेटा नहीं है।",
                   "es": "Aún no hay datos.", "fr": "Pas encore de données.",
                   "ar": "لا توجد بيانات بعد.", "pt": "Ainda não há dados.",
                   "de": "Noch keine Daten.", "ja": "まだデータがありません。"},
    "flash_saved": {"uk": "Ціну електроенергії збережено.", "en": "Electricity price saved.",
                    "zh": "电价已保存。", "hi": "बिजली की कीमत सहेजी गई।",
                    "es": "Precio de la electricidad guardado.", "fr": "Prix de l'électricité enregistré.",
                    "ar": "تم حفظ سعر الكهرباء.", "pt": "Preço da eletricidade guardado.",
                    "de": "Strompreis gespeichert.", "ja": "電気料金を保存しました。"},
    "flash_err": {"uk": "Некоректне значення ціни — введіть число.", "en": "Invalid price value — enter a number.",
                  "zh": "价格值无效——请输入数字。", "hi": "कीमत का मान अमान्य है — संख्या दर्ज करें।",
                  "es": "Valor de precio no válido — introduzca un número.", "fr": "Valeur de prix invalide — saisissez un nombre.",
                  "ar": "قيمة السعر غير صالحة — أدخل رقمًا.", "pt": "Valor de preço inválido — introduza um número.",
                  "de": "Ungültiger Preiswert — eine Zahl eingeben.", "ja": "価格の値が無効です — 数値を入力してください。"},
    "card_tokens": {"uk": "Токенів за 24 год (prompt+eval)", "en": "Tokens in 24 h (prompt+eval)",
                    "zh": "24 小时 token 数（prompt+eval）", "hi": "24 घंटे में टोकन (prompt+eval)",
                    "es": "Tokens en 24 h (prompt+eval)", "fr": "Tokens sur 24 h (prompt+eval)",
                    "ar": "الرموز خلال 24 ساعة (prompt+eval)", "pt": "Tokens em 24 h (prompt+eval)",
                    "de": "Token in 24 Std. (prompt+eval)", "ja": "24時間のトークン（prompt+eval）"},
    "card_reqs": {"uk": "Запитів за 24 год (успішних {x})", "en": "Requests in 24 h ({x} successful)",
                  "zh": "24 小时请求数（成功 {x}）", "hi": "24 घंटे में अनुरोध ({x} सफल)",
                  "es": "Solicitudes en 24 h ({x} con éxito)", "fr": "Requêtes sur 24 h ({x} réussies)",
                  "ar": "الطلبات خلال 24 ساعة ({x} ناجحة)", "pt": "Pedidos em 24 h ({x} com êxito)",
                  "de": "Anfragen in 24 Std. ({x} erfolgreich)", "ja": "24時間のリクエスト（成功 {x}）"},
    "card_kwh": {"uk": "кВт·год GPU за 24 год", "en": "kWh GPU in 24 h",
                 "zh": "24 小时 GPU 千瓦时", "hi": "24 घंटे में GPU kWh",
                 "es": "kWh de GPU en 24 h", "fr": "kWh GPU sur 24 h",
                 "ar": "كيلوواط ساعة GPU خلال 24 ساعة", "pt": "kWh de GPU em 24 h",
                 "de": "kWh GPU in 24 Std.", "ja": "24時間のGPU消費電力量（kWh）"},
    "card_avg_w": {"uk": "Середня потужність GPU за 24 год", "en": "Average GPU power in 24 h",
                   "zh": "24 小时 GPU 平均功率", "hi": "24 घंटे में औसत GPU शक्ति",
                   "es": "Potencia media de la GPU en 24 h", "fr": "Puissance moyenne du GPU sur 24 h",
                   "ar": "متوسط استطاعة GPU خلال 24 ساعة", "pt": "Potência média da GPU em 24 h",
                   "de": "Durchschnittliche GPU-Leistung in 24 Std.", "ja": "24時間のGPU平均電力"},
    "kv_kwh24": {"uk": "кВт·год за 24 год", "en": "kWh in 24 h",
                 "zh": "24 小时千瓦时", "hi": "24 घंटे में kWh",
                 "es": "kWh en 24 h", "fr": "kWh sur 24 h",
                 "ar": "كيلوواط ساعة خلال 24 ساعة", "pt": "kWh em 24 h",
                 "de": "kWh in 24 Std.", "ja": "24時間のkWh"},
    "kv_kwh7": {"uk": "кВт·год за 7 днів", "en": "kWh in 7 days",
                "zh": "7 天千瓦时", "hi": "7 दिनों में kWh",
                "es": "kWh en 7 días", "fr": "kWh sur 7 jours",
                "ar": "كيلوواط ساعة خلال 7 أيام", "pt": "kWh em 7 dias",
                "de": "kWh in 7 Tagen", "ja": "7日間のkWh"},
    "kv_cost24": {"uk": "≈ вартість за 24 год", "en": "≈ cost for 24 h",
                  "zh": "≈ 24 小时费用", "hi": "≈ 24 घंटे की लागत",
                  "es": "≈ coste de 24 h", "fr": "≈ coût sur 24 h",
                  "ar": "≈ التكلفة خلال 24 ساعة", "pt": "≈ custo de 24 h",
                  "de": "≈ Kosten für 24 Std.", "ja": "≈ 24時間のコスト"},
    "kv_cost7": {"uk": "≈ вартість за 7 днів", "en": "≈ cost for 7 days",
                 "zh": "≈ 7 天费用", "hi": "≈ 7 दिनों की लागत",
                 "es": "≈ coste de 7 días", "fr": "≈ coût sur 7 jours",
                 "ar": "≈ التكلفة خلال 7 أيام", "pt": "≈ custo de 7 dias",
                 "de": "≈ Kosten für 7 Tage", "ja": "≈ 7日間のコスト"},
    "uah_tpl": {"uk": "{x} ₴", "en": "{x} ₴", "zh": "{x} ₴", "hi": "{x} ₴",
                "es": "{x} ₴", "fr": "{x} ₴", "ar": "{x} ₴", "pt": "{x} ₴",
                "de": "{x} ₴", "ja": "{x} ₴"},
    "kv_cost_lbl": {"uk": "Вартість", "en": "Cost", "zh": "费用", "hi": "लागत",
                    "es": "Coste", "fr": "Coût", "ar": "التكلفة", "pt": "Custo",
                    "de": "Kosten", "ja": "コスト"},
    "kv_cost_hint": {"uk": "вкажіть ціну кВт·год у формі нижче", "en": "enter the kWh price in the form below",
                     "zh": "请在下方表单中填写每千瓦时的价格", "hi": "नीचे फ़ॉर्म में kWh की कीमत दर्ज करें",
                     "es": "indique el precio del kWh en el formulario inferior", "fr": "indiquez le prix du kWh dans le formulaire ci-dessous",
                     "ar": "أدخل سعر الكيلوواط ساعة في النموذج أدناه", "pt": "indique o preço do kWh no formulário abaixo",
                     "de": "kWh-Preis im Formular unten eingeben", "ja": "下のフォームで1 kWhあたりの価格を入力してください"},
    "kv_prec_lbl": {"uk": "Точність", "en": "Accuracy", "zh": "精度", "hi": "सटीकता",
                    "es": "Precisión", "fr": "Précision", "ar": "الدقة", "pt": "Precisão",
                    "de": "Genauigkeit", "ja": "精度"},
    "kv_prec_hint": {"uk": "поки замало точок — оцінка приблизна", "en": "too few points yet — the estimate is approximate",
                     "zh": "数据点还太少——估算仅为近似值", "hi": "अभी बहुत कम बिंदु हैं — अनुमान लगभग है",
                     "es": "aún hay pocos puntos — la estimación es aproximada", "fr": "trop peu de points pour l'instant — l'estimation est approximative",
                     "ar": "نقاط قليلة جدًا حتى الآن — التقدير تقريبي", "pt": "ainda há poucos pontos — a estimativa é aproximada",
                     "de": "noch zu wenige Punkte — die Schätzung ist ungefähr", "ja": "まだデータ点が少なすぎます — 推定は概算です"},
    "reqs_tpl": {"uk": "{x} запитів", "en": "{x} requests", "zh": "{x} 个请求", "hi": "{x} अनुरोध",
                 "es": "{x} solicitudes", "fr": "{x} requêtes", "ar": "{x} طلبات", "pt": "{x} pedidos",
                 "de": "{x} Anfragen", "ja": "{x} リクエスト"},
    "ok_pct_tpl": {"uk": "{x}% ок", "en": "{x}% ok", "zh": "{x}% 正常", "hi": "{x}% ठीक",
                   "es": "{x}% ok", "fr": "{x}% ok", "ar": "{x}% سليم", "pt": "{x}% ok",
                   "de": "{x}% ok", "ja": "{x}% OK"},
    "keys_empty": {"uk": "За 24 год запитів через API-шлюз не було", "en": "No requests through the API gateway in 24 h",
                   "zh": "24 小时内没有经 API 网关的请求", "hi": "24 घंटे में API गेटवे से कोई अनुरोध नहीं",
                   "es": "En 24 h no hubo solicitudes por el gateway API", "fr": "Aucune requête via la passerelle API en 24 h",
                   "ar": "خلال 24 ساعة لم تكن هناك طلبات عبر بوابة API", "pt": "Em 24 h não houve pedidos pelo gateway API",
                   "de": "In 24 Std. keine Anfragen über das API-Gateway", "ja": "24時間以内にAPIゲートウェイ経由のリクエストはありません"},
    "swap_empty": {"uk": "За 7 днів swap-подій не було", "en": "No swap events in 7 days",
                   "zh": "7 天内没有 swap 事件", "hi": "7 दिनों में कोई swap घटना नहीं",
                   "es": "En 7 días no hubo eventos de swap", "fr": "Aucun événement de swap en 7 jours",
                   "ar": "خلال 7 أيام لم تكن هناك أحداث swap", "pt": "Em 7 dias não houve eventos de swap",
                   "de": "In 7 Tagen keine Swap-Ereignisse", "ja": "7日間以内にswapイベントはありません"},
    "h_tokens": {"uk": "Токени", "en": "Tokens", "zh": "Token", "hi": "टोकन",
                 "es": "Tokens", "fr": "Tokens", "ar": "الرموز", "pt": "Tokens",
                 "de": "Token", "ja": "トークン"},
    "th_prompt24": {"uk": "prompt за 24 год", "en": "prompt in 24 h",
                    "zh": "prompt（24 小时）", "hi": "prompt (24 घंटे)",
                    "es": "prompt en 24 h", "fr": "prompt sur 24 h",
                    "ar": "prompt خلال 24 ساعة", "pt": "prompt em 24 h",
                    "de": "prompt in 24 Std.", "ja": "prompt（24時間）"},
    "th_eval24": {"uk": "eval за 24 год", "en": "eval in 24 h",
                  "zh": "eval（24 小时）", "hi": "eval (24 घंटे)",
                  "es": "eval en 24 h", "fr": "eval sur 24 h",
                  "ar": "eval خلال 24 ساعة", "pt": "eval em 24 h",
                  "de": "eval in 24 Std.", "ja": "eval（24時間）"},
    "th_total7": {"uk": "Всього за 7 днів", "en": "Total in 7 days",
                  "zh": "7 天合计", "hi": "7 दिनों में कुल",
                  "es": "Total en 7 días", "fr": "Total sur 7 jours",
                  "ar": "الإجمالي خلال 7 أيام", "pt": "Total em 7 dias",
                  "de": "Gesamt in 7 Tagen", "ja": "7日間の合計"},
    "tok_inactive": {"uk": "Облік токенів поки неактивний — полів токенів у apigw_log немає. Після підключення record_usage(model, prompt_t, eval_t) в app_apigw / app_swap сюди з'явиться статистика (prompt/eval токени по моделях).",
                     "en": "Token accounting is not active yet — there are no token fields in apigw_log. Once record_usage(model, prompt_t, eval_t) is wired up in app_apigw / app_swap, statistics will appear here (prompt/eval tokens per model).",
                     "zh": "Token 统计尚未启用——apigw_log 中没有 token 字段。在 app_apigw / app_swap 中接入 record_usage(model, prompt_t, eval_t) 后，这里会出现统计（各模型的 prompt/eval token）。",
                     "hi": "टोकन अकाउंटिंग अभी निष्क्रिय है — apigw_log में टोकन फ़ील्ड नहीं हैं। app_apigw / app_swap में record_usage(model, prompt_t, eval_t) जोड़ने के बाद यहाँ आंकड़े दिखेंगे (मॉडल के अनुसार prompt/eval टोकन)।",
                     "es": "El registro de tokens aún no está activo — no hay campos de tokens en apigw_log. Tras conectar record_usage(model, prompt_t, eval_t) en app_apigw / app_swap, aquí aparecerán las estadísticas (tokens prompt/eval por modelo).",
                     "fr": "Le suivi des tokens n'est pas encore actif — aucun champ de tokens dans apigw_log. Une fois record_usage(model, prompt_t, eval_t) branché dans app_apigw / app_swap, les statistiques apparaîtront ici (tokens prompt/eval par modèle).",
                     "ar": "محاسبة الرموز غير مفعلة بعد — لا توجد حقول رموز في apigw_log. بعد توصيل record_usage(model, prompt_t, eval_t) في app_apigw / app_swap ستظهر الإحصائيات هنا (رموز prompt/eval لكل نموذج).",
                     "pt": "A contabilidade de tokens ainda não está ativa — não há campos de tokens no apigw_log. Depois de ligar record_usage(model, prompt_t, eval_t) em app_apigw / app_swap, as estatísticas aparecerão aqui (tokens prompt/eval por modelo).",
                     "de": "Die Token-Erfassung ist noch nicht aktiv — keine Token-Felder in apigw_log. Sobald record_usage(model, prompt_t, eval_t) in app_apigw / app_swap angebunden ist, erscheinen hier Statistiken (prompt/eval-Token pro Modell).",
                     "ja": "トークンの計測はまだ無効です — apigw_log にトークン項目がありません。app_apigw / app_swap で record_usage(model, prompt_t, eval_t) を接続すると、ここに統計が表示されます（モデル別の prompt/eval トークン）。"},
    "h_energy": {"uk": "Енергія та вартість", "en": "Energy and cost",
                 "zh": "能耗与费用", "hi": "ऊर्जा और लागत",
                 "es": "Energía y coste", "fr": "Énergie et coût",
                 "ar": "الطاقة والتكلفة", "pt": "Energia e custo",
                 "de": "Energie und Kosten", "ja": "エネルギーとコスト"},
    "h_top7": {"uk": "Топ моделей за 7 днів (успішні запити)", "en": "Top models in 7 days (successful requests)",
               "zh": "7 天热门模型（成功请求）", "hi": "7 दिनों में शीर्ष मॉडल (सफल अनुरोध)",
               "es": "Modelos principales en 7 días (solicitudes con éxito)", "fr": "Top modèles sur 7 jours (requêtes réussies)",
               "ar": "أفضل النماذج خلال 7 أيام (طلبات ناجحة)", "pt": "Top de modelos em 7 dias (pedidos com êxito)",
               "de": "Top-Modelle in 7 Tagen (erfolgreiche Anfragen)", "ja": "7日間の上位モデル（成功リクエスト）"},
    "h_keys24": {"uk": "Активність ключів API-шлюзу за 24 години", "en": "API gateway key activity in 24 hours",
                 "zh": "24 小时内 API 网关密钥活动", "hi": "24 घंटे में API गेटवे कुंजी गतिविधि",
                 "es": "Actividad de claves del gateway API en 24 horas", "fr": "Activité des clés de la passerelle API sur 24 heures",
                 "ar": "نشاط مفاتيح بوابة API خلال 24 ساعة", "pt": "Atividade das chaves do gateway API em 24 horas",
                 "de": "API-Gateway-Schlüsselaktivität in 24 Stunden", "ja": "24時間のAPIゲートウェイキーの利用状況"},
    "th_key_prefix": {"uk": "Префікс ключа", "en": "Key prefix", "zh": "密钥前缀", "hi": "कुंजी उपसर्ग",
                      "es": "Prefijo de clave", "fr": "Préfixe de clé", "ar": "بادئة المفتاح", "pt": "Prefixo da chave",
                      "de": "Schlüsselpräfix", "ja": "キーのプレフィックス"},
    "th_reqs": {"uk": "Запитів", "en": "Requests", "zh": "请求数", "hi": "अनुरोध",
                "es": "Solicitudes", "fr": "Requêtes", "ar": "الطلبات", "pt": "Pedidos",
                "de": "Anfragen", "ja": "リクエスト"},
    "th_errors": {"uk": "Помилок", "en": "Errors", "zh": "错误数", "hi": "त्रुटियाँ",
                  "es": "Errores", "fr": "Erreurs", "ar": "الأخطاء", "pt": "Erros",
                  "de": "Fehler", "ja": "エラー"},
    "th_success": {"uk": "Успішність", "en": "Success rate", "zh": "成功率", "hi": "सफलता दर",
                   "es": "Éxito", "fr": "Réussite", "ar": "نسبة النجاح", "pt": "Êxito",
                   "de": "Erfolgsquote", "ja": "成功率"},
    "h_swap7": {"uk": "Swap-події за 7 днів", "en": "Swap events in 7 days",
                "zh": "7 天内的 swap 事件", "hi": "7 दिनों में swap घटनाएँ",
                "es": "Eventos de swap en 7 días", "fr": "Événements de swap sur 7 jours",
                "ar": "أحداث swap خلال 7 أيام", "pt": "Eventos de swap em 7 dias",
                "de": "Swap-Ereignisse in 7 Tagen", "ja": "7日間のswapイベント"},
    "th_loads": {"uk": "Завантажень (load)", "en": "Loads (load)", "zh": "加载次数（load）", "hi": "लोड (load)",
                 "es": "Cargas (load)", "fr": "Chargements (load)", "ar": "التحميلات (load)", "pt": "Carregamentos (load)",
                 "de": "Ladevorgänge (load)", "ja": "ロード回数（load）"},
    "th_unloads": {"uk": "Вивантажень (unload)", "en": "Unloads (unload)", "zh": "卸载次数（unload）", "hi": "अनलोड (unload)",
                   "es": "Descargas (unload)", "fr": "Déchargements (unload)", "ar": "التفريغات (unload)", "pt": "Descarregamentos (unload)",
                   "de": "Entladevorgänge (unload)", "ja": "アンロード回数（unload）"},
    "th_total": {"uk": "Всього", "en": "Total", "zh": "合计", "hi": "कुल",
                 "es": "Total", "fr": "Total", "ar": "الإجمالي", "pt": "Total",
                 "de": "Gesamt", "ja": "合計"},
    "h_price": {"uk": "Ціна електроенергії", "en": "Electricity price", "zh": "电价", "hi": "बिजली की कीमत",
                "es": "Precio de la electricidad", "fr": "Prix de l'électricité", "ar": "سعر الكهرباء", "pt": "Preço da eletricidade",
                "de": "Strompreis", "ja": "電気料金"},
    "ph_price": {"uk": "напр. 6.50", "en": "e.g. 6.50", "zh": "例如 6.50", "hi": "जैसे 6.50",
                 "es": "p. ej. 6,50", "fr": "p. ex. 6,50", "ar": "مثال: 6.50", "pt": "p. ex. 6,50",
                 "de": "z. B. 6,50", "ja": "例: 6.50"},
    "uah_per_kwh": {"uk": "грн за кВт·год", "en": "UAH per kWh", "zh": "格里夫纳/千瓦时", "hi": "ग्रिवना प्रति kWh",
                    "es": "UAH por kWh", "fr": "UAH par kWh", "ar": "هريفنيا لكل كيلوواط ساعة", "pt": "UAH por kWh",
                    "de": "UAH pro kWh", "ja": "1 kWhあたりのUAH"},
    "price_hint": {"uk": "Використовується для приблизного перерахунку кВт·год у гривні.",
                   "en": "Used for an approximate conversion of kWh into hryvnias.",
                   "zh": "用于将千瓦时近似换算为格里夫纳。",
                   "hi": "kWh को ग्रिवना में लगभग बदलने के लिए उपयोग किया जाता है।",
                   "es": "Se usa para convertir aproximadamente kWh a grivnas.",
                   "fr": "Sert à convertir approximativement les kWh en hryvnias.",
                   "ar": "يُستخدم للتحويل التقريبي للكيلوواط ساعة إلى هريفنيا.",
                   "pt": "Usado para uma conversão aproximada de kWh em hryvnias.",
                   "de": "Wird für die ungefähre Umrechnung von kWh in Grywnja verwendet.",
                   "ja": "kWhをグリブナに概算換算するために使用します。"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

HIST_FILE = DATA / "usage_history.jsonl"
TOKENS_FILE = DATA / "usage_tokens.jsonl"
SETTINGS_FILE = DATA / "usage_settings.json"
APIGW_LOG = DATA / "apigw_log.jsonl"
SWAP_LOG = DATA / "swap_log.jsonl"

MAX_LINES = 10000
SNAP_INTERVAL = 15 * 60      # фоновий цикл: 15 хв
SNAP_MIN_GAP = 5 * 60        # дедуп снапшота при відкритті сторінки: 5 хв
MAX_GAP = SNAP_INTERVAL * 2.5   # сегменти історії з більшим проміжком не інтегруємо
H24 = 24 * 3600
H7 = 7 * 24 * 3600

_lock = threading.Lock()        # файл usage_history
_tok_lock = threading.Lock()    # файл usage_tokens
_snap_lock = threading.Lock()
_snap_running = [False]
_last_t = [0.0]


# ---------- файловий каркас ----------
def _append(rec: dict):
    with _lock:
        try:
            lines = HIST_FILE.read_text().splitlines() if HIST_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            HIST_FILE.write_text("\n".join(lines) + "\n")
        except OSError:
            pass


def _read_jsonl(path):
    try:
        out = []
        for line in read_json_compat(path).splitlines():
            try:
                d = json.loads(line)
                if isinstance(d, dict):
                    out.append(d)
            except (ValueError, TypeError):
                continue
        return out
    except OSError:
        return []


def _parse_ts(v):
    """ISO-рядок або число -> epoch секунд; інакше None."""
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


# ---------- збір снапшотів ----------
def _measure_power():
    """Середній power.draw (Вт) з 3 замірів через 2 с; None якщо nvidia-smi недоступний."""
    vals = []
    for i in range(3):
        if i:
            time.sleep(2)
        out = run_cmd(["nvidia-smi", "--query-gpu=power.draw",
                       "--format=csv,noheader,nounits"], timeout=10)
        for line in (out or "").splitlines():
            s = line.strip().split(",")[0].replace(",", ".").replace("[", " ").strip()
            try:
                vals.append(float(s))
            except ValueError:
                continue
    return sum(vals) / len(vals) if vals else None


def _snapshot():
    pw = _measure_power()
    u, _mu, _mt = gpu_info()
    ps = ollama_api("/api/ps") or {}
    models = [{"model": m.get("name", ""), "size_vram": m.get("size_vram", 0)}
              for m in ps.get("models", []) if isinstance(m, dict)]
    rec = {"t": int(time.time()),
           "gpu_power_w": round(pw, 1) if pw is not None else None,
           "gpu_util": u, "models_loaded": models}
    _append(rec)
    _last_t[0] = rec["t"]


def _loop():
    while True:
        try:
            _snapshot()
        except Exception:
            pass
        time.sleep(SNAP_INTERVAL)


def _start_thread():
    threading.Thread(target=_loop, daemon=True, name="lh-usage").start()


def _maybe_snapshot():
    """Снапшот при відкритті сторінки, не частіше ніж раз на 5 хв; не блокує запит."""
    with _snap_lock:
        if _snap_running[0] or time.time() - _last_t[0] < SNAP_MIN_GAP:
            return
        _snap_running[0] = True

    def _run():
        try:
            _snapshot()
        except Exception:
            pass
        finally:
            _snap_running[0] = False

    threading.Thread(target=_run, daemon=True, name="lh-usage-once").start()


_start_thread()


# ---------- токени (викликається з інших модулів) ----------
def record_usage(model, prompt_t, eval_t):
    """Запис використання токенів: DATA/usage_tokens.jsonl {t, model, pt, et}.

    t — UTC ISO. Безпечна для виклику з будь-якого місця (напр. app_apigw, app_swap).
    """
    try:
        rec = {"t": datetime.utcnow().isoformat(timespec="seconds") + "Z",
               "model": model or "-", "pt": int(prompt_t or 0), "et": int(eval_t or 0)}
        with _tok_lock:
            lines = TOKENS_FILE.read_text().splitlines() if TOKENS_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            TOKENS_FILE.write_text("\n".join(lines) + "\n")
    except (OSError, TypeError, ValueError):
        pass


def _token_stats(now):
    """Токени за 24 год/7 днів: total, per-model; None якщо даних ще немає."""
    recs = _read_jsonl(TOKENS_FILE)
    if not recs:
        return None
    tot = {"pt": 0, "et": 0, "n": 0}
    per = {}
    for r in recs:
        t = _parse_ts(r.get("t"))
        if t is None or now - t > H7:
            continue
        age24 = now - t <= H24
        pt = r.get("pt") if isinstance(r.get("pt"), (int, float)) else 0
        et = r.get("et") if isinstance(r.get("et"), (int, float)) else 0
        m = str(r.get("model") or "-")
        a = per.setdefault(m, {"pt": 0, "et": 0, "n": 0, "pt24": 0, "et24": 0})
        if age24:
            tot["pt"] += int(pt); tot["et"] += int(et); tot["n"] += 1
            a["pt24"] += int(pt); a["et24"] += int(et)
        a["pt"] += int(pt); a["et"] += int(et); a["n"] += 1
    return {"total": tot, "per": per, "any": any(a["n"] for a in per.values())}


# ---------- агрегація логів ----------
def _apigw_stats(now):
    tot24 = ok24 = ok7 = 0
    per_model_7 = {}
    keys_24 = {}
    for r in _read_jsonl(APIGW_LOG):
        t = _parse_ts(r.get("t"))
        if t is None:
            continue
        age = now - t
        if age > H7:
            continue
        ok = bool(r.get("ok"))
        model = str(r.get("model") or "-")
        if ok:
            ok7 += 1
            per_model_7[model] = per_model_7.get(model, 0) + 1
        if age <= H24:
            tot24 += 1
            if ok:
                ok24 += 1
            k = str(r.get("key_prefix") or "-")
            a = keys_24.setdefault(k, {"n": 0, "err": 0})
            a["n"] += 1
            if not ok:
                a["err"] += 1
    return {"tot24": tot24, "ok24": ok24, "ok7": ok7, "per_model_7": per_model_7,
            "keys_24": keys_24}


def _swap_stats(now):
    loads = unloads = 0
    per = {}
    for r in _read_jsonl(SWAP_LOG):
        t = _parse_ts(r.get("t"))
        if t is None or now - t > H7:
            continue
        act = str(r.get("action") or "")
        if act not in ("load", "unload"):
            continue
        if act == "load":
            loads += 1
        else:
            unloads += 1
        a = per.setdefault(str(r.get("model") or "-"), {"load": 0, "unload": 0})
        a[act] += 1
    return {"load": loads, "unload": unloads, "per": per}


# ---------- енергія ----------
def _energy(hist, now, window):
    """Трапецієвидна інтеграція power.draw -> (kwh, avg_w, n_pts).

    Проміжки між точками більші за MAX_GAP не враховуються (сервер/збір міг бути офлайн).
    """
    pts = sorted((r["t"], float(r["gpu_power_w"])) for r in hist
                 if isinstance(r.get("t"), (int, float)) and now - r["t"] <= window
                 and isinstance(r.get("gpu_power_w"), (int, float))
                 and 0 <= r["gpu_power_w"] < 100000)
    kwh = 0.0
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        dt = t1 - t0
        if dt <= 0 or dt > MAX_GAP:
            continue
        kwh += (p0 + p1) / 2 * dt / 3.6e6  # Вт·с -> кВт·год
    avg_w = sum(p for _, p in pts) / len(pts) if pts else None
    return kwh, avg_w, len(pts)


def _load_price():
    try:
        s = json.loads(read_json_compat(SETTINGS_FILE))
        return float(s.get("price_uah") or 0)
    except Exception:
        return 0.0


def _save_price(price: float):
    try:
        SETTINGS_FILE.write_text(json.dumps({"price_uah": price}), encoding="utf-8")
        return True
    except OSError:
        return False


# ---------- спарклайн потужності ----------
def _power_sparkline(recs) -> str:
    pts = [(r["t"], r["gpu_power_w"]) for r in recs
           if isinstance(r.get("t"), (int, float))
           and isinstance(r.get("gpu_power_w"), (int, float))
           and 0 <= r["gpu_power_w"] < 100000]
    if len(pts) < 2:
        return f"<p class='mut'>{_i18n.tr('usage.spark_empty')}</p>"
    W, H, PAD = 720, 150, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    vmax = max(50, max(p for _, p in pts) * 1.1)

    def xy(t, v):
        x = PAD + (t - t0) / span * (W - 2 * PAD)
        y = H - PAD - min(1.0, v / vmax) * (H - 2 * PAD)
        return x, y

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    last_x, last_y = xy(*pts[-1])
    t0_hm = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_hm = datetime.fromtimestamp(t1).strftime("%d.%m %H:%M")
    avg = sum(p for _, p in pts) / len(pts)
    mx = max(p for _, p in pts)
    ylab = _i18n.tr("usage.w_tpl").format(x=f"{vmax:.0f}")
    avgmax_txt = _i18n.tr("usage.svg_avgmax").format(x=f"{avg:.0f}", y=f"{mx:.0f}")
    return f"""
<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:{W}px;height:auto;display:block' role='img'
     aria-label='{e(_i18n.tr('usage.h_power24'))}'>
  <rect x='0' y='0' width='{W}' height='{H}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H - PAD}' x2='{W - PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{W - PAD}' y2='{PAD}' stroke='#1c222d' stroke-dasharray='4 4'/>
  <polyline points='{poly}' fill='none' stroke='#e3b341' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{last_x:.1f}' cy='{last_y:.1f}' r='3.5' fill='#e3b341'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>{e(ylab)}</text>
  <text x='{PAD + 4}' y='{H - PAD - 4}' fill='#8b94a6' font-size='11'>{_i18n.tr('usage.svg_zero')}</text>
  <text x='{PAD + 4}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t0_hm}</text>
  <text x='{W - PAD - 110}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t1_hm}</text>
  <text x='{W - PAD}' y='{PAD + 12}' fill='#8b94a6' font-size='11' text-anchor='end'>{avgmax_txt}</text>
</svg>"""


def _bar_rows(counts: dict, fmt_val=str):
    """Рядки .bar для топ-моделей та інших лічильників."""
    if not counts:
        return f"<p class='mut'>{_i18n.tr('usage.bars_empty')}</p>"
    mx = max(counts.values()) or 1
    rows = ""
    for name, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        pct = round(v / mx * 100)
        rows += (f"<div class='kv'><span><b>{e(name)}</b> <span class='mut'>({fmt_val(v)})</span></span>"
                 f"<div class='bar' style='flex:1;max-width:340px;margin:8px 0 0'><i style='width:{pct}%'></i></div></div>")
    return f"<div class='card'>{rows}</div>"


# ---------- сторінка ----------
@router.get("/usage", response_class=HTMLResponse)
def usage_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    _maybe_snapshot()

    now = time.time()
    hist = [r for r in _read_jsonl(HIST_FILE)
            if isinstance(r.get("t"), (int, float)) and now - r["t"] <= H7]
    hist24 = [r for r in hist if now - r["t"] <= H24]

    gw = _apigw_stats(now)
    sw = _swap_stats(now)
    tok = _token_stats(now)
    kwh24, avg_w, n_pts24 = _energy(hist24, now, H24)
    kwh7, _avg7, _n7 = _energy(hist, now, H7)
    price = _load_price()

    q = req.url.query
    if "ok=1" in q:
        note = f"<div class='top-note ok'>{_i18n.tr('usage.flash_saved')}</div>"
    elif "err=1" in q:
        note = f"<div class='top-note err'>{_i18n.tr('usage.flash_err')}</div>"
    else:
        note = ""

    # .stat картки
    tok_card = ""
    if tok and tok["any"]:
        tok_n = f"{tok['total']['pt'] + tok['total']['et']:,}".replace(",", "\u2009")
        tok_card = (f"<div class='card stat'><div class='v'>{tok_n}</div>"
                    f"<div class='l'>{_i18n.tr('usage.card_tokens')}</div></div>")
    avg_w_txt = "—" if avg_w is None else _i18n.tr("usage.w_tpl").format(x=f"{avg_w:.0f}")
    cards = f"""
<div class='row'>
<div class='card stat'><div class='v'>{gw['tot24']}</div>
<div class='l'>{_i18n.tr('usage.card_reqs').format(x=gw['ok24'])}</div></div>
{tok_card}
<div class='card stat'><div class='v'>{kwh24:.2f}</div><div class='l'>{_i18n.tr('usage.card_kwh')}</div></div>
<div class='card stat'><div class='v'>{avg_w_txt}</div>
<div class='l'>{_i18n.tr('usage.card_avg_w')}</div></div>
</div>"""

    # енергія + вартість
    cost24 = kwh24 * price if price > 0 else None
    cost7 = kwh7 * price if price > 0 else None
    e_rows = (f"<div class='kv'><span>{_i18n.tr('usage.kv_kwh24')}</span><b>{kwh24:.2f}</b></div>"
              f"<div class='kv'><span>{_i18n.tr('usage.kv_kwh7')}</span><b>{kwh7:.2f}</b></div>")
    if cost24 is not None:
        cost24_txt = _i18n.tr("usage.uah_tpl").format(x=f"{cost24:.2f}")
        cost7_txt = _i18n.tr("usage.uah_tpl").format(x=f"{cost7:.2f}")
        e_rows += (f"<div class='kv'><span>{_i18n.tr('usage.kv_cost24')}</span><b>{cost24_txt}</b></div>"
                   f"<div class='kv'><span>{_i18n.tr('usage.kv_cost7')}</span><b>{cost7_txt}</b></div>")
    else:
        e_rows += (f"<div class='kv'><span class='mut'>{_i18n.tr('usage.kv_cost_lbl')}</span>"
                   f"<span class='mut'>{_i18n.tr('usage.kv_cost_hint')}</span></div>")
    if n_pts24 < 2:
        e_rows += (f"<div class='kv'><span class='mut'>{_i18n.tr('usage.kv_prec_lbl')}</span>"
                   f"<span class='mut'>{_i18n.tr('usage.kv_prec_hint')}</span></div>")

    # топ моделей за 7 днів (успішні запити)
    top7 = _bar_rows(dict(sorted(gw["per_model_7"].items(), key=lambda kv: -kv[1])[:10]),
                     lambda v: _i18n.tr("usage.reqs_tpl").format(x=v))

    # активність ключів за 24 год
    krows = ""
    for k in sorted(gw["keys_24"], key=lambda x: -gw["keys_24"][x]["n"]):
        a = gw["keys_24"][k]
        err_cell = f"<span class='err'>{a['err']}</span>" if a["err"] else ""
        ok_pct = 100 - round(a["err"] / a["n"] * 100) if a["n"] else 0
        krows += (f"<tr><td><b>{e(k)}</b></td><td>{a['n']}</td>"
                  f"<td>{err_cell}</td>"
                  f"<td class='mut'>{_i18n.tr('usage.ok_pct_tpl').format(x=ok_pct)}</td></tr>")
    if not krows:
        krows = f"<tr><td colspan='4' class='mut'>{_i18n.tr('usage.keys_empty')}</td></tr>"

    # swap-події за 7 днів
    srows = ""
    for m, a in sorted(sw["per"].items(), key=lambda kv: -(kv[1]["load"] + kv[1]["unload"])):
        srows += (f"<tr><td><b>{e(m)}</b></td><td>{a['load']}</td><td>{a['unload']}</td>"
                  f"<td>{a['load'] + a['unload']}</td></tr>")
    if not srows:
        srows = f"<tr><td colspan='4' class='mut'>{_i18n.tr('usage.swap_empty')}</td></tr>"

    # токени по моделях
    if tok and tok["any"]:
        trows = ""
        for m, a in sorted(tok["per"].items(), key=lambda kv: -(kv[1]["pt"] + kv[1]["et"])):
            trows += (f"<tr><td><b>{e(m)}</b></td>"
                      f"<td>{a['pt24']:,}</td><td>{a['et24']:,}</td>"
                      f"<td class='mut'>{a['pt'] + a['et']:,}</td></tr>".replace(",", "\u2009"))
        tsec = (f"<h2>{_i18n.tr('usage.h_tokens')}</h2><div class='card'><table><tr>"
                f"<th>{_i18n.tr('sys.th_model')}</th>"
                f"<th>{_i18n.tr('usage.th_prompt24')}</th><th>{_i18n.tr('usage.th_eval24')}</th>"
                f"<th>{_i18n.tr('usage.th_total7')}</th></tr>{trows}</table></div>")
    else:
        tsec = (f"<h2>{_i18n.tr('usage.h_tokens')}</h2><div class='card'>"
                f"<p class='mut'>{_i18n.tr('usage.tok_inactive')}</p></div>")

    body = (head(_i18n.tr("nav.usage"), _i18n.tr("usage.subtitle"))
            + note + cards
            + f"<h2>{_i18n.tr('usage.h_power24')}</h2><div class='card'>{_power_sparkline(hist24)}</div>"
            + f"<h2>{_i18n.tr('usage.h_energy')}</h2><div class='card'>{e_rows}</div>"
            + f"<h2>{_i18n.tr('usage.h_top7')}</h2>" + top7
            + f"<h2>{_i18n.tr('usage.h_keys24')}</h2><div class='card'><table>"
              f"<tr><th>{_i18n.tr('usage.th_key_prefix')}</th><th>{_i18n.tr('usage.th_reqs')}</th>"
              f"<th>{_i18n.tr('usage.th_errors')}</th><th>{_i18n.tr('usage.th_success')}</th></tr>{krows}</table></div>"
            + f"<h2>{_i18n.tr('usage.h_swap7')}</h2><div class='card'><table>"
              f"<tr><th>{_i18n.tr('sys.th_model')}</th><th>{_i18n.tr('usage.th_loads')}</th>"
              f"<th>{_i18n.tr('usage.th_unloads')}</th><th>{_i18n.tr('usage.th_total')}</th></tr>{srows}</table></div>"
            + tsec
            + f"<h2>{_i18n.tr('usage.h_price')}</h2><div class='card'>"
              "<form method='post' action='/usage/price' style='display:flex;gap:8px;align-items:center;flex-wrap:wrap'>"
              f"<input name='price' style='width:130px' value='{price if price > 0 else ''}' placeholder='{e(_i18n.tr('usage.ph_price'))}'>"
              f"<span class='mut'>{_i18n.tr('usage.uah_per_kwh')}</span>"
              f"<button>{_i18n.tr('common.save')}</button></form>"
              f"<p class='mut' style='margin-bottom:0'>{_i18n.tr('usage.price_hint')}</p></div>")
    return page(_i18n.tr("nav.usage"), body, "/usage")


@router.post("/usage/price")
async def usage_price(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        form = await req.form()
        price = float(str(form.get("price", "")).replace(",", ".").strip())
        if not (0 <= price < 1000):
            raise ValueError
    except (ValueError, TypeError):
        audit("usage_price", "некоректне значення")
        return RedirectResponse("/usage?err=1", 303)
    _save_price(round(price, 2))
    audit("usage_price", f"price={price:.2f}")
    return RedirectResponse("/usage?ok=1", 303)
