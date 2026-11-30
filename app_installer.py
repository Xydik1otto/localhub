#!/usr/bin/env python3
"""LocalHub v2 — встановлення сервісів: docker-compose з файлу, за посиланням або з GitHub."""
import base64, io, json, re, shutil, subprocess, tarfile, urllib.request, zipfile
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, audit, e, head, page, read_json_compat, session_ok,
                    set_ip)

# ---------- i18n: ключі модуля installer (uk — дослівні рядки з коду) ----------
_i18n.register("installer", {
    "status_deployed": {"uk": "встановлено", "en": "installed", "zh": "已安装", "hi": "इंस्टॉल है",
                        "es": "instalado", "fr": "installé", "ar": "مثبَّت", "pt": "instalado",
                        "de": "installiert", "ja": "インストール済み"},
    "status_saved": {"uk": "завантажено", "en": "downloaded", "zh": "已下载", "hi": "डाउनलोड है",
                     "es": "descargado", "fr": "téléchargé", "ar": "مُنزَّل", "pt": "descarregado",
                     "de": "heruntergeladen", "ja": "ダウンロード済み"},
    "status_error": {"uk": "помилка", "en": "error", "zh": "错误", "hi": "त्रुटि",
                     "es": "error", "fr": "erreur", "ar": "خطأ", "pt": "erro",
                     "de": "Fehler", "ja": "エラー"},
    "src_file": {"uk": "файл", "en": "file", "zh": "文件", "hi": "फ़ाइल",
                 "es": "archivo", "fr": "fichier", "ar": "ملف", "pt": "ficheiro",
                 "de": "Datei", "ja": "ファイル"},
    "src_link": {"uk": "посилання", "en": "link", "zh": "链接", "hi": "लिंक",
                 "es": "enlace", "fr": "lien", "ar": "رابط", "pt": "ligação",
                 "de": "Link", "ja": "リンク"},
    "title": {"uk": "Встановлення сервісів", "en": "Service installation", "zh": "服务安装",
              "hi": "सेवाएँ इंस्टॉल करना", "es": "Instalación de servicios",
              "fr": "Installation de services", "ar": "تثبيت الخدمات", "pt": "Instalação de serviços",
              "de": "Dienst-Installation", "ja": "サービスのインストール"},
    "subtitle": {"uk": "Додавання docker-compose-сервісів: файлом, за посиланням, з GitHub або з каталогу готових",
                 "en": "Adding docker-compose services: by file, by link, from GitHub or from the ready-made catalog",
                 "zh": "添加 docker-compose 服务：通过文件、链接、GitHub 或现成目录",
                 "hi": "docker-compose सेवाएँ जोड़ना: फ़ाइल से, लिंक से, GitHub से या तैयार कैटलॉग से",
                 "es": "Añadir servicios docker-compose: por archivo, por enlace, desde GitHub o desde el catálogo de servicios listos",
                 "fr": "Ajout de services docker-compose : par fichier, par lien, depuis GitHub ou depuis le catalogue prêt à l'emploi",
                 "ar": "إضافة خدمات docker-compose: عبر ملف أو رابط أو من GitHub أو من الكتالوج الجاهز",
                 "pt": "Adicionar serviços docker-compose: por ficheiro, por ligação, do GitHub ou do catálogo de serviços prontos",
                 "de": "Docker-Compose-Dienste hinzufügen: per Datei, per Link, von GitHub oder aus dem fertigen Katalog",
                 "ja": "docker-compose サービスの追加：ファイル、リンク、GitHub、または既成カタログから"},
    "yaml_no_pyyaml": {"uk": "PyYAML недоступний, у файлі не знайдено розділу 'services:'.",
                       "en": "PyYAML is unavailable, no 'services:' section found in the file.",
                       "zh": "PyYAML 不可用，文件中未找到 'services:' 部分。",
                       "hi": "PyYAML उपलब्ध नहीं है, फ़ाइल में 'services:' सेक्शन नहीं मिला।",
                       "es": "PyYAML no está disponible; no se encontró la sección 'services:' en el archivo.",
                       "fr": "PyYAML est indisponible, aucune section 'services:' trouvée dans le fichier.",
                       "ar": "PyYAML غير متاح، لم يُعثر على قسم 'services:' في الملف.",
                       "pt": "PyYAML indisponível, não foi encontrada a secção 'services:' no ficheiro.",
                       "de": "PyYAML ist nicht verfügbar, im File wurde kein Abschnitt 'services:' gefunden.",
                       "ja": "PyYAML が利用できないため、ファイルに 'services:' セクションが見つかりません。"},
    "yaml_pyyaml_limited": {"uk": "PyYAML недоступний — виконано лише спрощену перевірку наявності 'services:'.",
                            "en": "PyYAML is unavailable — only a simplified check for the presence of 'services:' was performed.",
                            "zh": "PyYAML 不可用——仅执行了是否包含 'services:' 的简化检查。",
                            "hi": "PyYAML उपलब्ध नहीं है — केवल 'services:' की उपस्थिति की सरल जाँच की गई।",
                            "es": "PyYAML no está disponible — solo se realizó una comprobación simplificada de la presencia de 'services:'.",
                            "fr": "PyYAML est indisponible — seule une vérification simplifiée de la présence de 'services:' a été effectuée.",
                            "ar": "PyYAML غير متاح — تم تنفيذ فحص مبسّط فقط لوجود 'services:'.",
                            "pt": "PyYAML indisponível — foi feita apenas uma verificação simplificada da presença de 'services:'.",
                            "de": "PyYAML ist nicht verfügbar — es wurde nur eine vereinfachte Prüfung auf 'services:' durchgeführt.",
                            "ja": "PyYAML が利用できないため — 'services:' の有無の簡易チェックのみ実行しました。"},
    "yaml_parse_error": {"uk": "Помилка розбору YAML: {ex}", "en": "YAML parsing error: {ex}",
                         "zh": "YAML 解析错误：{ex}", "hi": "YAML पार्सिंग त्रुटि: {ex}",
                         "es": "Error de análisis YAML: {ex}", "fr": "Erreur d'analyse YAML : {ex}",
                         "ar": "خطأ في تحليل YAML: {ex}", "pt": "Erro de análise YAML: {ex}",
                         "de": "YAML-Analysefehler: {ex}", "ja": "YAML 解析エラー: {ex}"},
    "yaml_not_map": {"uk": "YAML має бути мапою (словником) верхнього рівня.",
                     "en": "YAML must be a top-level mapping (dictionary).",
                     "zh": "YAML 必须是顶层的映射（字典）。",
                     "hi": "YAML एक शीर्ष-स्तरीय मैपिंग (डिक्शनरी) होनी चाहिए।",
                     "es": "YAML debe ser un mapeo (diccionario) de nivel superior.",
                     "fr": "Le YAML doit être un mappage (dictionnaire) de premier niveau.",
                     "ar": "يجب أن يكون YAML تعيينًا (قاموسًا) من المستوى الأعلى.",
                     "pt": "O YAML deve ser um mapeamento (dicionário) de nível superior.",
                     "de": "YAML muss ein Mapping (Wörterbuch) auf oberster Ebene sein.",
                     "ja": "YAML は最上位のマッピング（辞書）である必要があります。"},
    "yaml_no_services": {"uk": "У compose-файлі немає розділу 'services' з сервісами.",
                         "en": "The compose file has no 'services' section with services.",
                         "zh": "compose 文件中没有包含服务的 'services' 部分。",
                         "hi": "compose फ़ाइल में सेवाओं वाला 'services' सेक्शन नहीं है।",
                         "es": "El archivo compose no tiene una sección 'services' con servicios.",
                         "fr": "Le fichier compose n'a pas de section 'services' avec des services.",
                         "ar": "ملف compose لا يحتوي على قسم 'services' مع خدمات.",
                         "pt": "O ficheiro compose não tem uma secção 'services' com serviços.",
                         "de": "Die Compose-Datei hat keinen Abschnitt 'services' mit Diensten.",
                         "ja": "compose ファイルにサービスを含む 'services' セクションがありません。"},
    "vol_paths_bad": {"uk": "Заборонені абсолютні шляхи хоста поза ~ у volumes: {paths}. Використайте named volumes або шляхи під ~.",
                      "en": "Absolute host paths outside ~ are forbidden in volumes: {paths}. Use named volumes or paths under ~.",
                      "zh": "volumes 中禁止使用 ~ 以外的绝对主机路径：{paths}。请使用命名卷或 ~ 下的路径。",
                      "hi": "volumes में ~ के बाहर के पूर्ण होस्ट पथ वर्जित हैं: {paths}। नामित वॉल्यूम या ~ के अंतर्गत पथ उपयोग करें।",
                      "es": "No se permiten rutas absolutas del host fuera de ~ en volumes: {paths}. Use volúmenes con nombre o rutas bajo ~.",
                      "fr": "Les chemins absolus de l'hôte hors de ~ sont interdits dans volumes : {paths}. Utilisez des volumes nommés ou des chemins sous ~.",
                      "ar": "مسارات المضيف المطلقة خارج ~ ممنوعة في volumes: {paths}. استخدم وحدات تخزين مسماة أو مسارات تحت ~.",
                      "pt": "Caminhos absolutos do anfitrião fora de ~ são proibidos em volumes: {paths}. Use volumes nomeados ou caminhos sob ~.",
                      "de": "Absolute Host-Pfade außerhalb von ~ sind in volumes verboten: {paths}. Verwenden Sie benannte Volumes oder Pfade unter ~.",
                      "ja": "volumes で ~ 以外の絶対ホストパスは禁止です: {paths}。名前付きボリュームか ~ の下のパスを使用してください。"},
    "deploy_no_compose": {"uk": "Для «{name}» немає збереженого compose.yaml.",
                          "en": "There is no saved compose.yaml for «{name}».",
                          "zh": "「{name}」没有已保存的 compose.yaml。",
                          "hi": "«{name}» के लिए सहेजा गया compose.yaml नहीं है।",
                          "es": "No hay compose.yaml guardado para «{name}».",
                          "fr": "Il n'y a pas de compose.yaml enregistré pour « {name} ».",
                          "ar": "لا يوجد compose.yaml محفوظ لـ «{name}».",
                          "pt": "Não há compose.yaml guardado para «{name}».",
                          "de": "Für «{name}» gibt es keine gespeicherte compose.yaml.",
                          "ja": "「{name}」には保存済みの compose.yaml がありません。"},
    "deploy_prep_fail": {"uk": "Не вдалося підготувати {path}: {ex}", "en": "Failed to prepare {path}: {ex}",
                         "zh": "无法准备 {path}：{ex}", "hi": "{path} तैयार करने में विफल: {ex}",
                         "es": "No se pudo preparar {path}: {ex}", "fr": "Impossible de préparer {path} : {ex}",
                         "ar": "فشل تجهيز {path}: {ex}", "pt": "Falha ao preparar {path}: {ex}",
                         "de": "{path} konnte nicht vorbereitet werden: {ex}", "ja": "{path} の準備に失敗しました：{ex}"},
    "deploy_timeout": {"uk": "docker compose up перевищив таймаут 300 с.",
                       "en": "docker compose up exceeded the 300 s timeout.",
                       "zh": "docker compose up 超过 300 秒超时。",
                       "hi": "docker compose up ने 300 सेकंड का टाइमआउट पार कर लिया।",
                       "es": "docker compose up superó el tiempo de espera de 300 s.",
                       "fr": "docker compose up a dépassé le délai de 300 s.",
                       "ar": "docker compose up تجاوز المهلة 300 ثانية.",
                       "pt": "docker compose up excedeu o tempo limite de 300 s.",
                       "de": "docker compose up hat das 300-s-Zeitlimit überschritten.",
                       "ja": "docker compose up が 300 秒のタイムアウトを超えました。"},
    "docker_missing": {"uk": "Команда docker недоступна на сервері.",
                       "en": "The docker command is unavailable on the server.",
                       "zh": "服务器上 docker 命令不可用。",
                       "hi": "सर्वर पर docker कमांड उपलब्ध नहीं है।",
                       "es": "El comando docker no está disponible en el servidor.",
                       "fr": "La commande docker est indisponible sur le serveur.",
                       "ar": "أمر docker غير متاح على الخادم.",
                       "pt": "O comando docker não está disponível no servidor.",
                       "de": "Der Befehl docker ist auf dem Server nicht verfügbar.",
                       "ja": "サーバーで docker コマンドが利用できません。"},
    "exit_code": {"uk": "код виходу {code}", "en": "exit code {code}", "zh": "退出代码 {code}",
                  "hi": "एक्ज़िट कोड {code}", "es": "código de salida {code}", "fr": "code de sortie {code}",
                  "ar": "رمز الخروج {code}", "pt": "código de saída {code}", "de": "Exit-Code {code}",
                  "ja": "終了コード {code}"},
    "postcheck_hdr": {"uk": "Пост-перевірка:", "en": "Post-check:", "zh": "安装后检查：",
                      "hi": "पोस्ट-जाँच:", "es": "Posverificación:", "fr": "Post-vérification :",
                      "ar": "فحص لاحق:", "pt": "Pós-verificação:", "de": "Post-Check:", "ja": "ポストチェック："},
    "postcheck_no_containers": {"uk": "  контейнерів проєкту не видно — див. лог вище",
                                "en": "  no project containers visible — see the log above",
                                "zh": "  看不到项目的容器——见上方日志",
                                "hi": "  प्रोजेक्ट के कंटेनर नहीं दिख रहे — ऊपर लॉग देखें",
                                "es": "  no se ven contenedores del proyecto — ver el registro de arriba",
                                "fr": "  aucun conteneur du projet visible — voir le journal ci-dessus",
                                "ar": "  لا تظهر حاويات المشروع — انظر السجل أعلاه",
                                "pt": "  não se veem contentores do projeto — ver o registo acima",
                                "de": "  keine Container des Projekts sichtbar — siehe Log oben",
                                "ja": "  プロジェクトのコンテナが見えません — 上のログを参照"},
    "postcheck_fail": {"uk": "  пост-перевірка недоступна: {ex}", "en": "  post-check unavailable: {ex}",
                       "zh": "  安装后检查不可用：{ex}", "hi": "  पोस्ट-जाँच उपलब्ध नहीं: {ex}",
                       "es": "  posverificación no disponible: {ex}", "fr": "  post-vérification indisponible : {ex}",
                       "ar": "  الفحص اللاحق غير متاح: {ex}", "pt": "  pós-verificação indisponível: {ex}",
                       "de": "  Post-Check nicht verfügbar: {ex}", "ja": "  ポストチェック利用不可：{ex}"},
    "remove_no_compose": {"uk": "compose.yaml у ~/infra не знайдено — контейнери не зупиняли.",
                          "en": "compose.yaml not found in ~/infra — containers were not stopped.",
                          "zh": "在 ~/infra 中未找到 compose.yaml——未停止容器。",
                          "hi": "~/infra में compose.yaml नहीं मिला — कंटेनर बंद नहीं किए गए।",
                          "es": "compose.yaml no encontrado en ~/infra — no se detuvieron los contenedores.",
                          "fr": "compose.yaml introuvable dans ~/infra — les conteneurs n'ont pas été arrêtés.",
                          "ar": "لم يُعثر على compose.yaml في ~/infra — لم يتم إيقاف الحاويات.",
                          "pt": "compose.yaml não encontrado em ~/infra — os contentores não foram parados.",
                          "de": "compose.yaml wurde in ~/infra nicht gefunden — Container wurden nicht gestoppt.",
                          "ja": "~/infra に compose.yaml が見つかりません — コンテナは停止していません。"},
    "down_fail": {"uk": "docker compose down: {ex}", "en": "docker compose down: {ex}",
                  "zh": "docker compose down：{ex}", "hi": "docker compose down: {ex}",
                  "es": "docker compose down: {ex}", "fr": "docker compose down : {ex}",
                  "ar": "docker compose down: {ex}", "pt": "docker compose down: {ex}",
                  "de": "docker compose down: {ex}", "ja": "docker compose down：{ex}"},
    "removed_dirs": {"uk": " Папки видалено (томів у compose немає).",
                     "en": " Folders removed (no volumes in the compose).",
                     "zh": " 已删除文件夹（compose 中没有卷）。",
                     "hi": " फ़ोल्डर हटा दिए गए (compose में वॉल्यूम नहीं)।",
                     "es": " Carpetas eliminadas (no hay volúmenes en el compose).",
                     "fr": " Dossiers supprimés (pas de volumes dans le compose).",
                     "ar": " تم حذف المجلدات (لا توجد وحدات تخزين في compose).",
                     "pt": " Pastas removidas (não há volumes no compose).",
                     "de": " Ordner entfernt (keine Volumes im Compose).",
                     "ja": " フォルダを削除しました（compose にボリュームはありません）。"},
    "kept_dirs": {"uk": " Папку збережено: у compose є volumes (дані не чіпаємо; повне видалення — вручну).",
                  "en": " Folder kept: the compose has volumes (data untouched; full removal — manually).",
                  "zh": " 已保留文件夹：compose 中有 volumes（不动数据；完全删除请手动操作）。",
                  "hi": " फ़ोल्डर सहेजा गया: compose में volumes हैं (डेटा नहीं छेड़ा; पूर्ण हटाना — मैन्युअल रूप से)।",
                  "es": " Carpeta conservada: el compose tiene volumes (datos intactos; eliminación completa — manualmente).",
                  "fr": " Dossier conservé : le compose contient des volumes (données intactes ; suppression complète — manuellement).",
                  "ar": " تم الإبقاء على المجلد: يحتوي compose على volumes (لا نلمس البيانات؛ الحذف الكامل — يدويًا).",
                  "pt": " Pasta guardada: o compose tem volumes (dados intactos; remoção completa — manualmente).",
                  "de": " Ordner behalten: das Compose hat Volumes (Daten unberührt; vollständiges Entfernen — manuell).",
                  "ja": " フォルダは保持：compose にボリュームがあります（データは触りません；完全削除は手動で）。"},
    "fetch_too_big": {"uk": "відповідь більша за {mb} МБ", "en": "response larger than {mb} MB",
                      "zh": "响应超过 {mb} MB", "hi": "प्रतिक्रिया {mb} MB से बड़ी है",
                      "es": "respuesta mayor que {mb} MB", "fr": "réponse plus grande que {mb} Mo",
                      "ar": "الاستجابة أكبر من {mb} م.ب", "pt": "resposta maior que {mb} MB",
                      "de": "Antwort größer als {mb} MB", "ja": "応答が {mb} MB を超えています"},
    "empty_list": {"uk": "Ще нічого не встановлено.", "en": "Nothing installed yet.", "zh": "还没有安装任何东西。",
                   "hi": "अभी कुछ भी इंस्टॉल नहीं हुआ है।", "es": "Todavía no hay nada instalado.",
                   "fr": "Rien n'est encore installé.", "ar": "لم يُثبَّت شيء بعد.", "pt": "Ainda não há nada instalado.",
                   "de": "Noch nichts installiert.", "ja": "まだ何もインストールされていません。"},
    "tip_install": {"uk": "docker compose up -d у ~/infra/installs/{name}",
                    "en": "docker compose up -d in ~/infra/installs/{name}",
                    "zh": "在 ~/infra/installs/{name} 中执行 docker compose up -d",
                    "hi": "~/infra/installs/{name} में docker compose up -d",
                    "es": "docker compose up -d en ~/infra/installs/{name}",
                    "fr": "docker compose up -d dans ~/infra/installs/{name}",
                    "ar": "docker compose up -d في ~/infra/installs/{name}",
                    "pt": "docker compose up -d em ~/infra/installs/{name}",
                    "de": "docker compose up -d in ~/infra/installs/{name}",
                    "ja": "~/infra/installs/{name} で docker compose up -d を実行"},
    "tip_reinstall": {"uk": "Повторний docker compose up -d", "en": "Another docker compose up -d",
                      "zh": "再次执行 docker compose up -d", "hi": "दोबारा docker compose up -d",
                      "es": "Repetir docker compose up -d", "fr": "Réexécuter docker compose up -d",
                      "ar": "تكرار docker compose up -d", "pt": "Repetir docker compose up -d",
                      "de": "Erneutes docker compose up -d", "ja": "docker compose up -d を再実行"},
    "tip_remove": {"uk": "docker compose down (без -v); папка лишається, якщо є volumes",
                   "en": "docker compose down (without -v); the folder stays if there are volumes",
                   "zh": "docker compose down（不带 -v）；若有 volumes 则保留文件夹",
                   "hi": "docker compose down (-v के बिना); volumes हों तो फ़ोल्डर रहता है",
                   "es": "docker compose down (sin -v); la carpeta permanece si hay volumes",
                   "fr": "docker compose down (sans -v) ; le dossier reste s'il y a des volumes",
                   "ar": "docker compose down (بدون -v)؛ يبقى المجلد إذا كانت هناك volumes",
                   "pt": "docker compose down (sem -v); a pasta fica se houver volumes",
                   "de": "docker compose down (ohne -v); der Ordner bleibt, wenn Volumes vorhanden sind",
                   "ja": "docker compose down（-v なし）；volumes があればフォルダは残ります"},
    "confirm_remove": {"uk": "Зупинити та прибрати «{name}»?", "en": "Stop and remove «{name}»?",
                       "zh": "停止并移除「{name}」？", "hi": "«{name}» को रोकें और हटाएँ?",
                       "es": "¿Detener y quitar «{name}»?", "fr": "Arrêter et retirer « {name} » ?",
                       "ar": "إيقاف وإزالة «{name}»؟", "pt": "Parar e remover «{name}»?",
                       "de": "«{name}» stoppen und entfernen?", "ja": "「{name}」を停止して削除しますか？"},
    "btn_install": {"uk": "Встановити", "en": "Install", "zh": "安装", "hi": "इंस्टॉल करें",
                    "es": "Instalar", "fr": "Installer", "ar": "تثبيت", "pt": "Instalar",
                    "de": "Installieren", "ja": "インストール"},
    "btn_reinstall": {"uk": "Перевстановити", "en": "Reinstall", "zh": "重新安装", "hi": "पुनः इंस्टॉल करें",
                      "es": "Reinstalar", "fr": "Réinstaller", "ar": "إعادة تثبيت", "pt": "Reinstalar",
                      "de": "Neu installieren", "ja": "再インストール"},
    "th_source": {"uk": "Джерело", "en": "Source", "zh": "来源", "hi": "स्रोत",
                  "es": "Fuente", "fr": "Source", "ar": "المصدر", "pt": "Origem",
                  "de": "Quelle", "ja": "ソース"},
    "th_date": {"uk": "Дата", "en": "Date", "zh": "日期", "hi": "तारीख",
                "es": "Fecha", "fr": "Date", "ar": "التاريخ", "pt": "Data",
                "de": "Datum", "ja": "日付"},
    "th_compose": {"uk": "Compose", "en": "Compose", "zh": "Compose", "hi": "Compose",
                   "es": "Compose", "fr": "Compose", "ar": "Compose", "pt": "Compose",
                   "de": "Compose", "ja": "Compose"},
    "h2_file": {"uk": "1 · Файлом", "en": "1 · By file", "zh": "1 · 通过文件", "hi": "1 · फ़ाइल से",
                "es": "1 · Por archivo", "fr": "1 · Par fichier", "ar": "1 · عبر ملف", "pt": "1 · Por ficheiro",
                "de": "1 · Per Datei", "ja": "1 · ファイルで"},
    "ph_service_name": {"uk": "назва сервісу, напр. uptime-kuma", "en": "service name, e.g. uptime-kuma",
                        "zh": "服务名称，如 uptime-kuma", "hi": "सेवा का नाम, जैसे uptime-kuma",
                        "es": "nombre del servicio, p. ej. uptime-kuma", "fr": "nom du service, p. ex. uptime-kuma",
                        "ar": "اسم الخدمة، مثل uptime-kuma", "pt": "nome do serviço, por ex. uptime-kuma",
                        "de": "Dienstname, z. B. uptime-kuma", "ja": "サービス名（例: uptime-kuma）"},
    "tip_stack_name_rules": {"uk": "Назва стеку: літери, цифри, - _ . (до 40 символів)",
                             "en": "Stack name: letters, digits, - _ . (up to 40 characters)",
                             "zh": "堆栈名称：字母、数字、- _ .（最多 40 个字符）",
                             "hi": "स्टैक नाम: अक्षर, अंक, - _ . (40 वर्णों तक)",
                             "es": "Nombre del stack: letras, dígitos, - _ . (hasta 40 caracteres)",
                             "fr": "Nom du stack : lettres, chiffres, - _ . (jusqu'à 40 caractères)",
                             "ar": "اسم الحزمة: أحرف، أرقام، - _ . (حتى 40 حرفًا)",
                             "pt": "Nome do stack: letras, dígitos, - _ . (até 40 caracteres)",
                             "de": "Stack-Name: Buchstaben, Ziffern, - _ . (bis 40 Zeichen)",
                             "ja": "スタック名：英字、数字、- _ .（40 文字まで）"},
    "tip_file_types": {"uk": "docker-compose.yaml/yml, .env або архів .zip/.tar.gz з compose всередині (до 5 МБ)",
                       "en": "docker-compose.yaml/yml, .env or a .zip/.tar.gz archive with compose inside (up to 5 MB)",
                       "zh": "docker-compose.yaml/yml、.env 或内含 compose 的 .zip/.tar.gz 压缩包（最大 5 MB）",
                       "hi": "docker-compose.yaml/yml, .env या अंदर compose वाला .zip/.tar.gz आर्काइव (5 MB तक)",
                       "es": "docker-compose.yaml/yml, .env o un archivo .zip/.tar.gz con compose dentro (hasta 5 MB)",
                       "fr": "docker-compose.yaml/yml, .env ou une archive .zip/.tar.gz avec un compose à l'intérieur (jusqu'à 5 Mo)",
                       "ar": "docker-compose.yaml/yml أو .env أو أرشيف .zip/.tar.gz يحتوي على compose (حتى 5 م.ب)",
                       "pt": "docker-compose.yaml/yml, .env ou um arquivo .zip/.tar.gz com compose dentro (até 5 MB)",
                       "de": "docker-compose.yaml/yml, .env oder ein .zip/.tar.gz-Archiv mit compose darin (bis 5 MB)",
                       "ja": "docker-compose.yaml/yml、.env、または compose を含む .zip/.tar.gz アーカイブ（5 MB まで）"},
    "after_upload_note": {"uk": "Після завантаження зʼявиться кнопка «Встановити» у списку нижче.",
                          "en": "After uploading, an «Install» button will appear in the list below.",
                          "zh": "上传后，下方列表中会出现「安装」按钮。",
                          "hi": "अपलोड के बाद नीचे सूची में «इंस्टॉल करें» बटन दिखेगा।",
                          "es": "Después de subir, aparecerá un botón «Instalar» en la lista de abajo.",
                          "fr": "Après le téléversement, un bouton « Installer » apparaîtra dans la liste ci-dessous.",
                          "ar": "بعد الرفع سيظهر زر «تثبيت» في القائمة أدناه.",
                          "pt": "Depois de carregar, aparecerá um botão «Instalar» na lista abaixo.",
                          "de": "Nach dem Hochladen erscheint eine Schaltfläche „Installieren“ in der Liste unten.",
                          "ja": "アップロードすると、下のリストに「インストール」ボタンが表示されます。"},
    "h2_url": {"uk": "2 · З посилання", "en": "2 · From a link", "zh": "2 · 通过链接", "hi": "2 · लिंक से",
               "es": "2 · Desde un enlace", "fr": "2 · Depuis un lien", "ar": "2 · عبر رابط", "pt": "2 · De uma ligação",
               "de": "2 · Per Link", "ja": "2 · リンクから"},
    "ph_url": {"uk": "https://… raw-посилання на compose (github/gitlab raw, будь-який https)",
               "en": "https://… raw link to the compose (github/gitlab raw, any https)",
               "zh": "https://… compose 的 raw 链接（github/gitlab raw，任意 https）",
               "hi": "https://… compose का raw लिंक (github/gitlab raw, कोई भी https)",
               "es": "https://… enlace raw al compose (github/gitlab raw, cualquier https)",
               "fr": "https://… lien raw vers le compose (github/gitlab raw, tout https)",
               "ar": "https://… رابط raw إلى compose (github/gitlab raw، أي https)",
               "pt": "https://… ligação raw para o compose (github/gitlab raw, qualquer https)",
               "de": "https://… Raw-Link zum Compose (github/gitlab raw, beliebiges https)",
               "ja": "https://… compose への raw リンク（github/gitlab raw、任意の https）"},
    "btn_check_preview": {"uk": "Перевірити та показати превʼю", "en": "Check and show a preview",
                          "zh": "检查并显示预览", "hi": "जाँचें और प्रीव्यू दिखाएँ",
                          "es": "Comprobar y mostrar vista previa", "fr": "Vérifier et afficher l'aperçu",
                          "ar": "تحقق واعرض معاينة", "pt": "Verificar e mostrar pré-visualização",
                          "de": "Prüfen und Vorschau zeigen", "ja": "確認してプレビューを表示"},
    "url_note": {"uk": "Лише https, до 5 МБ. Перед встановленням буде показано перші 40 рядків.",
                 "en": "Only https, up to 5 MB. The first 40 lines will be shown before installing.",
                 "zh": "仅限 https，最大 5 MB。安装前将显示前 40 行。",
                 "hi": "केवल https, 5 MB तक। इंस्टॉल करने से पहले पहली 40 पंक्तियाँ दिखाई जाएँगी।",
                 "es": "Solo https, hasta 5 MB. Antes de instalar se mostrarán las primeras 40 líneas.",
                 "fr": "Uniquement https, jusqu'à 5 Mo. Les 40 premières lignes seront affichées avant l'installation.",
                 "ar": "https فقط، حتى 5 م.ب. قبل التثبيت ستُعرض أول 40 سطرًا.",
                 "pt": "Apenas https, até 5 MB. Antes de instalar serão mostradas as primeiras 40 linhas.",
                 "de": "Nur https, bis 5 MB. Vor der Installation werden die ersten 40 Zeilen angezeigt.",
                 "ja": "https のみ、5 MB まで。インストール前に最初の 40 行が表示されます。"},
    "h2_catalog": {"uk": "3 · З каталогу готових (в один клік)", "en": "3 · From the ready-made catalog (one click)",
                   "zh": "3 · 从现成目录（一键）", "hi": "3 · तैयार कैटलॉग से (एक क्लिक में)",
                   "es": "3 · Desde el catálogo de servicios listos (un clic)",
                   "fr": "3 · Depuis le catalogue prêt à l'emploi (en un clic)",
                   "ar": "3 · من الكتالوج الجاهز (بنقرة واحدة)", "pt": "3 · Do catálogo de serviços prontos (num clique)",
                   "de": "3 · Aus dem fertigen Katalog (mit einem Klick)", "ja": "3 · 既成カタログから（ワンクリック）"},
    "catalog_note": {"uk": "Популярні selfhosted-сервіси з офіційними minimal-compose (містять only required mounts). Обираєш -> відкривається превʼю -> «Підтвердити встановлення».",
                     "en": "Popular selfhosted services with official minimal-compose (containing only required mounts). You pick -> a preview opens -> «Confirm installation».",
                     "zh": "热门 selfhosted 服务，附带官方 minimal-compose（只包含必需的挂载）。选择 -> 打开预览 -> 「确认安装」。",
                     "hi": "लोकप्रिय selfhosted सेवाएँ आधिकारिक minimal-compose के साथ (केवल आवश्यक माउंट शामिल)। चुनें -> प्रीव्यू खुलेगा -> «इंस्टॉल की पुष्टि करें»।",
                     "es": "Servicios selfhosted populares con minimal-compose oficiales (contienen solo los montajes requeridos). Eliges -> se abre una vista previa -> «Confirmar instalación».",
                     "fr": "Services selfhosted populaires avec minimal-compose officiels (contenant uniquement les montages requis). Vous choisissez -> un aperçu s'ouvre -> « Confirmer l'installation ».",
                     "ar": "خدمات selfhosted شائعة مع minimal-compose رسمية (تحتوي على الـ mounts المطلوبة فقط). تختار -> تُفتح معاينة -> «تأكيد التثبيت».",
                     "pt": "Serviços selfhosted populares com minimal-compose oficiais (contêm apenas as montagens necessárias). Escolhe -> abre-se uma pré-visualização -> «Confirmar instalação».",
                     "de": "Beliebte Selfhosted-Dienste mit offiziellen minimal-compose (enthalten nur die erforderlichen Mounts). Auswählen -> Vorschau öffnet sich -> „Installation bestätigen“.",
                     "ja": "人気の selfhosted サービスに公式の minimal-compose（必要なマウントのみ）付き。選択 -> プレビューが開く -> 「インストールを確認」。"},
    "h2_github": {"uk": "4 · З GitHub-репозиторію", "en": "4 · From a GitHub repository", "zh": "4 · 从 GitHub 仓库",
                  "hi": "4 · GitHub रिपॉज़िटरी से", "es": "4 · Desde un repositorio de GitHub",
                  "fr": "4 · Depuis un dépôt GitHub", "ar": "4 · من مستودع GitHub", "pt": "4 · De um repositório GitHub",
                  "de": "4 · Aus einem GitHub-Repository", "ja": "4 · GitHub リポジトリから"},
    "btn_find_compose": {"uk": "Знайти compose-файли", "en": "Find compose files", "zh": "查找 compose 文件",
                         "hi": "compose फ़ाइलें खोजें", "es": "Buscar archivos compose",
                         "fr": "Trouver des fichiers compose", "ar": "ابحث عن ملفات compose", "pt": "Encontrar ficheiros compose",
                         "de": "Compose-Dateien finden", "ja": "compose ファイルを検索"},
    "github_note": {"uk": "Без авторизації, через GitHub API: пошук compose.yaml / docker-compose.yml / compose.yml у корені.",
                    "en": "Without authorization, via the GitHub API: search for compose.yaml / docker-compose.yml / compose.yml in the root.",
                    "zh": "无需授权，通过 GitHub API：在根目录搜索 compose.yaml / docker-compose.yml / compose.yml。",
                    "hi": "बिना प्राधिकरण, GitHub API के ज़रिए: रूट में compose.yaml / docker-compose.yml / compose.yml खोज।",
                    "es": "Sin autorización, mediante la API de GitHub: búsqueda de compose.yaml / docker-compose.yml / compose.yml en la raíz.",
                    "fr": "Sans autorisation, via l'API GitHub : recherche de compose.yaml / docker-compose.yml / compose.yml à la racine.",
                    "ar": "بدون تفويض، عبر GitHub API: البحث عن compose.yaml / docker-compose.yml / compose.yml في الجذر.",
                    "pt": "Sem autorização, via API do GitHub: procura de compose.yaml / docker-compose.yml / compose.yml na raiz.",
                    "de": "Ohne Autorisierung, über die GitHub-API: Suche nach compose.yaml / docker-compose.yml / compose.yml im Wurzelverzeichnis.",
                    "ja": "認証なし、GitHub API 経由：ルートで compose.yaml / docker-compose.yml / compose.yml を検索。"},
    "h2_installed": {"uk": "Встановлені", "en": "Installed", "zh": "已安装", "hi": "इंस्टॉल किए गए",
                     "es": "Instalados", "fr": "Installés", "ar": "المثبتة", "pt": "Instalados",
                     "de": "Installiert", "ja": "インストール済み"},
    "docs_h2": {"uk": "Як це працює", "en": "How it works", "zh": "工作原理", "hi": "यह कैसे काम करता है",
                "es": "Cómo funciona", "fr": "Comment ça marche", "ar": "كيف يعمل", "pt": "Como funciona",
                "de": "Wie es funktioniert", "ja": "動作の仕組み"},
    "docs_s1": {"uk": "1. <b>Завантажуєш</b> compose (файлом / посиланням / з репозиторію / з каталогу) -> валідація (YAML, захист від небезпечних host-шляхів поза <code>~</code>, попередження про небезпечні пункти).",
                "en": "1. <b>You upload</b> the compose (by file / link / from a repository / from the catalog) -> validation (YAML, protection against dangerous host paths outside <code>~</code>, warnings about dangerous items).",
                "zh": "1. <b>上传</b> compose（文件 / 链接 / 仓库 / 目录）-> 校验（YAML、防范 <code>~</code> 之外的危险主机路径、对危险条目的警告）。",
                "hi": "1. <b>आप compose अपलोड करते हैं</b> (फ़ाइल / लिंक / रिपॉज़िटरी / कैटलॉग से) -> सत्यापन (YAML, <code>~</code> के बाहर खतरनाक होस्ट पथों से सुरक्षा, खतरनाक आइटमों के बारे में चेतावनी)।",
                "es": "1. <b>Subes</b> el compose (por archivo / enlace / desde un repositorio / desde el catálogo) -> validación (YAML, protección contra rutas de host peligrosas fuera de <code>~</code>, avisos sobre puntos peligrosos).",
                "fr": "1. <b>Vous téléversez</b> le compose (par fichier / lien / depuis un dépôt / depuis le catalogue) -> validation (YAML, protection contre les chemins d'hôte dangereux hors de <code>~</code>, avertissements sur les points dangereux).",
                "ar": "1. <b>ترفع</b> compose (ملفًا / رابطًا / من مستودع / من الكتالوج) -> تحقق (YAML، حماية من مسارات المضيف الخطرة خارج <code>~</code>، تحذيرات حول البنود الخطرة).",
                "pt": "1. <b>Carregas</b> o compose (por ficheiro / ligação / de um repositório / do catálogo) -> validação (YAML, proteção contra caminhos de anfitrião perigosos fora de <code>~</code>, avisos sobre pontos perigosos).",
                "de": "1. <b>Du lädst</b> das Compose hoch (per Datei / Link / aus einem Repository / aus dem Katalog) -> Validierung (YAML, Schutz vor gefährlichen Host-Pfaden außerhalb von <code>~</code>, Warnungen zu gefährlichen Punkten).",
                "ja": "1. <b>compose をアップロード</b>します（ファイル / リンク / リポジトリ / カタログから）-> 検証（YAML、<code>~</code> 以外の危険なホストパスからの保護、危険な項目の警告）。"},
    "docs_s2": {"uk": "2. <b>«Встановити»</b> = <code>docker compose -p &lt;назва&gt; up -d</code> у <code>~/infra/installs/&lt;назва&gt;</code>. Після встановлення показується вивід команди + пост-перевірка (які контейнери піднялися і на яких портах).",
                "en": "2. <b>«Install»</b> = <code>docker compose -p &lt;name&gt; up -d</code> in <code>~/infra/installs/&lt;name&gt;</code>. After installation the command output + post-check is shown (which containers came up and on which ports).",
                "zh": "2. <b>「安装」</b> = <code>docker compose -p &lt;名称&gt; up -d</code>（在 <code>~/infra/installs/&lt;名称&gt;</code> 中）。安装后显示命令输出 + 安装后检查（哪些容器已启动、占用哪些端口）。",
                "hi": "2. <b>«इंस्टॉल करें»</b> = <code>docker compose -p &lt;नाम&gt; up -d</code>, <code>~/infra/installs/&lt;नाम&gt;</code> में। इंस्टॉल के बाद कमांड आउटपुट + पोस्ट-जाँच दिखती है (कौन से कंटेनर उठे और किन पोर्ट पर)।",
                "es": "2. <b>«Instalar»</b> = <code>docker compose -p &lt;nombre&gt; up -d</code> en <code>~/infra/installs/&lt;nombre&gt;</code>. Tras la instalación se muestra la salida del comando + la posverificación (qué contenedores se levantaron y en qué puertos).",
                "fr": "2. <b>« Installer »</b> = <code>docker compose -p &lt;nom&gt; up -d</code> dans <code>~/infra/installs/&lt;nom&gt;</code>. Après l'installation, la sortie de la commande + la post-vérification s'affichent (quels conteneurs ont démarré et sur quels ports).",
                "ar": "2. <b>«تثبيت»</b> = <code>docker compose -p &lt;الاسم&gt; up -d</code> في <code>~/infra/installs/&lt;الاسم&gt;</code>. بعد التثبيت يُعرض ناتج الأمر + الفحص اللاحق (أي الحاويات انطلقت وعلى أي منافذ).",
                "pt": "2. <b>«Instalar»</b> = <code>docker compose -p &lt;nome&gt; up -d</code> em <code>~/infra/installs/&lt;nome&gt;</code>. Após a instalação mostra-se a saída do comando + a pós-verificação (que contentores subiram e em que portas).",
                "de": "2. <b>„Installieren“</b> = <code>docker compose -p &lt;Name&gt; up -d</code> in <code>~/infra/installs/&lt;Name&gt;</code>. Nach der Installation werden die Befehlsausgabe + der Post-Check angezeigt (welche Container hochgekommen sind und auf welchen Ports).",
                "ja": "2. <b>「インストール」</b> = <code>docker compose -p &lt;名前&gt; up -d</code> を <code>~/infra/installs/&lt;名前&gt;</code> で実行。インストール後、コマンド出力 + ポストチェック（どのコンテナが立ち上がり、どのポートを使っているか）が表示されます。"},
    "docs_s3": {"uk": "3. <b>«Видалити»</b> = <code>docker compose down</code> (без -v). Якщо у compose є іменовані томи — папка лишається (дані не чіпаємо).",
                "en": "3. <b>«Remove»</b> = <code>docker compose down</code> (without -v). If the compose has named volumes, the folder stays (data untouched).",
                "zh": "3. <b>「移除」</b> = <code>docker compose down</code>（不带 -v）。如果 compose 中有命名卷，则保留文件夹（不动数据）。",
                "hi": "3. <b>«हटाएँ»</b> = <code>docker compose down</code> (-v के बिना)। यदि compose में नामित वॉल्यूम हैं — फ़ोल्डर रहता है (डेटा नहीं छेड़ा)।",
                "es": "3. <b>«Eliminar»</b> = <code>docker compose down</code> (sin -v). Si el compose tiene volúmenes con nombre, la carpeta permanece (datos intactos).",
                "fr": "3. <b>« Retirer »</b> = <code>docker compose down</code> (sans -v). Si le compose contient des volumes nommés, le dossier reste (données intactes).",
                "ar": "3. <b>«إزالة»</b> = <code>docker compose down</code> (بدون -v). إذا كان في compose وحدات تخزين مسماة — يبقى المجلد (لا نلمس البيانات).",
                "pt": "3. <b>«Remover»</b> = <code>docker compose down</code> (sem -v). Se o compose tiver volumes nomeados, a pasta fica (dados intactos).",
                "de": "3. <b>„Entfernen“</b> = <code>docker compose down</code> (ohne -v). Wenn das Compose benannte Volumes hat, bleibt der Ordner (Daten unberührt).",
                "ja": "3. <b>「削除」</b> = <code>docker compose down</code>（-v なし）。compose に名前付きボリュームがある場合、フォルダは残ります（データは触りません）。"},
    "docs_s4": {"uk": "Порти, з яких стукотять сервіси після встановлення, зʼявляться у пост-перевірці; щоб додати ярличок у розділ «Сервіси» — «Додати сервіс» там же.",
                "en": "The ports the services knock on after installation will appear in the post-check; to add a tile to the «Services» section — «Add service» right there.",
                "zh": "安装后服务所使用的端口会显示在安装后检查中；要在「服务」分区添加磁贴——就在那里的「添加服务」。",
                "hi": "इंस्टॉल के बाद सेवाएँ जिन पोर्ट पर संपर्क करती हैं, वे पोस्ट-जाँच में दिखेंगे; «सेवाएँ» सेक्शन में टाइल जोड़ने के लिए — वहीं «सेवा जोड़ें»।",
                "es": "Los puertos por los que los servicios tocan tras la instalación aparecerán en la posverificación; para añadir una tarjeta a la sección «Servicios» — «Añadir servicio» allí mismo.",
                "fr": "Les ports sur lesquels les services frappent après l'installation apparaîtront dans la post-vérification ; pour ajouter une tuile dans la section « Services » — « Ajouter un service » au même endroit.",
                "ar": "المنافذ التي تطرق عليها الخدمات بعد التثبيت ستظهر في الفحص اللاحق؛ لإضافة بطاقة إلى قسم «الخدمات» — «إضافة خدمة» هناك.",
                "pt": "As portas pelas quais os serviços batem após a instalação aparecerão na pós-verificação; para adicionar um azulejo à secção «Serviços» — «Adicionar serviço» aí mesmo.",
                "de": "Die Ports, auf denen die Dienste nach der Installation lauschen, erscheinen im Post-Check; um eine Kachel im Bereich «Dienste» hinzuzufügen — „Dienst hinzufügen“ ebenda.",
                "ja": "インストール後にサービスが使うポートはポストチェックに表示されます；「サービス」セクションにタイルを追加するには — 同じところの「サービスを追加」。"},
    "preset_uptime_kuma": {"uk": "Uptime-моніторинг (аналог Uptime Kuma)", "en": "Uptime monitoring (Uptime Kuma analog)",
                           "zh": "在线状态监控（Uptime Kuma 的替代品）", "hi": "अपटाइम मॉनिटरिंग (Uptime Kuma समकक्ष)",
                           "es": "Monitoreo de uptime (análogo a Uptime Kuma)", "fr": "Supervision d'uptime (équivalent d'Uptime Kuma)",
                           "ar": "مراقبة الجاهزية (بديل Uptime Kuma)", "pt": "Monitorização de uptime (análogo ao Uptime Kuma)",
                           "de": "Uptime-Monitoring (ähnlich Uptime Kuma)", "ja": "アップタイム監視（Uptime Kuma の代替）"},
    "preset_adguard": {"uk": "AdGuard Home — блокування реклами (DNS)", "en": "AdGuard Home — ad blocking (DNS)",
                       "zh": "AdGuard Home —— 广告拦截（DNS）", "hi": "AdGuard Home — विज्ञापन अवरोधन (DNS)",
                       "es": "AdGuard Home — bloqueo de anuncios (DNS)", "fr": "AdGuard Home — blocage de publicité (DNS)",
                       "ar": "AdGuard Home — حجب الإعلانات (DNS)", "pt": "AdGuard Home — bloqueio de publicidade (DNS)",
                       "de": "AdGuard Home — Werbeblockierung (DNS)", "ja": "AdGuard Home — 広告ブロック（DNS）"},
    "preset_vaultwarden": {"uk": "Менеджер паролів (Bitwarden-сумісний)", "en": "Password manager (Bitwarden-compatible)",
                           "zh": "密码管理器（兼容 Bitwarden）", "hi": "पासवर्ड प्रबंधक (Bitwarden-संगत)",
                           "es": "Gestor de contraseñas (compatible con Bitwarden)", "fr": "Gestionnaire de mots de passe (compatible Bitwarden)",
                           "ar": "مدير كلمات المرور (متوافق مع Bitwarden)", "pt": "Gestor de palavras-passe (compatível com Bitwarden)",
                           "de": "Passwort-Manager (Bitwarden-kompatibel)", "ja": "パスワードマネージャー（Bitwarden 互換）"},
    "preset_navidrome": {"uk": "Музичний сервер (Subsonic-сумісний)", "en": "Music server (Subsonic-compatible)",
                         "zh": "音乐服务器（兼容 Subsonic）", "hi": "म्यूज़िक सर्वर (Subsonic-संगत)",
                         "es": "Servidor de música (compatible con Subsonic)", "fr": "Serveur de musique (compatible Subsonic)",
                         "ar": "خادم موسيقى (متوافق مع Subsonic)", "pt": "Servidor de música (compatível com Subsonic)",
                         "de": "Musikserver (Subsonic-kompatibel)", "ja": "ミュージックサーバー（Subsonic 互換）"},
    "preset_syncthing": {"uk": "Синхронізація файлів між пристроями", "en": "File sync between devices",
                         "zh": "设备间文件同步", "hi": "डिवाइसों के बीच फ़ाइल सिंक",
                         "es": "Sincronización de archivos entre dispositivos", "fr": "Synchronisation de fichiers entre appareils",
                         "ar": "مزامنة الملفات بين الأجهزة", "pt": "Sincronização de ficheiros entre dispositivos",
                         "de": "Dateisynchronisierung zwischen Geräten", "ja": "デバイス間のファイル同期"},
    "preset_dozzle": {"uk": "Веб-переглядач логів усіх контейнерів", "en": "Web viewer of all container logs",
                      "zh": "所有容器日志的网页查看器", "hi": "सभी कंटेनर लॉग का वेब दर्शक",
                      "es": "Visor web de los registros de todos los contenedores", "fr": "Visionneuse web des journaux de tous les conteneurs",
                      "ar": "عارض ويب لسجلات جميع الحاويات", "pt": "Visualizador web dos registos de todos os contentores",
                      "de": "Web-Ansicht der Logs aller Container", "ja": "全コンテナのログを閲覧するウェブビューア"},
    "preset_check_hint": {"uk": "перевір compose перед встановленням", "en": "check the compose before installing",
                          "zh": "安装前检查 compose", "hi": "इंस्टॉल से पहले compose जाँचें",
                          "es": "revisa el compose antes de instalar", "fr": "vérifie le compose avant d'installer",
                          "ar": "تحقق من compose قبل التثبيت", "pt": "verifica o compose antes de instalar",
                          "de": "prüfe das Compose vor der Installation", "ja": "インストール前に compose を確認"},
    "err_unknown_preset": {"uk": "Невідомий пресет.", "en": "Unknown preset.", "zh": "未知预设。",
                           "hi": "अज्ञात प्रीसेट।", "es": "Preset desconocido.", "fr": "Préréglage inconnu.",
                           "ar": "إعداد مسبق غير معروف.", "pt": "Predefinição desconhecida.",
                           "de": "Unbekanntes Preset.", "ja": "不明なプリセットです。"},
    "preset_internal_error": {"uk": "Внутрішня помилка пресету: {msg}", "en": "Internal preset error: {msg}",
                              "zh": "预设内部错误：{msg}", "hi": "प्रीसेट की आंतरिक त्रुटि: {msg}",
                              "es": "Error interno del preset: {msg}", "fr": "Erreur interne du préréglage : {msg}",
                              "ar": "خطأ داخلي في الإعداد المسبق: {msg}", "pt": "Erro interno da predefinição: {msg}",
                              "de": "Interner Preset-Fehler: {msg}", "ja": "プリセットの内部エラー：{msg}"},
    "preset_title": {"uk": "Пресет: {name}", "en": "Preset: {name}", "zh": "预设：{name}", "hi": "प्रीसेट: {name}",
                     "es": "Preset: {name}", "fr": "Préréglage : {name}", "ar": "إعداد مسبق: {name}",
                     "pt": "Predefinição: {name}", "de": "Preset: {name}", "ja": "プリセット: {name}"},
    "btn_confirm_install": {"uk": "Підтвердити встановлення", "en": "Confirm installation", "zh": "确认安装",
                            "hi": "इंस्टॉल की पुष्टि करें", "es": "Confirmar instalación",
                            "fr": "Confirmer l'installation", "ar": "تأكيد التثبيت", "pt": "Confirmar instalação",
                            "de": "Installation bestätigen", "ja": "インストールを確認"},
    "link_back": {"uk": "До встановлення", "en": "Back to installation", "zh": "返回安装页", "hi": "इंस्टॉलेशन पर वापस",
                  "es": "Volver a la instalación", "fr": "Retour à l'installation", "ar": "العودة إلى التثبيت",
                  "pt": "Voltar à instalação", "de": "Zurück zur Installation", "ja": "インストールへ戻る"},
    "err_need_name_file": {"uk": "Потрібні назва сервісу та файл (.yaml/.yml/.env).",
                           "en": "A service name and a file (.yaml/.yml/.env) are required.",
                           "zh": "需要服务名称和文件（.yaml/.yml/.env）。",
                           "hi": "सेवा का नाम और फ़ाइल (.yaml/.yml/.env) आवश्यक है।",
                           "es": "Se necesitan el nombre del servicio y un archivo (.yaml/.yml/.env).",
                           "fr": "Le nom du service et un fichier (.yaml/.yml/.env) sont requis.",
                           "ar": "مطلوب اسم الخدمة وملف (.yaml/.yml/.env).",
                           "pt": "São necessários o nome do serviço e um ficheiro (.yaml/.yml/.env).",
                           "de": "Dienstname und Datei (.yaml/.yml/.env) sind erforderlich.",
                           "ja": "サービス名とファイル（.yaml/.yml/.env）が必要です。"},
    "err_file_too_big": {"uk": "{name} більший за 5 МБ.", "en": "{name} is larger than 5 MB.",
                         "zh": "{name} 超过 5 MB。", "hi": "{name} 5 MB से बड़ा है।",
                         "es": "{name} pesa más de 5 MB.", "fr": "{name} dépasse 5 Mo.",
                         "ar": "{name} أكبر من 5 م.ب.", "pt": "{name} é maior que 5 MB.",
                         "de": "{name} ist größer als 5 MB.", "ja": "{name} は 5 MB を超えています。"},
    "err_empty_file": {"uk": "Файл порожній.", "en": "The file is empty.", "zh": "文件为空。",
                       "hi": "फ़ाइल खाली है।", "es": "El archivo está vacío.", "fr": "Le fichier est vide.",
                       "ar": "الملف فارغ.", "pt": "O ficheiro está vazio.", "de": "Die Datei ist leer.",
                       "ja": "ファイルが空です。"},
    "env_saved_for": {"uk": ".env збережено для «{name}» (буде скопійовано при встановленні).",
                      "en": ".env saved for «{name}» (will be copied during installation).",
                      "zh": "已为「{name}」保存 .env（安装时将复制）。",
                      "hi": "«{name}» के लिए .env सहेजा गया (इंस्टॉल करते समय कॉपी होगा)।",
                      "es": ".env guardado para «{name}» (se copiará al instalar).",
                      "fr": ".env enregistré pour « {name} » (sera copié lors de l'installation).",
                      "ar": "تم حفظ .env لـ «{name}» (سيُنسخ عند التثبيت).",
                      "pt": ".env guardado para «{name}» (será copiado na instalação).",
                      "de": ".env für «{name}» gespeichert (wird bei der Installation kopiert).",
                      "ja": "「{name}」用の .env を保存しました（インストール時にコピーされます）。"},
    "archive_unreadable": {"uk": "Архів не читається: {ex}", "en": "Archive is unreadable: {ex}",
                           "zh": "压缩包无法读取：{ex}", "hi": "आर्काइव पढ़ा नहीं जा सकता: {ex}",
                           "es": "El archivo no se puede leer: {ex}", "fr": "L'archive est illisible : {ex}",
                           "ar": "الأرشيف غير قابل للقراءة: {ex}", "pt": "O arquivo não pode ser lido: {ex}",
                           "de": "Archiv ist nicht lesbar: {ex}", "ja": "アーカイブを読み取れません：{ex}"},
    "err_no_compose_in_archive": {"uk": "В архіві немає compose.yaml/docker-compose.yml (у корені або одній папці).",
                                  "en": "The archive has no compose.yaml/docker-compose.yml (in the root or one folder).",
                                  "zh": "压缩包中没有 compose.yaml/docker-compose.yml（在根目录或一层文件夹内）。",
                                  "hi": "आर्काइव में compose.yaml/docker-compose.yml नहीं है (रूट में या एक फ़ोल्डर में)।",
                                  "es": "En el archivo no hay compose.yaml/docker-compose.yml (en la raíz o en una carpeta).",
                                  "fr": "L'archive ne contient pas de compose.yaml/docker-compose.yml (à la racine ou dans un dossier).",
                                  "ar": "في الأرشيف لا يوجد compose.yaml/docker-compose.yml (في الجذر أو مجلد واحد).",
                                  "pt": "No arquivo não há compose.yaml/docker-compose.yml (na raiz ou numa pasta).",
                                  "de": "Im Archiv gibt es keine compose.yaml/docker-compose.yml (im Wurzelverzeichnis oder in einem Ordner).",
                                  "ja": "アーカイブに compose.yaml/docker-compose.yml がありません（ルートまたは1階層のフォルダ内）。"},
    "rejected": {"uk": "Відмовлено: {msg}", "en": "Rejected: {msg}", "zh": "已拒绝：{msg}", "hi": "अस्वीकृत: {msg}",
                 "es": "Rechazado: {msg}", "fr": "Refusé : {msg}", "ar": "مرفوض: {msg}", "pt": "Recusado: {msg}",
                 "de": "Abgelehnt: {msg}", "ja": "拒否されました：{msg}"},
    "from_archive": {"uk": "Compose взято з архіву: {name}. ", "en": "Compose taken from the archive: {name}. ",
                     "zh": "compose 取自压缩包：{name}。 ", "hi": "compose आर्काइव से लिया गया: {name}। ",
                     "es": "Compose tomado del archivo: {name}. ", "fr": "Compose pris de l'archive : {name}. ",
                     "ar": "أُخذ compose من الأرشيف: {name}. ", "pt": "Compose tirado do arquivo: {name}. ",
                     "de": "Compose aus dem Archiv übernommen: {name}. ", "ja": "compose はアーカイブから取得：{name}。 "},
    "env_saved_too": {"uk": ".env теж збережено ({name}). ", "en": ".env also saved ({name}). ",
                      "zh": ".env 也已保存（{name}）。 ", "hi": ".env भी सहेजा गया ({name})। ",
                      "es": ".env también guardado ({name}). ", "fr": ".env aussi enregistré ({name}). ",
                      "ar": "تم حفظ .env أيضًا ({name}). ", "pt": ".env também guardado ({name}). ",
                      "de": ".env ebenfalls gespeichert ({name}). ", "ja": ".env も保存しました（{name}）。 "},
    "saved_ok": {"uk": "compose.yaml збережено для «{name}».", "en": "compose.yaml saved for «{name}».",
                 "zh": "已为「{name}」保存 compose.yaml。", "hi": "«{name}» के लिए compose.yaml सहेजा गया।",
                 "es": "compose.yaml guardado para «{name}».", "fr": "compose.yaml enregistré pour « {name} ».",
                 "ar": "تم حفظ compose.yaml لـ «{name}».", "pt": "compose.yaml guardado para «{name}».",
                 "de": "compose.yaml für «{name}» gespeichert.", "ja": "「{name}」用に compose.yaml を保存しました。"},
    "hint_press_install": {"uk": "Натисніть «Встановити» у списку нижче.", "en": "Click «Install» in the list below.",
                           "zh": "在下方列表中点击「安装」。", "hi": "नीचे सूची में «इंस्टॉल करें» दबाएँ।",
                           "es": "Pulse «Instalar» en la lista de abajo.", "fr": "Cliquez « Installer » dans la liste ci-dessous.",
                           "ar": "اضغط «تثبيت» في القائمة أدناه.", "pt": "Prima «Instalar» na lista abaixo.",
                           "de": "Klicken Sie unten in der Liste auf „Installieren“.", "ja": "下のリストで「インストール」を押してください。"},
    "err_expected_types": {"uk": "Очікується docker-compose.yaml/yml, .env або архів .zip/.tar.gz з compose всередині.",
                           "en": "Expected docker-compose.yaml/yml, .env or a .zip/.tar.gz archive with compose inside.",
                           "zh": "应为 docker-compose.yaml/yml、.env 或内含 compose 的 .zip/.tar.gz 压缩包。",
                           "hi": "अपेक्षित: docker-compose.yaml/yml, .env या अंदर compose वाला .zip/.tar.gz आर्काइव।",
                           "es": "Se esperaba docker-compose.yaml/yml, .env o un archivo .zip/.tar.gz con compose dentro.",
                           "fr": "Attendu : docker-compose.yaml/yml, .env ou une archive .zip/.tar.gz avec un compose à l'intérieur.",
                           "ar": "المتوقع docker-compose.yaml/yml أو .env أو أرشيف .zip/.tar.gz يحتوي على compose.",
                           "pt": "Esperado docker-compose.yaml/yml, .env ou um arquivo .zip/.tar.gz com compose dentro.",
                           "de": "Erwartet: docker-compose.yaml/yml, .env oder ein .zip/.tar.gz-Archiv mit compose darin.",
                           "ja": "docker-compose.yaml/yml、.env、または compose を含む .zip/.tar.gz アーカイブを想定しています。"},
    "err_need_https": {"uk": "Потрібне https-посилання на raw compose-файл.",
                       "en": "An https link to the raw compose file is required.",
                       "zh": "需要指向 raw compose 文件的 https 链接。",
                       "hi": "raw compose फ़ाइल का https लिंक आवश्यक है।",
                       "es": "Se necesita un enlace https al archivo compose raw.",
                       "fr": "Un lien https vers le fichier compose raw est requis.",
                       "ar": "مطلوب رابط https إلى ملف compose الخام.",
                       "pt": "É necessária uma ligação https para o ficheiro compose raw.",
                       "de": "Ein https-Link zur raw Compose-Datei ist erforderlich.",
                       "ja": "raw compose ファイルへの https リンクが必要です。"},
    "err_fetch_fail": {"uk": "Не вдалося завантажити: {ex}", "en": "Failed to download: {ex}",
                       "zh": "下载失败：{ex}", "hi": "डाउनलोड विफल: {ex}",
                       "es": "No se pudo descargar: {ex}", "fr": "Échec du téléchargement : {ex}",
                       "ar": "فشل التنزيل: {ex}", "pt": "Falha ao descarregar: {ex}",
                       "de": "Download fehlgeschlagen: {ex}", "ja": "ダウンロードに失敗しました：{ex}"},
    "preview_title": {"uk": "Перевірка compose", "en": "Compose check", "zh": "compose 检查", "hi": "compose जाँच",
                      "es": "Comprobación del compose", "fr": "Vérification du compose", "ar": "فحص compose",
                      "pt": "Verificação do compose", "de": "Compose-Prüfung", "ja": "compose の確認"},
    "preview_sub": {"uk": "Превʼю перших 40 рядків з {url}", "en": "Preview of the first 40 lines from {url}",
                    "zh": "来自 {url} 的前 40 行预览", "hi": "{url} से पहली 40 पंक्तियों का प्रीव्यू",
                    "es": "Vista previa de las primeras 40 líneas de {url}", "fr": "Aperçu des 40 premières lignes de {url}",
                    "ar": "معاينة أول 40 سطرًا من {url}", "pt": "Pré-visualização das primeiras 40 linhas de {url}",
                    "de": "Vorschau der ersten 40 Zeilen aus {url}", "ja": "{url} の最初の 40 行のプレビュー"},
    "tip_stack_name": {"uk": "Назва стеку для встановлення", "en": "Stack name for the installation",
                       "zh": "用于安装的堆栈名称", "hi": "इंस्टॉलेशन के लिए स्टैक नाम",
                       "es": "Nombre del stack para la instalación", "fr": "Nom du stack pour l'installation",
                       "ar": "اسم الحزمة للتثبيت", "pt": "Nome do stack para a instalação",
                       "de": "Stack-Name für die Installation", "ja": "インストール用のスタック名"},
    "err_not_github": {"uk": "Не схоже на посилання github.com/user/repo.",
                       "en": "Doesn't look like a github.com/user/repo link.",
                       "zh": "不像 github.com/user/repo 链接。",
                       "hi": "github.com/user/repo लिंक जैसा नहीं लगता।",
                       "es": "No parece un enlace github.com/user/repo.",
                       "fr": "Ne ressemble pas à un lien github.com/user/repo.",
                       "ar": "لا يبدو رابط github.com/user/repo.",
                       "pt": "Não parece uma ligação github.com/user/repo.",
                       "de": "Sieht nicht nach einem github.com/user/repo-Link aus.",
                       "ja": "github.com/user/repo のリンクではないようです。"},
    "err_github_api": {"uk": "GitHub API недоступний: {ex}", "en": "GitHub API unavailable: {ex}",
                       "zh": "GitHub API 不可用：{ex}", "hi": "GitHub API उपलब्ध नहीं: {ex}",
                       "es": "API de GitHub no disponible: {ex}", "fr": "API GitHub indisponible : {ex}",
                       "ar": "GitHub API غير متاح: {ex}", "pt": "API do GitHub indisponível: {ex}",
                       "de": "GitHub-API nicht verfügbar: {ex}", "ja": "GitHub API が利用できません：{ex}"},
    "err_github_unexpected": {"uk": "GitHub відповів несподівано: {ex}", "en": "GitHub responded unexpectedly: {ex}",
                              "zh": "GitHub 的响应出乎意料：{ex}", "hi": "GitHub ने अप्रत्याशित जवाब दिया: {ex}",
                              "es": "GitHub respondió de forma inesperada: {ex}", "fr": "GitHub a répondu de façon inattendue : {ex}",
                              "ar": "أجاب GitHub بشكل غير متوقع: {ex}", "pt": "O GitHub respondeu de forma inesperada: {ex}",
                              "de": "GitHub hat unerwartet geantwortet: {ex}", "ja": "GitHub が予期しない応答を返しました：{ex}"},
    "err_no_composes": {"uk": "У корені репозиторія немає compose.yaml/docker-compose.yml/compose.yml.",
                        "en": "The repository root has no compose.yaml/docker-compose.yml/compose.yml.",
                        "zh": "仓库根目录中没有 compose.yaml/docker-compose.yml/compose.yml。",
                        "hi": "रिपॉज़िटरी रूट में compose.yaml/docker-compose.yml/compose.yml नहीं है।",
                        "es": "En la raíz del repositorio no hay compose.yaml/docker-compose.yml/compose.yml.",
                        "fr": "À la racine du dépôt, il n'y a pas de compose.yaml/docker-compose.yml/compose.yml.",
                        "ar": "في جذر المستودع لا يوجد compose.yaml/docker-compose.yml/compose.yml.",
                        "pt": "Na raiz do repositório não há compose.yaml/docker-compose.yml/compose.yml.",
                        "de": "Im Repository-Wurzelverzeichnis gibt es keine compose.yaml/docker-compose.yml/compose.yml.",
                        "ja": "リポジトリのルートに compose.yaml/docker-compose.yml/compose.yml がありません。"},
    "tip_raw_preview": {"uk": "Завантажити raw, перевірити та показати превʼю", "en": "Download raw, check and show a preview",
                        "zh": "下载 raw、检查并显示预览", "hi": "raw डाउनलोड करें, जाँचें और प्रीव्यू दिखाएँ",
                        "es": "Descargar raw, comprobar y mostrar vista previa", "fr": "Télécharger le raw, vérifier et afficher l'aperçu",
                        "ar": "نزّل raw وتحقق واعرض معاينة", "pt": "Descarregar raw, verificar e mostrar pré-visualização",
                        "de": "Raw herunterladen, prüfen und Vorschau zeigen", "ja": "raw をダウンロードして確認し、プレビューを表示"},
    "h2_readme": {"uk": "README (перші 60 рядків)", "en": "README (first 60 lines)", "zh": "README（前 60 行）",
                  "hi": "README (पहली 60 पंक्तियाँ)", "es": "README (primeras 60 líneas)",
                  "fr": "README (60 premières lignes)", "ar": "README (أول 60 سطرًا)", "pt": "README (primeiras 60 linhas)",
                  "de": "README (erste 60 Zeilen)", "ja": "README（最初の 60 行）"},
    "scan_sub": {"uk": "Знайдені compose-файли в корені репозиторія", "en": "Compose files found in the repository root",
                 "zh": "在仓库根目录找到的 compose 文件", "hi": "रिपॉज़िटरी रूट में मिली compose फ़ाइलें",
                 "es": "Archivos compose encontrados en la raíz del repositorio", "fr": "Fichiers compose trouvés à la racine du dépôt",
                 "ar": "ملفات compose عُثر عليها في جذر المستودع", "pt": "Ficheiros compose encontrados na raiz do repositório",
                 "de": "Im Repository-Wurzelverzeichnis gefundene Compose-Dateien", "ja": "リポジトリのルートで見つかった compose ファイル"},
    "err_bad_name_service": {"uk": "Некоректна назва сервісу.", "en": "Invalid service name.", "zh": "服务名称无效。",
                             "hi": "सेवा का नाम अमान्य है।", "es": "Nombre de servicio no válido.",
                             "fr": "Nom de service invalide.", "ar": "اسم الخدمة غير صالح.", "pt": "Nome de serviço inválido.",
                             "de": "Ungültiger Dienstname.", "ja": "サービス名が不正です。"},
    "err_bad_b64": {"uk": "Некоректні дані compose (b64).", "en": "Invalid compose data (b64).",
                    "zh": "compose 数据无效（b64）。", "hi": "compose डेटा अमान्य (b64)।",
                    "es": "Datos compose no válidos (b64).", "fr": "Données compose invalides (b64).",
                    "ar": "بيانات compose غير صالحة (b64).", "pt": "Dados compose inválidos (b64).",
                    "de": "Ungültige Compose-Daten (b64).", "ja": "compose データが不正です（b64）。"},
    "err_bad_name": {"uk": "Некоректна назва.", "en": "Invalid name.", "zh": "名称无效。", "hi": "नाम अमान्य है।",
                     "es": "Nombre no válido.", "fr": "Nom invalide.", "ar": "الاسم غير صالح.", "pt": "Nome inválido.",
                     "de": "Ungültiger Name.", "ja": "名前が不正です。"},
    "deploy_result": {"uk": "Встановлення «{name}»:", "en": "Installation of «{name}»:", "zh": "安装「{name}」：",
                      "hi": "«{name}» की इंस्टॉलेशन:", "es": "Instalación de «{name}»:",
                      "fr": "Installation de « {name} » :", "ar": "تثبيت «{name}»:", "pt": "Instalação de «{name}»:",
                      "de": "Installation von «{name}»:", "ja": "「{name}」のインストール："},
    "redeploy_result": {"uk": "Перевстановлення «{name}»:", "en": "Reinstallation of «{name}»:", "zh": "重新安装「{name}」：",
                        "hi": "«{name}» की पुनर्स्थापना:", "es": "Reinstalación de «{name}»:",
                        "fr": "Réinstallation de « {name} » :", "ar": "إعادة تثبيت «{name}»:", "pt": "Reinstalação de «{name}»:",
                        "de": "Neuinstallation von «{name}»:", "ja": "「{name}」の再インストール："},
    "remove_result": {"uk": "Видалення «{name}»:", "en": "Removal of «{name}»:", "zh": "移除「{name}」：",
                      "hi": "«{name}» को हटाना:", "es": "Eliminación de «{name}»:",
                      "fr": "Retrait de « {name} » :", "ar": "إزالة «{name}»:", "pt": "Remoção de «{name}»:",
                      "de": "Entfernen von «{name}»:", "ja": "「{name}」の削除："},
})

# значення поля source в index.json — дані, не UI: беремо дослівні uk-значення,
# щоб порівняння й запис не залежали від мови інтерфейсу (у таблиці показ через
# переклад src_*)
_SRC_FILE = _i18n.T["installer.src_file"]["uk"]
_SRC_LINK = _i18n.T["installer.src_link"]["uk"]
_SRC_KEY = {_SRC_FILE: "src_file", _SRC_LINK: "src_link"}
# статус теж дані index.json (deployed/saved/error); для показу — ключі перекладу
_STATUS_KEY = {"deployed": "status_deployed", "saved": "status_saved",
               "error": "status_error"}

router = APIRouter()

INSTALLS_DIR = DATA / "installs"
INSTALLS_DIR.mkdir(parents=True, exist_ok=True)
INDEX_FILE = INSTALLS_DIR / "index.json"
from common import HOST_HOME  # база для infra-стеків (не репозиторій)
INFRA_DIR = HOST_HOME / "infra" / "installs"
MAX_UPLOAD = 5 * 2**20  # 5 МБ
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
REPO_RE = re.compile(r"github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
COMPOSE_NAMES = {"compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml"}
UA = {"User-Agent": "LocalHub/2.0 (LAN panel)"}
STATUS_BADGE = {"deployed": "ok", "saved": "", "error": "bad"}


# ---------- валідація compose ----------
def _vol_problems(doc):
    """Absolute host paths у volumes поза ~ — список порушень."""
    bad = []
    for sname, svc in (doc.get("services") or {}).items():
        if not isinstance(svc, dict):
            continue
        vols = svc.get("volumes") or []
        if not isinstance(vols, list):
            continue
        for vol in vols:
            if isinstance(vol, str):
                src = vol.split(":", 1)[0].strip()
            elif isinstance(vol, dict):
                src = str(vol.get("source", "") or "").strip()
            else:
                continue
            if not src.startswith("/") or src.startswith("~/"):
                continue
            bad.append(f"{sname}: {src}")
    return bad


def validate_compose(text):
    """(ok, message): валідація YAML compose + захист від небезпечних host-шляхів."""
    try:
        import yaml
    except ImportError:
        # PyYAML відсутній — простий regex-check наявності розділу services:
        if not re.search(r"(?m)^\s*services\s*:", text):
            return False, _i18n.tr("installer.yaml_no_pyyaml")
        return True, _i18n.tr("installer.yaml_pyyaml_limited")
    try:
        doc = yaml.safe_load(text)
    except Exception as ex:
        return False, _i18n.tr("installer.yaml_parse_error").format(ex=e(str(ex)[:200]))
    if not isinstance(doc, dict):
        return False, _i18n.tr("installer.yaml_not_map")
    svcs = doc.get("services")
    if not isinstance(svcs, dict) or not svcs:
        return False, _i18n.tr("installer.yaml_no_services")
    bad = _vol_problems(doc)
    if bad:
        return False, _i18n.tr("installer.vol_paths_bad").format(paths="; ".join(bad[:8]))
    return True, ""


def _compose_uses_volumes(text):
    """Чи оголошує compose томи (обережне видалення: з томами папку не чіпаємо)."""
    try:
        import yaml
        doc = yaml.safe_load(text)
    except Exception:
        doc = None
    if isinstance(doc, dict):
        if doc.get("volumes"):
            return True
        for svc in (doc.get("services") or {}).values():
            if isinstance(svc, dict) and svc.get("volumes"):
                return True
        return False
    return "volumes:" in text  # не вдалося розібрати — обережно вважаємо, що є


# ---------- індекс встановлень ----------
def _load_index():
    try:
        return json.loads(read_json_compat(INDEX_FILE))
    except Exception:
        return []


def _save_index(lst):
    INDEX_FILE.write_text(json.dumps(lst, ensure_ascii=False, indent=1), encoding="utf-8")


def _index_set(name, source, compose_path, status):
    lst = [x for x in _load_index() if x.get("name") != name]
    lst.append({"name": name, "source": source,
                "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "compose_path": str(compose_path), "status": status})
    _save_index(lst)


def _index_pop(name):
    _save_index([x for x in _load_index() if x.get("name") != name])


def _index_source(name, default=_SRC_FILE):
    rec = next((x for x in _load_index() if x.get("name") == name), None)
    return (rec or {}).get("source") or default


# ---------- розгортання / видалення ----------
def _do_deploy(name, source):
    src = INSTALLS_DIR / name / "compose.yaml"
    if not src.is_file():
        return _i18n.tr("installer.deploy_no_compose").format(name=name)
    try:
        target = INFRA_DIR / name
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target / "compose.yaml")
        env_src = INSTALLS_DIR / name / ".env"
        if env_src.is_file():
            shutil.copyfile(env_src, target / ".env")
    except OSError as ex:
        audit("service_install_fail", f"{name}: {ex}")
        return _i18n.tr("installer.deploy_prep_fail").format(path=INFRA_DIR / name, ex=ex)
    try:
        p = subprocess.run(["docker", "compose", "-p", name, "-f", str(target / "compose.yaml"), "up", "-d"],
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        audit("service_install_fail", f"{name}: timeout 300с")
        return _i18n.tr("installer.deploy_timeout")
    except FileNotFoundError:
        audit("service_install_fail", f"{name}: docker недоступний")
        return _i18n.tr("installer.docker_missing")
    out = ((p.stdout or "") + (p.stderr or "")).strip() or _i18n.tr("installer.exit_code").format(code=p.returncode)
    ok = p.returncode == 0
    audit("service_install" if ok else "service_install_fail", f"{name}: {out[-200:]}")
    _index_set(name, source, target / "compose.yaml", "deployed" if ok else "error")
    # пост-статус: що реально запустилося (контейнери проєкту + їх стани/порти)
    extra = ["", _i18n.tr("installer.postcheck_hdr")]
    try:
        ps = subprocess.run(["docker", "compose", "-p", name, "ps", "--format",
                             "{{.Name}}|{{.State}}|{{.Status}}|{{.Publishers}}"],
                            capture_output=True, text=True, timeout=30)
        lines = [l for l in (ps.stdout or "").splitlines() if l.strip()]
        if lines:
            extra += [f"  {l}" for l in lines]
        else:
            extra.append(_i18n.tr("installer.postcheck_no_containers"))
    except Exception as ex:
        extra.append(_i18n.tr("installer.postcheck_fail").format(ex=ex))
    return out + "\n".join(extra)


def _do_remove(name):
    target = INFRA_DIR / name
    compose = target / "compose.yaml"
    if compose.is_file():
        try:
            p = subprocess.run(["docker", "compose", "-p", name, "-f", str(compose), "down"],
                               capture_output=True, text=True, timeout=180)
            out = ((p.stdout or "") + (p.stderr or "")).strip() or _i18n.tr("installer.exit_code").format(code=p.returncode)
        except Exception as ex:
            out = _i18n.tr("installer.down_fail").format(ex=ex)
    else:
        out = _i18n.tr("installer.remove_no_compose")
    keep = True
    if compose.is_file():
        keep = _compose_uses_volumes(compose.read_text(errors="replace"))
    if not keep:
        shutil.rmtree(target, ignore_errors=True)
        shutil.rmtree(INSTALLS_DIR / name, ignore_errors=True)
        out += _i18n.tr("installer.removed_dirs")
    else:
        out += _i18n.tr("installer.kept_dirs")
    _index_pop(name)
    audit("service_remove", f"{name}: {'з томами, папку збережено' if keep else 'повністю'}")
    return out


# ---------- завантаження URL ----------
def _fetch(url, timeout=30, limit=MAX_UPLOAD):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError(_i18n.tr("installer.fetch_too_big").format(mb=MAX_UPLOAD // 2**20))
    return data, ctype


def _render(req, note=""):
    return page(_i18n.tr("installer.title"), _install_body(note), active="/install")


# ---------- сторінка /install ----------
def _install_body(note=""):
    idx = {x.get("name"): x for x in _load_index()}
    saved = sorted(p.parent.name for p in INSTALLS_DIR.glob("*/compose.yaml"))
    names = sorted(set(saved) | set(idx), key=str.lower)
    rows = ""
    for name in names:
        rec = idx.get(name) or {}
        status = rec.get("status") or "saved"
        src_raw = rec.get("source") or _SRC_FILE
        src_key = _SRC_KEY.get(src_raw)
        source = _i18n.tr("installer." + src_key) if src_key else src_raw
        date = (rec.get("date") or "")[:19].replace("T", " ")
        path = rec.get("compose_path") or str(INSTALLS_DIR / name / "compose.yaml")
        if status != "deployed":
            acts = (f"<form class='inline' method='post' action='/install/deploy'>"
                    f"<input type='hidden' name='name' value='{e(name)}'>"
                    f"<button data-tip='{e(_i18n.tr('installer.tip_install').format(name=name))}'>"
                    f"{e(_i18n.tr('installer.btn_install'))}</button></form> ")
        else:
            acts = (f"<form class='inline' method='post' action='/install/redeploy'>"
                    f"<input type='hidden' name='name' value='{e(name)}'>"
                    f"<button class='gray' data-tip='{e(_i18n.tr('installer.tip_reinstall'))}'>"
                    f"{e(_i18n.tr('installer.btn_reinstall'))}</button></form> ")
        acts += (f"<form class='inline' method='post' action='/install/remove'>"
                 f"<input type='hidden' name='name' value='{e(name)}'>"
                 f"<button class='danger' data-tip='{e(_i18n.tr('installer.tip_remove'))}' "
                 f"onclick=\"return confirm('{e(_i18n.tr('installer.confirm_remove').format(name=name))}')\">"
                 f"{e(_i18n.tr('ui.delete'))}</button></form>")
        status_key = _STATUS_KEY.get(status)
        status_txt = _i18n.tr("installer." + status_key) if status_key else status
        rows += (f"<tr><td><b>{e(name)}</b></td><td>{e(source)}</td><td class='mut'>{e(date)}</td>"
                 f"<td><span class='badge {STATUS_BADGE.get(status, '')}'>{e(status_txt)}</span></td>"
                 f"<td class='mut' style='font-size:12px'>{e(path)}</td><td>{acts}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='6' class='mut'>{e(_i18n.tr('installer.empty_list'))}</td></tr>"

    preset_buttons = _preset_buttons()
    forms = f"""
<h2>{e(_i18n.tr('installer.h2_file'))}</h2>
<div class='card'>
<form method='post' action='/install/upload' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder='{e(_i18n.tr('installer.ph_service_name'))}' maxlength='40' required
       data-tip='{e(_i18n.tr('installer.tip_stack_name_rules'))}'>
<input type='file' name='file' accept='.yaml,.yml,.env,.zip,.tar.gz,.tgz' required
       data-tip='{e(_i18n.tr('installer.tip_file_types'))}'>
</div><br><button>{e(_i18n.tr('ui.download'))}</button>
<span class='mut' style='margin-left:12px'>{e(_i18n.tr('installer.after_upload_note'))}</span>
</form></div>
<h2>{e(_i18n.tr('installer.h2_url'))}</h2>
<div class='card'>
<form method='post' action='/install/from-url' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='url' placeholder='{e(_i18n.tr('installer.ph_url'))}'
       style='flex:1;min-width:280px' required>
<button>{e(_i18n.tr('installer.btn_check_preview'))}</button></form>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('installer.url_note'))}</p>
</div>
<h2>{e(_i18n.tr('installer.h2_catalog'))}</h2>
<div class='card'>
<p class='mut' style='margin-top:0'>{e(_i18n.tr('installer.catalog_note'))}</p>
<div class='row'>{preset_buttons}</div>
</div>
<h2>{e(_i18n.tr('installer.h2_github'))}</h2>
<div class='card'>
<form method='post' action='/install/scan' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='repo' placeholder='https://github.com/user/repo' style='flex:1;min-width:280px' required>
<button>{e(_i18n.tr('installer.btn_find_compose'))}</button></form>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('installer.github_note'))}</p>
</div>
<h2>{e(_i18n.tr('installer.h2_installed'))} <span class='mut' style='font-size:12px'>({len(names)})</span></h2>
<div class='card'><table>
<tr><th>{e(_i18n.tr('ui.name'))}</th><th>{e(_i18n.tr('installer.th_source'))}</th><th>{e(_i18n.tr('installer.th_date'))}</th><th>{e(_i18n.tr('ui.status'))}</th><th>{e(_i18n.tr('installer.th_compose'))}</th><th>{e(_i18n.tr('ui.actions'))}</th></tr>
{rows}</table></div>"""
    top = f"<div class='top-note'>{note}</div>" if note else ""
    # docs_s* містять інлайн-HTML (<b>/<code>) — вставляються без e()
    docs = f"""
<h2>{e(_i18n.tr('installer.docs_h2'))}</h2>
<div class='card'>
<p>{_i18n.tr('installer.docs_s1')}</p>
<p>{_i18n.tr('installer.docs_s2')}</p>
<p>{_i18n.tr('installer.docs_s3')}</p>
<p class='mut'>{_i18n.tr('installer.docs_s4')}</p>
</div>"""
    return (head(e(_i18n.tr("installer.title")), e(_i18n.tr("installer.subtitle")))
            + top + docs + forms)


@router.get("/install", response_class=HTMLResponse)
def install_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    return _render(req)




# ---------- каталог готових мінімальних compose ----------
PRESETS = {
    "uptime-kuma": {"desc_key": "installer.preset_uptime_kuma",
                    "yaml": """services:
  uptime-kuma:
    image: louislam/uptime-kuma:1
    container_name: uptime-kuma
    ports:
      - "3001:3001"
    volumes:
      - ~/infra/installs/uptime-kuma/data:/app/data
    restart: unless-stopped"""},
    "adguard": {"desc_key": "installer.preset_adguard",
                "yaml": """services:
  adguard:
    image: adguard/adguardhome:latest
    container_name: adguard
    ports:
      - "53:53/tcp"
      - "53:53/udp"
      - "3000:3000/tcp"
    volumes:
      - ~/infra/installs/adguard/work:/opt/adguardhome/work
      - ~/infra/installs/adguard/conf:/opt/adguardhome/conf
    restart: unless-stopped"""},
    "vaultwarden": {"desc_key": "installer.preset_vaultwarden",
                    "yaml": """services:
  vaultwarden:
    image: vaultwarden/server:latest
    container_name: vaultwarden
    environment:
      - WEBSOCKET_ENABLED=true
    ports:
      - "8222:80"
    volumes:
      - ~/infra/installs/vaultwarden/data:/data
    restart: unless-stopped"""},
    "navidrome": {"desc_key": "installer.preset_navidrome",
                  "yaml": """services:
  navidrome:
    image: deluan/navidrome:latest
    container_name: navidrome
    ports:
      - "4533:4533"
    volumes:
      - ~/infra/installs/navidrome/data:/data
      - ~/music:/music:ro
    restart: unless-stopped"""},
    "_syncthing": {"desc_key": "installer.preset_syncthing",
                   "yaml": """services:
  syncthing:
    image: syncthing/syncthing:latest
    container_name: syncthing
    hostname: localhub-syncthing
    environment:
      - PUID=1000
      - PGID=1000
    ports:
      - "8384:8384"
      - "22000:22000/tcp"
      - "22000:22000/udp"
    volumes:
      - ~/infra/installs/syncthing:/var/syncthing
    restart: unless-stopped"""},
    "dozzle": {"desc_key": "installer.preset_dozzle",
               "yaml": """services:
  dozzle:
    image: amir20/dozzle:latest
    container_name: dozzle
    ports:
      - "9999:8080"
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock:ro
    restart: unless-stopped"""},
}

def _preset_buttons() -> str:
    items = ""
    for name, pr in PRESETS.items():
        if name.startswith("_"):
            continue
        items += (f"<form class='inline' method='post' action='/install/preset'>"
                  f"<input type='hidden' name='preset' value='{e(name)}'>"
                  f"<button class='gray' data-tip='{e(_i18n.tr(pr['desc_key']))}'>{e(name)}</button></form> ")
    return items


@router.post("/install/preset")
async def install_preset(req: Request, preset: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    pr = PRESETS.get(preset)
    if pr is None:
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_unknown_preset'))}</span>")
    text = pr["yaml"]
    ok, msg = validate_compose(text)
    if not ok:
        return _render(req, f"<span class='err'>{_i18n.tr('installer.preset_internal_error').format(msg=e(msg))}</span>")
    b64 = base64.b64encode(text.encode()).decode()
    body = (head(_i18n.tr("installer.preset_title").format(name=e(preset)),
                 f"{e(_i18n.tr(pr['desc_key']))} — {_i18n.tr('installer.preset_check_hint')}")
            + f"<div class='card'><pre>{e(text)}</pre>"
              f"<form method='post' action='/install/deploy'>"
              f"<input type='hidden' name='content_b64' value='{b64}'>"
              f"<div class='row' style='margin-top:10px'>"
              f"<input name='name' value='{e(preset)}' maxlength='40' required>"
              f"<button>{e(_i18n.tr('installer.btn_confirm_install'))}</button></div></form></div>"
              f"<p><a href='/install'>{e(_i18n.tr('installer.link_back'))}</a></p>")
    return page(_i18n.tr("installer.title"), body, active="/install")


# ---------- спосіб 1: файл ----------
@router.post("/install/upload")
async def install_upload(req: Request, name: str = Form(""), file: UploadFile = File(None)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip())[:40].strip("._-")
    fname = file.filename if file and file.filename else ""
    low = fname.lower()
    if not safe or not fname:
        audit("service_upload_reject", f"{name[:40]}/{fname[:40]}")
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_need_name_file'))}</span>")
    chunks, total = [], 0
    while chunk := await file.read(2**20):
        total += len(chunk)
        if total > MAX_UPLOAD:
            audit("service_upload_reject", f"{safe}: >5 МБ")
            return _render(req, f"<span class='err'>{_i18n.tr('installer.err_file_too_big').format(name=e(fname))}</span>")
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_empty_file'))}</span>")
    d = INSTALLS_DIR / safe
    d.mkdir(parents=True, exist_ok=True)
    if low.endswith(".env"):
        (d / ".env").write_bytes(data)
        audit("service_upload", f"{safe}: .env ({total} Б)")
        return _render(req, f"<span class='ok'>{_i18n.tr('installer.env_saved_for').format(name=e(safe))}</span>")
    if low.endswith(".zip") or low.endswith(".tar.gz") or low.endswith(".tgz"):
        # архів: шукаємо compose.yaml/yml у корені або на 1 рівень вкладеності
        try:
            members = {}
            if low.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for info in z.infolist():
                        if info.is_dir():
                            continue
                        parts = [x for x in info.filename.split("/") if x]
                        if len(parts) == 1 or (len(parts) == 2 and parts[0] == parts[0]):
                            members["/".join(parts)] = z.read(info)
            else:
                with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as t:
                    for info in t.getmembers():
                        if not info.isfile():
                            continue
                        parts = [x for x in info.name.split("/") if x and x != "."]
                        if len(parts) <= 2:
                            members["/".join(parts)] = t.extractfile(info).read()
        except Exception as ex:
            shutil.rmtree(d, ignore_errors=True)
            audit("service_upload_reject", f"{safe}: archive {ex}")
            return _render(req, f"<span class='err'>{_i18n.tr('installer.archive_unreadable').format(ex=e(str(ex)[:150]))}</span>")
        cands = [k for k in members if k.rsplit("/", 1)[-1] in COMPOSE_NAMES]
        if not cands:
            shutil.rmtree(d, ignore_errors=True)
            return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_no_compose_in_archive'))}</span>")
        envs = [k for k in members if k.rsplit("/", 1)[-1].lower() == ".env"]
        cands.sort(key=lambda k: (k.count("/"), len(k)))
        text = members[cands[0]].decode("utf-8", errors="replace")
        ok, msg = validate_compose(text)
        if not ok:
            shutil.rmtree(d, ignore_errors=True)
            audit("service_upload_reject", f"{safe}: archive compose {msg[:120]}")
            return _render(req, f"<span class='err'>{_i18n.tr('installer.rejected').format(msg=e(msg))}</span>")
        (d / "compose.yaml").write_text(text)
        note = _i18n.tr("installer.from_archive").format(name=e(cands[0]))
        if envs:
            envk = sorted(envs, key=lambda k: (k.count("/"), len(k)))[0]
            (d / ".env").write_bytes(members[envk])
            note += _i18n.tr("installer.env_saved_too").format(name=e(envk))
        audit("service_upload", f"{safe}: archive {total // 1024} КБ")
        extra = f" <span class='mut'>{e(msg)}</span>" if msg else ""
        return _render(req, f"<span class='ok'>{_i18n.tr('installer.saved_ok').format(name=e(safe))}{extra}</span> {note}{e(_i18n.tr('installer.hint_press_install'))}")
    if not (low.endswith(".yaml") or low.endswith(".yml")):
        shutil.rmtree(d, ignore_errors=True)
        audit("service_upload_reject", f"{safe}: {fname[:40]}")
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_expected_types'))}</span>")
    text = data.decode("utf-8", errors="replace")
    ok, msg = validate_compose(text)
    if not ok:
        shutil.rmtree(d, ignore_errors=True)
        audit("service_upload_reject", f"{safe}: {msg[:120]}")
        return _render(req, f"<span class='err'>{_i18n.tr('installer.rejected').format(msg=msg)}</span>")
    (d / "compose.yaml").write_text(text)
    audit("service_upload", f"{safe} ({total // 1024} КБ)")
    extra = f" <span class='mut'>{e(msg)}</span>" if msg else ""
    return _render(req, f"<span class='ok'>{_i18n.tr('installer.saved_ok').format(name=e(safe))}{extra}</span>"
                        f" {e(_i18n.tr('installer.hint_press_install'))}")


# ---------- спосіб 2: посилання ----------
@router.post("/install/from-url")
async def install_from_url(req: Request, url: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith("https://") or len(url) > 500:
        audit("service_fromurl_reject", url[:100])
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_need_https'))}</span>")
    try:
        data, _ct = _fetch(url)
    except Exception as ex:
        audit("service_fromurl_fail", f"{url[:100]}: {ex}")
        return _render(req, f"<span class='err'>{_i18n.tr('installer.err_fetch_fail').format(ex=e(str(ex)[:200]))}</span>")
    text = data.decode("utf-8", errors="replace")
    ok, msg = validate_compose(text)
    if not ok:
        audit("service_fromurl_reject", f"{url[:100]}: {msg[:120]}")
        return _render(req, f"<span class='err'>{_i18n.tr('installer.rejected').format(msg=msg)}</span>")
    stem = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(url.split("?")[0]).stem)[:40].strip("._-") or "service"
    b64 = base64.b64encode(text.encode()).decode()
    preview = "\n".join(text.splitlines()[:40])
    warn = f"<div class='top-note'><span class='mut'>{e(msg)}</span></div>" if msg else ""
    body = (head(e(_i18n.tr("installer.preview_title")),
                 _i18n.tr("installer.preview_sub").format(url=e(url)))
            + warn
            + f"<div class='card'><pre>{e(preview)}</pre>"
              f"<form method='post' action='/install/deploy'>"
              f"<input type='hidden' name='content_b64' value='{b64}'>"
              f"<div class='row' style='margin-top:10px'>"
              f"<input name='name' value='{e(stem)}' maxlength='40' required "
              f"data-tip='{e(_i18n.tr('installer.tip_stack_name'))}'>"
              f"<button>{e(_i18n.tr('installer.btn_confirm_install'))}</button></div></form></div>"
              f"<p><a href='/install'>{e(_i18n.tr('installer.link_back'))}</a></p>")
    audit("service_fromurl_preview", url[:120])
    return page(_i18n.tr("installer.title"), body, active="/install")


# ---------- спосіб 3: GitHub-репозиторій ----------
@router.post("/install/scan")
async def install_scan(req: Request, repo: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    m = REPO_RE.search(repo.strip())
    if not m:
        audit("service_scan_reject", repo[:100])
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_not_github'))}</span>")
    u, r = m.group(1), m.group(2).removesuffix(".git")
    api = f"https://api.github.com/repos/{u}/{r}/contents/"
    try:
        data, _ct = _fetch(api, limit=2 * 2**20)
        listing = json.loads(data.decode("utf-8"))
    except Exception as ex:
        audit("service_scan_fail", f"{u}/{r}: {ex}")
        return _render(req, f"<span class='err'>{_i18n.tr('installer.err_github_api').format(ex=e(str(ex)[:200]))}</span>")
    if not isinstance(listing, list):
        return _render(req, f"<span class='err'>{_i18n.tr('installer.err_github_unexpected').format(ex=e(str(listing)[:200]))}</span>")
    composes = [f for f in listing if isinstance(f, dict) and f.get("type") == "file"
                and f.get("name") in COMPOSE_NAMES]
    files_html = f"<p class='err'>{e(_i18n.tr('installer.err_no_composes'))}</p>"
    if composes:
        items = ""
        for f in composes:
            raw = f.get("download_url") or f"https://raw.githubusercontent.com/{u}/{r}/HEAD/{f['name']}"
            items += (f"<div class='kv'><span><b>{e(f['name'])}</b>"
                      f"<span class='mut'> · {(f.get('size') or 0) // 1024} {_i18n.tr('unit.kb')}</span></span>"
                      f"<span><form class='inline' method='post' action='/install/from-url'>"
                      f"<input type='hidden' name='url' value='{e(raw)}'>"
                      f"<button data-tip='{e(_i18n.tr('installer.tip_raw_preview'))}'>{e(_i18n.tr('installer.btn_install'))}</button>"
                      f"</form></span></div>")
        files_html = f"<div class='card'>{items}</div>"
    readme_html = ""
    for f in listing:
        if isinstance(f, dict) and f.get("type") == "file" \
                and f.get("name", "").lower().startswith("readme"):
            try:
                rdata, _ct = _fetch(f["download_url"], limit=2**20)
                lines = rdata.decode("utf-8", errors="replace").splitlines()[:60]
                readme_html = (f"<h2>{e(_i18n.tr('installer.h2_readme'))}</h2>"
                               f"<div class='card'><pre>{e(chr(10).join(lines))}</pre></div>")
            except Exception:
                pass
            break
    body = (head(f"GitHub: {e(u)}/{e(r)}", e(_i18n.tr("installer.scan_sub")))
            + files_html + readme_html
            + f"<p><a href='/install'>{e(_i18n.tr('installer.link_back'))}</a></p>")
    audit("service_scan", f"{u}/{r}: {len(composes)} compose-файлів")
    return page(_i18n.tr("installer.title"), body, active="/install")


# ---------- розгортання / перевстановлення / видалення ----------
@router.post("/install/deploy")
async def install_deploy(req: Request, name: str = Form(""), content_b64: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip())[:40].strip("._-")
    if not NAME_RE.match(safe):
        audit("service_install_reject", name[:40])
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_bad_name_service'))}</span>")
    source = _index_source(safe)
    if content_b64:
        try:
            text = base64.b64decode(content_b64, validate=True).decode("utf-8", errors="replace")
        except Exception as ex:
            audit("service_install_reject", f"{safe}: b64 {ex}")
            return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_bad_b64'))}</span>")
        ok, msg = validate_compose(text)
        if not ok:
            audit("service_install_reject", f"{safe}: {msg[:120]}")
            return _render(req, f"<span class='err'>{_i18n.tr('installer.rejected').format(msg=msg)}</span>")
        d = INSTALLS_DIR / safe
        d.mkdir(parents=True, exist_ok=True)
        (d / "compose.yaml").write_text(text)
        source = source if source != _SRC_FILE else _SRC_LINK
    out = _do_deploy(safe, source)
    return _render(req, f"<b>{_i18n.tr('installer.deploy_result').format(name=e(safe))}</b><pre>{e(str(out)[-4000:])}</pre>")


@router.post("/install/redeploy")
async def install_redeploy(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = name.strip()
    if not NAME_RE.match(safe):
        audit("service_redeploy_reject", name[:40])
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_bad_name'))}</span>")
    out = _do_deploy(safe, _index_source(safe))
    return _render(req, f"<b>{_i18n.tr('installer.redeploy_result').format(name=e(safe))}</b><pre>{e(str(out)[-4000:])}</pre>")


@router.post("/install/remove")
async def install_remove(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe = name.strip()
    if not NAME_RE.match(safe):
        audit("service_remove_reject", name[:40])
        return _render(req, f"<span class='err'>{e(_i18n.tr('installer.err_bad_name'))}</span>")
    out = _do_remove(safe)
    return _render(req, f"<b>{_i18n.tr('installer.remove_result').format(name=e(safe))}</b><pre>{e(str(out)[-4000:])}</pre>")
