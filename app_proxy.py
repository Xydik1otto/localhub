#!/usr/bin/env python3
"""LocalHub v2 — reverse proxy менеджер для caddy: перегляд Caddyfile,
список site-блоків, додавання/видалення маршрутів з бекапом, валідацією
і reload; історія бекапів з відновленням. Сторінка /proxy.

Розвідка: caddy працює як docker-контейнер
«caddy» (образ caddy:2-alpine, systemd-юніт inactive). Caddyfile на хості
~/infra/caddy/Caddyfile (user володіє і може писати), змонтований
у контейнер read-only як /etc/caddy/Caddyfile. Валідація і reload — через
docker exec (user у групі docker, sudo не потрібен). Модуль сам робить
розвідку при кожному запиті і працює і з docker-, і з нативною установкою.
"""
import os, re, subprocess
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import DATA, HOST_IP, audit, e, head, page, session_ok, set_ip

# ---------- i18n: ключі модуля proxy (реєстрація на рівні імпорту) ----------
# note_readonly і tip_le містять HTML-тег/сутність &#39; — у HTML вставляються
# сирими, без e(); конфіг Caddyfile і shell-команди не перекладаються.
_i18n.register("proxy", {
    "no_caddy": {"uk": "caddy не знайдено (ні docker, ні native)",
                 "en": "caddy not found (neither docker nor native)",
                 "zh": "未找到 caddy（既无 docker 也无原生安装）",
                 "hi": "caddy नहीं मिला (न docker ही न native)",
                 "es": "caddy no encontrado (ni docker ni nativo)",
                 "fr": "caddy introuvable (ni docker ni natif)",
                 "ar": "لم يتم العثور على caddy (لا docker ولا native)",
                 "pt": "caddy não encontrado (nem docker nem nativo)",
                 "de": "caddy nicht gefunden (weder docker noch nativ)",
                 "ja": "caddyが見つかりません（dockerもネイティブもありません）"},
    "unknown_err": {"uk": "невідома помилка", "en": "unknown error", "zh": "未知错误",
                    "hi": "अज्ञात त्रुटि", "es": "error desconocido", "fr": "erreur inconnue",
                    "ar": "خطأ غير معروف", "pt": "erro desconhecido", "de": "unbekannter Fehler",
                    "ja": "不明なエラー"},
    "no_caddy_short": {"uk": "caddy не знайдено", "en": "caddy not found", "zh": "未找到 caddy",
                       "hi": "caddy नहीं मिला", "es": "caddy no encontrado", "fr": "caddy introuvable",
                       "ar": "لم يتم العثور على caddy", "pt": "caddy não encontrado",
                       "de": "caddy nicht gefunden", "ja": "caddyが見つかりません"},
    "err_no_write": {"uk": "Файл недоступний для запису", "en": "File is not writable",
                     "zh": "文件不可写", "hi": "फ़ाइल लिखने योग्य नहीं है",
                     "es": "El archivo no es escribible", "fr": "Le fichier n'est pas inscriptible",
                     "ar": "الملف غير قابل للكتابة", "pt": "O ficheiro não é gravável",
                     "de": "Datei ist nicht beschreibbar", "ja": "ファイルは書き込み可能ではありません"},
    "err_write_path": {"uk": "Не вдалося записати {path}: {ex}",
                       "en": "Could not write {path}: {ex}",
                       "zh": "无法写入 {path}：{ex}",
                       "hi": "{path} लिखने में विफल: {ex}",
                       "es": "No se pudo escribir {path}: {ex}",
                       "fr": "Impossible d'écrire {path} : {ex}",
                       "ar": "فشل كتابة {path}: {ex}",
                       "pt": "Não foi possível gravar {path}: {ex}",
                       "de": "{path} konnte nicht geschrieben werden: {ex}",
                       "ja": "{path} を書き込めませんでした：{ex}"},
    "err_validate": {"uk": "Помилка валідації: {out}", "en": "Validation error: {out}",
                     "zh": "校验错误：{out}", "hi": "सत्यापन त्रुटि: {out}",
                     "es": "Error de validación: {out}", "fr": "Erreur de validation : {out}",
                     "ar": "خطأ في التحقق: {out}", "pt": "Erro de validação: {out}",
                     "de": "Validierungsfehler: {out}", "ja": "検証エラー：{out}"},
    "ok_add": {"uk": "Маршрут додано, caddy перезавантажено.",
               "en": "Route added, caddy reloaded.",
               "zh": "路由已添加，caddy 已重新加载。",
               "hi": "रूट जोड़ा गया, caddy रीलोड हो गया।",
               "es": "Ruta añadida, caddy recargado.",
               "fr": "Route ajoutée, caddy rechargé.",
               "ar": "تمت إضافة المسار وإعادة تحميل caddy.",
               "pt": "Rota adicionada, caddy recarregado.",
               "de": "Route hinzugefügt, caddy neu geladen.",
               "ja": "ルートを追加し、caddyを再読み込みしました。"},
    "ok_delete": {"uk": "Маршрут видалено, caddy перезавантажено.",
                  "en": "Route deleted, caddy reloaded.",
                  "zh": "路由已删除，caddy 已重新加载。",
                  "hi": "रूट हटाया गया, caddy रीलोड हो गया।",
                  "es": "Ruta eliminada, caddy recargado.",
                  "fr": "Route supprimée, caddy rechargé.",
                  "ar": "تم حذف المسار وإعادة تحميل caddy.",
                  "pt": "Rota removida, caddy recarregado.",
                  "de": "Route entfernt, caddy neu geladen.",
                  "ja": "ルートを削除し、caddyを再読み込みしました。"},
    "ok_restore": {"uk": "Caddyfile відновлено з бекапу.",
                   "en": "Caddyfile restored from backup.",
                   "zh": "Caddyfile 已从备份恢复。",
                   "hi": "Caddyfile बैकअप से पुनर्स्थापित हो गया।",
                   "es": "Caddyfile restaurado desde la copia de seguridad.",
                   "fr": "Caddyfile restauré depuis la sauvegarde.",
                   "ar": "تمت استعادة Caddyfile من النسخة الاحتياطية.",
                   "pt": "Caddyfile restaurado a partir do backup.",
                   "de": "Caddyfile aus dem Backup wiederhergestellt.",
                   "ja": "Caddyfileをバックアップから復元しました。"},
    "ok_default": {"uk": "Готово.", "en": "Done.", "zh": "完成。", "hi": "हो गया।",
                   "es": "Hecho.", "fr": "Terminé.", "ar": "تم.", "pt": "Concluído.",
                   "de": "Fertig.", "ja": "完了。"},
    "err_invalid": {"uk": "Некоректний домен або ціль — блок не записано.",
                    "en": "Invalid domain or target — block not written.",
                    "zh": "域名或目标无效——块未写入。",
                    "hi": "अमान्य डोमेन या लक्ष्य — ब्लॉक लिखा नहीं गया।",
                    "es": "Dominio o destino no válido — bloque no escrito.",
                    "fr": "Domaine ou cible invalide — bloc non écrit.",
                    "ar": "النطاق أو الهدف غير صالح — لم تتم كتابة الكتلة.",
                    "pt": "Domínio ou destino inválido — bloco não gravado.",
                    "de": "Ungültige Domain oder Ziel — Block nicht geschrieben.",
                    "ja": "ドメインまたはターゲットが不正です — ブロックは書き込まれていません。"},
    "err_write": {"uk": "Не вдалося записати Caddyfile.", "en": "Could not write the Caddyfile.",
                  "zh": "无法写入 Caddyfile。", "hi": "Caddyfile लिखने में विफल।",
                  "es": "No se pudo escribir el Caddyfile.", "fr": "Impossible d'écrire le Caddyfile.",
                  "ar": "فشل كتابة Caddyfile.", "pt": "Não foi possível gravar o Caddyfile.",
                  "de": "Caddyfile konnte nicht geschrieben werden.",
                  "ja": "Caddyfileを書き込めませんでした。"},
    "err_validate_rollback": {"uk": "Валідація провалилась — бекап відновлено, конфіг не змінено.",
                              "en": "Validation failed — backup restored, config unchanged.",
                              "zh": "校验失败——已恢复备份，配置未更改。",
                              "hi": "सत्यापन विफल — बैकअप पुनर्स्थापित, कॉन्फ़िग अपरिवर्तित।",
                              "es": "La validación falló — copia restaurada, configuración sin cambios.",
                              "fr": "La validation a échoué — sauvegarde restaurée, configuration inchangée.",
                              "ar": "فشل التحقق — تمت استعادة النسخة الاحتياطية، ولم يتغير التكوين.",
                              "pt": "A validação falhou — backup restaurado, configuração inalterada.",
                              "de": "Validierung fehlgeschlagen — Backup wiederhergestellt, Konfiguration unverändert.",
                              "ja": "検証に失敗しました — バックアップを復元し、設定は変更されていません。"},
    "err_reload": {"uk": "Конфіг записано і валідний, але reload не вдався.",
                   "en": "Config written and valid, but reload failed.",
                   "zh": "配置已写入且有效，但重新加载失败。",
                   "hi": "कॉन्फ़िग लिखा गया और मान्य है, लेकिन reload विफल रहा।",
                   "es": "Configuración escrita y válida, pero la recarga falló.",
                   "fr": "Configuration écrite et valide, mais le rechargement a échoué.",
                   "ar": "تمت كتابة التكوين وهو صالح، لكن إعادة التحميل فشلت.",
                   "pt": "Configuração gravada e válida, mas o reload falhou.",
                   "de": "Konfiguration geschrieben und gültig, aber Reload fehlgeschlagen.",
                   "ja": "設定は書き込まれ有効ですが、再読み込みに失敗しました。"},
    "err_restore": {"uk": "Не вдалося відновити з бекапу.",
                    "en": "Could not restore from backup.",
                    "zh": "无法从备份恢复。", "hi": "बैकअप से पुनर्स्थापना विफल।",
                    "es": "No se pudo restaurar desde la copia de seguridad.",
                    "fr": "Impossible de restaurer depuis la sauvegarde.",
                    "ar": "فشلت الاستعادة من النسخة الاحتياطية.",
                    "pt": "Não foi possível restaurar a partir do backup.",
                    "de": "Wiederherstellung aus dem Backup fehlgeschlagen.",
                    "ja": "バックアップから復元できませんでした。"},
    "err_notfound": {"uk": "Блок або бекап не знайдено.", "en": "Block or backup not found.",
                     "zh": "未找到块或备份。", "hi": "ब्लॉक या बैकअप नहीं मिला।",
                     "es": "Bloque o copia de seguridad no encontrado.",
                     "fr": "Bloc ou sauvegarde introuvable.",
                     "ar": "الكتلة أو النسخة الاحتياطية غير موجودة.",
                     "pt": "Bloco ou backup não encontrado.", "de": "Block oder Backup nicht gefunden.",
                     "ja": "ブロックまたはバックアップが見つかりません。"},
    "err_default": {"uk": "Помилка.", "en": "Error.", "zh": "错误。", "hi": "त्रुटि।",
                    "es": "Error.", "fr": "Erreur.", "ar": "خطأ.", "pt": "Erro.",
                    "de": "Fehler.", "ja": "エラー。"},
    "note_no_caddy": {"uk": "Caddy не знайдено: ні docker-контейнер «caddy», ні нативний сервіс.",
                      "en": "Caddy not found: neither the docker container «caddy» nor a native service.",
                      "zh": "未找到 Caddy：既没有 docker 容器「caddy」，也没有原生服务。",
                      "hi": "Caddy नहीं मिला: न docker कंटेनर «caddy» ही, न ही native सेवा।",
                      "es": "Caddy no encontrado: ni el contenedor docker «caddy» ni un servicio nativo.",
                      "fr": "Caddy introuvable : ni le conteneur docker « caddy » ni un service natif.",
                      "ar": "لم يتم العثور على Caddy: لا حاوية docker «caddy» ولا خدمة أصلية.",
                      "pt": "Caddy não encontrado: nem o contentor docker «caddy» nem um serviço nativo.",
                      "de": "Caddy nicht gefunden: weder der docker-Container „caddy“ noch ein nativer Dienst.",
                      "ja": "Caddyが見つかりません：dockerコンテナ「caddy」もネイティブサービスもありません。"},
    "note_unreadable": {"uk": "Caddyfile не читається для user.",
                        "en": "Caddyfile is not readable for user.",
                        "zh": "user 无法读取 Caddyfile。",
                        "hi": "user के लिए Caddyfile पढ़ने योग्य नहीं है।",
                        "es": "Caddyfile no es legible para user.",
                        "fr": "Le Caddyfile n'est pas lisible pour user.",
                        "ar": "Caddyfile غير قابل للقراءة للمستخدم user.",
                        "pt": "O Caddyfile não é legível para user.",
                        "de": "Die Caddyfile ist für user nicht lesbar.",
                        "ja": "user はCaddyfileを読み取れません。"},
    "ready_cmd": {"uk": "Готова команда для копіювання:", "en": "Ready command to copy:",
                  "zh": "可直接复制的命令：", "hi": "कॉपी करने के लिए तैयार कमांड:",
                  "es": "Comando listo para copiar:", "fr": "Commande prête à copier :",
                  "ar": "أمر جاهز للنسخ:", "pt": "Comando pronto para copiar:",
                  "de": "Fertiger Befehl zum Kopieren:", "ja": "コピー用のコマンド："},
    "or_group": {"uk": "або додайте user у групу caddy", "en": "or add user to the caddy group",
                 "zh": "或将 user 加入 caddy 组", "hi": "या user को caddy समूह में जोड़ें",
                 "es": "o añada user al grupo caddy", "fr": "ou ajoutez user au groupe caddy",
                 "ar": "أو أضف user إلى مجموعة caddy", "pt": "ou adicione user ao grupo caddy",
                 "de": "oder fügen Sie user der Gruppe caddy hinzu",
                 "ja": "またはuserをcaddyグループに追加してください"},
    "note_readonly": {"uk": "Режим <b>read-only</b>: файл не записуваний для user. Маршрути можна лише генерувати для копіювання. Готова команда:",
                      "en": "Mode <b>read-only</b>: the file is not writable for user. Routes can only be generated for copying. Ready command:",
                      "zh": "模式 <b>read-only</b>：文件对 user 不可写。路由只能生成用于复制。现成的命令：",
                      "hi": "मोड <b>read-only</b>: फ़ाइल user के लिए लिखने योग्य नहीं है। रूट केवल कॉपी करने के लिए जेनरेट किए जा सकते हैं। तैयार कमांड:",
                      "es": "Modo <b>read-only</b>: el archivo no es escribible para user. Las rutas solo se pueden generar para copiar. Comando listo:",
                      "fr": "Mode <b>read-only</b> : le fichier n'est pas inscriptible pour user. Les routes peuvent seulement être générées pour copie. Commande prête :",
                      "ar": "وضع <b>read-only</b>: الملف غير قابل للكتابة من قبل user. يمكن فقط توليد المسارات للنسخ. أمر جاهز:",
                      "pt": "Modo <b>read-only</b>: o ficheiro não é gravável para user. As rotas só podem ser geradas para copiar. Comando pronto:",
                      "de": "Modus <b>read-only</b>: die Datei ist für user nicht beschreibbar. Routen können nur zum Kopieren generiert werden. Fertiger Befehl:",
                      "ja": "モード <b>read-only</b>：user はファイルに書き込めません。ルートはコピー用に生成するだけです。用意されたコマンド："},
    "badge_local": {"uk": "локальний", "en": "local", "zh": "本地", "hi": "स्थानीय",
                    "es": "local", "fr": "local", "ar": "محلي", "pt": "local",
                    "de": "lokal", "ja": "ローカル"},
    "badge_le": {"uk": "потрібен LE", "en": "LE required", "zh": "需要 LE", "hi": "LE आवश्यक",
                 "es": "necesita LE", "fr": "LE requis", "ar": "يحتاج LE", "pt": "precisa de LE",
                 "de": "LE nötig", "ja": "LEが必要"},
    "tip_le": {"uk": "Let&#39;s Encrypt: caddy сам отримає сертифікат лише якщо домен доступний з інтернету на портах 80/443 (порт-форвардинг роутера)",
               "en": "Let&#39;s Encrypt: caddy obtains the certificate itself only if the domain is reachable from the internet on ports 80/443 (router port forwarding)",
               "zh": "Let&#39;s Encrypt：仅当域名可从互联网通过 80/443 端口访问（路由器端口转发）时，caddy 才会自动获取证书",
               "hi": "Let&#39;s Encrypt: caddy स्वयं प्रमाणपत्र तभी लेगा जब डोमेन इंटरनेट से पोर्ट 80/443 पर सुलभ हो (राउटर पोर्ट फ़ॉरवर्डिंग)",
               "es": "Let&#39;s Encrypt: caddy obtiene el certificado por sí mismo solo si el dominio es accesible desde internet en los puertos 80/443 (redirección de puertos del router)",
               "fr": "Let&#39;s Encrypt : caddy obtient lui-même le certificat seulement si le domaine est accessible depuis internet sur les ports 80/443 (redirection de ports du routeur)",
               "ar": "Let&#39;s Encrypt: يحصل caddy على الشهادة تلقائيًا فقط إذا كان النطاق متاحًا من الإنترنت على المنفذين 80/443 (توجيه منافذ الراوتر)",
               "pt": "Let&#39;s Encrypt: o caddy obtém o certificado por si só apenas se o domínio estiver acessível da internet nas portas 80/443 (encaminhamento de portas do router)",
               "de": "Let&#39;s Encrypt: caddy holt das Zertifikat selbst nur, wenn die Domain aus dem Internet über die Ports 80/443 erreichbar ist (Port-Forwarding des Routers)",
               "ja": "Let&#39;s Encrypt：ドメインがインターネットからポート80/443で到達可能な場合のみ、caddyが自動的に証明書を取得します（ルーターのポート転送）"},
    "confirm_del": {"uk": "Видалити маршрут {dom}? Буде створено бекап і запущено валідацію.",
                    "en": "Delete the route {dom}? A backup will be created and validation run.",
                    "zh": "删除路由 {dom}？将创建备份并运行校验。",
                    "hi": "रूट {dom} हटाएँ? बैकअप बनाया जाएगा और सत्यापन चलेगा।",
                    "es": "¿Eliminar la ruta {dom}? Se creará una copia de seguridad y se ejecutará la validación.",
                    "fr": "Supprimer la route {dom} ? Une sauvegarde sera créée et la validation lancée.",
                    "ar": "حذف المسار {dom}؟ سيتم إنشاء نسخة احتياطية وتشغيل التحقق.",
                    "pt": "Eliminar a rota {dom}? Será criado um backup e a validação será executada.",
                    "de": "Route {dom} löschen? Es wird ein Backup erstellt und die Validierung ausgeführt.",
                    "ja": "ルート {dom} を削除しますか？バックアップが作成され、検証が実行されます。"},
    "confirm_restore": {"uk": "Відновити Caddyfile з {name}? Поточний конфіг теж буде збережено у бекап.",
                        "en": "Restore the Caddyfile from {name}? The current config will also be saved to a backup.",
                        "zh": "从 {name} 恢复 Caddyfile？当前配置也会保存到备份。",
                        "hi": "{name} से Caddyfile पुनर्स्थापित करें? वर्तमान कॉन्फ़िग भी बैकअप में सहेजा जाएगा।",
                        "es": "¿Restaurar el Caddyfile desde {name}? La configuración actual también se guardará en una copia.",
                        "fr": "Restaurer le Caddyfile depuis {name} ? La configuration actuelle sera aussi sauvegardée.",
                        "ar": "استعادة Caddyfile من {name}؟ سيتم أيضًا حفظ التكوين الحالي في نسخة احتياطية.",
                        "pt": "Restaurar o Caddyfile a partir de {name}? A configuração atual também será guardada em backup.",
                        "de": "Caddyfile aus {name} wiederherstellen? Die aktuelle Konfiguration wird ebenfalls als Backup gesichert.",
                        "ja": "{name} からCaddyfileを復元しますか？現在の設定もバックアップに保存されます。"},
    "lines_one": {"uk": "{n} рядок", "en": "{n} line", "zh": "{n} 行", "hi": "{n} पंक्ति",
                  "es": "{n} línea", "fr": "{n} ligne", "ar": "{n} سطر", "pt": "{n} linha",
                  "de": "{n} Zeile", "ja": "{n} 行"},
    "lines_few": {"uk": "{n} рядки", "en": "{n} lines", "zh": "{n} 行", "hi": "{n} पंक्तियाँ",
                  "es": "{n} líneas", "fr": "{n} lignes", "ar": "{n} أسطر", "pt": "{n} linhas",
                  "de": "{n} Zeilen", "ja": "{n} 行"},
    "lines_many": {"uk": "{n} рядків", "en": "{n} lines", "zh": "{n} 行", "hi": "{n} पंक्तियाँ",
                   "es": "{n} líneas", "fr": "{n} lignes", "ar": "{n} سطرًا", "pt": "{n} linhas",
                   "de": "{n} Zeilen", "ja": "{n} 行"},
    "lines_other": {"uk": "{n} рядків", "en": "{n} lines", "zh": "{n} 行", "hi": "{n} पंक्तियाँ",
                    "es": "{n} líneas", "fr": "{n} lignes", "ar": "{n} سطر", "pt": "{n} linhas",
                    "de": "{n} Zeilen", "ja": "{n} 行"},
    "empty_blocks": {"uk": "Site-блоків не знайдено", "en": "No site blocks found",
                     "zh": "未找到 site 块", "hi": "कोई site-ब्लॉक नहीं मिला",
                     "es": "No se encontraron bloques site", "fr": "Aucun bloc site trouvé",
                     "ar": "لم يتم العثور على كتل site", "pt": "Nenhum bloco site encontrado",
                     "de": "Keine Site-Blöcke gefunden", "ja": "siteブロックが見つかりません"},
    "empty_backups": {"uk": "Бекапів ще немає", "en": "No backups yet", "zh": "还没有备份",
                      "hi": "अभी कोई बैकअप नहीं", "es": "Aún no hay copias de seguridad",
                      "fr": "Pas encore de sauvegardes", "ar": "لا توجد نسخ احتياطية بعد",
                      "pt": "Ainda não há backups", "de": "Noch keine Backups",
                      "ja": "バックアップはまだありません"},
    "ph_domain_full": {"uk": "Домен: app.lan.example.com або :8081",
                       "en": "Domain: app.lan.example.com or :8081",
                       "zh": "域名：app.lan.example.com 或 :8081",
                       "hi": "डोमेन: app.lan.example.com या :8081",
                       "es": "Dominio: app.lan.example.com o :8081",
                       "fr": "Domaine : app.lan.example.com ou :8081",
                       "ar": "النطاق: app.lan.example.com أو :8081",
                       "pt": "Domínio: app.lan.example.com ou :8081",
                       "de": "Domain: app.lan.example.com oder :8081",
                       "ja": "ドメイン: app.lan.example.com または :8081"},
    "ph_target_full": {"uk": "Ціль: http://ХОСТ:ПОРТ", "en": "Target: http://HOST:PORT",
                       "zh": "目标：http://主机:端口", "hi": "लक्ष्य: http://होस्ट:पोर्ट",
                       "es": "Destino: http://HOST:PUERTO", "fr": "Cible : http://HÔTE:PORT",
                       "ar": "الهدف: http://HOST:PORT", "pt": "Destino: http://HOST:PORTA",
                       "de": "Ziel: http://HOST:PORT", "ja": "ターゲット: http://ホスト:ポート"},
    "ph_target_ro": {"uk": "http://ХОСТ:ПОРТ", "en": "http://HOST:PORT", "zh": "http://主机:端口",
                     "hi": "http://होस्ट:पोर्ट", "es": "http://HOST:PUERTO", "fr": "http://HÔTE:PORT",
                     "ar": "http://HOST:PORT", "pt": "http://HOST:PORTA", "de": "http://HOST:PORT",
                     "ja": "http://ホスト:ポート"},
    "h_add": {"uk": "Додати маршрут", "en": "Add a route", "zh": "添加路由", "hi": "रूट जोड़ें",
              "es": "Añadir ruta", "fr": "Ajouter une route", "ar": "إضافة مسار",
              "pt": "Adicionar rota", "de": "Route hinzufügen", "ja": "ルートを追加"},
    "add_note": {"uk": "Перед записом створюється бекап, потім caddy validate; при помилці конфіг відкочується.",
                 "en": "A backup is created before writing, then caddy validate; on error the config is rolled back.",
                 "zh": "写入前会创建备份，然后运行 caddy validate；出错时配置会回滚。",
                 "hi": "लिखने से पहले बैकअप बनता है, फिर caddy validate; त्रुटि पर कॉन्फ़िग रोलबैक हो जाता है।",
                 "es": "Antes de escribir se crea una copia de seguridad, luego caddy validate; en caso de error la configuración se revierte.",
                 "fr": "Une sauvegarde est créée avant l'écriture, puis caddy validate ; en cas d'erreur la configuration est annulée.",
                 "ar": "قبل الكتابة تُنشأ نسخة احتياطية، ثم caddy validate؛ عند الخطأ يُستعاد التكوين.",
                 "pt": "Antes de gravar é criado um backup, depois caddy validate; em caso de erro a configuração é revertida.",
                 "de": "Vor dem Schreiben wird ein Backup erstellt, dann caddy validate; bei Fehler wird die Konfiguration zurückgesetzt.",
                 "ja": "書き込む前にバックアップを作成し、次に caddy validate を実行します。エラー時は設定をロールバックします。"},
    "ro_note": {"uk": "Файл не записуваний — заповніть форму, і блок буде підготовлено для копіювання вручну.",
                "en": "The file is not writable — fill in the form and the block will be prepared for manual copying.",
                "zh": "文件不可写——填写表单，块将被生成供手动复制。",
                "hi": "फ़ाइल लिखने योग्य नहीं है — फ़ॉर्म भरें, और ब्लॉक मैन्युअल कॉपी के लिए तैयार होगा।",
                "es": "El archivo no es escribible — rellene el formulario y el bloque se preparará para copiarlo manualmente.",
                "fr": "Le fichier n'est pas inscriptible — remplissez le formulaire et le bloc sera préparé pour copie manuelle.",
                "ar": "الملف غير قابل للكتابة — املأ النموذج وستُجهَّز الكتلة للنسخ يدويًا.",
                "pt": "O ficheiro não é gravável — preencha o formulário e o bloco será preparado para cópia manual.",
                "de": "Die Datei ist nicht beschreibbar — füllen Sie das Formular aus, und der Block wird zum manuellen Kopieren vorbereitet.",
                "ja": "ファイルは書き込み不可です — フォームに記入すると、ブロックが手動コピー用に生成されます。"},
    "btn_generate": {"uk": "Згенерувати блок", "en": "Generate block", "zh": "生成块",
                     "hi": "ब्लॉक जेनरेट करें", "es": "Generar bloque", "fr": "Générer le bloc",
                     "ar": "توليد الكتلة", "pt": "Gerar bloco", "de": "Block generieren",
                     "ja": "ブロックを生成"},
    "btn_restore": {"uk": "Відновити", "en": "Restore", "zh": "恢复", "hi": "पुनर्स्थापित करें",
                    "es": "Restaurar", "fr": "Restaurer", "ar": "استعادة", "pt": "Restaurar",
                    "de": "Wiederherstellen", "ja": "復元"},
    "sub": {"uk": "Маршрути caddy: перегляд Caddyfile, додавання/видалення з бекапом, валідацією та reload",
            "en": "Caddy routes: view the Caddyfile, add/remove with backup, validation and reload",
            "zh": "caddy 路由：查看 Caddyfile，添加/删除，带备份、校验和重新加载",
            "hi": "caddy रूट: Caddyfile देखें, बैकअप, सत्यापन और reload के साथ जोड़ें/हटाएँ",
            "es": "Rutas de caddy: ver el Caddyfile, añadir/eliminar con copia de seguridad, validación y recarga",
            "fr": "Routes caddy : voir le Caddyfile, ajouter/supprimer avec sauvegarde, validation et rechargement",
            "ar": "مسارات caddy: عرض Caddyfile، إضافة/حذف مع نسخة احتياطية وتحقق وإعادة تحميل",
            "pt": "Rotas do caddy: ver o Caddyfile, adicionar/remover com backup, validação e reload",
            "de": "Caddy-Routen: Caddyfile ansehen, Hinzufügen/Entfernen mit Backup, Validierung und Reload",
            "ja": "caddyルート：Caddyfileの表示、バックアップ・検証・再読み込み付きの追加/削除"},
    "h_routes": {"uk": "Маршрути (site-блоки)", "en": "Routes (site blocks)",
                 "zh": "路由（site 块）", "hi": "रूट (site-ब्लॉक)", "es": "Rutas (bloques site)",
                 "fr": "Routes (blocs site)", "ar": "المسارات (كتل site)",
                 "pt": "Rotas (blocos site)", "de": "Routen (Site-Blöcke)",
                 "ja": "ルート（siteブロック）"},
    "th_domain": {"uk": "Домен", "en": "Domain", "zh": "域名", "hi": "डोमेन", "es": "Dominio",
                  "fr": "Domaine", "ar": "النطاق", "pt": "Domínio", "de": "Domain", "ja": "ドメイン"},
    "th_target": {"uk": "Ціль (reverse_proxy)", "en": "Target (reverse_proxy)",
                  "zh": "目标（reverse_proxy）", "hi": "लक्ष्य (reverse_proxy)",
                  "es": "Destino (reverse_proxy)", "fr": "Cible (reverse_proxy)",
                  "ar": "الهدف (reverse_proxy)", "pt": "Destino (reverse_proxy)",
                  "de": "Ziel (reverse_proxy)", "ja": "ターゲット（reverse_proxy）"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार", "es": "Tamaño",
                "fr": "Taille", "ar": "الحجم", "pt": "Tamanho", "de": "Größe", "ja": "サイズ"},
    "h_backups": {"uk": "Бекапи", "en": "Backups", "zh": "备份", "hi": "बैकअप",
                  "es": "Copias de seguridad", "fr": "Sauvegardes", "ar": "النسخ الاحتياطية",
                  "pt": "Backups", "de": "Backups", "ja": "バックアップ"},
    "th_file": {"uk": "Файл", "en": "File", "zh": "文件", "hi": "फ़ाइल", "es": "Archivo",
                "fr": "Fichier", "ar": "الملف", "pt": "Ficheiro", "de": "Datei", "ja": "ファイル"},
    "th_time": {"uk": "Час", "en": "Time", "zh": "时间", "hi": "समय", "es": "Hora",
                "fr": "Heure", "ar": "الوقت", "pt": "Hora", "de": "Zeit", "ja": "時刻"},
    "hint_https": {"uk": "Підказка HTTPS: для доменів, відмінних від локальних (*.lan, IP, :порт), caddy сам отримає сертифікат через Let's Encrypt — але лише якщо домен реально доступний з інтернету (порти 80/443 проброшені на сервер). Локальні домени працюють тільки всередині LAN.",
                   "en": "HTTPS tip: for domains other than local ones (*.lan, IP, :port), caddy obtains the certificate itself via Let's Encrypt — but only if the domain is really reachable from the internet (ports 80/443 forwarded to the server). Local domains work only inside the LAN.",
                   "zh": "HTTPS 提示：对于非本地域名（*.lan、IP、:端口），caddy 会通过 Let's Encrypt 自动获取证书——但前提是该域名确实可从互联网访问（80/443 端口已转发到服务器）。本地域名只在局域网内工作。",
                   "hi": "HTTPS संकेत: स्थानीय (*.lan, IP, :पोर्ट) के अलावा डोमेन के लिए caddy Let's Encrypt से स्वयं प्रमाणपत्र लेगा — लेकिन केवल तब जब डोमेन वास्तव में इंटरनेट से सुलभ हो (पोर्ट 80/443 सर्वर पर फ़ॉरवर्ड)। स्थानीय डोमेन केवल LAN के भीतर काम करते हैं।",
                   "es": "Consejo HTTPS: para dominios distintos de los locales (*.lan, IP, :puerto), caddy obtiene el certificado por sí mismo vía Let's Encrypt — pero solo si el dominio es realmente accesible desde internet (puertos 80/443 redirigidos al servidor). Los dominios locales funcionan solo dentro de la LAN.",
                   "fr": "Astuce HTTPS : pour les domaines autres que locaux (*.lan, IP, :port), caddy obtient lui-même le certificat via Let's Encrypt — mais seulement si le domaine est réellement accessible depuis internet (ports 80/443 redirigés vers le serveur). Les domaines locaux fonctionnent uniquement au sein du LAN.",
                   "ar": "تلميح HTTPS: للنطاقات غير المحلية (*.lan، IP، :منفذ)، يحصل caddy على الشهادة تلقائيًا عبر Let's Encrypt — ولكن فقط إذا كان النطاق متاحًا فعلًا من الإنترنت (المنفذان 80/443 موجهان إلى الخادم). النطاقات المحلية تعمل داخل LAN فقط.",
                   "pt": "Dica HTTPS: para domínios diferentes dos locais (*.lan, IP, :porta), o caddy obtém o certificado por si próprio via Let's Encrypt — mas apenas se o domínio for realmente acessível da internet (portas 80/443 encaminhadas para o servidor). Domínios locais funcionam apenas dentro da LAN.",
                   "de": "HTTPS-Hinweis: für Domains außer lokalen (*.lan, IP, :Port) holt caddy das Zertifikat selbst über Let's Encrypt — aber nur, wenn die Domain wirklich aus dem Internet erreichbar ist (Ports 80/443 zum Server weitergeleitet). Lokale Domains funktionieren nur innerhalb des LAN.",
                   "ja": "HTTPSのヒント：ローカル（*.lan、IP、:ポート）以外のドメインでは、caddyがLet's Encrypt経由で証明書を自動取得します — ただしドメインが実際にインターネットから到達可能な場合のみ（ポート80/443がサーバーに転送済み）。ローカルドメインはLAN内でのみ機能します。"},
    "cmd_hint_1": {"uk": "# 1) додайте блок у кінець Caddyfile:",
                   "en": "# 1) add the block at the end of the Caddyfile:",
                   "zh": "# 1) 在 Caddyfile 末尾添加块：",
                   "hi": "# 1) Caddyfile के अंत में ब्लॉक जोड़ें:",
                   "es": "# 1) añada el bloque al final del Caddyfile:",
                   "fr": "# 1) ajoutez le bloc à la fin du Caddyfile :",
                   "ar": "# 1) أضف الكتلة في نهاية Caddyfile:",
                   "pt": "# 1) adicione o bloco ao final do Caddyfile:",
                   "de": "# 1) Block am Ende der Caddyfile hinzufügen:",
                   "ja": "# 1) Caddyfileの末尾にブロックを追加："},
    "cmd_hint_2": {"uk": "# 2) перевірка та перезавантаження:", "en": "# 2) check and reload:",
                   "zh": "# 2) 检查并重新加载：", "hi": "# 2) जाँच और रीलोड:",
                   "es": "# 2) comprobación y recarga:", "fr": "# 2) vérification et rechargement :",
                   "ar": "# 2) التحقق وإعادة التحميل:", "pt": "# 2) verificação e recarga:",
                   "de": "# 2) Prüfung und Neuladen:", "ja": "# 2) 検証と再読み込み："},
    "sudo_note": {"uk": " (sudo не потрібен — user у групі docker)",
                  "en": " (sudo not needed — user is in the docker group)",
                  "zh": "（无需 sudo — user 在 docker 组中）",
                  "hi": " (sudo की आवश्यकता नहीं — user docker समूह में है)",
                  "es": " (sudo no es necesario — user está en el grupo docker)",
                  "fr": " (sudo inutile — user est dans le groupe docker)",
                  "ar": " (لا حاجة إلى sudo — user في مجموعة docker)",
                  "pt": " (sudo não é necessário — user está no grupo docker)",
                  "de": " (sudo nicht nötig — user ist in der docker-Gruppe)",
                  "ja": "（sudo不要 — userはdockerグループに所属）"},
    "ro_title": {"uk": "Reverse proxy — готовий блок", "en": "Reverse proxy — ready block",
                 "zh": "反向代理 — 现成的块", "hi": "Reverse proxy — तैयार ब्लॉक",
                 "es": "Proxy inverso — bloque listo", "fr": "Proxy inverse — bloc prêt",
                 "ar": "الوكيل العكسي — كتلة جاهزة", "pt": "Proxy reverso — bloco pronto",
                 "de": "Reverse-Proxy — fertiger Block", "ja": "リバースプロキシ — 完成したブロック"},
    "ro_sub": {"uk": "Скопіюйте та застосуйте вручну", "en": "Copy and apply manually",
               "zh": "复制并手动应用", "hi": "कॉपी करें और मैन्युअल रूप से लागू करें",
               "es": "Copie y aplique manualmente", "fr": "Copiez et appliquez manuellement",
               "ar": "انسخ وطبّق يدويًا", "pt": "Copie e aplique manualmente",
               "de": "Kopieren und manuell anwenden", "ja": "コピーして手動で適用してください"},
    "ro_file_note": {"uk": "Файл {path} не записуваний. Додайте блок у кінець Caddyfile та застосуйте:",
                     "en": "The file {path} is not writable. Add the block at the end of the Caddyfile and apply:",
                     "zh": "文件 {path} 不可写。请在 Caddyfile 末尾添加块并应用：",
                     "hi": "फ़ाइल {path} लिखने योग्य नहीं है। Caddyfile के अंत में ब्लॉक जोड़ें और लागू करें:",
                     "es": "El archivo {path} no es escribible. Añada el bloque al final del Caddyfile y aplique:",
                     "fr": "Le fichier {path} n'est pas inscriptible. Ajoutez le bloc à la fin du Caddyfile et appliquez :",
                     "ar": "الملف {path} غير قابل للكتابة. أضف الكتلة في نهاية Caddyfile وطبّق:",
                     "pt": "O ficheiro {path} não é gravável. Adicione o bloco ao final do Caddyfile e aplique:",
                     "de": "Die Datei {path} ist nicht beschreibbar. Fügen Sie den Block am Ende der Caddyfile hinzu und wenden Sie an:",
                     "ja": "ファイル {path} は書き込み不可です。Caddyfileの末尾にブロックを追加して適用してください："},
    "cmds": {"uk": "Команди", "en": "Commands", "zh": "命令", "hi": "कमांड", "es": "Comandos",
             "fr": "Commandes", "ar": "الأوامر", "pt": "Comandos", "de": "Befehle",
             "ja": "コマンド"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

BACKUP_DIR = DATA / "proxy_backups"
CONTAINER = "caddy"
CONTAINER_CONF = "/etc/caddy/Caddyfile"
HOST_CANDIDATES = ["~/infra/caddy/Caddyfile", "/etc/caddy/Caddyfile",
                   "/usr/local/etc/caddy/Caddyfile"]
KEEP_BACKUPS = 20

DOMAIN_RE = re.compile(r"^[A-Za-z0-9*_.-]+(:\d{1,5})?$")
TARGET_RE = re.compile(r"^(https?://)?[A-Za-z0-9._-]+(:\d{1,5})?$")
BACKUP_NAME_RE = re.compile(r"^Caddyfile\.\d{8}-\d{6}$")

# локальні домени: сертифікат Let's Encrypt для них не потрібен/неможливий
# (":порт", localhost, IP-адреса, *.lan, *.local, *.home.arpa, *.internal,
#  а також домени з лейблом .lan. — як app.lan.example.com)
_LOCAL_RE = re.compile(
    r"^:\d+$|^localhost$|^\d{1,3}(\.\d{1,3}){3}$"
    r"|(?:^|\.)lan(?:\.|$)|(?:^|\.)(local|home\.arpa|internal)$", re.I)


def _exec(cmd, timeout=30):
    """subprocess з timeout і захопленням stderr (на відміну від run_cmd)."""
    try:
        p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except Exception as ex:
        return 1, str(ex)


# ---------- розвідка установки caddy ----------
def _caddy_info() -> dict:
    info = {"mode": "none", "container": "", "host_path": "",
            "readable": False, "writable": False}
    rc, _ = _exec(["docker", "inspect", "--format", "{{.State.Running}}", CONTAINER])
    if rc == 0 and "true" in _exec(["docker", "inspect", "--format",
                                    "{{.State.Running}}", CONTAINER])[1]:
        info["mode"] = "docker"
        info["container"] = CONTAINER
        mounts = _exec(["docker", "inspect", "--format",
                        "{{range .Mounts}}{{println .Source .Destination}}{{end}}",
                        CONTAINER])[1]
        for line in mounts.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] == CONTAINER_CONF:
                info["host_path"] = parts[0]
    elif _exec(["systemctl", "is-active", "--quiet", "caddy"])[0] == 0:
        info["mode"] = "native"
    if not info["host_path"]:
        for cand in HOST_CANDIDATES:
            if Path(cand).exists():
                info["host_path"] = cand
                break
    if info["host_path"]:
        info["readable"] = os.access(info["host_path"], os.R_OK)
        info["writable"] = os.access(info["host_path"], os.W_OK)
    return info


def _read_conf(info) -> str:
    """Читає Caddyfile: спочатку хост-файл, якщо ні — docker exec (read-only)."""
    if info["host_path"] and info["readable"]:
        try:
            return Path(info["host_path"]).read_text(errors="replace")
        except OSError:
            pass
    if info["container"]:
        out = _exec(["docker", "exec", info["container"], "cat", CONTAINER_CONF])
        if out[0] == 0:
            return out[1]
    return ""


def _validate(info) -> tuple:
    """Валідація конфіга. Повертає (ok, вивід)."""
    if info["container"]:
        rc, out = _exec(["docker", "exec", info["container"],
                         "caddy", "validate", "--config", CONTAINER_CONF])
    elif info["mode"] == "native" and info["host_path"]:
        rc, out = _exec(["caddy", "validate", "--config", info["host_path"]])
    else:
        return False, _i18n.tr("proxy.no_caddy")
    return rc == 0, out or ("OK" if rc == 0 else _i18n.tr("proxy.unknown_err"))


def _reload(info) -> tuple:
    """Reload caddy. Повертає (ok, вивід)."""
    if info["container"]:
        return _exec(["docker", "exec", info["container"],
                      "caddy", "reload", "--config", CONTAINER_CONF, "--force"])
    if info["mode"] == "native":
        return _exec(["systemctl", "reload", "caddy"])
    return 1, _i18n.tr("proxy.no_caddy_short")


# ---------- парсинг блоків ----------
def _parse_blocks(text: str) -> list:
    """Site-блоки: [{"domain", "start", "end", "lines", "upstream"}] індекси рядків."""
    blocks, cur, depth = [], None, 0
    lines = text.splitlines()
    for i, raw in enumerate(lines):
        if cur is None:
            s = raw.strip()
            if s and s != "{" and not s.startswith("#") and s.endswith("{"):
                cur = {"domain": s[:-1].strip(), "start": i, "lines": []}
                depth = 1
            continue
        cur["lines"].append(raw)
        depth += raw.count("{") - raw.count("}")
        if depth <= 0:
            body = cur["lines"]
            while body and not body[-1].strip():
                body.pop()
            if body and body[-1].strip() == "}":
                body.pop()
            cur["lines"] = body
            cur["end"] = i
            blocks.append(cur)
            cur = None
    if cur:  # незакритий блок — ігноруємо (валідація на записі все одно спрацює)
        cur = None
    for b in blocks:
        b["upstream"] = ""
        for ln in b["lines"]:
            ls = ln.strip()
            if ls.startswith("reverse_proxy"):
                b["upstream"] = ls[len("reverse_proxy"):].strip()
                break
    return blocks


def _highlight(text: str) -> str:
    """Escape + підсвітка site-блоків і ключових слів для <pre>."""
    out, inblock, depth = [], False, 0
    for ln in text.splitlines():
        s = ln.strip()
        if not inblock:
            if s and s != "{" and not s.startswith("#") and s.endswith("{"):
                inblock, depth = True, 1
                out.append(f"<span class='pb'>{e(ln)}</span>")
                continue
            esc = e(ln)
            if s.startswith("#"):
                esc = f"<span class='pc'>{esc}</span>"
            else:
                esc = re.sub(r"^(\s*)(reverse_proxy|tls|handle|handle_path|root|encode)(\s)",
                             r"\1<span class='pk'>\2</span>\3", esc)
            out.append(esc)
        else:
            depth += ln.count("{") - ln.count("}")
            esc = re.sub(r"^(\s*)(reverse_proxy|tls|handle|handle_path|root|encode)(\s)",
                         r"\1<span class='pk'>\2</span>\3", e(ln))
            out.append(f"<span class='pb'>{esc}</span>")
            if depth <= 0:
                inblock = False
    return "\n".join(out)


def _is_local_domain(dom: str) -> bool:
    return bool(_LOCAL_RE.search(dom.strip()))


def _backup(old_text: str) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = BACKUP_DIR / f"Caddyfile.{ts}"
    bak.write_text(old_text)
    # тримаємо останні KEEP_BACKUPS
    baks = sorted(BACKUP_DIR.glob("Caddyfile.*"))
    for old in baks[:-KEEP_BACKUPS]:
        try:
            old.unlink()
        except OSError:
            pass
    return bak


def _write_cycle(info, new_text: str, action: str, detail: str) -> tuple:
    """Бекап -> запис -> валідація -> reload.
    Повертає (ok, err_kind, msg, reload_cmd) — усі поля чистим текстом."""
    if not (info["host_path"] and info["writable"]):
        return False, "write", _i18n.tr("proxy.err_no_write"), ""
    old = _read_conf(info)
    bak = _backup(old)
    try:
        Path(info["host_path"]).write_text(new_text)
    except OSError as ex:
        return False, "write", _i18n.tr("proxy.err_write_path").format(
            path=info["host_path"], ex=ex)[:300], ""
    ok, vout = _validate(info)
    if not ok:
        try:
            Path(info["host_path"]).write_text(old)  # відкат на бекап
        except OSError:
            pass
        audit(action + "_invalid", detail)
        return False, "validate", _i18n.tr("proxy.err_validate").format(out=vout[-400:]), ""
    rok, rout = _reload(info)
    audit(action, detail)
    if not rok:
        cmd = (f"docker exec {info['container']} caddy reload --config {CONTAINER_CONF} --force"
               if info["container"] else "sudo systemctl reload caddy")
        return True, "reload", rout[-250:], cmd
    return True, "", "", ""


# ---------- сторінка ----------
_PAGE_STYLE = ("<style>.pb{display:block;background:#1a2130}"
               ".pk{color:#5b8cff;font-weight:600}.pc{color:#8b94a6;font-style:italic}</style>")


def _banner(q: str) -> str:
    if "ok=" in q:
        what = q.split("ok=", 1)[1].split("&")[0]
        words = {"add": _i18n.tr("proxy.ok_add"),
                 "delete": _i18n.tr("proxy.ok_delete"),
                 "restore": _i18n.tr("proxy.ok_restore")}
        html = f"<div class='top-note ok'>{words.get(what, _i18n.tr('proxy.ok_default'))}"
        if "warn=" in q:
            html += f"<br><span class='err'>{e(q.split('warn=', 1)[1].split('&')[0])[:300]}</span>"
            if "rcmd=" in q:
                html += (f"<br><code style='user-select:all'>"
                         f"{e(q.split('rcmd=', 1)[1].split('&')[0])}</code>")
        return html + "</div>"
    if "err=" in q:
        kind = q.split("err=", 1)[1].split("&")[0]
        msgs = {"invalid": _i18n.tr("proxy.err_invalid"),
                "write": _i18n.tr("proxy.err_write"),
                "validate": _i18n.tr("proxy.err_validate_rollback"),
                "reload": _i18n.tr("proxy.err_reload"),
                "restore": _i18n.tr("proxy.err_restore"),
                "notfound": _i18n.tr("proxy.err_notfound")}
        html = f"<div class='top-note'><span class='err'>{msgs.get(kind, _i18n.tr('proxy.err_default'))}</span>"
        if "msg=" in q:
            html += f"<br><code style='user-select:all'>{e(q.split('msg=', 1)[1].split('&')[0])[:400]}</code>"
        return html + "</div>"
    return ""


@router.get("/proxy", response_class=HTMLResponse)
def proxy_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = req.url.query
    info = _caddy_info()
    text = _read_conf(info)
    blocks = _parse_blocks(text) if text else []

    note = _banner(q)
    if info["mode"] == "none":
        note += (f"<div class='top-note'><span class='err'>"
                 f"{e(_i18n.tr('proxy.note_no_caddy'))}</span></div>")
    elif not text:
        note += (f"<div class='top-note'><span class='err'>"
                 f"{e(_i18n.tr('proxy.note_unreadable'))}</span> "
                 f"{e(_i18n.tr('proxy.ready_cmd'))}<br>"
                 f"<code style='user-select:all'>sudo chmod o+r {e(info['host_path'])}</code> "
                 f"<span class='mut'>{e(_i18n.tr('proxy.or_group'))}</span></div>")
    elif not info["writable"]:
        note += (f"<div class='top-note'>{_i18n.tr('proxy.note_readonly')}"
                 f"<br><code style='user-select:all'>sudo chown user:user {e(info['host_path'])}</code></div>")

    # --- вміст Caddyfile ---
    conf_html = ""
    if text:
        conf_html = (f"<h2>Caddyfile <span class='badge'>{e(info['host_path'] or CONTAINER_CONF)}</span>"
                     f"{' <span class=badge warn>read-only</span>' if not info['writable'] else ''}</h2>"
                     f"<div class='card'><pre>{_highlight(text)}</pre></div>")

    # --- список блоків ---
    rows = ""
    for i, b in enumerate(blocks):
        dom = b["domain"]
        local = _is_local_domain(dom)
        if local:
            https_badge = f"<span class='badge ok'>{e(_i18n.tr('proxy.badge_local'))}</span>"
        else:
            # підказка з HTML-сутністю &#39; — вставляємо сирою, без e()
            https_badge = (f"<span class='badge warn' data-tip='{_i18n.tr('proxy.tip_le')}'>"
                           f"{e(_i18n.tr('proxy.badge_le'))}</span>")
        del_btn = ""
        if info["writable"]:
            cfd = e(_i18n.tr("proxy.confirm_del").format(dom=dom))
            del_btn = (f"<form class='inline' method='post' action='/proxy/delete'>"
                       f"<input type='hidden' name='idx' value='{i}'>"
                       f"<button class='danger' onclick=\"return confirm('{cfd}')\">"
                       f"{e(_i18n.tr('ui.delete'))}</button></form>")
        nlines = len(b["lines"])
        rows += (f"<tr><td><b>{e(dom)}</b></td>"
                 f"<td><code>{e(b['upstream'] or '—')}</code></td>"
                 f"<td class='mut'>{_i18n.plural(nlines, 'proxy.lines').format(n=nlines)}</td>"
                 f"<td>{https_badge}</td><td>{del_btn}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='5' class='mut'>{e(_i18n.tr('proxy.empty_blocks'))}</td></tr>"

    # --- форма додавання ---
    if info["writable"]:
        add_form = (f"""<div class='card'><form method='post' action='/proxy/add'>
<div class='row'>
<input name='domain' placeholder='{e(_i18n.tr('proxy.ph_domain_full'))}' maxlength='100' required style='flex:2;min-width:220px'>
<input name='target' placeholder='{e(_i18n.tr('proxy.ph_target_full'))}' maxlength='100' required style='flex:2;min-width:220px'>
<button>{e(_i18n.tr('proxy.h_add'))}</button>
</div><p class='mut'>{e(_i18n.tr('proxy.add_note'))}</p></form></div>""")
    else:
        add_form = (f"<div class='card'><p class='mut'>{e(_i18n.tr('proxy.ro_note'))}</p>"
                    f"""<form method='post' action='/proxy/add'>
<div class='row'>
<input name='domain' placeholder='{e(_i18n.tr('proxy.th_domain'))}' maxlength='100' required style='flex:2;min-width:220px'>
<input name='target' placeholder='{e(_i18n.tr('proxy.ph_target_ro'))}' maxlength='100' required style='flex:2;min-width:220px'>
<button class='gray'>{e(_i18n.tr('proxy.btn_generate'))}</button>
</div></form></div>""")

    # --- бекапи ---
    baks = sorted(BACKUP_DIR.glob("Caddyfile.*"), reverse=True) if BACKUP_DIR.exists() else []
    brows = ""
    for bak in baks:
        st = bak.stat()
        mt = datetime.fromtimestamp(st.st_mtime).strftime("%d.%m.%Y %H:%M")
        can_restore = info["writable"] and bak.exists()
        if can_restore:
            cfr = e(_i18n.tr("proxy.confirm_restore").format(name=bak.name))
            btn = (f"<form class='inline' method='post' action='/proxy/restore'>"
                   f"<input type='hidden' name='name' value='{e(bak.name)}'>"
                   f"<button class='gray' onclick=\"return confirm('{cfr}')\">"
                   f"{e(_i18n.tr('proxy.btn_restore'))}</button></form>")
        else:
            btn = "<span class='mut'>read-only</span>"
        brows += (f"<tr><td><code>{e(bak.name)}</code></td><td class='mut'>{e(mt)}</td>"
                  f"<td class='mut'>{st.st_size} {_i18n.tr('unit.b')}</td><td>{btn}</td></tr>")
    if not brows:
        brows = f"<tr><td colspan='4' class='mut'>{e(_i18n.tr('proxy.empty_backups'))}</td></tr>"

    reload_note = ""
    if "warn=" in q and "rcmd=" not in q:
        reload_note = ""

    body = (head(e(_i18n.tr("nav.proxy")), e(_i18n.tr("proxy.sub")))
            + _PAGE_STYLE + note + reload_note
            + conf_html
            + f"<h2>{e(_i18n.tr('proxy.h_routes'))}</h2>"
            + f"<div class='card'><table><tr><th>{e(_i18n.tr('proxy.th_domain'))}</th>"
              f"<th>{e(_i18n.tr('proxy.th_target'))}</th>"
              f"<th>{e(_i18n.tr('proxy.th_size'))}</th><th>HTTPS</th><th></th></tr>{rows}</table></div>"
            + f"<h2>{e(_i18n.tr('proxy.h_add'))}</h2>" + add_form
            + f"<h2>{e(_i18n.tr('proxy.h_backups'))}</h2>"
            + f"<div class='card'><table><tr><th>{e(_i18n.tr('proxy.th_file'))}</th>"
              f"<th>{e(_i18n.tr('proxy.th_time'))}</th><th>{e(_i18n.tr('proxy.th_size'))}</th>"
              f"<th></th></tr>{brows}</table></div>"
            + f"<p class='mut'>{e(_i18n.tr('proxy.hint_https'))}</p>")
    return page(_i18n.tr("nav.proxy"), body, "/proxy")


# ---------- додавання ----------
@router.post("/proxy/add")
def proxy_add(req: Request, domain: str = Form(""), target: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    info = _caddy_info()
    domain = domain.strip()
    target = target.strip()

    if not DOMAIN_RE.match(domain) or not TARGET_RE.match(target) or not target.rsplit("/", 1)[-1]:
        audit("proxy_add_reject", f"{domain[:40]} -> {target[:40]}")
        return RedirectResponse("/proxy?err=invalid", 303)
    if "{" in target or "}" in target or "\n" in domain or "\n" in target:
        return RedirectResponse("/proxy?err=invalid", 303)
    if "://" not in target:
        target = "http://" + target

    block = f"{domain} {{\n    reverse_proxy {target}\n}}\n"

    if not (info["host_path"] and info["writable"]):
        # read-only: генеруємо блок + команди для копіювання
        audit("proxy_add_manual", f"{domain} -> {target}")
        cmds = (_i18n.tr("proxy.cmd_hint_1") + "\n"
                + ("sudo nano " + info["host_path"] if info["host_path"]
                   else f"docker exec {CONTAINER} vi {CONTAINER_CONF}")
                + "\n" + _i18n.tr("proxy.cmd_hint_2") + "\n"
                + f"docker exec {CONTAINER} caddy validate --config {CONTAINER_CONF}\n"
                + f"docker exec {CONTAINER} caddy reload --config {CONTAINER_CONF} --force")
        sudo_note = _i18n.tr("proxy.sudo_note") if info["container"] else ""
        body = (head(e(_i18n.tr("proxy.ro_title")), e(_i18n.tr("proxy.ro_sub")))
                + f"<div class='top-note'>{e(_i18n.tr('proxy.ro_file_note').format(path=info['host_path'] or CONTAINER_CONF))}</div>"
                + f"<div class='card'><pre style='user-select:all'>{e(block)}</pre>"
                  f"<p>{e(_i18n.tr('proxy.cmds'))}{sudo_note}:</p>"
                  f"<pre style='user-select:all'>{e(cmds)}</pre></div>"
                + f"<p><a href='/proxy'>{e(_i18n.tr('ui.back'))}</a></p>")
        return page(_i18n.tr("nav.proxy"), body, "/proxy")

    text = _read_conf(info)
    if not text:
        return RedirectResponse("/proxy?err=write", 303)
    new_text = text.rstrip("\n") + "\n\n" + block
    ok, kind, msg, rcmd = _write_cycle(info, new_text, "proxy_add", f"{domain} -> {target}")
    if not ok:
        return RedirectResponse(f"/proxy?err={kind}&msg={quote(msg)}", 303)
    if kind == "reload":
        return RedirectResponse(f"/proxy?ok=add&warn={quote(msg[:200])}&rcmd={quote(rcmd)}", 303)
    return RedirectResponse("/proxy?ok=add", 303)


# ---------- видалення ----------
@router.post("/proxy/delete")
def proxy_delete(req: Request, idx: int = Form(-1)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    info = _caddy_info()
    text = _read_conf(info)
    blocks = _parse_blocks(text) if text else []
    if not (0 <= idx < len(blocks)):
        audit("proxy_delete_reject", str(idx))
        return RedirectResponse("/proxy?err=notfound", 303)
    b = blocks[idx]
    lines = text.splitlines()
    # захоплюємо також порожній рядок одразу після блоку, щоб не накопичувались пробіли
    end = b["end"] + 1
    if end < len(lines) and not lines[end].strip():
        end += 1
    new_text = "\n".join(lines[:b["start"]] + lines[end:])
    if new_text and not new_text.endswith("\n"):
        new_text += "\n"
    ok, kind, msg, rcmd = _write_cycle(info, new_text, "proxy_delete", b["domain"])
    if not ok:
        return RedirectResponse(f"/proxy?err={kind}&msg={quote(msg)}", 303)
    if kind == "reload":
        return RedirectResponse(f"/proxy?ok=delete&warn={quote(msg[:200])}&rcmd={quote(rcmd)}", 303)
    return RedirectResponse("/proxy?ok=delete", 303)


# ---------- відновлення ----------
@router.post("/proxy/restore")
def proxy_restore(req: Request, name: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    info = _caddy_info()
    name = name.strip()
    if not BACKUP_NAME_RE.match(name):
        audit("proxy_restore_reject", name[:60])
        return RedirectResponse("/proxy?err=notfound", 303)
    bak = BACKUP_DIR / name
    if not bak.exists() or not (info["host_path"] and info["writable"]):
        audit("proxy_restore_reject", name[:60])
        return RedirectResponse("/proxy?err=restore", 303)
    try:
        content = bak.read_text(errors="replace")
    except OSError:
        return RedirectResponse("/proxy?err=restore", 303)
    ok, kind, msg, rcmd = _write_cycle(info, content, "proxy_restore", name)
    if not ok:
        return RedirectResponse(f"/proxy?err={kind}&msg={quote(msg)}", 303)
    if kind == "reload":
        return RedirectResponse(f"/proxy?ok=restore&warn={quote(msg[:200])}&rcmd={quote(rcmd)}", 303)
    return RedirectResponse("/proxy?ok=restore", 303)
