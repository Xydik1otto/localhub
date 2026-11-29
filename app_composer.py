#!/usr/bin/env python3
"""LocalHub v2 — живий редактор compose для встановлених сервісів (Dockge-style).

Сторінки: /composer (список стеків), /composer/edit (редактор + .env + бекапи),
/composer/logs. Дії: save (бекап -> запис -> docker compose config), validate
(без запису), apply (up -d + перевірка через 5 с), restart, restore
(бекап поточного -> запис бекапу -> validate -> apply).
"""
import re, shutil, subprocess, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import DATA, audit, e, head, page, session_ok, set_ip
from app_installer import (INFRA_DIR, INSTALLS_DIR, MAX_UPLOAD, NAME_RE,
                           _load_index, validate_compose)

# ---------- i18n: ключі модуля composer (реєстрація на рівні імпорту) ----------
_i18n.register("composer", {
    "title": {"uk": "Compose-редактор", "en": "Compose editor", "zh": "Compose 编辑器",
              "hi": "Compose संपादक", "es": "Editor de Compose", "fr": "Éditeur Compose",
              "ar": "محرر Compose", "pt": "Editor de Compose", "de": "Compose-Editor",
              "ja": "Composeエディタ"},
    "subtitle": {"uk": "Живий редактор docker-compose для встановлених стеків (Dockge-style)",
                 "en": "Live docker-compose editor for installed stacks (Dockge-style)",
                 "zh": "针对已安装堆栈的实时 docker-compose 编辑器（Dockge 风格）",
                 "hi": "इंस्टॉल किए गए स्टैक के लिए लाइव docker-compose संपादक (Dockge-शैली)",
                 "es": "Editor docker-compose en vivo para stacks instalados (estilo Dockge)",
                 "fr": "Éditeur docker-compose en direct pour les stacks installés (style Dockge)",
                 "ar": "محرر docker-compose مباشر للحزم المثبتة (بأسلوب Dockge)",
                 "pt": "Editor docker-compose em direto para stacks instalados (estilo Dockge)",
                 "de": "Live-Docker-Compose-Editor für installierte Stacks (Dockge-Stil)",
                 "ja": "インストール済みスタック向けのライブ docker-compose エディタ（Dockge スタイル）"},
    "st_running": {"uk": "працює", "en": "running", "zh": "运行中", "hi": "चल रहा है",
                   "es": "en ejecución", "fr": "en cours", "ar": "يعمل",
                   "pt": "em execução", "de": "läuft", "ja": "稼働中"},
    "st_partial": {"uk": "частково", "en": "partial", "zh": "部分运行", "hi": "आंशिक",
                   "es": "parcial", "fr": "partiel", "ar": "جزئي", "pt": "parcial",
                   "de": "teilweise", "ja": "一部稼働"},
    "st_stopped": {"uk": "зупинено", "en": "stopped", "zh": "已停止", "hi": "रुका हुआ",
                   "es": "detenido", "fr": "arrêté", "ar": "متوقف", "pt": "parado",
                   "de": "gestoppt", "ja": "停止中"},
    "dc_timeout": {"uk": "перевищено таймаут {timeout} с", "en": "timeout of {timeout} s exceeded",
                   "zh": "已超时（{timeout} 秒）", "hi": "{timeout} सेकंड का समय समाप्त",
                   "es": "tiempo de espera de {timeout} s superado", "fr": "délai de {timeout} s dépassé",
                   "ar": "انتهت مهلة {timeout} ثانية", "pt": "tempo limite de {timeout} s excedido",
                   "de": "Timeout von {timeout} s überschritten", "ja": "タイムアウト（{timeout} 秒）超過"},
    "docker_missing": {"uk": "docker недоступний", "en": "docker unavailable", "zh": "docker 不可用",
                       "hi": "docker अनुपलब्ध", "es": "docker no disponible", "fr": "docker indisponible",
                       "ar": "docker غير متاح", "pt": "docker indisponível",
                       "de": "docker nicht verfügbar", "ja": "docker を利用できません"},
    "exit_code": {"uk": "код виходу {code}", "en": "exit code {code}", "zh": "退出代码 {code}",
                  "hi": "एक्ज़िट कोड {code}", "es": "código de salida {code}", "fr": "code de sortie {code}",
                  "ar": "رمز الخروج {code}", "pt": "código de saída {code}", "de": "Exit-Code {code}",
                  "ja": "終了コード {code}"},
    "err_bad_name": {"uk": "Некоректна назва стеку.", "en": "Invalid stack name.", "zh": "无效的堆栈名称。",
                     "hi": "अमान्य स्टैक नाम।", "es": "Nombre de stack no válido.", "fr": "Nom de stack invalide.",
                     "ar": "اسم الحزمة غير صالح.", "pt": "Nome de stack inválido.",
                     "de": "Ungültiger Stack-Name.", "ja": "スタック名が不正です。"},
    "err_no_stack": {"uk": "Стек «{name}» не знайдено в індексі встановлень.",
                     "en": "Stack «{name}» not found in the installations index.",
                     "zh": "在安装索引中未找到堆栈「{name}」。",
                     "hi": "«{name}» स्टैक इंस्टॉलेशन इंडेक्स में नहीं मिला।",
                     "es": "No se encontró el stack «{name}» en el índice de instalaciones.",
                     "fr": "Stack « {name} » introuvable dans l'index des installations.",
                     "ar": "لم يُعثر على الحزمة «{name}» في فهرس التثبيتات.",
                     "pt": "Stack «{name}» não encontrada no índice de instalações.",
                     "de": "Stack «{name}» wurde im Installationsindex nicht gefunden.",
                     "ja": "スタック「{name}」がインストールインデックスに見つかりません。"},
    "err_no_compose": {"uk": "compose-файл для «{name}» не знайдено.",
                       "en": "compose file for «{name}» not found.",
                       "zh": "未找到「{name}」的 compose 文件。",
                       "hi": "«{name}» के लिए compose फ़ाइल नहीं मिली।",
                       "es": "No se encontró el archivo compose para «{name}».",
                       "fr": "Fichier compose pour « {name} » introuvable.",
                       "ar": "لم يُعثر على ملف compose لـ «{name}».",
                       "pt": "Ficheiro compose para «{name}» não encontrado.",
                       "de": "compose-Datei für «{name}» nicht gefunden.",
                       "ja": "「{name}」の compose ファイルが見つかりません。"},
    "err_path_outside": {"uk": "Шлях compose поза дозволеними каталогами (infra/installs) — відмовлено.",
                         "en": "compose path is outside the allowed directories (infra/installs) — denied.",
                         "zh": "compose 路径超出允许的目录（infra/installs）——已拒绝。",
                         "hi": "compose पथ अनुमत निर्देशिकाओं (infra/installs) के बाहर है — अस्वीकृत।",
                         "es": "La ruta compose está fuera de los directorios permitidos (infra/installs) — denegado.",
                         "fr": "Le chemin compose est en dehors des répertoires autorisés (infra/installs) — refusé.",
                         "ar": "مسار compose خارج المجلدات المسموحة (infra/installs) — تم الرفض.",
                         "pt": "O caminho compose está fora dos diretórios permitidos (infra/installs) — recusado.",
                         "de": "Der compose-Pfad liegt außerhalb der erlaubten Verzeichnisse (infra/installs) — abgelehnt.",
                         "ja": "compose のパスが許可されたディレクトリ（infra/installs）の外にあります — 拒否されました。"},
    "back_link": {"uk": "До списку стеків", "en": "Back to stack list", "zh": "返回堆栈列表",
                  "hi": "स्टैक सूची पर वापस", "es": "Volver a la lista de stacks",
                  "fr": "Retour à la liste des stacks", "ar": "العودة إلى قائمة الحزم",
                  "pt": "Voltar à lista de stacks", "de": "Zurück zur Stack-Liste",
                  "ja": "スタック一覧に戻る"},
    "tip_apply": {"uk": "docker compose -p {slug} up -d (таймаут 300 с), перевірка стану через 5 с",
                  "en": "docker compose -p {slug} up -d (timeout 300 s), state check after 5 s",
                  "zh": "docker compose -p {slug} up -d（超时 300 秒），5 秒后检查状态",
                  "hi": "docker compose -p {slug} up -d (टाइमआउट 300 सेकंड), 5 सेकंड बाद स्थिति जाँच",
                  "es": "docker compose -p {slug} up -d (tiempo de espera 300 s), comprobación de estado tras 5 s",
                  "fr": "docker compose -p {slug} up -d (délai 300 s), vérification de l'état après 5 s",
                  "ar": "docker compose -p {slug} up -d (مهلة 300 ثانية)، فحص الحالة بعد 5 ثوان",
                  "pt": "docker compose -p {slug} up -d (tempo limite 300 s), verificação de estado após 5 s",
                  "de": "docker compose -p {slug} up -d (Timeout 300 s), Zustandsprüfung nach 5 s",
                  "ja": "docker compose -p {slug} up -d（タイムアウト 300 秒）、5 秒後に状態を確認"},
    "btn_logs": {"uk": "Логи", "en": "Logs", "zh": "日志", "hi": "लॉग", "es": "Registros",
                 "fr": "Journaux", "ar": "السجلات", "pt": "Registos", "de": "Logs", "ja": "ログ"},
    "confirm_restore": {"uk": "Відновити з {name}? Поточний файл буде збережено як новий бекап, потім валідація і apply.",
                        "en": "Restore from {name}? The current file will be saved as a new backup, then validation and apply.",
                        "zh": "从 {name} 恢复？当前文件将保存为新备份，然后进行验证和 apply。",
                        "hi": "{name} से पुनर्स्थापित करें? वर्तमान फ़ाइल नए बैकअप के रूप में सहेजी जाएगी, फिर सत्यापन और apply।",
                        "es": "¿Restaurar desde {name}? El archivo actual se guardará como nueva copia de seguridad, luego validación y apply.",
                        "fr": "Restaurer depuis {name} ? Le fichier actuel sera enregistré comme nouvelle sauvegarde, puis validation et apply.",
                        "ar": "الاستعادة من {name}؟ سيُحفظ الملف الحالي كنسخة احتياطية جديدة، ثم التحقق وapply.",
                        "pt": "Restaurar a partir de {name}? O ficheiro atual será guardado como novo backup, depois validação e apply.",
                        "de": "Aus {name} wiederherstellen? Die aktuelle Datei wird als neues Backup gespeichert, danach Validierung und Apply.",
                        "ja": "{name} から復元しますか？現在のファイルは新しいバックアップとして保存され、その後検証と apply が行われます。"},
    "btn_restore": {"uk": "Відновити", "en": "Restore", "zh": "恢复", "hi": "पुनर्स्थापित करें",
                    "es": "Restaurar", "fr": "Restaurer", "ar": "استعادة", "pt": "Restaurar",
                    "de": "Wiederherstellen", "ja": "復元"},
    "btn_edit": {"uk": "Редагувати", "en": "Edit", "zh": "编辑", "hi": "संपादित करें",
                 "es": "Editar", "fr": "Modifier", "ar": "تحرير", "pt": "Editar",
                 "de": "Bearbeiten", "ja": "編集"},
    "confirm_restart": {"uk": "Перезапустити «{slug}»?", "en": "Restart «{slug}»?",
                        "zh": "重启「{slug}」？", "hi": "«{slug}» पुनरारंभ करें?",
                        "es": "¿Reiniciar «{slug}»?", "fr": "Redémarrer « {slug} » ?",
                        "ar": "إعادة تشغيل «{slug}»؟", "pt": "Reiniciar «{slug}»?",
                        "de": "«{slug}» neu starten?", "ja": "「{slug}」を再起動しますか？"},
    "no_compose": {"uk": "compose не знайдено", "en": "compose not found", "zh": "未找到 compose",
                   "hi": "compose नहीं मिला", "es": "compose no encontrado", "fr": "compose introuvable",
                   "ar": "compose غير موجود", "pt": "compose não encontrado",
                   "de": "compose nicht gefunden", "ja": "compose が見つかりません"},
    "empty_index": {"uk": "Індекс встановлень порожній — встановіть сервіси в розділі «Встановлення».",
                    "en": "The installations index is empty — install services in the «Install» section.",
                    "zh": "安装索引为空——请在「安装」部分安装服务。",
                    "hi": "इंस्टॉलेशन इंडेक्स खाली है — «इंस्टॉल» अनुभाग में सेवाएँ इंस्टॉल करें।",
                    "es": "El índice de instalaciones está vacío — instale servicios en la sección «Instalar».",
                    "fr": "L'index des installations est vide — installez des services dans la section « Installation ».",
                    "ar": "فهرس التثبيتات فارغ — ثبّت الخدمات في قسم «التثبيت».",
                    "pt": "O índice de instalações está vazio — instale serviços na secção «Instalar».",
                    "de": "Der Installationsindex ist leer — installieren Sie Dienste im Abschnitt «Installation».",
                    "ja": "インストールインデックスは空です —「インストール」セクションでサービスをインストールしてください。"},
    "h_stacks": {"uk": "Стеки", "en": "Stacks", "zh": "堆栈", "hi": "स्टैक", "es": "Stacks",
                 "fr": "Stacks", "ar": "الحزم", "pt": "Stacks", "de": "Stacks", "ja": "スタック"},
    "note_status": {"uk": "Статус — за docker ps з label com.docker.compose.project=&lt;назва&gt;. Перед кожним записом створюється бекап у localhub/data/compose_backups/&lt;стек&gt;/&lt;timestamp&gt;.yml.",
                    "en": "Status — from docker ps with label com.docker.compose.project=&lt;name&gt;. A backup is created in localhub/data/compose_backups/&lt;stack&gt;/&lt;timestamp&gt;.yml before every write.",
                    "zh": "状态——来自带 label com.docker.compose.project=&lt;名称&gt; 的 docker ps。每次写入前都会在 localhub/data/compose_backups/&lt;堆栈&gt;/&lt;时间戳&gt;.yml 创建备份。",
                    "hi": "स्थिति — label com.docker.compose.project=&lt;नाम&gt; के साथ docker ps से। हर लेखन से पहले localhub/data/compose_backups/&lt;स्टैक&gt;/&lt;टाइमस्टैम्प&gt;.yml में बैकअप बनाया जाता है।",
                    "es": "Estado — según docker ps con la label com.docker.compose.project=&lt;nombre&gt;. Antes de cada escritura se crea una copia en localhub/data/compose_backups/&lt;stack&gt;/&lt;marca&gt;.yml.",
                    "fr": "Statut — d'après docker ps avec le label com.docker.compose.project=&lt;nom&gt;. Une sauvegarde est créée dans localhub/data/compose_backups/&lt;stack&gt;/&lt;horodatage&gt;.yml avant chaque écriture.",
                    "ar": "الحالة — من docker ps بالوسم com.docker.compose.project=&lt;الاسم&gt;. قبل كل كتابة يُنشأ نسخ احتياطي في localhub/data/compose_backups/&lt;الحزمة&gt;/&lt;الطابع&gt;.yml.",
                    "pt": "Estado — via docker ps com a label com.docker.compose.project=&lt;nome&gt;. Antes de cada gravação é criado um backup em localhub/data/compose_backups/&lt;stack&gt;/&lt;marca&gt;.yml.",
                    "de": "Status — laut docker ps mit dem Label com.docker.compose.project=&lt;Name&gt;. Vor jedem Schreibvorgang wird ein Backup unter localhub/data/compose_backups/&lt;Stack&gt;/&lt;Zeitstempel&gt;.yml erstellt.",
                    "ja": "ステータス — label com.docker.compose.project=&lt;名前&gt; の docker ps による。書き込みのたびに localhub/data/compose_backups/&lt;スタック&gt;/&lt;タイムスタンプ&gt;.yml にバックアップを作成します。"},
    "head_stack": {"uk": "Compose: {slug}", "en": "Compose: {slug}", "zh": "Compose：{slug}",
                   "hi": "Compose: {slug}", "es": "Compose: {slug}", "fr": "Compose : {slug}",
                   "ar": "Compose: {slug}", "pt": "Compose: {slug}", "de": "Compose: {slug}",
                   "ja": "Compose: {slug}"},
    "err_read_compose": {"uk": "Не вдалося прочитати compose: {ex}", "en": "Failed to read compose: {ex}",
                         "zh": "读取 compose 失败：{ex}", "hi": "compose पढ़ने में विफल: {ex}",
                         "es": "No se pudo leer compose: {ex}", "fr": "Impossible de lire compose : {ex}",
                         "ar": "فشل قراءة compose: {ex}", "pt": "Falha ao ler compose: {ex}",
                         "de": "compose konnte nicht gelesen werden: {ex}", "ja": "compose を読み込めませんでした：{ex}"},
    "tip_validate": {"uk": "Перевірка без запису: YAML + docker compose config",
                     "en": "Check without saving: YAML + docker compose config",
                     "zh": "不保存检查：YAML + docker compose config",
                     "hi": "बिना सहेजे जाँच: YAML + docker compose config",
                     "es": "Comprobación sin guardar: YAML + docker compose config",
                     "fr": "Vérification sans enregistrement : YAML + docker compose config",
                     "ar": "فحص بدون حفظ: YAML + docker compose config",
                     "pt": "Verificação sem guardar: YAML + docker compose config",
                     "de": "Prüfung ohne Speichern: YAML + docker compose config",
                     "ja": "保存せずにチェック：YAML + docker compose config"},
    "btn_validate": {"uk": "Перевірити", "en": "Check", "zh": "检查", "hi": "जाँचें",
                     "es": "Comprobar", "fr": "Vérifier", "ar": "فحص", "pt": "Verificar",
                     "de": "Prüfen", "ja": "チェック"},
    "th_backup": {"uk": "Бекап", "en": "Backup", "zh": "备份", "hi": "बैकअप", "es": "Copia",
                  "fr": "Sauvegarde", "ar": "نسخة احتياطية", "pt": "Backup", "de": "Backup",
                  "ja": "バックアップ"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार", "es": "Tamaño",
                "fr": "Taille", "ar": "الحجم", "pt": "Tamanho", "de": "Größe", "ja": "サイズ"},
    "th_compose": {"uk": "Compose", "en": "Compose", "zh": "Compose", "hi": "Compose",
                   "es": "Compose", "fr": "Compose", "ar": "Compose", "pt": "Compose",
                   "de": "Compose", "ja": "Compose"},
    "no_backups": {"uk": "Бекапів ще немає — зʼявляться після першого збереження.",
                   "en": "No backups yet — they will appear after the first save.",
                   "zh": "尚无备份——首次保存后会出现。",
                   "hi": "अभी कोई बैकअप नहीं — पहली सहेजने के बाद दिखेंगे।",
                   "es": "Aún no hay copias — aparecerán tras el primer guardado.",
                   "fr": "Pas encore de sauvegardes — elles apparaîtront après le premier enregistrement.",
                   "ar": "لا نسخ احتياطية بعد — ستظهر بعد أول حفظ.",
                   "pt": "Ainda sem backups — aparecerão após a primeira gravação.",
                   "de": "Noch keine Backups — sie erscheinen nach dem ersten Speichern.",
                   "ja": "バックアップはまだありません — 初回保存後に表示されます。"},
    "env_note": {"uk": "read-only, значення масковано (перші 2 символи)",
                 "en": "read-only, values masked (first 2 characters)",
                 "zh": "只读，值已掩码（前 2 个字符）",
                 "hi": "read-only, मान मास्क किए गए (पहले 2 अक्षर)",
                 "es": "solo lectura, valores enmascarados (primeros 2 caracteres)",
                 "fr": "lecture seule, valeurs masquées (2 premiers caractères)",
                 "ar": "للقراءة فقط، القيم مقنعة (أول حرفين)",
                 "pt": "somente leitura, valores mascarados (primeiros 2 caracteres)",
                 "de": "read-only, Werte maskiert (erste 2 Zeichen)",
                 "ja": "読み取り専用、値はマスク済み（先頭 2 文字）"},
    "h_editor": {"uk": "Редактор docker-compose", "en": "docker-compose editor", "zh": "docker-compose 编辑器",
                 "hi": "docker-compose संपादक", "es": "Editor docker-compose", "fr": "Éditeur docker-compose",
                 "ar": "محرر docker-compose", "pt": "Editor docker-compose", "de": "docker-compose-Editor",
                 "ja": "docker-compose エディタ"},
    "h_actions": {"uk": "Дії зі стеком", "en": "Stack actions", "zh": "堆栈操作", "hi": "स्टैक क्रियाएँ",
                  "es": "Acciones del stack", "fr": "Actions sur le stack", "ar": "إجراءات الحزمة",
                  "pt": "Ações do stack", "de": "Stack-Aktionen", "ja": "スタック操作"},
    "h_backups": {"uk": "Історія бекапів", "en": "Backup history", "zh": "备份历史", "hi": "बैकअप इतिहास",
                  "es": "Historial de copias", "fr": "Historique des sauvegardes", "ar": "سجل النسخ الاحتياطية",
                  "pt": "Histórico de backups", "de": "Backup-Verlauf", "ja": "バックアップ履歴"},
    "title_logs": {"uk": "Логи compose", "en": "compose logs", "zh": "compose 日志", "hi": "compose लॉग",
                   "es": "Registros de compose", "fr": "Journaux compose", "ar": "سجلات compose",
                   "pt": "Registos do compose", "de": "compose-Logs", "ja": "compose ログ"},
    "head_logs": {"uk": "Логи: {slug}", "en": "Logs: {slug}", "zh": "日志：{slug}", "hi": "लॉग: {slug}",
                  "es": "Registros: {slug}", "fr": "Journaux : {slug}", "ar": "السجلات: {slug}",
                  "pt": "Registos: {slug}", "de": "Logs: {slug}", "ja": "ログ: {slug}"},
    "err_too_big": {"uk": "Файл більший за {mb} МБ — збереження відхилено.",
                    "en": "File is larger than {mb} MB — saving denied.",
                    "zh": "文件大于 {mb} MB——保存被拒绝。",
                    "hi": "फ़ाइल {mb} MB से बड़ी है — सहेजना अस्वीकृत।",
                    "es": "El archivo supera los {mb} MB — guardado denegado.",
                    "fr": "Le fichier dépasse {mb} Mo — enregistrement refusé.",
                    "ar": "الملف أكبر من {mb} م.ب — تم رفض الحفظ.",
                    "pt": "O ficheiro excede {mb} MB — gravação recusada.",
                    "de": "Die Datei ist größer als {mb} MB — Speichern abgelehnt.",
                    "ja": "ファイルが {mb} MB を超えています — 保存は拒否されました。"},
    "err_backup_fail": {"uk": "Не вдалося створити бекап — збереження відхилено (бекап обовʼязковий перед кожним записом).",
                        "en": "Failed to create a backup — saving denied (a backup is mandatory before every write).",
                        "zh": "创建备份失败——保存被拒绝（每次写入前必须备份）。",
                        "hi": "बैकअप बनाने में विफल — सहेजना अस्वीकृत (हर लेखन से पहले बैकअप अनिवार्य है)।",
                        "es": "No se pudo crear la copia — guardado denegado (la copia es obligatoria antes de cada escritura).",
                        "fr": "Impossible de créer une sauvegarde — enregistrement refusé (une sauvegarde est obligatoire avant chaque écriture).",
                        "ar": "فشل إنشاء نسخة احتياطية — تم رفض الحفظ (النسخ الاحتياطي إلزامي قبل كل كتابة).",
                        "pt": "Falha ao criar backup — gravação recusada (o backup é obrigatório antes de cada gravação).",
                        "de": "Backup konnte nicht erstellt werden — Speichern abgelehnt (vor jedem Schreibvorgang ist ein Backup Pflicht).",
                        "ja": "バックアップを作成できませんでした — 保存は拒否されました（各書き込みの前にバックアップが必須です）。"},
    "err_write_fail": {"uk": "Помилка запису файлу: {ex}", "en": "File write error: {ex}",
                       "zh": "文件写入错误：{ex}", "hi": "फ़ाइल लेखन त्रुटि: {ex}",
                       "es": "Error al escribir el archivo: {ex}", "fr": "Erreur d'écriture du fichier : {ex}",
                       "ar": "خطأ في كتابة الملف: {ex}", "pt": "Erro ao gravar o ficheiro: {ex}",
                       "de": "Fehler beim Schreiben der Datei: {ex}", "ja": "ファイル書き込みエラー：{ex}"},
    "saved_ok": {"uk": "Збережено. Валідація: {msg}.", "en": "Saved. Validation: {msg}.",
                 "zh": "已保存。验证：{msg}。", "hi": "सहेजा गया। सत्यापन: {msg}।",
                 "es": "Guardado. Validación: {msg}.", "fr": "Enregistré. Validation : {msg}.",
                 "ar": "تم الحفظ. التحقق: {msg}.", "pt": "Guardado. Validação: {msg}.",
                 "de": "Gespeichert. Validierung: {msg}.", "ja": "保存しました。検証：{msg}。"},
    "apply_now_q": {"uk": "Застосувати зараз?", "en": "Apply now?", "zh": "立即应用？",
                    "hi": "अभी लागू करें?", "es": "¿Aplicar ahora?", "fr": "Appliquer maintenant ?",
                    "ar": "التطبيق الآن؟", "pt": "Aplicar agora?", "de": "Jetzt anwenden?",
                    "ja": "今すぐ適用しますか？"},
    "apply_now": {"uk": "Застосувати зараз", "en": "Apply now", "zh": "立即应用", "hi": "अभी लागू करें",
                  "es": "Aplicar ahora", "fr": "Appliquer maintenant", "ar": "التطبيق الآن",
                  "pt": "Aplicar agora", "de": "Jetzt anwenden", "ja": "今すぐ適用"},
    "saved_bad_t": {"uk": "Файл записано, але валідація не пройшла.",
                    "en": "The file was written, but validation failed.",
                    "zh": "文件已写入，但验证未通过。", "hi": "फ़ाइल लिखी गई, लेकिन सत्यापन विफल रहा।",
                    "es": "El archivo se escribió, pero la validación no pasó.",
                    "fr": "Le fichier a été enregistré, mais la validation a échoué.",
                    "ar": "تمت كتابة الملف، لكن التحقق لم ينجح.",
                    "pt": "O ficheiro foi gravado, mas a validação falhou.",
                    "de": "Die Datei wurde geschrieben, aber die Validierung ist fehlgeschlagen.",
                    "ja": "ファイルは書き込まれましたが、検証に失敗しました。"},
    "saved_bad_b": {"uk": "Виправте помилки ітеративно або відновіть бекап.",
                    "en": "Fix the errors iteratively or restore the backup.",
                    "zh": "请迭代修复错误或恢复备份。",
                    "hi": "त्रुटियाँ पुनरावृत्त रूप से ठीक करें या बैकअप पुनर्स्थापित करें।",
                    "es": "Corrija los errores iterativamente o restaure la copia.",
                    "fr": "Corrigez les erreurs de manière itérative ou restaurez la sauvegarde.",
                    "ar": "أصلح الأخطاء تكراريًا أو استعد النسخة الاحتياطية.",
                    "pt": "Corrija os erros iterativamente ou restaure o backup.",
                    "de": "Beheben Sie die Fehler iterativ oder stellen Sie das Backup wieder her.",
                    "ja": "エラーを繰り返し修正するか、バックアップを復元してください。"},
    "yaml_ok": {"uk": "YAML/структура: ок.", "en": "YAML/structure: ok.", "zh": "YAML/结构：正常。",
                "hi": "YAML/संरचना: ठीक।", "es": "YAML/estructura: correcto.", "fr": "YAML/structure : ok.",
                "ar": "YAML/البنية: سليم.", "pt": "YAML/estrutura: ok.", "de": "YAML/Struktur: ok.",
                "ja": "YAML/構造：正常。"},
    "yaml_fail": {"uk": "YAML/структура: {msg}", "en": "YAML/structure: {msg}", "zh": "YAML/结构：{msg}",
                  "hi": "YAML/संरचना: {msg}", "es": "YAML/estructura: {msg}", "fr": "YAML/structure : {msg}",
                  "ar": "YAML/البنية: {msg}", "pt": "YAML/estrutura: {msg}", "de": "YAML/Struktur: {msg}",
                  "ja": "YAML/構造：{msg}"},
    "not_run": {"uk": "не виконано", "en": "not run", "zh": "未执行", "hi": "नहीं चलाया गया",
                "es": "no ejecutado", "fr": "non exécuté", "ar": "لم يُنفَّذ", "pt": "não executado",
                "de": "nicht ausgeführt", "ja": "未実行"},
    "tmp_write_fail": {"uk": "не вдалося записати тимчасовий файл: {ex}",
                       "en": "failed to write the temporary file: {ex}",
                       "zh": "无法写入临时文件：{ex}", "hi": "अस्थायी फ़ाइल लिखने में विफल: {ex}",
                       "es": "no se pudo escribir el archivo temporal: {ex}",
                       "fr": "impossible d'écrire le fichier temporaire : {ex}",
                       "ar": "فشل كتابة الملف المؤقت: {ex}", "pt": "falha ao gravar o ficheiro temporário: {ex}",
                       "de": "temporäre Datei konnte nicht geschrieben werden: {ex}",
                       "ja": "一時ファイルを書き込めませんでした：{ex}"},
    "cfg_ok": {"uk": "docker compose config: ок.", "en": "docker compose config: ok.",
               "zh": "docker compose config：正常。", "hi": "docker compose config: ठीक।",
               "es": "docker compose config: correcto.", "fr": "docker compose config : ok.",
               "ar": "docker compose config: سليم.", "pt": "docker compose config: ok.",
               "de": "docker compose config: ok.", "ja": "docker compose config：正常。"},
    "validate_hdr": {"uk": "Перевірка (без запису):", "en": "Check (without saving):",
                     "zh": "检查（不保存）：", "hi": "जाँच (बिना सहेजे):",
                     "es": "Comprobación (sin guardar):", "fr": "Vérification (sans enregistrement) :",
                     "ar": "فحص (بدون حفظ):", "pt": "Verificação (sem guardar):",
                     "de": "Prüfung (ohne Speichern):", "ja": "チェック（保存なし）："},
    "log_apply_cmd": {"uk": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (таймаут 300 с)",
                      "en": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (timeout 300 s)",
                      "zh": "[{ts}] $ docker compose -p {slug} -f {compose} up -d（超时 300 秒）",
                      "hi": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (टाइमआउट 300 सेकंड)",
                      "es": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (tiempo de espera 300 s)",
                      "fr": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (délai 300 s)",
                      "ar": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (مهلة 300 ثانية)",
                      "pt": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (tempo limite 300 s)",
                      "de": "[{ts}] $ docker compose -p {slug} -f {compose} up -d (Timeout 300 s)",
                      "ja": "[{ts}] $ docker compose -p {slug} -f {compose} up -d（タイムアウト 300 秒）"},
    "log_check": {"uk": "перевірка через 5 с:", "en": "check after 5 s:", "zh": "5 秒后检查：",
                  "hi": "5 सेकंड बाद जाँच:", "es": "comprobación tras 5 s:", "fr": "vérification après 5 s :",
                  "ar": "فحص بعد 5 ثوان:", "pt": "verificação após 5 s:", "de": "Prüfung nach 5 s:",
                  "ja": "5 秒後に確認："},
    "log_check_ok": {"uk": "усі контейнери running", "en": "all containers running",
                     "zh": "所有容器均在运行", "hi": "सभी कंटेनर चल रहे हैं",
                     "es": "todos los contenedores en ejecución", "fr": "tous les conteneurs en cours",
                     "ar": "جميع الحاويات تعمل", "pt": "todos os contentores em execução",
                     "de": "alle Container laufen", "ja": "すべてのコンテナが稼働中"},
    "log_check_bad": {"uk": "контейнери НЕ running", "en": "containers NOT running",
                      "zh": "容器未在运行", "hi": "कंटेनर चल नहीं रहे",
                      "es": "contenedores NO en ejecución", "fr": "conteneurs NON en cours",
                      "ar": "الحاويات لا تعمل", "pt": "contentores NÃO em execução",
                      "de": "Container laufen NICHT", "ja": "コンテナが稼働していません"},
    "apply_ok": {"uk": "Застосовано: усі контейнери running.", "en": "Applied: all containers running.",
                 "zh": "已应用：所有容器均在运行。", "hi": "लागू किया गया: सभी कंटेनर चल रहे हैं।",
                 "es": "Aplicado: todos los contenedores en ejecución.", "fr": "Appliqué : tous les conteneurs en cours.",
                 "ar": "تم التطبيق: جميع الحاويات تعمل.", "pt": "Aplicado: todos os contentores em execução.",
                 "de": "Angewendet: alle Container laufen.", "ja": "適用済み：すべてのコンテナが稼働中。"},
    "apply_partial": {"uk": "Команда завершилась, але контейнери НЕ running. Авто-відкат НЕ виконується (його робить розділ «Безпечні оновлення») — дивіться «Логи» або виправте compose.",
                      "en": "The command finished, but the containers are NOT running. Automatic rollback is NOT performed (that is the job of the «Safe updates» section) — see «Logs» or fix the compose.",
                      "zh": "命令已结束，但容器未在运行。不执行自动回滚（由「安全更新」部分负责）——请查看「日志」或修复 compose。",
                      "hi": "कमांड पूरी हुई, लेकिन कंटेनर चल नहीं रहे। ऑटो-रोलबैक नहीं किया जाता (यह «सुरक्षित अपडेट» अनुभाग करता है) — «लॉग» देखें या compose ठीक करें।",
                      "es": "El comando terminó, pero los contenedores NO están en ejecución. No se realiza reversión automática (lo hace la sección «Actualizaciones seguras») — vea «Registros» o corrija el compose.",
                      "fr": "La commande s'est terminée, mais les conteneurs ne sont PAS en cours. Le retour arrière automatique n'est PAS effectué (c'est le rôle de la section « Mises à jour sûres ») — consultez « Journaux » ou corrigez le compose.",
                      "ar": "انتهى الأمر، لكن الحاويات لا تعمل. لا يتم التراجع التلقائي (يتكفل به قسم «التحديثات الآمنة») — راجع «السجلات» أو أصلح compose.",
                      "pt": "O comando terminou, mas os contentores NÃO estão em execução. A reversão automática NÃO é feita (isso cabe à secção «Atualizações seguras») — veja «Registos» ou corrija o compose.",
                      "de": "Der Befehl wurde beendet, aber die Container laufen NICHT. Ein automatischer Rollback erfolgt NICHT (dies übernimmt der Abschnitt «Sichere Updates») — siehe «Logs» oder korrigieren Sie das compose.",
                      "ja": "コマンドは完了しましたが、コンテナが稼働していません。自動ロールバックは実行されません（「安全なアップデート」セクションの役割です）—「ログ」を確認するか compose を修正してください。"},
    "apply_fail": {"uk": "docker compose up -d завершився з помилкою. Авто-відкат НЕ виконується — дивіться вивід нижче.",
                   "en": "docker compose up -d finished with an error. Automatic rollback is NOT performed — see the output below.",
                   "zh": "docker compose up -d 以错误结束。不执行自动回滚——请查看下方输出。",
                   "hi": "docker compose up -d त्रुटि के साथ समाप्त हुआ। ऑटो-रोलबैक नहीं किया जाता — नीचे आउटपुट देखें।",
                   "es": "docker compose up -d terminó con error. No se realiza reversión automática — vea la salida inferior.",
                   "fr": "docker compose up -d s'est terminé avec une erreur. Le retour arrière automatique n'est PAS effectué — voyez la sortie ci-dessous.",
                   "ar": "انتهى docker compose up -d بخطأ. لا يتم التراجع التلقائي — راجع المخرجات أدناه.",
                   "pt": "docker compose up -d terminou com erro. A reversão automática NÃO é feita — veja a saída abaixo.",
                   "de": "docker compose up -d wurde mit einem Fehler beendet. Ein automatischer Rollback erfolgt NICHT — siehe die Ausgabe unten.",
                   "ja": "docker compose up -d がエラーで終了しました。自動ロールバックは実行されません — 下の出力を確認してください。"},
    "apply_hdr": {"uk": "Застосування «{slug}»:", "en": "Applying «{slug}»:", "zh": "应用「{slug}」：",
                  "hi": "«{slug}» लागू कर रहे हैं:", "es": "Aplicando «{slug}»:",
                  "fr": "Application de « {slug} » :", "ar": "تطبيق «{slug}»:",
                  "pt": "A aplicar «{slug}»:", "de": "Anwenden von «{slug}»:", "ja": "「{slug}」を適用中："},
    "restart_hdr": {"uk": "Перезапуск «{slug}»:", "en": "Restarting «{slug}»:", "zh": "重启「{slug}」：",
                    "hi": "«{slug}» पुनरारंभ:", "es": "Reiniciando «{slug}»:",
                    "fr": "Redémarrage de « {slug} » :", "ar": "إعادة تشغيل «{slug}»:",
                    "pt": "A reiniciar «{slug}»:", "de": "Neustart von «{slug}»:", "ja": "「{slug}」を再起動中："},
    "done": {"uk": "виконано.", "en": "done.", "zh": "已完成。", "hi": "पूर्ण।", "es": "hecho.",
             "fr": "fait.", "ar": "تم.", "pt": "feito.", "de": "erledigt.", "ja": "完了。"},
    "fail": {"uk": "помилка.", "en": "error.", "zh": "错误。", "hi": "त्रुटि।", "es": "error.",
             "fr": "erreur.", "ar": "خطأ.", "pt": "erro.", "de": "Fehler.", "ja": "エラー。"},
    "err_bad_ts": {"uk": "Некоректна мітка часу бекапу.", "en": "Invalid backup timestamp.",
                   "zh": "无效的备份时间戳。", "hi": "अमान्य बैकअप टाइमस्टैम्प।",
                   "es": "Marca de tiempo de copia no válida.", "fr": "Horodatage de sauvegarde invalide.",
                   "ar": "طابع زمني للنسخة الاحتياطية غير صالح.", "pt": "Marca temporal de backup inválida.",
                   "de": "Ungültiger Backup-Zeitstempel.", "ja": "バックアップのタイムスタンプが不正です。"},
    "err_no_backup": {"uk": "Бекап {ts}.yml не знайдено.", "en": "Backup {ts}.yml not found.",
                      "zh": "未找到备份 {ts}.yml。", "hi": "बैकअप {ts}.yml नहीं मिला।",
                      "es": "No se encontró la copia {ts}.yml.", "fr": "Sauvegarde {ts}.yml introuvable.",
                      "ar": "لم يُعثر على النسخة الاحتياطية {ts}.yml.", "pt": "Backup {ts}.yml não encontrado.",
                      "de": "Backup {ts}.yml nicht gefunden.", "ja": "バックアップ {ts}.yml が見つかりません。"},
    "log_restore": {"uk": "[{ts}] відновлення «{slug}» з бекапу {file}",
                    "en": "[{ts}] restoring «{slug}» from backup {file}",
                    "zh": "[{ts}] 从备份 {file} 恢复「{slug}」",
                    "hi": "[{ts}] बैकअप {file} से «{slug}» पुनर्स्थापित कर रहे हैं",
                    "es": "[{ts}] restaurando «{slug}» desde la copia {file}",
                    "fr": "[{ts}] restauration de « {slug} » depuis la sauvegarde {file}",
                    "ar": "[{ts}] استعادة «{slug}» من النسخة الاحتياطية {file}",
                    "pt": "[{ts}] a restaurar «{slug}» a partir do backup {file}",
                    "de": "[{ts}] Wiederherstellung von «{slug}» aus Backup {file}",
                    "ja": "[{ts}] バックアップ {file} から「{slug}」を復元中"},
    "log_saved": {"uk": "поточний стан збережено: {state}", "en": "current state saved: {state}",
                  "zh": "当前状态已保存：{state}", "hi": "वर्तमान स्थिति सहेजी गई: {state}",
                  "es": "estado actual guardado: {state}", "fr": "état actuel enregistré : {state}",
                  "ar": "تم حفظ الحالة الحالية: {state}", "pt": "estado atual guardado: {state}",
                  "de": "aktueller Zustand gespeichert: {state}", "ja": "現在の状態を保存：{state}"},
    "not_ok": {"uk": "НЕ вдалося", "en": "FAILED", "zh": "失败", "hi": "विफल", "es": "NO se pudo",
               "fr": "ÉCHEC", "ar": "فشل", "pt": "FALHOU", "de": "FEHLGESCHLAGEN", "ja": "失敗"},
    "log_written": {"uk": "записано: {path}", "en": "written: {path}", "zh": "已写入：{path}",
                    "hi": "लिखा गया: {path}", "es": "escrito: {path}", "fr": "écrit : {path}",
                    "ar": "تمت الكتابة: {path}", "pt": "gravado: {path}", "de": "geschrieben: {path}",
                    "ja": "書き込み済み：{path}"},
    "err_restore_fail": {"uk": "Помилка відновлення: {ex}", "en": "Restore error: {ex}",
                         "zh": "恢复错误：{ex}", "hi": "पुनर्स्थापन त्रुटि: {ex}",
                         "es": "Error de restauración: {ex}", "fr": "Erreur de restauration : {ex}",
                         "ar": "خطأ في الاستعادة: {ex}", "pt": "Erro de restauração: {ex}",
                         "de": "Wiederherstellungsfehler: {ex}", "ja": "復元エラー：{ex}"},
    "log_validate": {"uk": "валідація: {msg}", "en": "validation: {msg}", "zh": "验证：{msg}",
                     "hi": "सत्यापन: {msg}", "es": "validación: {msg}", "fr": "validation : {msg}",
                     "ar": "التحقق: {msg}", "pt": "validação: {msg}", "de": "Validierung: {msg}",
                     "ja": "検証：{msg}"},
    "log_state": {"uk": "стан через 5 с:", "en": "state after 5 s:", "zh": "5 秒后的状态：",
                  "hi": "5 सेकंड बाद स्थिति:", "es": "estado tras 5 s:", "fr": "état après 5 s :",
                  "ar": "الحالة بعد 5 ثوان:", "pt": "estado após 5 s:", "de": "Zustand nach 5 s:",
                  "ja": "5 秒後の状態："},
    "log_state_bad": {"uk": "НЕ running", "en": "NOT running", "zh": "未运行", "hi": "चल नहीं रहा",
                      "es": "NO en ejecución", "fr": "PAS en cours", "ar": "لا يعمل",
                      "pt": "NÃO em execução", "de": "NICHT laufend", "ja": "稼働していません"},
    "restore_ok": {"uk": "Відновлено та застосовано.", "en": "Restored and applied.",
                   "zh": "已恢复并应用。", "hi": "पुनर्स्थापित और लागू।", "es": "Restaurado y aplicado.",
                   "fr": "Restauré et appliqué.", "ar": "تمت الاستعادة والتطبيق.", "pt": "Restaurado e aplicado.",
                   "de": "Wiederhergestellt und angewendet.", "ja": "復元して適用しました。"},
    "restore_applied_bad": {"uk": "Відновлено, apply виконано, але контейнери НЕ running.",
                            "en": "Restored, apply was executed, but the containers are NOT running.",
                            "zh": "已恢复，apply 已执行，但容器未在运行。",
                            "hi": "पुनर्स्थापित, apply चलाया गया, लेकिन कंटेनर चल नहीं रहे।",
                            "es": "Restaurado, apply ejecutado, pero los contenedores NO están en ejecución.",
                            "fr": "Restauré, apply exécuté, mais les conteneurs ne sont PAS en cours.",
                            "ar": "تمت الاستعادة، ونُفِّذ apply، لكن الحاويات لا تعمل.",
                            "pt": "Restaurado, apply executado, mas os contentores NÃO estão em execução.",
                            "de": "Wiederhergestellt, apply ausgeführt, aber die Container laufen NICHT.",
                            "ja": "復元し apply を実行しましたが、コンテナが稼働していません。"},
    "restore_validate_fail": {"uk": "Відновлено, але валідація не пройшла (apply не виконано).",
                              "en": "Restored, but validation failed (apply not executed).",
                              "zh": "已恢复，但验证未通过（未执行 apply）。",
                              "hi": "पुनर्स्थापित, लेकिन सत्यापन विफल (apply नहीं चलाया गया)।",
                              "es": "Restaurado, pero la validación no pasó (apply no ejecutado).",
                              "fr": "Restauré, mais la validation a échoué (apply non exécuté).",
                              "ar": "تمت الاستعادة، لكن التحقق لم ينجح (لم يُنفَّذ apply).",
                              "pt": "Restaurado, mas a validação falhou (apply não executado).",
                              "de": "Wiederhergestellt, aber die Validierung ist fehlgeschlagen (apply nicht ausgeführt).",
                              "ja": "復元しましたが、検証に失敗しました（apply は未実行）。"},
    "restore_hdr": {"uk": "Відновлення «{slug}»:", "en": "Restoring «{slug}»:", "zh": "恢复「{slug}」：",
                    "hi": "«{slug}» पुनर्स्थापन:", "es": "Restaurando «{slug}»:",
                    "fr": "Restauration de « {slug} » :", "ar": "استعادة «{slug}»:",
                    "pt": "A restaurar «{slug}»:", "de": "Wiederherstellung von «{slug}»:",
                    "ja": "「{slug}」を復元中："},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

BACKUPS_DIR = DATA / "compose_backups"
TS_RE = re.compile(r"^\d{8}-\d{6}(?:-\d+)?$")
APPLY_TIMEOUT = 300
STATUS_BADGE = {"running": "ok", "partial": "warn", "stopped": "bad"}
# значення — ключі i18n (переклад на момент рендера); споживачів ззовні немає
_STATUS_KEY = {"running": "composer.st_running", "partial": "composer.st_partial",
               "stopped": "composer.st_stopped"}


# ---------- guard / час ----------
def _guard(req):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    return None


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- docker helpers ----------
def _dc(slug, compose, *args, timeout=APPLY_TIMEOUT):
    """docker compose -p <slug> -f <compose> args -> (ok, output)."""
    try:
        p = subprocess.run(["docker", "compose", "-p", slug, "-f", str(compose), *args],
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, _i18n.tr("composer.dc_timeout").format(timeout=timeout)
    except FileNotFoundError:
        return False, _i18n.tr("composer.docker_missing")
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    return p.returncode == 0, (out or _i18n.tr("composer.exit_code").format(code=p.returncode))


def _docker(*args, timeout=30):
    try:
        p = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip() if p.returncode == 0 else ""
    except Exception:
        return ""


def _states(slug):
    out = _docker("ps", "-a", "--filter", f"label=com.docker.compose.project={slug}",
                  "--format", "{{.State}}", timeout=20)
    return [l.strip() for l in out.splitlines() if l.strip()]


def _status(slug):
    st = _states(slug)
    if not st:
        return ""
    if all(s == "running" for s in st):
        return "running"
    if all(s != "running" for s in st):
        return "stopped"
    return "partial"


def _running_ok(slug):
    st = _states(slug)
    return bool(st) and all(s == "running" for s in st)


def _check_config(compose):
    """docker compose -f <file> config --quiet -> (ok, message)."""
    try:
        p = subprocess.run(["docker", "compose", "-f", str(compose), "config", "--quiet"],
                           capture_output=True, text=True, timeout=60, cwd=str(compose.parent))
    except subprocess.TimeoutExpired:
        return False, _i18n.tr("composer.dc_timeout").format(timeout=60)
    except FileNotFoundError:
        return False, _i18n.tr("composer.docker_missing")
    if p.returncode == 0:
        return True, "docker compose config --quiet: OK"
    return False, (((p.stderr or "") + (p.stdout or "")).strip()
                   or _i18n.tr("composer.exit_code").format(code=p.returncode))


# ---------- шляхи / стеки ----------
def _compose_path(rec):
    p = rec.get("compose_path") or ""
    if p and Path(p).is_file():
        return Path(p)
    name = rec.get("name") or ""
    for cand in (INFRA_DIR / name / "compose.yaml", INSTALLS_DIR / name / "compose.yaml"):
        if cand.is_file():
            return cand
    return None


def _allowed(compose):
    """Шлях compose має бути під INFRA_DIR або INSTALLS_DIR."""
    try:
        rp = Path(compose).resolve()
    except OSError:
        return False
    for base in (INFRA_DIR, INSTALLS_DIR):
        try:
            rp.relative_to(Path(base).resolve())
            return True
        except ValueError:
            continue
    return False


def _get(slug):
    """-> (rec, compose_path) або (None, текст помилки)."""
    safe = (slug or "").strip()
    if not NAME_RE.match(safe):
        return None, _i18n.tr("composer.err_bad_name")
    rec = next((x for x in _load_index() if x.get("name") == safe), None)
    if not rec:
        return None, _i18n.tr("composer.err_no_stack").format(name=safe)
    compose = _compose_path(rec)
    if compose is None:
        return None, _i18n.tr("composer.err_no_compose").format(name=safe)
    if not _allowed(compose):
        return None, _i18n.tr("composer.err_path_outside")
    return rec, compose


# ---------- бекапи / .env ----------
def _backup(slug, compose):
    """Копія поточного compose у DATA/compose_backups/<slug>/<ts>.yml -> Path | None."""
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    try:
        d = BACKUPS_DIR / slug
        d.mkdir(parents=True, exist_ok=True)
        dst = d / f"{ts}.yml"
        n = 0
        while dst.exists():  # дві дії в межах однієї секунди — не перезаписуємо бекап
            n += 1
            dst = d / f"{ts}-{n}.yml"
        shutil.copy2(compose, dst)
        return dst
    except OSError as ex:
        audit("compose_backup_fail", f"{slug}: {ex}")
        return None


def _backups(slug, limit=20):
    d = BACKUPS_DIR / slug
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.yml"), reverse=True)[:limit]:
        try:
            out.append((p, p.stat().st_size))
        except OSError:
            continue
    return out


def _env_masked(compose):
    """Вміст .env поруч із compose; значення масковано (перші 2 символи)."""
    env = compose.parent / ".env"
    if not env.is_file():
        return ""
    lines = []
    for ln in env.read_text(errors="replace").splitlines():
        if ln.strip() and not ln.lstrip().startswith("#") and "=" in ln:
            k, v = ln.split("=", 1)
            val = v.strip().strip("'\"")
            lines.append(f"{k.strip()}={val[:2]}******" if val else f"{k.strip()}=")
        else:
            lines.append(ln)
    return "\n".join(lines)


# ---------- UI ----------
def _back():
    return ("<p style='margin:0 0 12px'><a href='/composer' style='display:inline-block;padding:8px 14px;"
            "border:1px solid #333b4c;border-radius:9px;background:#232a37;color:#c6cdd9'>"
            + _i18n.tr("composer.back_link") + "</a></p>")


def _apply_form(slug, label=None, cls=""):
    if label is None:
        label = _i18n.tr("ui.apply")
    return (f"<form class='inline' method='post' action='/composer/apply'>"
            f"<input type='hidden' name='slug' value='{e(slug)}'>"
            f"<button class='{cls}' "
            f"data-tip='{e(_i18n.tr('composer.tip_apply').format(slug=slug))}'>"
            f"{e(label)}</button></form>")


def _logs_form(slug):
    return (f"<form class='inline' method='get' action='/composer/logs'>"
            f"<input type='hidden' name='slug' value='{e(slug)}'>"
            f"<button class='gray'>{_i18n.tr('composer.btn_logs')}</button></form>")


def _restore_form(slug, ts, name, cls="gray"):
    return (f"<form class='inline' method='post' action='/composer/restore'>"
            f"<input type='hidden' name='slug' value='{e(slug)}'>"
            f"<input type='hidden' name='ts' value='{e(ts)}'>"
            f"<button class='{cls}' onclick=\"return confirm("
            f"'{e(_i18n.tr('composer.confirm_restore').format(name=name))}')\">"
            f"{_i18n.tr('composer.btn_restore')}</button></form>")


def _list_page(note=""):
    rows = ""
    for rec in _load_index():
        slug = rec.get("name") or ""
        if not slug:
            continue
        compose = _compose_path(rec)
        status = _status(slug) if compose else ""
        badge = STATUS_BADGE.get(status, "")
        status_key = _STATUS_KEY.get(status)
        txt = _i18n.tr("composer." + status_key) if status_key else "—"
        path = str(compose) if compose else (rec.get("compose_path") or "—")
        if compose:
            acts = (f"<form class='inline' method='get' action='/composer/edit'>"
                    f"<input type='hidden' name='slug' value='{e(slug)}'>"
                    f"<button class='gray'>{_i18n.tr('composer.btn_edit')}</button></form> "
                    + _apply_form(slug)
                    + " " + _logs_form(slug) + " "
                    + (f"<form class='inline' method='post' action='/composer/restart'>"
                       f"<input type='hidden' name='slug' value='{e(slug)}'>"
                       f"<button class='gray' onclick=\"return confirm("
                       f"'{e(_i18n.tr('composer.confirm_restart').format(slug=slug))}')\">"
                       f"{_i18n.tr('ui.restart')}</button></form>"))
        else:
            acts = f"<span class='mut'>{_i18n.tr('composer.no_compose')}</span>"
        rows += (f"<tr><td><b>{e(slug)}</b></td>"
                 f"<td class='mut' style='font-size:12px'>{e(path)}</td>"
                 f"<td><span class='badge {badge}'>{e(txt)}</span></td>"
                 f"<td>{acts}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='4' class='mut'>{_i18n.tr('composer.empty_index')}</td></tr>"
    body = (head(_i18n.tr("composer.title"), _i18n.tr("composer.subtitle"))
            + (f"<div class='top-note'>{note}</div>" if note else "")
            + f"<h2>{_i18n.tr('composer.h_stacks')}</h2>"
              "<div class='card' style='overflow-x:auto'><table>"
              f"<tr><th>{_i18n.tr('ui.name')}</th><th>{_i18n.tr('composer.th_compose')}</th>"
              f"<th>{_i18n.tr('ui.status')}</th><th>{_i18n.tr('ui.actions')}</th></tr>"
              + rows + "</table></div>"
            + f"<p class='mut' style='font-size:12px'>{_i18n.tr('composer.note_status')}</p>")
    return page(_i18n.tr("composer.title"), body, active="/composer")


def _edit_page(slug, compose, note=""):
    try:
        text = compose.read_text(errors="replace")
    except OSError as ex:
        body = (_back() + head(_i18n.tr("composer.head_stack").format(slug=e(slug)), e(compose))
                + f"<p class='err'>{_i18n.tr('composer.err_read_compose').format(ex=e(str(ex)[:200]))}</p>")
        return page(_i18n.tr("composer.title"), body, active="/composer")

    save_form = (f"<form method='post' action='/composer/save'>"
                 f"<input type='hidden' name='slug' value='{e(slug)}'>"
                 f"<textarea name='content' spellcheck='false' style='font-family:ui-monospace,"
                 f"Consolas,monospace;font-size:13px;line-height:1.45;min-height:420px;"
                 f"white-space:pre'>{e(text)}</textarea>"
                 f"<div class='row' style='margin-top:10px'>"
                 f"<button>{_i18n.tr('ui.save')}</button>"
                 f"<button type='submit' class='gray' formaction='/composer/validate' "
                 f"data-tip='{e(_i18n.tr('composer.tip_validate'))}'>"
                 f"{_i18n.tr('composer.btn_validate')}</button>"
                 f"</div></form>")

    restart_form = (f"<form class='inline' method='post' action='/composer/restart'>"
                    f"<input type='hidden' name='slug' value='{e(slug)}'>"
                    f"<button class='gray' onclick=\"return confirm("
                    f"'{e(_i18n.tr('composer.confirm_restart').format(slug=slug))}')\">"
                    f"{_i18n.tr('ui.restart')}</button></form>")

    brows = ""
    blist = _backups(slug)
    for p, size in blist:
        brows += (f"<tr><td><code>{e(p.name)}</code></td>"
                  f"<td class='mut'>{size // 1024} {_i18n.tr('unit.kb')}</td>"
                  f"<td>{_restore_form(slug, p.stem, p.name)}</td></tr>")
    btable = (f"<table><tr><th>{_i18n.tr('composer.th_backup')}</th>"
              f"<th>{_i18n.tr('composer.th_size')}</th><th></th></tr>{brows}</table>"
              if brows else f"<p class='mut'>{_i18n.tr('composer.no_backups')}</p>")

    env_text = _env_masked(compose)
    env_html = (f"<h2>.env <span class='mut' style='font-size:12px'>"
                f"{_i18n.tr('composer.env_note')}</span></h2>"
                f"<div class='card'><pre>{e(env_text)}</pre></div>" if env_text else "")

    body = (_back() + head(_i18n.tr("composer.head_stack").format(slug=e(slug)), e(compose))
            + (f"<div class='top-note'>{note}</div>" if note else "")
            + f"<h2>{_i18n.tr('composer.h_editor')}</h2><div class='card'>{save_form}</div>"
            + f"<h2>{_i18n.tr('composer.h_actions')}</h2><div class='card'>"
              + _apply_form(slug) + " " + _logs_form(slug) + " " + restart_form
              + "</div>"
            + env_html
            + f"<h2>{_i18n.tr('composer.h_backups')} <span class='mut' style='font-size:12px'>({len(blist)})</span></h2>"
              f"<div class='card'>{btable}</div>")
    return page(_i18n.tr("composer.title"), body, active="/composer")


# ---------- маршрути: сторінки ----------
@router.get("/composer", response_class=HTMLResponse)
def composer_page(req: Request):
    g = _guard(req)
    if g:
        return g
    return _list_page()


@router.get("/composer/edit", response_class=HTMLResponse)
def composer_edit(req: Request, slug: str = ""):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    return _edit_page(rec["name"], _compose_path(rec))


@router.get("/composer/logs", response_class=HTMLResponse)
def composer_logs(req: Request, slug: str = ""):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    ok, out = _dc(slug, compose, "logs", "--tail", "100", timeout=60)
    refresh = (f"<form class='inline' method='get' action='/composer/logs'>"
               f"<input type='hidden' name='slug' value='{e(slug)}'>"
               f"<button class='gray'>{_i18n.tr('ui.refresh')}</button></form>")
    audit("compose_logs", slug)
    body = (_back() + head(_i18n.tr("composer.head_logs").format(slug=e(slug)),
                           "docker compose logs --tail=100")
            + refresh
            + f"<div class='card'><pre style='max-height:65vh;overflow:auto'>{e(out)}</pre></div>")
    return page(_i18n.tr("composer.title_logs"), body, active="/composer")


# ---------- маршрути: дії ----------
@router.post("/composer/save")
def composer_save(req: Request, slug: str = Form(""), content: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    if len(content.encode("utf-8", errors="replace")) > MAX_UPLOAD:
        audit("compose_save_reject", f"{slug}: >{MAX_UPLOAD // 2**20} МБ")
        return _edit_page(slug, compose,
                          f"<span class='err'>"
                          f"{_i18n.tr('composer.err_too_big').format(mb=MAX_UPLOAD // 2**20)}</span>")
    bak = _backup(slug, compose)  # бекап ЗАВЖДИ перед записом
    if bak is None:
        return _edit_page(slug, compose,
                          f"<span class='err'>{_i18n.tr('composer.err_backup_fail')}</span>")
    try:
        compose.write_text(content)
    except OSError as ex:
        audit("compose_save_fail", f"{slug}: {ex}")
        return _edit_page(slug, compose,
                          f"<span class='err'>"
                          f"{_i18n.tr('composer.err_write_fail').format(ex=e(str(ex)[:200]))}</span>")
    ok, msg = _check_config(compose)
    if ok:
        audit("compose_save", f"{slug}: збережено, валідація ок, бекап {bak.name}")
        note = (f"<span class='ok'>{_i18n.tr('composer.saved_ok').format(msg=e(msg))}</span> "
                f"{_i18n.tr('composer.apply_now_q')} "
                + _apply_form(slug, label=_i18n.tr("composer.apply_now")))
    else:
        audit("compose_save", f"{slug}: збережено з помилками валідації, бекап {bak.name}")
        note = (f"<span class='err'><b>{_i18n.tr('composer.saved_bad_t')}</b> "
                f"{_i18n.tr('composer.saved_bad_b')}</span><br>"
                + _restore_form(slug, bak.stem, bak.name, cls="danger")
                + f"<pre>{e(msg)}</pre>")
    return _edit_page(slug, compose, note)


@router.post("/composer/validate")
def composer_validate(req: Request, slug: str = Form(""), content: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    parts = []
    ok_yaml, msg_yaml = validate_compose(content)
    if ok_yaml:
        extra = f" <span class='mut'>{e(msg_yaml)}</span>" if msg_yaml else ""
        parts.append(f"<span class='ok'>{_i18n.tr('composer.yaml_ok')}{extra}</span>")
    else:
        parts.append(f"<span class='err'>{_i18n.tr('composer.yaml_fail').format(msg=e(msg_yaml))}</span>")
    tmp = compose.parent / f".{slug}.lh_validate.yml"
    ok_cfg, msg_cfg = False, _i18n.tr("composer.not_run")
    try:
        tmp.write_text(content)
        ok_cfg, msg_cfg = _check_config(tmp)
    except OSError as ex:
        msg_cfg = _i18n.tr("composer.tmp_write_fail").format(ex=ex)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    if ok_cfg:
        parts.append(f"<span class='ok'>{_i18n.tr('composer.cfg_ok')}</span>")
    else:
        parts.append(f"<span class='err'>docker compose config:</span><pre>{e(msg_cfg)}</pre>")
    audit("compose_validate", f"{slug}: {'ok' if ok_yaml and ok_cfg else 'fail'}")
    note = f"<b>{_i18n.tr('composer.validate_hdr')}</b><br>" + "<br>".join(parts)
    return _edit_page(slug, compose, note)


@router.post("/composer/apply")
def composer_apply(req: Request, slug: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    log = [_i18n.tr("composer.log_apply_cmd").format(ts=_now(), slug=slug, compose=compose)]
    ok, out = _dc(slug, compose, "up", "-d", timeout=APPLY_TIMEOUT)
    log.append(out[-2500:])
    time.sleep(5)
    running = _running_ok(slug)
    log.append(f"[{_now()}] {_i18n.tr('composer.log_check')} "
               + (_i18n.tr("composer.log_check_ok") if running
                  else _i18n.tr("composer.log_check_bad")))
    audit("compose_apply",
          f"{slug}: {'ок' if ok and running else ('запущено, але не running' if ok else 'помилка')}")
    if running:
        cls, verdict = "ok", _i18n.tr("composer.apply_ok")
    elif ok:
        cls, verdict = "err", _i18n.tr("composer.apply_partial")
    else:
        cls, verdict = "err", _i18n.tr("composer.apply_fail")
    note = (f"<b>{_i18n.tr('composer.apply_hdr').format(slug=e(slug))}</b> "
            f"<span class='{cls}'>{verdict}</span>"
            f"<pre>{e(chr(10).join(log))[-4000:]}</pre>")
    return _edit_page(slug, compose, note)


@router.post("/composer/restart")
def composer_restart(req: Request, slug: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    ok, out = _dc(slug, compose, "restart", timeout=180)
    audit("compose_restart", f"{slug}: {'ok' if ok else 'fail'}")
    cls = "ok" if ok else "err"
    note = (f"<b>{_i18n.tr('composer.restart_hdr').format(slug=e(slug))}</b> <span class='{cls}'>"
            f"{_i18n.tr('composer.done') if ok else _i18n.tr('composer.fail')}</span>"
            f"<pre>{e(out)[-3000:]}</pre>")
    return _edit_page(slug, compose, note)


@router.post("/composer/restore")
def composer_restore(req: Request, slug: str = Form(""), ts: str = Form("")):
    g = _guard(req)
    if g:
        return g
    rec, err = _get(slug)
    if rec is None:
        return _list_page(f"<span class='err'>{e(err)}</span>")
    slug = rec["name"]
    compose = _compose_path(rec)
    ts = ts.strip()
    if not TS_RE.match(ts):
        audit("compose_restore_reject", f"{slug}: {ts[:40]}")
        return _edit_page(slug, compose,
                          f"<span class='err'>{_i18n.tr('composer.err_bad_ts')}</span>")
    src = BACKUPS_DIR / slug / f"{ts}.yml"
    if not src.is_file():
        return _edit_page(slug, compose,
                          f"<span class='err'>{_i18n.tr('composer.err_no_backup').format(ts=e(ts))}</span>")
    log = [_i18n.tr("composer.log_restore").format(ts=_now(), slug=slug, file=src.name)]
    bak = _backup(slug, compose)  # бекап поточного перед відновленням
    log.append(_i18n.tr("composer.log_saved").format(
        state=bak.name if bak else _i18n.tr("composer.not_ok")))
    try:
        shutil.copy2(src, compose)
        log.append(_i18n.tr("composer.log_written").format(path=compose))
    except OSError as ex:
        audit("compose_restore_fail", f"{slug}: {ex}")
        return _edit_page(slug, compose,
                          f"<span class='err'>"
                          f"{_i18n.tr('composer.err_restore_fail').format(ex=e(str(ex)[:200]))}</span>")
    ok, msg = _check_config(compose)
    log.append(_i18n.tr("composer.log_validate").format(msg=msg))
    if ok:
        aok, out = _dc(slug, compose, "up", "-d", timeout=APPLY_TIMEOUT)
        log.append(f"apply: {out[-1500:]}")
        time.sleep(5)
        running = _running_ok(slug)
        log.append(_i18n.tr("composer.log_state") + " "
                   + ("running" if running else _i18n.tr("composer.log_state_bad")))
        verdict = (f"<span class='ok'>{_i18n.tr('composer.restore_ok')}</span>" if running else
                   f"<span class='err'>{_i18n.tr('composer.restore_applied_bad')}</span>")
        audit("compose_restore", f"{slug}: з {src.name}, running={running}")
    else:
        verdict = f"<span class='err'>{_i18n.tr('composer.restore_validate_fail')}</span>"
        audit("compose_restore", f"{slug}: з {src.name}, валідація fail")
    note = (f"<b>{_i18n.tr('composer.restore_hdr').format(slug=e(slug))}</b> {verdict}"
            f"<pre>{e(chr(10).join(log))[-4000:]}</pre>")
    return _edit_page(slug, compose, note)
