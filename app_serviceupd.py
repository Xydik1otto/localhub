#!/usr/bin/env python3
"""LocalHub v2 — безпечні оновлення сервісів: снапшот compose/.env, відкат, check-all."""
import json, re, shutil, subprocess, threading, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, audit, e, head, page, read_json_compat, session_ok,
                    set_ip)
from app_installer import (INFRA_DIR, INSTALLS_DIR, INDEX_FILE, NAME_RE,
                           _load_index, validate_compose)

# ---------- i18n: ключі модуля serviceupd (реєстрація на рівні імпорту) ----------
_i18n.register("serviceupd", {
    "title": {"uk": "Безпечні оновлення сервісів", "en": "Safe service updates",
              "zh": "服务安全更新", "hi": "सुरक्षित सेवा अपडेट",
              "es": "Actualizaciones seguras de servicios", "fr": "Mises à jour sûres des services",
              "ar": "تحديثات آمنة للخدمات", "pt": "Atualizações seguras de serviços",
              "de": "Sichere Dienst-Updates", "ja": "サービスの安全な更新"},
    "subtitle": {"uk": "Оновлення docker-сервісів з compose-снапшотом, журналом версій та автоматичним відкатом",
                 "en": "Docker service updates with a compose snapshot, a version log and automatic rollback",
                 "zh": "带 compose 快照、版本日志与自动回滚的 Docker 服务更新",
                 "hi": "compose स्नैपशॉट, संस्करण लॉग और स्वचालित रोलबैक के साथ Docker सेवा अपडेट",
                 "es": "Actualización de servicios Docker con instantánea de compose, registro de versiones y reversión automática",
                 "fr": "Mise à jour des services Docker avec instantané compose, journal des versions et retour arrière automatique",
                 "ar": "تحديث خدمات Docker مع لقطة compose وسجل للإصدارات وتراجع تلقائي",
                 "pt": "Atualização de serviços Docker com instantâneo de compose, registo de versões e reversão automática",
                 "de": "Docker-Dienst-Updates mit Compose-Snapshot, Versionsprotokoll und automatischem Rollback",
                 "ja": "composeスナップショット・バージョン履歴・自動ロールバック付きのDockerサービス更新"},
    "h2_services": {"uk": "Встановлені сервіси", "en": "Installed services",
                    "zh": "已安装的服务", "hi": "इंस्टॉल की गई सेवाएँ",
                    "es": "Servicios instalados", "fr": "Services installés",
                    "ar": "الخدمات المثبتة", "pt": "Serviços instalados",
                    "de": "Installierte Dienste", "ja": "インストール済みサービス"},
    "th_name": {"uk": "Назва", "en": "Name", "zh": "名称", "hi": "नाम",
                "es": "Nombre", "fr": "Nom", "ar": "الاسم", "pt": "Nome",
                "de": "Name", "ja": "名前"},
    "th_image": {"uk": "Поточний образ", "en": "Current image", "zh": "当前镜像", "hi": "वर्तमान इमेज",
                 "es": "Imagen actual", "fr": "Image actuelle", "ar": "الصورة الحالية", "pt": "Imagem atual",
                 "de": "Aktuelles Image", "ja": "現在のイメージ"},
    "th_status": {"uk": "Статус", "en": "Status", "zh": "状态", "hi": "स्थिति",
                  "es": "Estado", "fr": "Statut", "ar": "الحالة", "pt": "Estado",
                  "de": "Status", "ja": "状態"},
    "th_updated": {"uk": "Останнє оновлення", "en": "Last update", "zh": "上次更新", "hi": "अंतिम अपडेट",
                   "es": "Última actualización", "fr": "Dernière mise à jour", "ar": "آخر تحديث", "pt": "Última atualização",
                   "de": "Letztes Update", "ja": "最終更新"},
    "th_actions": {"uk": "Дії", "en": "Actions", "zh": "操作", "hi": "क्रियाएँ",
                   "es": "Acciones", "fr": "Actions", "ar": "الإجراءات", "pt": "Ações",
                   "de": "Aktionen", "ja": "操作"},
    "st_running": {"uk": "running", "en": "running", "zh": "运行中", "hi": "चल रहा है",
                   "es": "en ejecución", "fr": "en cours", "ar": "قيد التشغيل", "pt": "em execução",
                   "de": "läuft", "ja": "実行中"},
    "st_stopped": {"uk": "stopped", "en": "stopped", "zh": "已停止", "hi": "रुका हुआ",
                   "es": "detenido", "fr": "arrêté", "ar": "متوقف", "pt": "parado",
                   "de": "gestoppt", "ja": "停止中"},
    "ph_note": {"uk": "нотатка (опційно)", "en": "note (optional)", "zh": "备注（可选）", "hi": "नोट (वैकल्पिक)",
                "es": "nota (opcional)", "fr": "note (facultatif)", "ar": "ملاحظة (اختياري)", "pt": "nota (opcional)",
                "de": "Notiz (optional)", "ja": "メモ（任意）"},
    "tip_update": {"uk": "Снапшот + pull + up -d; авто-відкат, якщо контейнер не піднявся",
                   "en": "Snapshot + pull + up -d; automatic rollback if the container did not come up",
                   "zh": "快照 + pull + up -d；容器未启动则自动回滚",
                   "hi": "स्नैपशॉट + pull + up -d; कंटेनर न उठने पर स्वचालित रोलबैक",
                   "es": "Instantánea + pull + up -d; reversión automática si el contenedor no arranca",
                   "fr": "Instantané + pull + up -d ; retour arrière automatique si le conteneur ne démarre pas",
                   "ar": "لقطة + pull + up -d؛ تراجع تلقائي إذا لم تقم الحاوية",
                   "pt": "Instantâneo + pull + up -d; reversão automática se o contentor não arrancar",
                   "de": "Snapshot + pull + up -d; automatischer Rollback, falls der Container nicht hochkommt",
                   "ja": "スナップショット＋pull＋up -d。コンテナが起動しなければ自動ロールバック"},
    "btn_update": {"uk": "Оновити", "en": "Update", "zh": "更新", "hi": "अपडेट करें",
                   "es": "Actualizar", "fr": "Mettre à jour", "ar": "تحديث", "pt": "Atualizar",
                   "de": "Aktualisieren", "ja": "更新"},
    "tip_rollback": {"uk": "Останній снапшот: compose + образ",
                     "en": "Latest snapshot: compose + image",
                     "zh": "最新快照：compose + 镜像",
                     "hi": "नवीनतम स्नैपशॉट: compose + इमेज",
                     "es": "Última instantánea: compose + imagen",
                     "fr": "Dernier instantané : compose + image",
                     "ar": "أحدث لقطة: compose + صورة",
                     "pt": "Último instantâneo: compose + imagem",
                     "de": "Letzter Snapshot: Compose + Image",
                     "ja": "最新スナップショット：compose＋イメージ"},
    "btn_rollback": {"uk": "Відкатити", "en": "Roll back", "zh": "回滚", "hi": "रोलबैक करें",
                     "es": "Revertir", "fr": "Revenir en arrière", "ar": "تراجع", "pt": "Reverter",
                     "de": "Rollback", "ja": "ロールバック"},
    "hist_tip": {"uk": "Історія: {tip}", "en": "History: {tip}", "zh": "历史：{tip}", "hi": "इतिहास: {tip}",
                 "es": "Historial: {tip}", "fr": "Historique : {tip}", "ar": "السجل: {tip}", "pt": "Histórico: {tip}",
                 "de": "Verlauf: {tip}", "ja": "履歴：{tip}"},
    "hist_empty": {"uk": "Історії ще немає", "en": "No history yet", "zh": "暂无历史", "hi": "अभी कोई इतिहास नहीं",
                   "es": "Aún no hay historial", "fr": "Pas encore d'historique", "ar": "لا يوجد سجل بعد", "pt": "Ainda sem histórico",
                   "de": "Noch kein Verlauf", "ja": "履歴はまだありません"},
    "hist_count": {"uk": "записів: {n}", "en": "entries: {n}", "zh": "条数：{n}", "hi": "प्रविष्टियाँ: {n}",
                   "es": "registros: {n}", "fr": "entrées : {n}", "ar": "السجلات: {n}", "pt": "registos: {n}",
                   "de": "Einträge: {n}", "ja": "件数：{n}"},
    "empty_index": {"uk": "У індексі встановлень немає сервісів — встановіть їх у розділі «Встановлення».",
                    "en": "No services in the installs index — install them in the «Install» section.",
                    "zh": "安装索引中没有服务——请在「安装」部分安装。",
                    "hi": "इंस्टॉल इंडेक्स में कोई सेवा नहीं है — उन्हें «इंस्टॉल» अनुभाग में इंस्टॉल करें।",
                    "es": "No hay servicios en el índice de instalaciones — instálalos en la sección «Instalar».",
                    "fr": "Aucun service dans l'index des installations — installez-les dans la section « Installation ».",
                    "ar": "لا توجد خدمات في فهرس التثبيتات — ثبّتها في قسم «تثبيت».",
                    "pt": "Não há serviços no índice de instalações — instale-os na secção «Instalar».",
                    "de": "Keine Dienste im Installationsindex — installieren Sie sie im Abschnitt „Installation“.",
                    "ja": "インストール索引にサービスがありません。「インストール」セクションでインストールしてください。"},
    "auto_never": {"uk": "ще не запускався", "en": "never ran yet", "zh": "尚未运行", "hi": "अभी तक नहीं चला",
                   "es": "aún no se ha ejecutado", "fr": "pas encore lancé", "ar": "لم يُشغَّل بعد", "pt": "ainda não correu",
                   "de": "noch nie gelaufen", "ja": "まだ実行されていません"},
    "auto_line": {"uk": "<p class='mut' style='font-size:12px'>Автоперевірка фоном: раз на 6 год, лише вночі (4:00–6:59) — останній автозапуск: {when}.</p>",
                  "en": "<p class='mut' style='font-size:12px'>Background auto-check: every 6 h, at night only (4:00–6:59) — last auto-run: {when}.</p>",
                  "zh": "<p class='mut' style='font-size:12px'>后台自动检查：每 6 小时一次，仅夜间（4:00–6:59）——上次自动运行：{when}。</p>",
                  "hi": "<p class='mut' style='font-size:12px'>बैकग्राउंड ऑटो-जाँच: हर 6 घंटे, केवल रात में (4:00–6:59) — अंतिम स्वतः रन: {when}।</p>",
                  "es": "<p class='mut' style='font-size:12px'>Comprobación automática en segundo plano: cada 6 h, solo de noche (4:00–6:59) — última ejecución automática: {when}.</p>",
                  "fr": "<p class='mut' style='font-size:12px'>Vérification automatique en arrière-plan : toutes les 6 h, la nuit seulement (4:00–6:59) — dernier lancement automatique : {when}.</p>",
                  "ar": "<p class='mut' style='font-size:12px'>فحص تلقائي في الخلفية: كل 6 ساعات، ليلاً فقط (4:00–6:59) — آخر تشغيل تلقائي: {when}.</p>",
                  "pt": "<p class='mut' style='font-size:12px'>Verificação automática em segundo plano: a cada 6 h, apenas de noite (4:00–6:59) — última execução automática: {when}.</p>",
                  "de": "<p class='mut' style='font-size:12px'>Hintergrund-Autoprüfung: alle 6 Std., nur nachts (4:00–6:59) — letzter automatischer Lauf: {when}.</p>",
                  "ja": "<p class='mut' style='font-size:12px'>バックグラウンド自動チェック：6時間ごと、夜間のみ（4:00–6:59）— 最終自動実行：{when}。</p>"},
    "h2_check": {"uk": "Перевірити оновлення всіх", "en": "Check updates for all", "zh": "检查所有更新",
                 "hi": "सभी के लिए अपडेट जाँचें", "es": "Comprobar actualizaciones de todos",
                 "fr": "Vérifier les mises à jour de tous", "ar": "التحقق من تحديثات الجميع",
                 "pt": "Verificar atualizações de todos", "de": "Updates für alle prüfen", "ja": "全件の更新を確認"},
    "btn_check_all": {"uk": "Перевірити оновлення всіх (pull --quiet)", "en": "Check updates for all (pull --quiet)",
                      "zh": "检查所有更新（pull --quiet）", "hi": "सभी के लिए अपडेट जाँचें (pull --quiet)",
                      "es": "Comprobar actualizaciones de todos (pull --quiet)",
                      "fr": "Vérifier les mises à jour de tous (pull --quiet)",
                      "ar": "التحقق من تحديثات الجميع (pull --quiet)",
                      "pt": "Verificar atualizações de todos (pull --quiet)",
                      "de": "Updates für alle prüfen (pull --quiet)", "ja": "全件の更新を確認（pull --quiet）"},
    "snap_count": {"uk": "снапшотів у сховищі: {n}", "en": "snapshots in storage: {n}", "zh": "存储中的快照：{n}",
                   "hi": "स्टोरेज में स्नैपशॉट: {n}", "es": "instantáneas en el almacén: {n}",
                   "fr": "instantanés dans le stockage : {n}", "ar": "اللقطات في المخزن: {n}",
                   "pt": "instantâneos no armazém: {n}", "de": "Snapshots im Speicher: {n}", "ja": "ストレージ内のスナップショット：{n}"},
    "digest_note": {"uk": "Порівняння за docker images --digests: якщо після pull з'явилися нові дайджести — їх буде пораховано; застосування змін — кнопкою «Оновити» біля сервісу.",
                    "en": "Comparison via docker images --digests: if new digests appear after pull, they will be counted; apply the changes with the «Update» button next to the service.",
                    "zh": "基于 docker images --digests 的比较：如果 pull 后出现新摘要，将被计入；用服务旁的「更新」按钮应用更改。",
                    "hi": "docker images --digests द्वारा तुलना: pull के बाद नए डाइजेस्ट आएँ तो उन्हें गिना जाएगा; बदलाव «अपडेट» बटन से लागू करें।",
                    "es": "Comparación mediante docker images --digests: si tras el pull aparecen nuevos resúmenes, se contarán; aplica los cambios con el botón «Actualizar» junto al servicio.",
                    "fr": "Comparaison via docker images --digests : si de nouveaux digests apparaissent après le pull, ils seront comptés ; appliquez les changements avec le bouton « Mettre à jour » à côté du service.",
                    "ar": "المقارنة عبر docker images --digests: إذا ظهرت ملخصات جديدة بعد pull فستُحتسب؛ طبّق التغييرات بزر «تحديث» بجانب الخدمة.",
                    "pt": "Comparação via docker images --digests: se após o pull surgirem novos digest, serão contados; aplique as alterações com o botão «Atualizar» junto ao serviço.",
                    "de": "Vergleich über docker images --digests: Erscheinen nach dem Pull neue Digests, werden sie gezählt; die Änderungen mit der Schaltfläche „Aktualisieren“ neben dem Dienst anwenden.",
                    "ja": "docker images --digests による比較：pull の後に新しいダイジェストが出現すればカウントされます。変更の適用はサービス横の「更新」ボタンで。"},
    "err_bad_name": {"uk": "Некоректна назва сервісу.", "en": "Invalid service name.", "zh": "服务名称无效。",
                     "hi": "अमान्य सेवा नाम।", "es": "Nombre de servicio no válido.", "fr": "Nom de service non valide.",
                     "ar": "اسم الخدمة غير صالح.", "pt": "Nome de serviço inválido.", "de": "Ungültiger Dienstname.",
                     "ja": "サービス名が不正です。"},
    "flash_update_ok": {"uk": "<b>Оновлення «{slug}» виконано:</b><pre>{log}</pre>",
                        "en": "<b>Update of «{slug}» completed:</b><pre>{log}</pre>",
                        "zh": "<b>「{slug}」更新已完成：</b><pre>{log}</pre>",
                        "hi": "<b>«{slug}» का अपडेट पूरा हुआ:</b><pre>{log}</pre>",
                        "es": "<b>Actualización de «{slug}» completada:</b><pre>{log}</pre>",
                        "fr": "<b>Mise à jour de « {slug} » effectuée :</b><pre>{log}</pre>",
                        "ar": "<b>اكتمل تحديث «{slug}»:</b><pre>{log}</pre>",
                        "pt": "<b>Atualização de «{slug}» concluída:</b><pre>{log}</pre>",
                        "de": "<b>Aktualisierung von „{slug}“ abgeschlossen:</b><pre>{log}</pre>",
                        "ja": "<b>「{slug}」の更新が完了しました：</b><pre>{log}</pre>"},
    "flash_update_fail": {"uk": "<b>Оновлення «{slug}»:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "en": "<b>Update of «{slug}»:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "zh": "<b>「{slug}」更新：</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "hi": "<b>«{slug}» का अपडेट:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "es": "<b>Actualización de «{slug}»:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "fr": "<b>Mise à jour de « {slug} » :</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "ar": "<b>تحديث «{slug}»:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "pt": "<b>Atualização de «{slug}»:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "de": "<b>Aktualisierung von „{slug}“:</b> <span class='err'>{status}</span><pre>{log}</pre>",
                          "ja": "<b>「{slug}」の更新：</b> <span class='err'>{status}</span><pre>{log}</pre>"},
    "flash_rollback": {"uk": "<b>Відкат «{slug}»:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "en": "<b>Rollback of «{slug}»:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "zh": "<b>「{slug}」回滚：</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "hi": "<b>«{slug}» का रोलबैक:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "es": "<b>Reversión de «{slug}»:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "fr": "<b>Retour arrière de « {slug} » :</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "ar": "<b>تراجع «{slug}»:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "pt": "<b>Reversão de «{slug}»:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "de": "<b>Rollback von „{slug}“:</b> <span class='{cls}'>{status}</span><pre>{log}</pre>",
                       "ja": "<b>「{slug}」のロールバック：</b> <span class='{cls}'>{status}</span><pre>{log}</pre>"},
    "rb_done": {"uk": "виконано.", "en": "done.", "zh": "已完成。", "hi": "पूरा हुआ।",
                "es": "completado.", "fr": "effectué.", "ar": "تم.", "pt": "concluído.",
                "de": "erledigt.", "ja": "完了。"},
    "err_generic": {"uk": "помилка.", "en": "error.", "zh": "错误。", "hi": "त्रुटि।",
                    "es": "error.", "fr": "erreur.", "ar": "خطأ.", "pt": "erro.",
                    "de": "Fehler.", "ja": "エラー。"},
    "rb_note": {"uk": "Оновлення не вдалося, відкат виконано.", "en": "Update failed, rollback performed.",
                "zh": "更新失败，已执行回滚。", "hi": "अपडेट विफल, रोलबैक किया गया।",
                "es": "La actualización falló, se realizó la reversión.",
                "fr": "La mise à jour a échoué, retour arrière effectué.",
                "ar": "فشل التحديث، تم تنفيذ التراجع.", "pt": "A atualização falhou, reversão executada.",
                "de": "Update fehlgeschlagen, Rollback durchgeführt.",
                "ja": "更新に失敗し、ロールバックを実行しました。"},
    "dc_timeout": {"uk": "timeout {timeout}с", "en": "timeout {timeout}s", "zh": "超时 {timeout} 秒",
                   "hi": "टाइमआउट {timeout} सेकंड", "es": "tiempo agotado {timeout}s", "fr": "délai dépassé {timeout}s",
                   "ar": "انتهت المهلة {timeout} ث", "pt": "tempo esgotado {timeout}s", "de": "Timeout {timeout}s",
                   "ja": "タイムアウト {timeout}秒"},
    "docker_missing": {"uk": "docker недоступний", "en": "docker unavailable", "zh": "docker 不可用",
                       "hi": "docker अनुपलब्ध", "es": "docker no disponible", "fr": "docker indisponible",
                       "ar": "docker غير متاح", "pt": "docker indisponível", "de": "docker nicht verfügbar",
                       "ja": "docker を利用できません"},
    "dc_exit": {"uk": "код вихода {code}", "en": "exit code {code}", "zh": "退出码 {code}",
                "hi": "एग्जिट कोड {code}", "es": "código de salida {code}", "fr": "code de sortie {code}",
                "ar": "رمز الخروج {code}", "pt": "código de saída {code}", "de": "Exit-Code {code}",
                "ja": "終了コード {code}"},
    "idx_missing": {"uk": "Сервіс не знайдено в індексі встановлень.", "en": "Service not found in the installs index.",
                    "zh": "在安装索引中未找到该服务。", "hi": "इंस्टॉल इंडेक्स में सेवा नहीं मिली।",
                    "es": "Servicio no encontrado en el índice de instalaciones.",
                    "fr": "Service introuvable dans l'index des installations.",
                    "ar": "الخدمة غير موجودة في فهرس التثبيتات.", "pt": "Serviço não encontrado no índice de instalações.",
                    "de": "Dienst nicht im Installationsindex gefunden.",
                    "ja": "サービスがインストール索引に見つかりません。"},
    "compose_missing": {"uk": "compose.yaml для сервісу не знайдено.", "en": "compose.yaml for the service not found.",
                        "zh": "未找到该服务的 compose.yaml。", "hi": "सेवा के लिए compose.yaml नहीं मिला।",
                        "es": "compose.yaml del servicio no encontrado.", "fr": "compose.yaml du service introuvable.",
                        "ar": "لم يُعثر على compose.yaml للخدمة.", "pt": "compose.yaml do serviço não encontrado.",
                        "de": "compose.yaml für den Dienst nicht gefunden.",
                        "ja": "サービスの compose.yaml が見つかりません。"},
    "snap_fail": {"uk": "Не вдалося створити снапшот — оновлення скасовано.",
                  "en": "Could not create a snapshot — update cancelled.",
                  "zh": "无法创建快照——更新已取消。", "hi": "स्नैपशॉट नहीं बन सका — अपडेट रद्द।",
                  "es": "No se pudo crear la instantánea — actualización cancelada.",
                  "fr": "Impossible de créer l'instantané — mise à jour annulée.",
                  "ar": "تعذّر إنشاء اللقطة — تم إلغاء التحديث.",
                  "pt": "Não foi possível criar o instantâneo — atualização cancelada.",
                  "de": "Snapshot konnte nicht erstellt werden — Update abgebrochen.",
                  "ja": "スナップショットを作成できませんでした—更新を中止しました。"},
    "snap_no_compose": {"uk": "у снапшоті {name} немає compose.yaml", "en": "snapshot {name} has no compose.yaml",
                        "zh": "快照 {name} 中没有 compose.yaml", "hi": "स्नैपशॉट {name} में compose.yaml नहीं",
                        "es": "la instantánea {name} no tiene compose.yaml", "fr": "l'instantané {name} n'a pas de compose.yaml",
                        "ar": "اللقطة {name} لا تحتوي compose.yaml", "pt": "o instantâneo {name} não tem compose.yaml",
                        "de": "Snapshot {name} hat kein compose.yaml", "ja": "スナップショット {name} に compose.yaml がありません"},
    "log_snap": {"uk": "снапшот: {snap}", "en": "snapshot: {snap}", "zh": "快照：{snap}", "hi": "स्नैपशॉट: {snap}",
                 "es": "instantánea: {snap}", "fr": "instantané : {snap}", "ar": "لقطة: {snap}", "pt": "instantâneo: {snap}",
                 "de": "Snapshot: {snap}", "ja": "スナップショット：{snap}"},
    "log_prev_image": {"uk": "попередній образ: {img}", "en": "previous image: {img}", "zh": "先前的镜像：{img}",
                       "hi": "पिछली इमेज: {img}", "es": "imagen anterior: {img}", "fr": "image précédente : {img}",
                       "ar": "الصورة السابقة: {img}", "pt": "imagem anterior: {img}", "de": "vorheriges Image: {img}",
                       "ja": "以前のイメージ：{img}"},
    "unknown": {"uk": "(невідомо)", "en": "(unknown)", "zh": "（未知）", "hi": "(अज्ञात)",
                "es": "(desconocido)", "fr": "(inconnu)", "ar": "(غير معروف)", "pt": "(desconhecido)",
                "de": "(unbekannt)", "ja": "（不明）"},
    "pull_fail_log": {"uk": "pull не вдався — оновлення перервано, зміни не застосовано.",
                      "en": "pull failed — update aborted, no changes applied.",
                      "zh": "pull 失败——更新中止，未应用任何更改。",
                      "hi": "pull विफल — अपडेट रोका गया, कोई बदलाव लागू नहीं।",
                      "es": "pull fallido — actualización interrumpida, cambios no aplicados.",
                      "fr": "pull échoué — mise à jour interrompue, changements non appliqués.",
                      "ar": "فشل pull — تم إيقاف التحديث، لم تُطبق التغييرات.",
                      "pt": "pull falhou — atualização interrompida, alterações não aplicadas.",
                      "de": "pull fehlgeschlagen — Update abgebrochen, keine Änderungen angewendet.",
                      "ja": "pull に失敗—更新を中断し、変更は未適用です。"},
    "log_no_running": {"uk": "контейнер(и) не running після up — АВТОВІДКАТ",
                       "en": "container(s) not running after up — AUTOMATIC ROLLBACK",
                       "zh": "up 后容器未处于 running —— 自动回滚",
                       "hi": "up के बाद कंटेनर चालू नहीं — स्वचालित रोलबैक",
                       "es": "contenedor(es) sin running tras up — REVERSIÓN AUTOMÁTICA",
                       "fr": "conteneur(s) pas running après up — RETOUR ARRIÈRE AUTOMATIQUE",
                       "ar": "الحاوية(ات) ليست running بعد up — تراجع تلقائي",
                       "pt": "contentor(es) sem running após up — REVERSÃO AUTOMÁTICA",
                       "de": "Container nicht running nach up — AUTOMATISCHER ROLLBACK",
                       "ja": "up 後コンテナが running でない — 自動ロールバック"},
    "log_restored": {"uk": "відкат: compose відновлено з {path}", "en": "rollback: compose restored from {path}",
                     "zh": "回滚：compose 已从 {path} 恢复", "hi": "रोलबैक: compose {path} से पुनर्स्थापित",
                     "es": "reversión: compose restaurado desde {path}", "fr": "retour arrière : compose restauré depuis {path}",
                     "ar": "تراجع: تمت استعادة compose من {path}", "pt": "reversão: compose restaurado de {path}",
                     "de": "Rollback: Compose aus {path} wiederhergestellt", "ja": "ロールバック：compose を {path} から復元"},
    "log_rb_fail": {"uk": "помилка відкату: {msg}", "en": "rollback error: {msg}", "zh": "回滚错误：{msg}",
                    "hi": "रोलबैक त्रुटि: {msg}", "es": "error de reversión: {msg}", "fr": "erreur de retour arrière : {msg}",
                    "ar": "خطأ في التراجع: {msg}", "pt": "erro de reversão: {msg}", "de": "Rollback-Fehler: {msg}",
                    "ja": "ロールバックエラー：{msg}"},
    "log_updated": {"uk": "оновлено: {old} -> {new}", "en": "updated: {old} -> {new}", "zh": "已更新：{old} -> {new}",
                    "hi": "अपडेट हुआ: {old} -> {new}", "es": "actualizado: {old} -> {new}", "fr": "mis à jour : {old} -> {new}",
                    "ar": "تم التحديث: {old} -> {new}", "pt": "atualizado: {old} -> {new}", "de": "aktualisiert: {old} -> {new}",
                    "ja": "更新済み：{old} -> {new}"},
    "rb_none": {"uk": "Снапшотів для цього сервісу немає — відкат неможливий.",
                "en": "No snapshots for this service — rollback impossible.",
                "zh": "该服务没有快照——无法回滚。", "hi": "इस सेवा के लिए कोई स्नैपशॉट नहीं — रोलबैक असंभव।",
                "es": "No hay instantáneas para este servicio — reversión imposible.",
                "fr": "Aucun instantané pour ce service — retour arrière impossible.",
                "ar": "لا توجد لقطات لهذه الخدمة — التراجع مستحيل.",
                "pt": "Não há instantâneos para este serviço — reversão impossível.",
                "de": "Keine Snapshots für diesen Dienst — Rollback unmöglich.",
                "ja": "このサービスのスナップショットなし—ロールバック不可。"},
    "log_rb_start": {"uk": "відкат «{slug}» до образу {img} зі снапшота {snap}",
                     "en": "rollback of «{slug}» to image {img} from snapshot {snap}",
                     "zh": "将「{slug}」回滚到镜像 {img}（快照 {snap}）",
                     "hi": "«{slug}» को इमेज {img} पर स्नैपशॉट {snap} से रोलबैक",
                     "es": "reversión de «{slug}» a la imagen {img} desde la instantánea {snap}",
                     "fr": "retour arrière de « {slug} » vers l'image {img} depuis l'instantané {snap}",
                     "ar": "تراجع «{slug}» إلى الصورة {img} من اللقطة {snap}",
                     "pt": "reversão de «{slug}» para a imagem {img} a partir do instantâneo {snap}",
                     "de": "Rollback von „{slug}“ auf Image {img} aus Snapshot {snap}",
                     "ja": "「{slug}」をイメージ {img} へスナップショット {snap} からロールバック"},
    "rb_no_compose": {"uk": "У снапшоті немає compose.yaml — відкат неможливий.",
                      "en": "The snapshot has no compose.yaml — rollback impossible.",
                      "zh": "快照中没有 compose.yaml——无法回滚。",
                      "hi": "स्नैपशॉट में compose.yaml नहीं — रोलबैक असंभव।",
                      "es": "La instantánea no tiene compose.yaml — reversión imposible.",
                      "fr": "L'instantané n'a pas de compose.yaml — retour arrière impossible.",
                      "ar": "اللقطة لا تحتوي compose.yaml — التراجع مستحيل.",
                      "pt": "O instantâneo não tem compose.yaml — reversão impossível.",
                      "de": "Der Snapshot hat kein compose.yaml — Rollback unmöglich.",
                      "ja": "スナップショットに compose.yaml なし—ロールバック不可。"},
    "rb_restore_fail": {"uk": "Не вдалося відновити файли: {msg}", "en": "Could not restore files: {msg}",
                        "zh": "无法恢复文件：{msg}", "hi": "फ़ाइलें पुनर्स्थापित नहीं हो सकीं: {msg}",
                        "es": "No se pudieron restaurar los archivos: {msg}",
                        "fr": "Impossible de restaurer les fichiers : {msg}",
                        "ar": "تعذّرت استعادة الملفات: {msg}", "pt": "Não foi possível restaurar os ficheiros: {msg}",
                        "de": "Dateien konnten nicht wiederhergestellt werden: {msg}",
                        "ja": "ファイルを復元できませんでした：{msg}"},
    "log_files_restored": {"uk": "файли відновлено з {path}", "en": "files restored from {path}",
                           "zh": "文件已从 {path} 恢复", "hi": "फ़ाइलें {path} से पुनर्स्थापित",
                           "es": "archivos restaurados desde {path}", "fr": "fichiers restaurés depuis {path}",
                           "ar": "تمت استعادة الملفات من {path}", "pt": "ficheiros restaurados de {path}",
                           "de": "Dateien aus {path} wiederhergestellt", "ja": "ファイルを {path} から復元"},
    "log_state_after": {"uk": "стан після відкату: {state}", "en": "state after rollback: {state}",
                        "zh": "回滚后的状态：{state}", "hi": "रोलबैक के बाद की स्थिति: {state}",
                        "es": "estado tras la reversión: {state}", "fr": "état après le retour arrière : {state}",
                        "ar": "الحالة بعد التراجع: {state}", "pt": "estado após a reversão: {state}",
                        "de": "Zustand nach dem Rollback: {state}", "ja": "ロールバック後の状態：{state}"},
    "checkall_none": {"uk": "Сервісів в індексі встановлень немає.", "en": "No services in the installs index.",
                      "zh": "安装索引中没有服务。", "hi": "इंस्टॉल इंडेक्स में कोई सेवा नहीं।",
                      "es": "No hay servicios en el índice de instalaciones.",
                      "fr": "Aucun service dans l'index des installations.",
                      "ar": "لا توجد خدمات في فهرس التثبيتات.", "pt": "Não há serviços no índice de instalações.",
                      "de": "Keine Dienste im Installationsindex.",
                      "ja": "インストール索引にサービスがありません。"},
    "check_skip": {"uk": "{slug}: compose не знайдено — пропущено", "en": "{slug}: compose not found — skipped",
                   "zh": "{slug}：未找到 compose — 已跳过", "hi": "{slug}: compose नहीं मिला — छोड़ा गया",
                   "es": "{slug}: compose no encontrado — omitido", "fr": "{slug} : compose introuvable — ignoré",
                   "ar": "{slug}: compose غير موجود — تم التخطي", "pt": "{slug}: compose não encontrado — ignorado",
                   "de": "{slug}: compose nicht gefunden — übersprungen", "ja": "{slug}：compose が見つからず—スキップ"},
    "check_pull_fail": {"uk": "{slug}: pull не вдався ({err})", "en": "{slug}: pull failed ({err})",
                        "zh": "{slug}：pull 失败（{err}）", "hi": "{slug}: pull विफल ({err})",
                        "es": "{slug}: pull fallido ({err})", "fr": "{slug} : pull échoué ({err})",
                        "ar": "{slug}: فشل pull ({err})", "pt": "{slug}: pull falhou ({err})",
                        "de": "{slug}: pull fehlgeschlagen ({err})", "ja": "{slug}：pull 失敗（{err}）"},
    "check_updated": {"uk": "{slug}: pull виконано, {n} образ(ів) оновлено на диску — перезапусти зміни через «Оновити»",
                      "en": "{slug}: pull done, {n} image(s) updated on disk — apply the changes via «Update»",
                      "zh": "{slug}：pull 已执行，{n} 个镜像已在磁盘更新——请通过「更新」应用更改",
                      "hi": "{slug}: pull पूरा, {n} इमेज डिस्क पर अपडेट — «अपडेट» से बदलाव लागू करें",
                      "es": "{slug}: pull ejecutado, {n} imagen(es) actualizada(s) en disco — aplica los cambios con «Actualizar»",
                      "fr": "{slug} : pull effectué, {n} image(s) mise(s) à jour sur le disque — appliquez les changements via « Mettre à jour »",
                      "ar": "{slug}: تم pull، وُجد {n} صورة محدثة على القرص — طبّق التغييرات عبر «تحديث»",
                      "pt": "{slug}: pull executado, {n} imagem(ns) atualizada(s) no disco — aplique as alterações via «Atualizar»",
                      "de": "{slug}: pull ausgeführt, {n} Image(s) auf der Platte aktualisiert — Änderungen über „Aktualisieren“ anwenden",
                      "ja": "{slug}：pull 完了、{n} 個のイメージがディスクで更新—「更新」で変更を適用してください"},
    "check_no_new": {"uk": "{slug}: pull виконано, нових образів немає", "en": "{slug}: pull done, no new images",
                     "zh": "{slug}：pull 已执行，没有新镜像", "hi": "{slug}: pull पूरा, कोई नई इमेज नहीं",
                     "es": "{slug}: pull ejecutado, no hay imágenes nuevas", "fr": "{slug} : pull effectué, aucune nouvelle image",
                     "ar": "{slug}: تم pull، لا صور جديدة", "pt": "{slug}: pull executado, sem imagens novas",
                     "de": "{slug}: pull ausgeführt, keine neuen Images", "ja": "{slug}：pull 完了、新しいイメージなし"},
    "check_summary": {"uk": "<b>Перевірка оновлень:</b> pull виконано для всіх сервісів, нових образів: {n}. Перезапусти зміни через «Оновити».<pre>{log}</pre>",
                      "en": "<b>Update check:</b> pull run for all services, new images: {n}. Apply the changes via «Update».<pre>{log}</pre>",
                      "zh": "<b>更新检查：</b>已对所有服务执行 pull，新镜像：{n}。请通过「更新」应用更改。<pre>{log}</pre>",
                      "hi": "<b>अपडेट जाँच:</b> सभी सेवाओं के लिए pull चला, नई इमेज: {n}। «अपडेट» से बदलाव लागू करें।<pre>{log}</pre>",
                      "es": "<b>Comprobación de actualizaciones:</b> pull ejecutado para todos los servicios, imágenes nuevas: {n}. Aplica los cambios con «Actualizar».<pre>{log}</pre>",
                      "fr": "<b>Vérification des mises à jour :</b> pull effectué pour tous les services, nouvelles images : {n}. Appliquez les changements via « Mettre à jour ».<pre>{log}</pre>",
                      "ar": "<b>فحص التحديثات:</b> تم تنفيذ pull لجميع الخدمات، صور جديدة: {n}. طبّق التغييرات عبر «تحديث».<pre>{log}</pre>",
                      "pt": "<b>Verificação de atualizações:</b> pull executado para todos os serviços, imagens novas: {n}. Aplique as alterações via «Atualizar».<pre>{log}</pre>",
                      "de": "<b>Update-Prüfung:</b> pull für alle Dienste ausgeführt, neue Images: {n}. Änderungen über „Aktualisieren“ anwenden.<pre>{log}</pre>",
                      "ja": "<b>更新チェック：</b>全サービスで pull を実行、新しいイメージ：{n}。「更新」で変更を適用してください。<pre>{log}</pre>"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

VERSIONS_FILE = DATA / "service_versions.json"
SNAPSHOTS_DIR = DATA / "service_snapshots"
DOCKER_TIMEOUT = 300

STATUS_BADGE = {"running": "ok", "stopped": "warn"}
# значення — ключі i18n (переклад на момент рендера); споживачів ззовні немає
_STATUS_KEY = {"running": "st_running", "stopped": "st_stopped"}


# ---------- versions.json ----------
def _load_versions():
    try:
        d = json.loads(read_json_compat(VERSIONS_FILE))
    except Exception:
        d = {}
    return d if isinstance(d, dict) else {}


def _save_versions(d):
    VERSIONS_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- docker helpers ----------
def _dc(slug, compose, *args, timeout=DOCKER_TIMEOUT):
    """docker compose -p <slug> -f <compose> args -> (ok, output)."""
    try:
        p = subprocess.run(["docker", "compose", "-p", slug, "-f", str(compose), *args],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, _i18n.tr("serviceupd.dc_timeout").format(timeout=timeout)
    except FileNotFoundError:
        return False, _i18n.tr("serviceupd.docker_missing")
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, (out or _i18n.tr("serviceupd.dc_exit").format(code=p.returncode))


def _docker(*args, timeout=30):
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def _first_container(slug):
    out = _docker("ps", "-q", "--filter", f"label=com.docker.compose.project={slug}")
    return out.splitlines()[0].strip() if out else ""


def _current_image(slug):
    cid = _first_container(slug)
    if not cid:
        return ""
    return _docker("inspect", "--format", "{{.Config.Image}}", cid, timeout=15)


def _running_ok(slug):
    """Усі контейнери проєкту running і їх більше нуля."""
    out = _docker("ps", "-a", "--filter", f"label=com.docker.compose.project={slug}",
                  "--format", "{{.State}}", timeout=20)
    states = [l.strip() for l in out.splitlines() if l.strip()]
    return bool(states) and all(s == "running" for s in states)


def _service_status(slug):
    if _first_container(slug):
        return "running"
    if _docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={slug}", timeout=20):
        return "stopped"
    return ""


# ---------- compose / снапшоти ----------
def _compose_path(rec):
    p = rec.get("compose_path") or ""
    if p and Path(p).is_file():
        return Path(p)
    for cand in (INFRA_DIR / rec["name"] / "compose.yaml", INSTALLS_DIR / rec["name"] / "compose.yaml"):
        if cand.is_file():
            return cand
    return None


def _make_snapshot(slug, compose, image_tag):
    """Копію compose.yaml + .env (+ image.txt) у DATA/service_snapshots/<slug>/<ts>/. -> Path | None"""
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    d = SNAPSHOTS_DIR / slug / ts
    try:
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(compose, d / "compose.yaml")
        env = compose.parent / ".env"
        if env.is_file():
            shutil.copy2(env, d / ".env")
        (d / "image.txt").write_text(image_tag or "")
        (d / "meta.json").write_text(json.dumps(
            {"slug": slug, "ts": ts, "image": image_tag or "",
             "compose": str(compose), "date": _now_iso()}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError as ex:
        audit("service_snapshot_fail", f"{slug}: {ex}")
        return None
    return d


def _latest_snapshot(slug):
    snaps = sorted((p for p in (SNAPSHOTS_DIR / slug).glob("*") if p.is_dir()), reverse=True)
    return snaps[0] if snaps else None


def _restore_snapshot(slug, snap):
    """Повернути compose.yaml/.env з снапшота в робочу папку (infra + installs)."""
    src = snap / "compose.yaml"
    if not src.is_file():
        return False, _i18n.tr("serviceupd.snap_no_compose").format(name=snap.name)
    try:
        for base in (INFRA_DIR / slug, INSTALLS_DIR / slug):
            base.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, base / "compose.yaml")
            env = snap / ".env"
            if env.is_file():
                shutil.copy2(env, base / ".env")
    except OSError as ex:
        return False, str(ex)[:200]
    return True, str(snap)


def _all_images_digests():
    out = _docker("images", "--digests", "--format", "{{.Repository}}:{{.Tag}} {{.Digest}}", timeout=60)
    return {l.strip() for l in out.splitlines() if l.strip()}


# ---------- оновлення ----------
def _do_update(slug, note=""):
    """-> (ok, log-повідомлення, виконано авто-відкат)."""
    idx = {x.get("name"): x for x in _load_index()}
    rec = idx.get(slug)
    if not rec:
        return False, _i18n.tr("serviceupd.idx_missing"), False
    compose = _compose_path(rec)
    if compose is None:
        return False, _i18n.tr("serviceupd.compose_missing"), False

    versions = _load_versions()
    vrec = versions.get(slug) or {}
    old_image = _current_image(slug) or (vrec.get("image_tag") or "")

    # 1) поточний образ у history
    entry = {"date": _now_iso(), "tag": old_image,
             "note": (note or "").strip()[:200]}
    vrec.setdefault("history", []).append(entry)

    # 2) снапшот compose + env
    snap = _make_snapshot(slug, compose, old_image)
    if snap is None:
        versions[slug] = vrec
        _save_versions(versions)
        return False, _i18n.tr("serviceupd.snap_fail"), False

    log = [f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_snap").format(snap=snap),
           f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_prev_image").format(
               img=old_image or _i18n.tr("serviceupd.unknown")),
           f"[{_now_iso()}] $ docker compose -p {slug} pull"]
    ok, out = _dc(slug, compose, "pull")
    log.append(out[-1500:])
    if not ok:
        log.append(_i18n.tr("serviceupd.pull_fail_log"))
        versions[slug] = vrec
        _save_versions(versions)
        audit("service_update_fail", f"{slug}: pull fail")
        return False, "\n".join(log), False

    log.append(f"[{_now_iso()}] $ docker compose -p {slug} up -d")
    ok, out = _dc(slug, compose, "up", "-d")
    log.append(out[-1500:])
    time.sleep(5)
    if not _running_ok(slug):
        # АВТОВІДКАТ
        log.append(f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_no_running"))
        _dc(slug, compose, "down")
        rok, rmsg = _restore_snapshot(slug, snap)
        if rok:
            ok2, out2 = _dc(slug, snap / "compose.yaml", "up", "-d")
            log.append(f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_restored").format(path=rmsg))
            log.append(out2[-800:])
        else:
            log.append(f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_rb_fail").format(msg=rmsg))
        versions[slug] = vrec
        _save_versions(versions)
        audit("service_rollback", f"{slug}: авто-відкат після невдалого оновлення")
        return False, "\n".join(log) + "\n" + _i18n.tr("serviceupd.rb_note"), True

    new_image = _current_image(slug) or old_image
    vrec["image_tag"] = new_image
    vrec["updated_at"] = _now_iso()
    versions[slug] = vrec
    _save_versions(versions)
    audit("service_update", f"{slug}: {old_image or '?'} -> {new_image}")
    log.append(f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_updated").format(
        old=old_image or "?", new=new_image))
    return True, "\n".join(log), False


def _do_rollback(slug):
    idx = {x.get("name"): x for x in _load_index()}
    if slug not in idx:
        return False, _i18n.tr("serviceupd.idx_missing")
    snap = _latest_snapshot(slug)
    if snap is None:
        return False, _i18n.tr("serviceupd.rb_none")
    versions = _load_versions()
    vrec = versions.get(slug) or {}
    hist = vrec.get("history") or []
    prev_tag = (hist[-1].get("tag") if hist else "") or ""
    try:
        prev_tag = (snap / "image.txt").read_text().strip() or prev_tag
    except OSError:
        pass

    log = [f"[{_now_iso()}] " + _i18n.tr("serviceupd.log_rb_start").format(
        slug=slug, img=prev_tag or _i18n.tr("serviceupd.unknown"), snap=snap.name)]
    if not (snap / "compose.yaml").is_file():
        return False, _i18n.tr("serviceupd.rb_no_compose")
    _dc(slug, _compose_path(idx[slug]) or (snap / "compose.yaml"), "down")
    rok, rmsg = _restore_snapshot(slug, snap)
    if not rok:
        return False, _i18n.tr("serviceupd.rb_restore_fail").format(msg=rmsg)
    log.append(_i18n.tr("serviceupd.log_files_restored").format(path=rmsg))
    ok, out = _dc(slug, snap / "compose.yaml", "up", "-d")
    log.append(out[-1200:])
    time.sleep(5)
    state = "running" if _running_ok(slug) else "NOT running"
    log.append(_i18n.tr("serviceupd.log_state_after").format(state=state))

    entry = {"date": _now_iso(), "tag": prev_tag, "note": "відкат"}  # поле JSON — не мігрується
    vrec.setdefault("history", []).append(entry)
    vrec["image_tag"] = prev_tag
    vrec["updated_at"] = _now_iso()
    versions[slug] = vrec
    _save_versions(versions)
    audit("service_rollback" if ok else "service_rollback_fail",
          f"{slug}: до {prev_tag or '?'} ({state})")
    return ok, "\n".join(log)


def _do_check_all():
    idx = [x for x in _load_index()]
    if not idx:
        return _i18n.tr("serviceupd.checkall_none")
    lines = []
    updated_total = 0
    for rec in idx:
        slug = rec.get("name") or ""
        compose = _compose_path(rec)
        if not compose or not compose.is_file():
            lines.append(_i18n.tr("serviceupd.check_skip").format(slug=slug))
            continue
        before = _all_images_digests()
        ok, out = _dc(slug, compose, "pull", "--quiet")
        after = _all_images_digests()
        if not ok:
            lines.append(_i18n.tr("serviceupd.check_pull_fail").format(slug=slug, err=out[-120:]))
            continue
        fresh = len(after - before)
        updated_total += fresh
        if fresh:
            lines.append(_i18n.tr("serviceupd.check_updated").format(slug=slug, n=fresh))
        else:
            lines.append(_i18n.tr("serviceupd.check_no_new").format(slug=slug))
    audit("service_check_all", f"{len(idx)} сервісів, {updated_total} нових образів")
    return _i18n.tr("serviceupd.check_summary").format(n=updated_total, log=e("\n".join(lines)))


# ---------- фоновий авточек ----------
CHECK_INTERVAL = 45 * 60         # тик раз на 45 хв — щоб нічне вікно не промахнулось
AUTO_KEY = "_auto"               # метадані автозапуску — у вкладеному ключі, окремо від slug-ів

_BG_STARTED = False
_BG_LOCK = threading.Lock()


def _start_bg():
    """Запуск демона автоперевірки оновлень (один раз на процес)."""
    global _BG_STARTED
    with _BG_LOCK:
        if _BG_STARTED:
            return
        _BG_STARTED = True
    threading.Thread(target=_bg_loop, daemon=True).start()


def _bg_loop():
    while True:
        try:
            _auto_tick()
        except Exception as ex:   # тик мусить пережити будь-який збій
            try:
                audit("serviceupd_auto_err", repr(ex)[:200])
            except Exception:
                pass
        time.sleep(CHECK_INTERVAL)


def _auto_tick():
    """Один тик автоперевірки: вночі (4:00–6:59), раз на добу, за живого docker."""
    if not (4 <= time.localtime().tm_hour <= 6):
        return                        # вдень не смикати
    versions = _load_versions()
    meta = versions.get(AUTO_KEY) or {}
    last = meta.get("last") or versions.get("auto_last") or ""
    if last:
        try:                          # не частіше ніж раз на 20 год
            if (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() < 20 * 3600:
                return
        except (ValueError, TypeError):
            pass
    if not _docker("info", timeout=30):
        audit("serviceupd_autock", "docker недоступний")
        return
    out = _do_check_all()
    audit("serviceupd_auto", out[:120])
    meta["last"] = _now_iso()
    # чистий текст без тегів — для показу на сторінці
    meta["result"] = re.sub(r"<[^>]*>", " ", out)[:400]
    versions[AUTO_KEY] = meta
    _save_versions(versions)


# ---------- сторінка ----------
def _render(note=""):
    idx = _load_index()
    versions = _load_versions()
    rows = ""
    for rec in idx:
        slug = rec.get("name") or ""
        vrec = versions.get(slug) or {}
        image = _current_image(slug) or (vrec.get("image_tag") or "—")
        status = _service_status(slug) or "—"
        badge = STATUS_BADGE.get(status, "")
        skey = _STATUS_KEY.get(status)
        st_txt = _i18n.tr("serviceupd." + skey) if skey else status
        updated = (vrec.get("updated_at") or "")[:19].replace("T", " ") or "—"
        hist = vrec.get("history") or []
        hist_tip = " ; ".join(f"{h.get('date', '')[:19]} {h.get('tag', '')}" for h in hist[-3:])
        tip_txt = (_i18n.tr("serviceupd.hist_tip").format(tip=hist_tip) if hist_tip
                   else _i18n.tr("serviceupd.hist_empty"))
        acts = (f"<form class='inline' method='post' action='/service-updates/update'>"
                f"<input type='hidden' name='slug' value='{e(slug)}'>"
                f"<input name='note' placeholder='{e(_i18n.tr('serviceupd.ph_note'))}' maxlength='200' style='width:170px'>"
                f"<button data-tip='{e(_i18n.tr('serviceupd.tip_update'))}'>"
                f"{e(_i18n.tr('serviceupd.btn_update'))}</button></form> "
                f"<form class='inline' method='post' action='/service-updates/rollback'>"
                f"<input type='hidden' name='slug' value='{e(slug)}'>"
                f"<button class='gray' data-tip='{e(_i18n.tr('serviceupd.tip_rollback'))}'>"
                f"{e(_i18n.tr('serviceupd.btn_rollback'))}</button></form>")
        rows += (f"<tr><td><b>{e(slug)}</b></td>"
                 f"<td style='font-size:12px'><code>{e(image)}</code></td>"
                 f"<td><span class='badge {badge}'>{e(st_txt)}</span></td>"
                 f"<td class='mut'>{e(updated)}<br>"
                 f"<span style='font-size:11.5px' data-tip='{e(tip_txt)}'>"
                 f"{e(_i18n.tr('serviceupd.hist_count').format(n=len(hist)))}</span></td>"
                 f"<td>{acts}</td></tr>")
    if not rows:
        rows = (f"<tr><td colspan='5' class='mut'>"
                f"{e(_i18n.tr('serviceupd.empty_index'))}</td></tr>")
    snap_count = len([p for p in SNAPSHOTS_DIR.glob("*/*") if p.is_dir()])
    # останній автозапуск фонової перевірки — показуємо лише коли є сервіси
    auto_line = ""
    if idx:
        _am = versions.get(AUTO_KEY) or {}
        auto_when = ((_am.get("last") or versions.get("auto_last") or "")[:19].replace("T", " ")
                     or _i18n.tr("serviceupd.auto_never"))
        auto_line = _i18n.tr("serviceupd.auto_line").format(when=e(auto_when))
    body = (head(e(_i18n.tr("serviceupd.title")), e(_i18n.tr("serviceupd.subtitle")))
            + (f"<div class='top-note'>{note}</div>" if note else "")
            + f"<h2>{e(_i18n.tr('serviceupd.h2_services'))}</h2><div class='card'><table>"
              f"<tr><th>{e(_i18n.tr('serviceupd.th_name'))}</th>"
              f"<th>{e(_i18n.tr('serviceupd.th_image'))}</th>"
              f"<th>{e(_i18n.tr('serviceupd.th_status'))}</th>"
              f"<th>{e(_i18n.tr('serviceupd.th_updated'))}</th>"
              f"<th>{e(_i18n.tr('serviceupd.th_actions'))}</th></tr>"
              + rows + "</table></div>"
            + f"<h2>{e(_i18n.tr('serviceupd.h2_check'))}</h2><div class='card'>"
              "<form method='post' action='/service-updates/check-all'>"
              f"<button>{e(_i18n.tr('serviceupd.btn_check_all'))}</button> "
              f"<span class='mut'>{e(_i18n.tr('serviceupd.snap_count').format(n=snap_count))}</span></form>"
              + auto_line +
              f"<p class='mut' style='font-size:12px'>{e(_i18n.tr('serviceupd.digest_note'))}</p></div>")
    return page(_i18n.tr("nav.service_updates"), body, active="/service-updates")


# ---------- маршрути ----------
@router.get("/service-updates", response_class=HTMLResponse)
def service_updates_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    _start_bg()                   # демон автоперевірки — раз на процес
    return _render()


@router.post("/service-updates/update")
def service_updates_update(req: Request, slug: str = Form(""), note: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    safe = slug.strip()
    if not NAME_RE.match(safe):
        audit("service_update_reject", slug[:60])
        return _render(f"<span class='err'>{e(_i18n.tr('serviceupd.err_bad_name'))}</span>")
    ok, msg, rolled = _do_update(safe, note)
    if ok:
        return _render(_i18n.tr("serviceupd.flash_update_ok").format(
            slug=e(safe), log=e(str(msg)[-4000:])))
    status = (_i18n.tr("serviceupd.rb_note") if rolled
              else _i18n.tr("serviceupd.err_generic"))
    return _render(_i18n.tr("serviceupd.flash_update_fail").format(
        slug=e(safe), status=e(status), log=e(str(msg)[-4000:])))


@router.post("/service-updates/rollback")
def service_updates_rollback(req: Request, slug: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    safe = slug.strip()
    if not NAME_RE.match(safe):
        audit("service_rollback_reject", slug[:60])
        return _render(f"<span class='err'>{e(_i18n.tr('serviceupd.err_bad_name'))}</span>")
    ok, msg = _do_rollback(safe)
    cls = "ok" if ok else "err"
    status = _i18n.tr("serviceupd.rb_done") if ok else _i18n.tr("serviceupd.err_generic")
    return _render(_i18n.tr("serviceupd.flash_rollback").format(
        slug=e(safe), cls=cls, status=e(status), log=e(str(msg)[-4000:])))


@router.post("/service-updates/check-all")
def service_updates_check_all(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    return _render(_do_check_all())
