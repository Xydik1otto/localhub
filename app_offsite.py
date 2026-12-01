#!/usr/bin/env python3
"""LocalHub v2 — оффсайт-бекапи (3-2-1): rclone sync локального бекапу на S3/WebDAV/SFTP/local_dir.

Дані: DATA/offsite_targets.json, DATA/offsite_settings.json, лог: DATA/offsite_log.jsonl (cap 3000).
rclone remotes створюються в SSH (rclone config create — готові команди на сторінці).
Расписание: daemon-thread щогодини перевіряє schedule_hours.
"""
import json, re, secrets, shutil, subprocess, threading, time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import (DATA, IS_LINUX, audit, e, fmt_size, head, page,
                    read_json_compat, run_cmd, session_ok, set_ip)
from app_backup import _backup_dir
import i18n as _i18n

# ---------- i18n: ключі модуля offsite (реєстрація на рівні імпорту) ----------
# uk-значення — дослівні рядки сторінки /offsite; nav.offsite вже у спільному i18n.py.
# Навмисно НЕ мігрується (легітимні залишки для allowlist гейта): rclone-команди
# з укр. фрагментами (RCLONE_CMDS s3/webdav, install_hint) і err-рядки _test_conn/
# _run_target, що споживаються лише audit()/offsite_log.jsonl (вивід логів).
_i18n.register("offsite", {
    "sub": {"uk": "3-2-1: синхронізація локальних бекапів на віддалені сховища через rclone", "en": "3-2-1: syncing local backups to remote storage via rclone",
            "zh": "3-2-1：通过 rclone 将本地备份同步到远程存储", "hi": "3-2-1: rclone के ज़रिए लोकल बैकअप को रिमोट स्टोरेज पर सिंक करना",
            "es": "3-2-1: sincronización de copias locales a almacenamiento remoto mediante rclone", "fr": "3-2-1 : synchronisation des sauvegardes locales vers un stockage distant via rclone",
            "ar": "3-2-1: مزامنة النسخ الاحتياطية المحلية مع التخزين البعيد عبر rclone", "pt": "3-2-1: sincronização de backups locais para armazenamento remoto via rclone",
            "de": "3-2-1: Synchronisierung lokaler Backups auf entfernten Speicher via rclone", "ja": "3-2-1: rcloneでローカルバックアップをリモートストレージへ同期"},
    "note_sent": {"uk": "Бекап надіслано на оффсайт-ціль(і).", "en": "Backup sent to the offsite target(s).",
                  "zh": "备份已发送到异地目标。", "hi": "बैकअप ऑफसाइट लक्ष्य(ों) पर भेजा गया।",
                  "es": "Copia enviada a los destinos externos.", "fr": "Sauvegarde envoyée vers la ou les cibles externes.",
                  "ar": "تم إرسال النسخة الاحتياطية إلى الوجهة (الوجهات) الخارجية.", "pt": "Backup enviado para o(s) destino(s) externo(s).",
                  "de": "Backup an die Offsite-Ziele gesendet.", "ja": "バックアップをオフサイト宛先に送信しました。"},
    "note_err_run": {"uk": "Помилка запуску: rclone відсутній або ціль неактивна.", "en": "Run error: rclone missing or target disabled.",
                     "zh": "运行错误：rclone 缺失或目标未启用。", "hi": "रन त्रुटि: rclone अनुपलब्ध या लक्ष्य अक्षम है।",
                     "es": "Error de ejecución: falta rclone o el destino está desactivado.", "fr": "Erreur d'exécution : rclone absent ou cible désactivée.",
                     "ar": "خطأ في التشغيل: rclone مفقود أو الوجهة غير مفعلة.", "pt": "Erro de execução: rclone em falta ou destino desativado.",
                     "de": "Fehler beim Start: rclone fehlt oder Ziel ist deaktiviert.", "ja": "実行エラー：rcloneがないか、宛先が無効です。"},
    "note_test_ok": {"uk": "Зв'язок є — remote доступний.", "en": "Connection OK — the remote is reachable.",
                     "zh": "连接正常——远程可访问。", "hi": "कनेक्शन है — रिमोट सुलभ है।",
                     "es": "Hay conexión — el remoto es accesible.", "fr": "Connexion OK — le remote est accessible.",
                     "ar": "الاتصال متاح — الوجهة البعيدة يمكن الوصول إليها.", "pt": "Há ligação — o remoto está acessível.",
                     "de": "Verbindung besteht — Remote ist erreichbar.", "ja": "接続あり — リモートにアクセスできます。"},
    "note_test_fail": {"uk": "Зв'язку немає — перевірте rclone config і шлях (деталі в аудит-журналі).",
                       "en": "No connection — check rclone config and the path (details in the audit log).",
                       "zh": "无连接——请检查 rclone config 和路径（详情见审计日志）。",
                       "hi": "कनेक्शन नहीं — rclone config और पथ जाँचें (विवरण ऑडिट लॉग में)।",
                       "es": "Sin conexión — revise rclone config y la ruta (detalles en el registro de auditoría).",
                       "fr": "Pas de connexion — vérifiez rclone config et le chemin (détails dans le journal d'audit).",
                       "ar": "لا اتصال — تحقق من rclone config والمسار (التفاصيل في سجل التدقيق).",
                       "pt": "Sem ligação — verifique o rclone config e o caminho (detalhes no registo de auditoria).",
                       "de": "Keine Verbindung — rclone config und Pfad prüfen (Details im Audit-Log).",
                       "ja": "接続なし — rclone config とパスを確認してください（詳細は監査ログ）。"},
    "note_add": {"uk": "Ціль додано.", "en": "Target added.",
                 "zh": "目标已添加。", "hi": "लक्ष्य जोड़ा गया।",
                 "es": "Destino añadido.", "fr": "Cible ajoutée.",
                 "ar": "تمت إضافة الوجهة.", "pt": "Destino adicionado.",
                 "de": "Ziel hinzugefügt.", "ja": "宛先を追加しました。"},
    "note_set": {"uk": "Налаштування збережено.", "en": "Settings saved.",
                 "zh": "设置已保存。", "hi": "सेटिंग्स सेव हो गईं।",
                 "es": "Ajustes guardados.", "fr": "Paramètres enregistrés.",
                 "ar": "تم حفظ الإعدادات.", "pt": "Definições guardadas.",
                 "de": "Einstellungen gespeichert.", "ja": "設定を保存しました。"},
    "note_err_val": {"uk": "Некоректні дані: ім'я — латиница/цифри/дефіск; для s3/webdav/sftp шлях має бути виду «remote:шлях»; для local_dir — абсолютний локальний шлях.",
                     "en": "Invalid input: name — Latin letters/digits/dash; for s3/webdav/sftp the path must look like «remote:path»; for local_dir — an absolute local path.",
                     "zh": "输入无效：名称——拉丁字母/数字/连字符；s3/webdav/sftp 的路径须形如 «remote:路径»；local_dir 须为绝对本地路径。",
                     "hi": "अमान्य इनपुट: नाम — लैटिन/अंक/हाइफ़न; s3/webdav/sftp के लिए पथ «remote:पथ» जैसा होना चाहिए; local_dir के लिए — पूर्ण स्थानीय पथ।",
                     "es": "Datos no válidos: nombre — latín/dígitos/guion; para s3/webdav/sftp la ruta debe ser del tipo «remote:ruta»; para local_dir — una ruta local absoluta.",
                     "fr": "Données non valides : nom — lettres latines/chiffres/tiret ; pour s3/webdav/sftp le chemin doit être de la forme « remote:chemin » ; pour local_dir — un chemin local absolu.",
                     "ar": "بيانات غير صالحة: الاسم — حروف لاتينية/أرقام/شرطة؛ لـ s3/webdav/sftp يجب أن يكون المسار بالشكل «remote:مسار»؛ ولـ local_dir — مسار محلي مطلق.",
                     "pt": "Dados inválidos: nome — latim/dígitos/hífen; para s3/webdav/sftp o caminho deve ser do tipo «remote:caminho»; para local_dir — um caminho local absoluto.",
                     "de": "Ungültige Eingabe: Name — lateinische Buchstaben/Ziffern/Bindestrich; für s3/webdav/sftp muss der Pfad wie «remote:Pfad» aussehen; für local_dir — ein absoluter lokaler Pfad.",
                     "ja": "無効な入力：名前はラテン文字/数字/ハイフン。s3/webdav/sftp のパスは «remote:パス» 形式、local_dir は絶対ローカルパスである必要があります。"},
    "note_err_nf": {"uk": "Ціль не знайдено.", "en": "Target not found.",
                    "zh": "未找到目标。", "hi": "लक्ष्य नहीं मिला।",
                    "es": "Destino no encontrado.", "fr": "Cible introuvable.",
                    "ar": "الوجهة غير موجودة.", "pt": "Destino não encontrado.",
                    "de": "Ziel nicht gefunden.", "ja": "宛先が見つかりません。"},
    "no_tool": {"uk": "<b>Інструмент не знайдено на сервері (rclone)</b> — оффсайт-бекапи не працюватимуть. Локальний бекап (сторінка «Резервні копії») лежить на тому ж сервері: якщо диск помре, загинуть і дані, і їхні копії. Третя копія на віддаленому сховищі (3-2-1) рятує саме від цього.<br><pre>{cmds}</pre>",
                "en": "<b>Tool not found on the server (rclone)</b> — offsite backups won't work. The local backup (the «Backups» page) lives on the same server: if the disk dies, both the data and its copies are lost. A third copy on remote storage (3-2-1) protects exactly against that.<br><pre>{cmds}</pre>",
                "zh": "<b>服务器上未找到工具（rclone）</b>——异地备份将无法工作。本地备份（「备份」页面）在同一台服务器上：如果磁盘损坏，数据和副本会一起丢失。远程存储上的第三份副本（3-2-1）正是防备这种情况。<br><pre>{cmds}</pre>",
                "hi": "<b>सर्वर पर टूल नहीं मिला (rclone)</b> — ऑफसाइट बैकअप काम नहीं करेंगे। लोकल बैकअप («बैकअप» पेज) उसी सर्वर पर है: डिस्क खराब होने पर डेटा और उसकी कॉपियाँ दोनों चली जाएँगी। रिमोट स्टोरेज पर तीसरी कॉपी (3-2-1) बिल्कुल इसी से बचाती है।<br><pre>{cmds}</pre>",
                "es": "<b>Herramienta no encontrada en el servidor (rclone)</b> — las copias externas no funcionarán. La copia local (página «Copias de seguridad») está en el mismo servidor: si el disco muere, se pierden los datos y sus copias. Una tercera copia en almacenamiento remoto (3-2-1) protege justo contra eso.<br><pre>{cmds}</pre>",
                "fr": "<b>Outil introuvable sur le serveur (rclone)</b> — les sauvegardes externes ne fonctionneront pas. La sauvegarde locale (page « Sauvegardes ») se trouve sur le même serveur : si le disque meurt, les données et leurs copies disparaissent. Une troisième copie sur un stockage distant (3-2-1) protège précisément contre cela.<br><pre>{cmds}</pre>",
                "ar": "<b>الأداة غير موجودة على الخادم (rclone)</b> — لن تعمل النسخ الاحتياطية الخارجية. النسخة المحلية (صفحة «النسخ الاحتياطية») على نفس الخادم: إذا تعطل القرص، تضيع البيانات ونسخها معًا. النسخة الثالثة على تخزين بعيد (3-2-1) تحمي من هذا تحديدًا.<br><pre>{cmds}</pre>",
                "pt": "<b>Ferramenta não encontrada no servidor (rclone)</b> — os backups externos não funcionarão. O backup local (página «Backups») está no mesmo servidor: se o disco morrer, perdem-se os dados e as cópias. Uma terceira cópia em armazenamento remoto (3-2-1) protege precisamente disso.<br><pre>{cmds}</pre>",
                "de": "<b>Werkzeug auf dem Server nicht gefunden (rclone)</b> — Offsite-Backups funktionieren nicht. Das lokale Backup (Seite «Backups») liegt auf demselben Server: Stirbt die Platte, gehen Daten und Kopien verloren. Eine dritte Kopie auf entferntem Speicher (3-2-1) schützt genau davor.<br><pre>{cmds}</pre>",
                "ja": "<b>サーバーにツールが見つかりません（rclone）</b> — オフサイトバックアップは機能しません。ローカルバックアップ（「バックアップ」ページ）は同じサーバー上にあります。ディスクが死ぬとデータもコピーも失われます。リモートストレージの第3コピー（3-2-1）がまさにこれを防ぎます。<br><pre>{cmds}</pre>"},
    "ok_note": {"uk": "rclone: <span class='ok'>{ver}</span> — локальні tar.gz з «Резервних копій» синхронізуються на віддалені сховища.",
                "en": "rclone: <span class='ok'>{ver}</span> — local tar.gz archives from «Backups» sync to remote storage.",
                "zh": "rclone: <span class='ok'>{ver}</span> — 来自「备份」的本地 tar.gz 会同步到远程存储。",
                "hi": "rclone: <span class='ok'>{ver}</span> — «बैकअप» से लोकल tar.gz रिमोट स्टोरेज पर सिंक होते हैं।",
                "es": "rclone: <span class='ok'>{ver}</span> — los tar.gz locales de «Copias de seguridad» se sincronizan con el almacenamiento remoto.",
                "fr": "rclone : <span class='ok'>{ver}</span> — les tar.gz locaux de « Sauvegardes » se synchronisent vers le stockage distant.",
                "ar": "rclone: <span class='ok'>{ver}</span> — أرشيفات tar.gz المحلية من «النسخ الاحتياطية» تُزامَن مع التخزين البعيد.",
                "pt": "rclone: <span class='ok'>{ver}</span> — os tar.gz locais de «Backups» sincronizam para o armazenamento remoto.",
                "de": "rclone: <span class='ok'>{ver}</span> — lokale tar.gz aus «Backups» werden auf entfernten Speicher synchronisiert.",
                "ja": "rclone: <span class='ok'>{ver}</span> — 「バックアップ」のローカル tar.gz をリモートストレージへ同期します。"},
    "stat_enabled": {"uk": "Цілей увімкнено", "en": "Targets enabled",
                     "zh": "已启用的目标", "hi": "सक्रिय लक्ष्य",
                     "es": "Destinos activados", "fr": "Cibles activées",
                     "ar": "الوجهات المفعلة", "pt": "Destinos ativados",
                     "de": "Ziele aktiviert", "ja": "有効な宛先"},
    "stat_last": {"uk": "Останній оффсайт-бекап", "en": "Last offsite backup",
                  "zh": "上次异地备份", "hi": "अंतिम ऑफसाइट बैकअप",
                  "es": "Última copia externa", "fr": "Dernière sauvegarde externe",
                  "ar": "آخر نسخة احتياطية خارجية", "pt": "Último backup externo",
                  "de": "Letztes Offsite-Backup", "ja": "最終オフサイトバックアップ"},
    "stat_interval": {"uk": "Інтервал (0 = вимк)", "en": "Interval (0 = off)",
                      "zh": "间隔（0 = 关闭）", "hi": "अंतराल (0 = बंद)",
                      "es": "Intervalo (0 = desactivar)", "fr": "Intervalle (0 = désactivé)",
                      "ar": "الفاصل الزمني (0 = إيقاف)", "pt": "Intervalo (0 = desativado)",
                      "de": "Intervall (0 = aus)", "ja": "間隔（0 = 無効）"},
    "stat_retain": {"uk": "Версій на remote", "en": "Versions on remote",
                    "zh": "远程保留版本数", "hi": "रिमोट पर संस्करण",
                    "es": "Versiones en remoto", "fr": "Versions sur le remote",
                    "ar": "إصدارات على الجهاز البعيد", "pt": "Versões no remoto",
                    "de": "Versionen auf dem Remote", "ja": "リモートのバージョン数"},
    "val_hours": {"uk": "{n} год", "en": "{n} h",
                  "zh": "{n} 小时", "hi": "{n} घंटे",
                  "es": "{n} h", "fr": "{n} h",
                  "ar": "{n} ساعة", "pt": "{n} h",
                  "de": "{n} Std.", "ja": "{n} 時間"},
    "h2_targets": {"uk": "Цілі", "en": "Targets",
                   "zh": "目标", "hi": "लक्ष्य",
                   "es": "Destinos", "fr": "Cibles",
                   "ar": "الوجهات", "pt": "Destinos",
                   "de": "Ziele", "ja": "宛先"},
    "btn_backup_now": {"uk": "Бекап зараз (усі увімкнені)", "en": "Backup now (all enabled)",
                       "zh": "立即备份（所有已启用的）", "hi": "अभी बैकअप (सभी सक्रिय)",
                       "es": "Copia ahora (todos los activados)", "fr": "Sauvegarder maintenant (toutes activées)",
                       "ar": "نسخ احتياطي الآن (جميع المفعلة)", "pt": "Backup agora (todos ativos)",
                       "de": "Jetzt Backup (alle aktivierten)", "ja": "今すぐバックアップ（有効なすべて）"},
    "add_target": {"uk": "Додати ціль", "en": "Add target",
                   "zh": "添加目标", "hi": "लक्ष्य जोड़ें",
                   "es": "Añadir destino", "fr": "Ajouter une cible",
                   "ar": "إضافة وجهة", "pt": "Adicionar destino",
                   "de": "Ziel hinzufügen", "ja": "宛先を追加"},
    "add_hint": {"uk": "rclone config — інтерактивний, тому remotes додаються в SSH: виберіть тип — панель дасть готову команду для копіювання; потім заповніть форму.",
                 "en": "rclone config is interactive, so remotes are added via SSH: pick a type — the panel gives a ready command to copy; then fill in the form.",
                 "zh": "rclone config 是交互式的，因此 remote 在 SSH 中添加：选择类型——面板会给出可复制的现成命令；然后填写表单。",
                 "hi": "rclone config इंटरैक्टिव है, इसलिए remotes SSH में जोड़े जाते हैं: प्रकार चुनें — पैनल कॉपी करने के लिए तैयार कमांड देगा; फिर फ़ॉर्म भरें।",
                 "es": "rclone config es interactivo, por eso los remotes se añaden por SSH: elija el tipo — el panel dará el comando listo para copiar; luego rellene el formulario.",
                 "fr": "rclone config est interactif, donc les remotes s'ajoutent en SSH : choisissez le type — le panneau donnera la commande prête à copier ; puis remplissez le formulaire.",
                 "ar": "rclone config تفاعلي، لذلك تُضاف الـ remotes عبر SSH: اختر النوع — ستقدم اللوحة أمرًا جاهزًا للنسخ؛ ثم املأ النموذج.",
                 "pt": "O rclone config é interativo, por isso os remotes adicionam-se via SSH: escolha o tipo — o painel dará o comando pronto para copiar; depois preencha o formulário.",
                 "de": "rclone config ist interaktiv, daher werden Remotes per SSH hinzugefügt: Typ wählen — das Panel liefert den fertigen Befehl zum Kopieren; dann das Formular ausfüllen.",
                 "ja": "rclone config は対話型のため、remote は SSH で追加します。タイプを選ぶとパネルがコピー用のコマンドを出します。その後フォームを入力してください。"},
    "lbl_type": {"uk": "Тип", "en": "Type",
                 "zh": "类型", "hi": "प्रकार",
                 "es": "Tipo", "fr": "Type",
                 "ar": "النوع", "pt": "Tipo",
                 "de": "Typ", "ja": "タイプ"},
    "opt_local_dir": {"uk": "Локальний каталог", "en": "Local directory",
                      "zh": "本地目录", "hi": "लोकल डायरेक्टरी",
                      "es": "Directorio local", "fr": "Répertoire local",
                      "ar": "مجلد محلي", "pt": "Diretório local",
                      "de": "Lokales Verzeichnis", "ja": "ローカルディレクトリ"},
    "ph_name": {"uk": "напр. mys3-localhub", "en": "e.g. mys3-localhub",
                "zh": "例如 mys3-localhub", "hi": "जैसे mys3-localhub",
                "es": "p. ej. mys3-localhub", "fr": "p. ex. mys3-localhub",
                "ar": "مثال mys3-localhub", "pt": "ex.: mys3-localhub",
                "de": "z. B. mys3-localhub", "ja": "例: mys3-localhub"},
    "lbl_name": {"uk": "Назва цілі (латиницею)", "en": "Target name (Latin letters)",
                 "zh": "目标名称（拉丁字母）", "hi": "लक्ष्य का नाम (लैटिन में)",
                 "es": "Nombre del destino (en latín)", "fr": "Nom de la cible (en latin)",
                 "ar": "اسم الوجهة (بحروف لاتينية)", "pt": "Nome do destino (em latim)",
                 "de": "Zielname (lateinisch)", "ja": "宛先名（ラテン文字）"},
    "lbl_path": {"uk": "Remote:шлях або локальний шлях", "en": "Remote:path or local path",
                 "zh": "Remote:路径或本地路径", "hi": "रिमोट:पथ या स्थानीय पथ",
                 "es": "Remote:ruta o ruta local", "fr": "Remote:chemin ou chemin local",
                 "ar": "remote:مسار أو مسار محلي", "pt": "Remote:caminho ou caminho local",
                 "de": "Remote:Pfad oder lokaler Pfad", "ja": "remote:パスまたはローカルパス"},
    "ph_path": {"uk": "mys3:bucket/localhub або /mnt/usb/backup", "en": "mys3:bucket/localhub or /mnt/usb/backup",
                "zh": "mys3:bucket/localhub 或 /mnt/usb/backup", "hi": "mys3:bucket/localhub या /mnt/usb/backup",
                "es": "mys3:bucket/localhub o /mnt/usb/backup", "fr": "mys3:bucket/localhub ou /mnt/usb/backup",
                "ar": "mys3:bucket/localhub أو /mnt/usb/backup", "pt": "mys3:bucket/localhub ou /mnt/usb/backup",
                "de": "mys3:bucket/localhub oder /mnt/usb/backup", "ja": "mys3:bucket/localhub または /mnt/usb/backup"},
    "lbl_enabled": {"uk": "Увімкнено", "en": "Enabled",
                    "zh": "已启用", "hi": "सक्रिय",
                    "es": "Activado", "fr": "Activé",
                    "ar": "مفعل", "pt": "Ativado",
                    "de": "Aktiviert", "ja": "有効"},
    "h2_cmds": {"uk": "Команди для SSH", "en": "Commands for SSH",
                "zh": "SSH 命令", "hi": "SSH कमांड",
                "es": "Comandos para SSH", "fr": "Commandes pour SSH",
                "ar": "أوامر لـ SSH", "pt": "Comandos para SSH",
                "de": "Befehle für SSH", "ja": "SSH用コマンド"},
    "h2_settings": {"uk": "Налаштування", "en": "Settings",
                    "zh": "设置", "hi": "सेटिंग्स",
                    "es": "Ajustes", "fr": "Paramètres",
                    "ar": "الإعدادات", "pt": "Definições",
                    "de": "Einstellungen", "ja": "設定"},
    "lbl_interval": {"uk": "Інтервал расписання, годин (0 = вимкнути)", "en": "Schedule interval, hours (0 = disable)",
                     "zh": "计划间隔，小时（0 = 禁用）", "hi": "शेड्यूल अंतराल, घंटे (0 = अक्षम)",
                     "es": "Intervalo de programación, horas (0 = desactivar)", "fr": "Intervalle de planification, heures (0 = désactiver)",
                     "ar": "فاصل الجدولة بالساعات (0 = تعطيل)", "pt": "Intervalo de agendamento, horas (0 = desativar)",
                     "de": "Zeitplan-Intervall, Stunden (0 = deaktivieren)", "ja": "スケジュール間隔、時間（0 = 無効）"},
    "lbl_retain": {"uk": "Скільки версій тримати на remote (0 = лише остання)", "en": "How many versions to keep on the remote (0 = only the latest)",
                   "zh": "在远程保留多少个版本（0 = 仅最新）", "hi": "रिमोट पर कितने संस्करण रखने हैं (0 = केवल नवीनतम)",
                   "es": "Cuántas versiones mantener en el remoto (0 = solo la última)", "fr": "Combien de versions garder sur le remote (0 = seule la dernière)",
                   "ar": "كم إصدارًا يُحتفظ به على الجهاز البعيد (0 = الأخير فقط)", "pt": "Quantas versões manter no remoto (0 = apenas a última)",
                   "de": "Wie viele Versionen auf dem Remote behalten (0 = nur die letzte)", "ja": "リモートに保持するバージョン数（0 = 最新のみ）"},
    "tip_retain": {"uk": "Старі файли після sync переносяться у _versions/&lt;timestamp&gt; на remote — history без delete",
                   "en": "Old files after sync are moved to _versions/&lt;timestamp&gt; on the remote — history without delete",
                   "zh": "sync 后的旧文件移到远程的 _versions/&lt;timestamp&gt;——保留历史而不删除",
                   "hi": "sync के बाद पुरानी फ़ाइलें रिमोट पर _versions/&lt;timestamp&gt; में चली जाती हैं — delete के बिना इतिहास",
                   "es": "Los archivos antiguos tras el sync se mueven a _versions/&lt;timestamp&gt; en el remoto — historial sin borrado",
                   "fr": "Les anciens fichiers après sync sont déplacés vers _versions/&lt;timestamp&gt; sur le remote — historique sans suppression",
                   "ar": "الملفات القديمة بعد sync تُنقل إلى _versions/&lt;timestamp&gt; على الجهاز البعيد — سجل بدون حذف",
                   "pt": "Os ficheiros antigos após o sync vão para _versions/&lt;timestamp&gt; no remoto — histórico sem eliminação",
                   "de": "Alte Dateien wandern nach dem Sync nach _versions/&lt;timestamp&gt; auf dem Remote — Historie ohne Löschen",
                   "ja": "sync 後の古いファイルはリモートの _versions/&lt;timestamp&gt; へ移されます — 削除なしの履歴"},
    "btn_save_settings": {"uk": "Зберегти налаштування", "en": "Save settings",
                          "zh": "保存设置", "hi": "सेटिंग्स सेव करें",
                          "es": "Guardar ajustes", "fr": "Enregistrer les paramètres",
                          "ar": "حفظ الإعدادات", "pt": "Guardar definições",
                          "de": "Einstellungen speichern", "ja": "設定を保存"},
    "h2_runs": {"uk": "Останні запуски", "en": "Recent runs",
                "zh": "最近的运行", "hi": "हाल के रन",
                "es": "Ejecuciones recientes", "fr": "Exécutions récentes",
                "ar": "آخر التشغيلات", "pt": "Execuções recentes",
                "de": "Letzte Läufe", "ja": "最近の実行"},
    "h2_321": {"uk": "Правило 3-2-1", "en": "The 3-2-1 rule",
               "zh": "3-2-1 原则", "hi": "3-2-1 नियम",
               "es": "Regla 3-2-1", "fr": "Règle 3-2-1",
               "ar": "قاعدة 3-2-1", "pt": "Regra 3-2-1",
               "de": "3-2-1-Regel", "ja": "3-2-1 ルール"},
    "rule_321": {"uk": "<b>3</b> копії даних · <b>2</b> різні носії · <b>1</b> — за межами приміщення. Локальний бекап на диску даних — це копії №2; оффсайт через rclone — копія №3, яка переживає пожежу/кражу/зіпсуття обох дисків. <span class='mut'>Радимо мінімум дві різні оффсайт-цілі (наприклад S3 + SFTP у родичів).</span>",
                 "en": "<b>3</b> copies of data · <b>2</b> different media · <b>1</b> — off-site. The local backup on the data disk is copy #2; the offsite via rclone is copy #3, which survives a fire/theft/failure of both disks. <span class='mut'>Two different offsite targets are recommended (e.g. S3 + SFTP at relatives).</span>",
                 "zh": "<b>3</b> 份数据副本 · <b>2</b> 种不同介质 · <b>1</b> — 存放在场所之外。数据盘上的本地备份是第2份副本；通过 rclone 的异地备份是第3份，能在火灾/失窃/两块盘同时损坏时幸存。<span class='mut'>建议至少两个不同的异地目标（例如 S3 + SFTP 放在亲戚处）。</span>",
                 "hi": "<b>3</b> डेटा कॉपियाँ · <b>2</b> अलग माध्यम · <b>1</b> — परिसर के बाहर। डेटा डिस्क पर लोकल बैकअप कॉपी #2 है; rclone से ऑफसाइट कॉपी #3 है, जो आग/चोरी/दोनों डिस्क के खराब होने पर बच जाती है। <span class='mut'>कम से कम दो अलग ऑफसाइट लक्ष्य रखें (जैसे S3 + SFTP रिश्तेदारों के पास)।</span>",
                 "es": "<b>3</b> copias de datos · <b>2</b> soportes distintos · <b>1</b> — fuera del recinto. La copia local en el disco de datos es la copia nº2; la externa vía rclone es la nº3, que sobrevive a incendio/robo/avería de ambos discos. <span class='mut'>Se recomienda mínimo dos destinos externos distintos (p. ej. S3 + SFTP en casa de familiares).</span>",
                 "fr": "<b>3</b> copies des données · <b>2</b> supports différents · <b>1</b> — hors des lieux. La sauvegarde locale sur le disque de données est la copie n°2 ; l'externe via rclone est la copie n°3, qui survit à un incendie/un vol/la défaillance des deux disques. <span class='mut'>Au minimum deux cibles externes distinctes sont conseillées (p. ex. S3 + SFTP chez des proches).</span>",
                 "ar": "<b>3</b> نسخ من البيانات · <b>2</b> وسائط مختلفة · <b>1</b> — خارج المبنى. النسخة المحلية على قرص البيانات هي النسخة رقم 2؛ والنسخة الخارجية عبر rclone هي رقم 3، التي تنجو من حريق/سرقة/تعطل القرصين. <span class='mut'>يُنصح بوجهتين خارجيتين مختلفتين على الأقل (مثل S3 + SFTP عند الأقارب).</span>",
                 "pt": "<b>3</b> cópias dos dados · <b>2</b> suportes diferentes · <b>1</b> — fora do local. O backup local no disco de dados é a cópia n.º2; a externa via rclone é a n.º3, que sobrevive a incêndio/roubo/avaria de ambos os discos. <span class='mut'>Recomendam-se no mínimo dois destinos externos diferentes (p. ex. S3 + SFTP em familiares).</span>",
                 "de": "<b>3</b> Kopien der Daten · <b>2</b> verschiedene Medien · <b>1</b> — außer Haus. Das lokale Backup auf der Datenplatte ist Kopie Nr. 2; das Offsite via rclone ist Kopie Nr. 3, die Brand/Diebstahl/Ausfall beider Platten übersteht. <span class='mut'>Mindestens zwei verschiedene Offsite-Ziele empfohlen (z. B. S3 + SFTP bei Verwandten).</span>",
                 "ja": "<b>3</b> つのデータコピー · <b>2</b> つの異なる媒体 · <b>1</b> — 建物の外に。データディスク上のローカルバックアップはコピー第2。rclone 経由のオフサイトは第3で、火災・盗難・両ディスクの故障を生き残ります。<span class='mut'>異なるオフサイト宛先を2つ以上推奨（例：S3 + SFTP を親類側に）。</span>"},
    "th_target": {"uk": "Ціль", "en": "Target",
                  "zh": "目标", "hi": "लक्ष्य",
                  "es": "Destino", "fr": "Cible",
                  "ar": "الوجهة", "pt": "Destino",
                  "de": "Ziel", "ja": "宛先"},
    "th_remote": {"uk": "Remote:шлях", "en": "Remote:path",
                  "zh": "Remote:路径", "hi": "रिमोट:पथ",
                  "es": "Remote:ruta", "fr": "Remote:chemin",
                  "ar": "remote:مسار", "pt": "Remote:caminho",
                  "de": "Remote:Pfad", "ja": "remote:パス"},
    "th_status": {"uk": "Статус / останній бекап", "en": "Status / last backup",
                  "zh": "状态 / 上次备份", "hi": "स्थिति / अंतिम बैकअप",
                  "es": "Estado / última copia", "fr": "Statut / dernière sauvegarde",
                  "ar": "الحالة / آخر نسخة", "pt": "Estado / último backup",
                  "de": "Status / letztes Backup", "ja": "状態 / 最終バックアップ"},
    "th_size": {"uk": "Розмір", "en": "Size",
                "zh": "大小", "hi": "आकार",
                "es": "Tamaño", "fr": "Taille",
                "ar": "الحجم", "pt": "Tamanho",
                "de": "Größe", "ja": "サイズ"},
    "n_files": {"uk": "{n} файлів", "en": "{n} files",
                "zh": "{n} 个文件", "hi": "{n} फ़ाइलें",
                "es": "{n} archivos", "fr": "{n} fichiers",
                "ar": "{n} ملفات", "pt": "{n} ficheiros",
                "de": "{n} Dateien", "ja": "{n} ファイル"},
    "btn_backup": {"uk": "Бекап", "en": "Backup",
                   "zh": "备份", "hi": "बैकअप",
                   "es": "Copia", "fr": "Sauvegarde",
                   "ar": "نسخ احتياطي", "pt": "Backup",
                   "de": "Backup", "ja": "バックアップ"},
    "btn_test": {"uk": "Зв'язок", "en": "Connection",
                 "zh": "连接测试", "hi": "कनेक्शन",
                 "es": "Conexión", "fr": "Connexion",
                 "ar": "الاتصال", "pt": "Ligação",
                 "de": "Verbindung", "ja": "接続テスト"},
    "btn_enable": {"uk": "Увімкнути", "en": "Enable",
                   "zh": "启用", "hi": "सक्रिय करें",
                   "es": "Activar", "fr": "Activer",
                   "ar": "تفعيل", "pt": "Ativar",
                   "de": "Aktivieren", "ja": "有効化"},
    "btn_disable": {"uk": "Вимкнути", "en": "Disable",
                    "zh": "停用", "hi": "अक्षम करें",
                    "es": "Desactivar", "fr": "Désactiver",
                    "ar": "تعطيل", "pt": "Desativar",
                    "de": "Deaktivieren", "ja": "無効化"},
    "tip_del": {"uk": "Видалити ціль (дані на remote не чіпаються)", "en": "Delete target (data on the remote is not touched)",
                "zh": "删除目标（远程上的数据不动）", "hi": "लक्ष्य हटाएँ (रिमोट पर डेटा नहीं छेड़ा जाता)",
                "es": "Eliminar destino (los datos del remoto no se tocan)", "fr": "Supprimer la cible (les données sur le remote ne sont pas touchées)",
                "ar": "حذف الوجهة (البيانات على الجهاز البعيد لا تُمس)", "pt": "Eliminar destino (os dados no remoto não são tocados)",
                "de": "Ziel löschen (Daten auf dem Remote bleiben unberührt)", "ja": "宛先を削除（リモートのデータには触れません）"},
    "empty_targets": {"uk": "Цілей ще немає — додайте першу нижче (команда rclone config create — в SSH).",
                      "en": "No targets yet — add the first one below (the rclone config create command goes in SSH).",
                      "zh": "还没有目标——在下方添加第一个（rclone config create 命令在 SSH 中执行）。",
                      "hi": "अभी कोई लक्ष्य नहीं — नीचे पहला जोड़ें (rclone config create कमांड SSH में)।",
                      "es": "Aún no hay destinos — añada el primero abajo (el comando rclone config create va por SSH).",
                      "fr": "Pas encore de cibles — ajoutez la première ci-dessous (la commande rclone config create se fait en SSH).",
                      "ar": "لا توجد وجهات بعد — أضف الأولى أدناه (أمر rclone config create يُنفذ في SSH).",
                      "pt": "Ainda não há destinos — adicione o primeiro abaixo (o comando rclone config create é via SSH).",
                      "de": "Noch keine Ziele — unten die erste hinzufügen (der Befehl rclone config create läuft in SSH).",
                      "ja": "宛先はまだありません — 下で最初のものを追加してください（rclone config create コマンドは SSH で）。"},
    "sched_every": {"uk": "кожні {h} год", "en": "every {h} h",
                    "zh": "每 {h} 小时", "hi": "हर {h} घंटे",
                    "es": "cada {h} h", "fr": "toutes les {h} h",
                    "ar": "كل {h} ساعة", "pt": "cada {h} h",
                    "de": "alle {h} Std.", "ja": "{h} 時間ごと"},
    "sched_off": {"uk": "вимкнено (0 год)", "en": "disabled (0 h)",
                  "zh": "已停用（0 小时）", "hi": "बंद (0 घंटे)",
                  "es": "desactivado (0 h)", "fr": "désactivé (0 h)",
                  "ar": "معطل (0 ساعة)", "pt": "desativado (0 h)",
                  "de": "deaktiviert (0 Std.)", "ja": "無効（0 時間）"},
    "sched_note": {"uk": "Расписание: <b>{sched}</b> · retain: <b>{n} версій</b> (_versions/&lt;timestamp&gt; на remote, старі файли не видаляються).",
                   "en": "Schedule: <b>{sched}</b> · retain: <b>{n} versions</b> (_versions/&lt;timestamp&gt; on the remote, old files are not deleted).",
                   "zh": "计划：<b>{sched}</b> · retain：<b>{n} 个版本</b>（远程上的 _versions/&lt;timestamp&gt;，旧文件不删除）。",
                   "hi": "शेड्यूल: <b>{sched}</b> · retain: <b>{n} संस्करण</b> (रिमोट पर _versions/&lt;timestamp&gt;, पुरानी फ़ाइलें नहीं हटतीं)।",
                   "es": "Programación: <b>{sched}</b> · retain: <b>{n} versiones</b> (_versions/&lt;timestamp&gt; en el remoto, los archivos antiguos no se borran).",
                   "fr": "Planification : <b>{sched}</b> · retain : <b>{n} versions</b> (_versions/&lt;timestamp&gt; sur le remote, les anciens fichiers ne sont pas supprimés).",
                   "ar": "الجدولة: <b>{sched}</b> · retain: <b>{n} إصدارات</b> (_versions/&lt;timestamp&gt; على الجهاز البعيد، الملفات القديمة لا تُحذف).",
                   "pt": "Agendamento: <b>{sched}</b> · retain: <b>{n} versões</b> (_versions/&lt;timestamp&gt; no remoto, os ficheiros antigos não são eliminados).",
                   "de": "Zeitplan: <b>{sched}</b> · retain: <b>{n} Versionen</b> (_versions/&lt;timestamp&gt; auf dem Remote, alte Dateien werden nicht gelöscht).",
                   "ja": "スケジュール: <b>{sched}</b> · retain: <b>{n} バージョン</b>（リモートの _versions/&lt;timestamp&gt;、古いファイルは削除されません）。"},
    "empty_runs": {"uk": "Запусків ще не було.", "en": "No runs yet.",
                   "zh": "还没有运行记录。", "hi": "अभी कोई रन नहीं।",
                   "es": "Aún no ha habido ejecuciones.", "fr": "Aucune exécution pour l'instant.",
                   "ar": "لم تكن هناك تشغيلات بعد.", "pt": "Ainda não houve execuções.",
                   "de": "Noch keine Läufe.", "ja": "まだ実行されていません。"},
    "th_time": {"uk": "Час", "en": "Time",
                "zh": "时间", "hi": "समय",
                "es": "Hora", "fr": "Heure",
                "ar": "الوقت", "pt": "Hora",
                "de": "Zeit", "ja": "時刻"},
    "th_result": {"uk": "Результат", "en": "Result",
                  "zh": "结果", "hi": "परिणाम",
                  "es": "Resultado", "fr": "Résultat",
                  "ar": "النتيجة", "pt": "Resultado",
                  "de": "Ergebnis", "ja": "結果"},
    "th_files": {"uk": "Файлів", "en": "Files",
                 "zh": "文件数", "hi": "फ़ाइलें",
                 "es": "Archivos", "fr": "Fichiers",
                 "ar": "الملفات", "pt": "Ficheiros",
                 "de": "Dateien", "ja": "ファイル数"},
    "th_volume": {"uk": "Об'єм", "en": "Volume",
                  "zh": "容量", "hi": "मात्रा",
                  "es": "Volumen", "fr": "Volume",
                  "ar": "الحجم", "pt": "Volume",
                  "de": "Volumen", "ja": "容量"},
    "sum_note": {"uk": "Сумарний об'єм успішних запусків за 30 днів: <b>{v}</b>.", "en": "Total volume of successful runs over 30 days: <b>{v}</b>.",
                 "zh": "30 天内成功运行的总量：<b>{v}</b>。", "hi": "30 दिनों में सफल रनों का कुल आकार: <b>{v}</b>।",
                 "es": "Volumen total de ejecuciones exitosas en 30 días: <b>{v}</b>.", "fr": "Volume total des exécutions réussies sur 30 jours : <b>{v}</b>.",
                 "ar": "إجمالي حجم التشغيلات الناجحة خلال 30 يومًا: <b>{v}</b>.", "pt": "Volume total das execuções bem-sucedidas em 30 dias: <b>{v}</b>.",
                 "de": "Gesamtvolumen erfolgreicher Läufe in 30 Tagen: <b>{v}</b>.", "ja": "30日間の成功実行の合計容量: <b>{v}</b>。"},
    "hint_s3": {"uk": "Замініть mys3 на своє ім'я remote. Для Wasabi / Backblaze B2 (S3-сумісних) / Minio вкажіть їхній endpoint і region за потреби. Потім у формі нижче: тип s3, ім'я remote і шлях виду <code>mys3:bucket/localhub</code>.",
                "en": "Replace mys3 with your own remote name. For Wasabi / Backblaze B2 (S3-compatible) / Minio specify their endpoint and region as needed. Then in the form below: type s3, the remote name and a path like <code>mys3:bucket/localhub</code>.",
                "zh": "将 mys3 换成你自己的 remote 名称。Wasabi / Backblaze B2（S3 兼容）/ Minio 请按需填写它们的 endpoint 和 region。然后在下方表单：类型 s3，remote 名称和形如 <code>mys3:bucket/localhub</code> 的路径。",
                "hi": "mys3 को अपने remote नाम से बदलें। Wasabi / Backblaze B2 (S3-संगत) / Minio के लिए ज़रूरत भर उनका endpoint और region दर्ज करें। फिर नीचे फ़ॉर्म में: प्रकार s3, remote नाम और <code>mys3:bucket/localhub</code> जैसा पथ।",
                "es": "Sustituya mys3 por su propio nombre de remote. Para Wasabi / Backblaze B2 (compatibles con S3) / Minio indique su endpoint y region según convenga. Luego, en el formulario de abajo: tipo s3, nombre del remote y una ruta como <code>mys3:bucket/localhub</code>.",
                "fr": "Remplacez mys3 par votre propre nom de remote. Pour Wasabi / Backblaze B2 (compatibles S3) / Minio, indiquez leur endpoint et region au besoin. Puis dans le formulaire ci-dessous : type s3, nom du remote et un chemin comme <code>mys3:bucket/localhub</code>.",
                "ar": "استبدل mys3 باسم الـ remote الخاص بك. لـ Wasabi / Backblaze B2 (المتوافقة مع S3) / Minio حدد endpoint وregion حسب الحاجة. ثم في النموذج أدناه: النوع s3، واسم الـ remote، ومسار مثل <code>mys3:bucket/localhub</code>.",
                "pt": "Substitua mys3 pelo seu próprio nome de remote. Para Wasabi / Backblaze B2 (compatíveis com S3) / Minio indique o endpoint e region deles conforme necessário. Depois, no formulário abaixo: tipo s3, nome do remote e um caminho como <code>mys3:bucket/localhub</code>.",
                "de": "mys3 durch Ihren eigenen Remote-Namen ersetzen. Für Wasabi / Backblaze B2 (S3-kompatibel) / Minio ggf. deren endpoint und region angeben. Dann im Formular unten: Typ s3, Remote-Name und ein Pfad wie <code>mys3:bucket/localhub</code>.",
                "ja": "mys3 は自分の remote 名に置き換えてください。Wasabi / Backblaze B2（S3互換）/ Minio では必要に応じて endpoint と region を指定します。その後、下のフォームで：タイプ s3、remote 名、<code>mys3:bucket/localhub</code> 形式のパス。"},
    "hint_webdav": {"uk": "pass має бути «захищений» через rclone obscure — у відкритому вигляді config не приймає. У формі нижче: тип webdav, шлях виду <code>mydav:localhub</code> (шлях на сервері WebDAV).",
                    "en": "pass must be «protected» via rclone obscure — config doesn't accept it in plain form. In the form below: type webdav, a path like <code>mydav:localhub</code> (the path on the WebDAV server).",
                    "zh": "pass 必须经 rclone obscure「加密」——config 不接受明文。在下方表单中：类型 webdav，路径形如 <code>mydav:localhub</code>（WebDAV 服务器上的路径）。",
                    "hi": "pass को rclone obscure से «सुरक्षित» होना चाहिए — config सादा रूप स्वीकार नहीं करता। नीचे फ़ॉर्म में: प्रकार webdav, पथ <code>mydav:localhub</code> जैसा (WebDAV सर्वर पर पथ)।",
                    "es": "pass debe estar «protegido» con rclone obscure — config no lo acepta en claro. En el formulario de abajo: tipo webdav, una ruta como <code>mydav:localhub</code> (la ruta en el servidor WebDAV).",
                    "fr": "pass doit être « protégé » via rclone obscure — config n'accepte pas la forme en clair. Dans le formulaire ci-dessous : type webdav, un chemin comme <code>mydav:localhub</code> (le chemin sur le serveur WebDAV).",
                    "ar": "يجب أن يكون pass «محميًا» عبر rclone obscure — config لا يقبل الصريح. في النموذج أدناه: النوع webdav، ومسار مثل <code>mydav:localhub</code> (المسار على خادم WebDAV).",
                    "pt": "O pass tem de estar «protegido» via rclone obscure — o config não aceita em claro. No formulário abaixo: tipo webdav, um caminho como <code>mydav:localhub</code> (o caminho no servidor WebDAV).",
                    "de": "pass muss über rclone obscure „geschützt“ sein — config nimmt Klartext nicht an. Im Formular unten: Typ webdav, ein Pfad wie <code>mydav:localhub</code> (der Pfad auf dem WebDAV-Server).",
                    "ja": "pass は rclone obscure で「保護」する必要があります — config は平文を受け付けません。下のフォームで：タイプ webdav、<code>mydav:localhub</code> 形式のパス（WebDAV サーバー上のパス）。"},
    "hint_sftp": {"uk": "Краще через SSH-ключ (він уже є на цьому сервері — сторінка «SSH-ключі»). Замість key_file можна pass=$(rclone obscure 'пароль'). У формі нижче: тип sftp, шлях виду <code>mysftp:/mnt/backup/localhub</code>.",
                  "en": "Better via an SSH key (it already exists on this server — the «SSH keys» page). Instead of key_file you can use pass=$(rclone obscure 'password'). In the form below: type sftp, a path like <code>mysftp:/mnt/backup/localhub</code>.",
                  "zh": "最好用 SSH 密钥（本服务器上已有——见「SSH 密钥」页面）。也可用 pass=$(rclone obscure '密码') 代替 key_file。在下方表单中：类型 sftp，路径形如 <code>mysftp:/mnt/backup/localhub</code>。",
                  "hi": "SSH कुंजी से बेहतर (वह इस सर्वर पर पहले से है — «SSH कुंजियाँ» पेज)। key_file की जगह pass=$(rclone obscure 'पासवर्ड') भी चल सकता है। नीचे फ़ॉर्म में: प्रकार sftp, पथ <code>mysftp:/mnt/backup/localhub</code> जैसा।",
                  "es": "Mejor con clave SSH (ya existe en este servidor — página «Claves SSH»). En lugar de key_file puede usarse pass=$(rclone obscure 'contraseña'). En el formulario de abajo: tipo sftp, una ruta como <code>mysftp:/mnt/backup/localhub</code>.",
                  "fr": "Mieux via une clé SSH (elle existe déjà sur ce serveur — page « Clés SSH »). À la place de key_file, on peut utiliser pass=$(rclone obscure 'mot de passe'). Dans le formulaire ci-dessous : type sftp, un chemin comme <code>mysftp:/mnt/backup/localhub</code>.",
                  "ar": "الأفضل عبر مفتاح SSH (موجود أصلًا على هذا الخادم — صفحة «مفاتيح SSH»). بدل key_file يمكن pass=$(rclone obscure 'كلمة المرور'). في النموذج أدناه: النوع sftp، ومسار مثل <code>mysftp:/mnt/backup/localhub</code>.",
                  "pt": "Melhor via chave SSH (já existe neste servidor — página «Chaves SSH»). Em vez de key_file pode usar-se pass=$(rclone obscure 'palavra-passe'). No formulário abaixo: tipo sftp, um caminho como <code>mysftp:/mnt/backup/localhub</code>.",
                  "de": "Besser über einen SSH-Key (auf diesem Server vorhanden — Seite «SSH-Schlüssel»). Statt key_file geht auch pass=$(rclone obscure 'Passwort'). Im Formular unten: Typ sftp, ein Pfad wie <code>mysftp:/mnt/backup/localhub</code>.",
                  "ja": "SSH キー推奨（このサーバーに既にあります — 「SSH キー」ページ）。key_file の代わりに pass=$(rclone obscure 'パスワード') も使えます。下のフォームで：タイプ sftp、<code>mysftp:/mnt/backup/localhub</code> 形式のパス。"},
    "hint_local_dir": {"uk": "Команда не потрібна: вкажіть локальний шлях у формі нижче (наприклад /mnt/usb/backup — диск має бути змонтований і записуваний).",
                       "en": "No command needed: enter a local path in the form below (e.g. /mnt/usb/backup — the disk must be mounted and writable).",
                       "zh": "无需命令：在下方表单中填写本地路径（例如 /mnt/usb/backup —— 磁盘须已挂载且可写）。",
                       "hi": "कमांड की ज़रूरत नहीं: नीचे फ़ॉर्म में स्थानीय पथ दर्ज करें (जैसे /mnt/usb/backup — डिस्क माउंट और राइटेबल होनी चाहिए)।",
                       "es": "No hace falta comando: indique una ruta local en el formulario de abajo (p. ej. /mnt/usb/backup — el disco debe estar montado y ser escribible).",
                       "fr": "Pas de commande nécessaire : indiquez un chemin local dans le formulaire ci-dessous (p. ex. /mnt/usb/backup — le disque doit être monté et inscriptible).",
                       "ar": "لا حاجة لأمر: أدخل مسارًا محليًا في النموذج أدناه (مثل /mnt/usb/backup — يجب أن يكون القرص مركّبًا وقابلًا للكتابة).",
                       "pt": "Comando desnecessário: indique um caminho local no formulário abaixo (p. ex. /mnt/usb/backup — o disco tem de estar montado e gravável).",
                       "de": "Kein Befehl nötig: unten im Formular einen lokalen Pfad angeben (z. B. /mnt/usb/backup — die Platte muss eingebunden und beschreibbar sein).",
                       "ja": "コマンド不要：下のフォームにローカルパスを入力してください（例：/mnt/usb/backup — ディスクはマウント済みで書き込み可能であること）。"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

TARGETS_FILE = DATA / "offsite_targets.json"
SETTINGS_FILE = DATA / "offsite_settings.json"
LOG_FILE = DATA / "offsite_log.jsonl"
LOG_CAP = 3000
TYPES = ("s3", "webdav", "sftp", "local_dir")
DEFAULT_HOURS = 24
DEFAULT_RETAIN = 3
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
PATH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/@ +-]{0,200}$")
LOCAL_RE = re.compile(r"^/[\w .:/@+-]{1,200}$")
# Windows-локальні шляхи виду D:\backup — приймаються лише не на Linux
WIN_LOCAL_RE = re.compile(r"^[A-Za-z]:[\\/][\w .:\\/@+-]{0,200}$")
_lock = threading.Lock()
_running = set()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- зберігання ----------
def _load_settings() -> dict:
    try:
        s = json.loads(read_json_compat(SETTINGS_FILE))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        s = {}
    if not isinstance(s, dict):
        s = {}
    try:
        hours = int(s.get("schedule_hours", DEFAULT_HOURS))
    except (TypeError, ValueError):
        hours = DEFAULT_HOURS
    if not 0 <= hours <= 720:
        hours = DEFAULT_HOURS
    try:
        retain = int(s.get("retain_versions", DEFAULT_RETAIN))
    except (TypeError, ValueError):
        retain = DEFAULT_RETAIN
    if not 0 <= retain <= 10:
        retain = DEFAULT_RETAIN
    return {"schedule_hours": hours, "retain_versions": retain}


def _save_settings(s: dict) -> bool:
    try:
        SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except OSError:
        return False


def _load_targets() -> list:
    try:
        d = json.loads(read_json_compat(TARGETS_FILE))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        d = {}
    targets = d.get("targets")
    if not isinstance(targets, list):
        targets = []
    for t in targets:
        if not isinstance(t, dict):
            continue
        t.setdefault("id", secrets.token_hex(4))
        t.setdefault("name", "")
        t.setdefault("type", "local_dir")
        t.setdefault("remote_path", "")
        t.setdefault("enabled", False)
        t.setdefault("last_run", 0)
        t.setdefault("last_status", "never")
        t.setdefault("last_files", 0)
        t.setdefault("last_bytes", 0)
    return [t for t in targets if isinstance(t, dict)]


def _save_targets(lst: list) -> bool:
    try:
        TARGETS_FILE.write_text(json.dumps({"targets": lst}, ensure_ascii=False, indent=1),
                                encoding="utf-8")
        return True
    except OSError:
        return False


def _read_log() -> list:
    entries = []
    try:
        for ln in LOG_FILE.read_text().splitlines():
            try:
                entries.append(json.loads(ln))
            except json.JSONDecodeError:
                continue
    except OSError:
        pass
    return entries


def _log(entry: dict):
    with _lock:
        try:
            with LOG_FILE.open("a") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            lines = LOG_FILE.read_text().splitlines()
            if len(lines) > LOG_CAP:
                LOG_FILE.write_text("\n".join(lines[-LOG_CAP:]) + "\n")
        except OSError:
            pass


# ---------- rclone ----------
def rclone_version() -> str:
    if not shutil.which("rclone"):
        return ""
    out = run_cmd(["rclone", "version"], 10)
    return out.splitlines()[0].strip() if out else ""


def _rclone_ok() -> bool:
    return bool(shutil.which("rclone"))


def _test_conn(t: dict):
    """rclone lsl <remote:path> --max-depth 1 -> (ok, err)."""
    if not _rclone_ok():
        # гейт: без інструменту сторінка/дія показують повідомлення, а не падають
        return False, "інструмент не знайдено на сервері (rclone)"
    rp = str(t.get("remote_path", "")).strip().rstrip("/")
    try:
        r = subprocess.run(["rclone", "lsl", rp, "--max-depth", "1"],
                           capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return False, "timeout 30 c"
    except Exception as ex:
        return False, str(ex)[:200]
    if r.returncode != 0:
        return False, ((r.stderr or "").strip() or f"rc={r.returncode}")[:200]
    return True, ""


def _rclone_size(dst: str):
    """rclone size --json -> (count, bytes)."""
    try:
        r = subprocess.run(["rclone", "size", dst, "--json"],
                           capture_output=True, text=True, timeout=120)
        d = json.loads(r.stdout or "{}")
        return int(d.get("count", 0)), int(d.get("bytes", 0))
    except Exception:
        return 0, 0


def _run_target(t: dict, manual: bool):
    """rclone sync локальний_бекап -> remote:path [--backup-dir remote:_versions/<ts>]."""
    if t["id"] in _running:
        return False, "уже виконується", 0, 0
    _running.add(t["id"])
    try:
        if not _rclone_ok():
            ok, err, n, b = False, "інструмент не знайдено на сервері (rclone)", 0, 0
        else:
            src = str(_backup_dir())
            rp = str(t.get("remote_path", "")).strip().rstrip("/")
            if not rp:
                ok, err, n, b = False, "порожній remote_path", 0, 0
            else:
                s = _load_settings()
                cmd = ["rclone", "sync", src, rp]
                if s["retain_versions"] > 0:
                    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
                    cmd += ["--backup-dir", f"{rp}/_versions/{ts}"]
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
                    if r.returncode != 0:
                        ok, err = False, ((r.stderr or "").strip() or f"rc={r.returncode}")[:300]
                    else:
                        ok, err = True, ""
                    n, b = _rclone_size(rp)
                except subprocess.TimeoutExpired:
                    ok, err, n, b = False, "timeout 3600 c", 0, 0
                except Exception as ex:
                    ok, err, n, b = False, str(ex)[:300], 0, 0
        with _lock:
            targets = _load_targets()
            for x in targets:
                if x["id"] == t["id"]:
                    x["last_run"] = time.time()
                    x["last_status"] = "ok" if ok else "fail"
                    x["last_files"] = n
                    x["last_bytes"] = b
            _save_targets(targets)
        _log({"t": _now(), "target": t["name"] or t["id"], "ok": ok,
              "files": n, "bytes": b, "err": err})
        audit("offsite_run" if manual else "offsite_schedule_run",
              f"{t['name'] or t['id']}: {'ok' if ok else 'fail: ' + err[:80]}")
        return ok, err, n, b
    finally:
        _running.discard(t["id"])


# ---------- расписание (daemon-thread) ----------
def _check_schedule():
    s = _load_settings()
    if s["schedule_hours"] <= 0 or not _rclone_ok():
        return
    now = time.time()
    for t in _load_targets():
        if not t.get("enabled"):
            continue
        if now - (t.get("last_run") or 0) >= s["schedule_hours"] * 3600:
            _run_target(t, manual=False)


def _scheduler_loop():
    while True:
        time.sleep(3600)
        try:
            _check_schedule()
        except Exception:
            pass


if not globals().get("_sched_started"):
    _sched_started = True
    try:
        threading.Thread(target=_scheduler_loop, daemon=True, name="lh-offsite").start()
    except Exception:
        pass


# ---------- сторінка ----------
def _badge(status: str) -> str:
    if status == "ok":
        return "<span class='badge ok'>ok</span>"
    if status == "fail":
        return "<span class='badge bad'>fail</span>"
    return "<span class='badge'>never</span>"


def _ts_fmt(ts) -> str:
    if not ts:
        return "—"
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"


def _fmt_when_left(iso: str) -> str:
    try:
        t = datetime.fromisoformat(iso).timestamp()
        return _ts_fmt(t)
    except Exception:
        return "—"


RCLONE_CMDS = {
    "s3": ("rclone config create mys3 s3 provider=AWS access_key_id=ВАШ_КЛЮЧ \\\n"
           "  secret_access_key=ВАШ_СЕКРЕТ endpoint=https://s3.<регіон>.amazonaws.com",
           "offsite.hint_s3"),
    "webdav": ("rclone obscure 'ВАШ_ПАРОЛЬ'   # спочатку — дає рядок для pass\n\n"
               "rclone config create mydav webdav url=https://example.com/remote.php/dav/files/КОРИСТУВАЧ \\\n"
               "  vendor=other user=КОРИСТУВАЧ pass=РЯДОК_ВІД_OBSCURE",
               "offsite.hint_webdav"),
    "sftp": ("rclone config create mysftp sftp host=NAS.local user=user port=22 \\\n"
             "  key_file=~/.ssh/id_ed25519",
             "offsite.hint_sftp"),
    "local_dir": ("", "offsite.hint_local_dir"),
}


def _targets_table(targets: list, s: dict) -> str:
    rows = ""
    for t in targets:
        st = t.get("last_status", "never")
        rows += (
            f"<tr><td><b>{e(t.get('name') or t['id'])}</b><br>"
            f"<span class='mut' style='font-size:11.5px'>{e(t['type'])}</span></td>"
            f"<td class='mut' style='font-size:12px'>{e(t.get('remote_path', ''))}</td>"
            f"<td>{_badge(st)}<br><span class='mut' style='font-size:11.5px'>{_ts_fmt(t.get('last_run'))}</span></td>"
            f"<td>{fmt_size(t.get('last_bytes') or 0)}<br>"
            f"<span class='mut' style='font-size:11.5px'>{_i18n.tr('offsite.n_files').format(n=t.get('last_files') or 0)}</span></td>"
            f"<td><form class='inline' method='post' action='/offsite/run'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button {'disabled' if not t.get('enabled') else ''}>{e(_i18n.tr('offsite.btn_backup'))}</button></form> "
            f"<form class='inline' method='post' action='/offsite/test'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button class='gray'>{e(_i18n.tr('offsite.btn_test'))}</button></form> "
            f"<form class='inline' method='post' action='/offsite/toggle'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button class='gray'>{e(_i18n.tr('offsite.btn_disable') if t.get('enabled') else _i18n.tr('offsite.btn_enable'))}</button></form> "
            f"<form class='inline' method='post' action='/offsite/del'>"
            f"<input type='hidden' name='id' value='{e(t['id'])}'>"
            f"<button class='danger' data-tip='{e(_i18n.tr('offsite.tip_del'))}'>{e(_i18n.tr('ui.delete'))}</button></form></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='5' class='mut'>{e(_i18n.tr('offsite.empty_targets'))}</td></tr>"
    sched = (_i18n.tr('offsite.sched_every').format(h=s["schedule_hours"]) if s["schedule_hours"] > 0
             else _i18n.tr('offsite.sched_off'))
    return (f"<table><tr><th>{e(_i18n.tr('offsite.th_target'))}</th><th>{e(_i18n.tr('offsite.th_remote'))}</th>"
            f"<th>{e(_i18n.tr('offsite.th_status'))}</th>"
            f"<th>{e(_i18n.tr('offsite.th_size'))}</th><th></th></tr>{rows}</table>"
            f"<div class='top-note'>" + _i18n.tr('offsite.sched_note').format(sched=e(sched), n=s['retain_versions']) + "</div>")


def _stats_tables(entries: list) -> str:
    recent = list(reversed(entries[-15:]))
    rows = ""
    for x in recent:
        badge = "<span class='ok'>ok</span>" if x.get('ok') else "<span class='err'>fail</span>"
        rows += (f"<tr><td>{e(_fmt_when_left(x.get('t', '')))}</td>"
                 f"<td>{e(str(x.get('target', '')))}</td>"
                 f"<td>{badge}"
                 f"{(' — ' + e(str(x.get('err', ''))[:120])) if x.get('err') and not x.get('ok') else ''}</td>"
                 f"<td>{x.get('files', 0)}</td><td>{fmt_size(x.get('bytes', 0) or 0)}</td></tr>")
    if not rows:
        rows = f"<tr><td colspan='5' class='mut'>{e(_i18n.tr('offsite.empty_runs'))}</td></tr>"
    cutoff = time.time() - 30 * 86400
    total = 0
    for x in entries:
        if not x.get("ok"):
            continue
        try:
            if datetime.fromisoformat(x.get("t", "")).timestamp() >= cutoff:
                total += int(x.get("bytes", 0) or 0)
        except (TypeError, ValueError):
            continue
    return (f"<table><tr><th>{e(_i18n.tr('offsite.th_time'))}</th><th>{e(_i18n.tr('offsite.th_target'))}</th>"
            f"<th>{e(_i18n.tr('offsite.th_result'))}</th><th>{e(_i18n.tr('offsite.th_files'))}</th>"
            f"<th>{e(_i18n.tr('offsite.th_volume'))}</th></tr>{rows}</table>"
            f"<div class='top-note'>" + _i18n.tr('offsite.sum_note').format(v=fmt_size(total)) + "</div>")


@router.get("/offsite", response_class=HTMLResponse)
def offsite_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    s = _load_settings()
    targets = _load_targets()
    entries = _read_log()
    ver = rclone_version()
    q = req.url.query
    note = ""
    if "ok=1" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('offsite.note_sent'))}</div>"
    elif "err=run" in q:
        note = f"<p class='err'>{e(_i18n.tr('offsite.note_err_run'))}</p>"
    elif "test_ok" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('offsite.note_test_ok'))}</div>"
    elif "test_fail" in q:
        note = f"<p class='err'>{e(_i18n.tr('offsite.note_test_fail'))}</p>"
    elif "add=1" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('offsite.note_add'))}</div>"
    elif "set=1" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('offsite.note_set'))}</div>"
    elif "err=val" in q:
        note = f"<p class='err'>{e(_i18n.tr('offsite.note_err_val'))}</p>"
    elif "err=nf" in q:
        note = f"<p class='err'>{e(_i18n.tr('offsite.note_err_nf'))}</p>"

    if not ver:
        install_hint = ("sudo apt install rclone\n"
                        "# або новіша версія:\n"
                        "curl https://rclone.org/install.sh | sudo bash"
                        if IS_LINUX else
                        "# Завантаж rclone для своєї ОС:\nhttps://rclone.org/install/  -> додати у PATH")
        top = ("<div class='top-note' style='border-color:#7e2b2b;background:#241417'>"
               + _i18n.tr('offsite.no_tool').format(cmds=e(install_hint)) + "</div>")
    else:
        top = "<div class='top-note'>" + _i18n.tr('offsite.ok_note').format(ver=e(ver)) + "</div>"

    en = [t for t in targets if t.get("enabled")]
    last_any = max((t.get("last_run") or 0) for t in targets) if targets else 0
    cards = (
        f"<div class='row'>"
        f"<div class='card stat'><div class='v'>{len(en)}/{len(targets)}</div><div class='l'>{e(_i18n.tr('offsite.stat_enabled'))}</div></div>"
        f"<div class='card stat'><div class='v'>{_ts_fmt(last_any)}</div><div class='l'>{e(_i18n.tr('offsite.stat_last'))}</div></div>"
        f"<div class='card stat'><div class='v'>{_i18n.tr('offsite.val_hours').format(n=s['schedule_hours'])}</div><div class='l'>{e(_i18n.tr('offsite.stat_interval'))}</div></div>"
        f"<div class='card stat'><div class='v'>{s['retain_versions']}</div><div class='l'>{e(_i18n.tr('offsite.stat_retain'))}</div></div></div>")

    cmd_blocks = ""
    for i, (tp, (cmd, hint_key)) in enumerate(RCLONE_CMDS.items()):
        cmd_blocks += (f"<div id='cmd_{tp}' style='display:{'block' if i == 0 else 'none'}'>"
                       f"{('<pre>' + e(cmd) + '</pre>') if cmd else ''}"
                       f"<p class='mut' style='font-size:12.5px'>{_i18n.tr(hint_key)}</p></div>")

    body = (head(e(_i18n.tr("nav.offsite")), e(_i18n.tr("offsite.sub")))
            + note + top + cards
            + f"<h2>{e(_i18n.tr('offsite.h2_targets'))}</h2><div class='card'>" + _targets_table(targets, s)
            + "<br><form class='inline' method='post' action='/offsite/run'>"
              f"<button>{e(_i18n.tr('offsite.btn_backup_now'))}</button></form></div>"
            + f"<h2>{e(_i18n.tr('offsite.add_target'))}</h2><div class='card'>"
              f"<p class='mut'>{e(_i18n.tr('offsite.add_hint'))}</p>"
              "<form method='post' action='/offsite/add'>"
              f"<div class='kv'><span>{e(_i18n.tr('offsite.lbl_type'))}</span><select name='type' id='t_type' onchange='selType()' style='min-width:220px'>"
              + "".join(f"<option value='{tp}'>{lbl}</option>" for tp, lbl in
                        (("s3", "S3"), ("webdav", "WebDAV"), ("sftp", "SFTP"),
                         ("local_dir", e(_i18n.tr('offsite.opt_local_dir')))))
              + "</select></div>"
              f"<div class='kv'><span>{e(_i18n.tr('offsite.lbl_name'))}</span>"
              f"<input name='name' placeholder='{e(_i18n.tr('offsite.ph_name'))}' style='width:280px'></div>"
              f"<div class='kv'><span>{e(_i18n.tr('offsite.lbl_path'))}</span>"
              f"<input name='remote_path' placeholder='{e(_i18n.tr('offsite.ph_path'))}' style='width:380px'></div>"
              f"<div class='kv'><span>{e(_i18n.tr('offsite.lbl_enabled'))}</span><input type='checkbox' name='enabled' value='on' checked></div><br>"
              f"<button>{e(_i18n.tr('offsite.add_target'))}</button></form>"
              f"<h2 style='margin-top:18px'>{e(_i18n.tr('offsite.h2_cmds'))}</h2>" + cmd_blocks + "</div>"
            + f"<h2>{e(_i18n.tr('offsite.h2_settings'))}</h2><div class='card'>"
              "<form method='post' action='/offsite/settings'>"
              f"<div class='kv'><span>{e(_i18n.tr('offsite.lbl_interval'))}</span>"
              f"<input name='schedule_hours' type='number' min='0' max='720' value='{s['schedule_hours']}' style='width:120px'></div>"
              f"<div class='kv'><span data-tip='{_i18n.tr('offsite.tip_retain')}'>"
              f"{e(_i18n.tr('offsite.lbl_retain'))}</span>"
              f"<input name='retain_versions' type='number' min='0' max='10' value='{s['retain_versions']}' style='width:120px'></div><br>"
              f"<button>{e(_i18n.tr('offsite.btn_save_settings'))}</button></form></div>"
            + f"<h2>{e(_i18n.tr('offsite.h2_runs'))}</h2><div class='card'>" + _stats_tables(entries) + "</div>"
            + f"<h2>{e(_i18n.tr('offsite.h2_321'))}</h2><div class='card'>"
              + _i18n.tr('offsite.rule_321') + "</div>")
    return page(_i18n.tr("nav.offsite"), body, "/offsite")


# ---------- дії ----------
def _find_target(tid: str):
    for t in _load_targets():
        if t.get("id") == tid:
            return t
    return None


@router.post("/offsite/add")
def offsite_add(req: Request, name: str = Form(""), ttype: str = Form(""),
                remote_path: str = Form(""), enabled: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = name.strip()
    rp = remote_path.strip()
    tp = ttype.strip()
    ok = False
    if tp in TYPES and NAME_RE.match(name):
        if tp == "local_dir":
            ok = bool(LOCAL_RE.match(rp)) or (not IS_LINUX and bool(WIN_LOCAL_RE.match(rp)))
        else:
            ok = bool(PATH_RE.match(rp)) and ":" in rp.split("/")[0]
    if not ok:
        audit("offsite_add_reject", f"{tp}: {name[:40]} / {rp[:60]}")
        return RedirectResponse("/offsite?err=val", 303)
    with _lock:
        targets = _load_targets()
        targets.append({"id": secrets.token_hex(4), "name": name, "type": tp,
                        "remote_path": rp, "enabled": enabled == "on",
                        "last_run": 0, "last_status": "never",
                        "last_files": 0, "last_bytes": 0})
        _save_targets(targets)
    audit("offsite_add", f"{tp}: {name} -> {rp[:80]}")
    return RedirectResponse("/offsite?add=1", 303)


@router.post("/offsite/toggle")
def offsite_toggle(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        targets = _load_targets()
        found = False
        for t in targets:
            if t["id"] == tid:
                t["enabled"] = not t.get("enabled")
                found = True
        _save_targets(targets)
    if not found:
        return RedirectResponse("/offsite?err=nf", 303)
    audit("offsite_toggle", tid)
    return RedirectResponse("/offsite", 303)


@router.post("/offsite/del")
def offsite_del(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        targets = _load_targets()
        rest = [t for t in targets if t["id"] != tid]
        _save_targets(rest)
    audit("offsite_del", tid if len(rest) < len(targets) else f"{tid}: не знайдено")
    return RedirectResponse("/offsite", 303)


@router.post("/offsite/test")
def offsite_test(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    t = _find_target(tid)
    if t is None:
        audit("offsite_test_reject", tid)
        return RedirectResponse("/offsite?err=nf", 303)
    ok, err = _test_conn(t)
    audit("offsite_test", f"{t['name'] or tid}: {'ok' if ok else 'fail: ' + err[:80]}")
    return RedirectResponse(f"/offsite?{'test_ok' if ok else 'test_fail'}", 303)


@router.post("/offsite/run")
def offsite_run(req: Request, tid: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not _rclone_ok():
        audit("offsite_run_reject", "rclone відсутній")
        return RedirectResponse("/offsite?err=run", 303)
    if tid:
        t = _find_target(tid)
        if t is None or not t.get("enabled"):
            audit("offsite_run_reject", tid)
            return RedirectResponse("/offsite?err=run", 303)
        _run_target(t, manual=True)
        return RedirectResponse("/offsite?ok=1", 303)
    ran = False
    for t in _load_targets():
        if t.get("enabled"):
            _run_target(t, manual=True)
            ran = True
    audit("offsite_run", "усі цілі" if ran else "немає увімкнених цілей")
    return RedirectResponse(f"/offsite?{'ok=1' if ran else 'err=run'}", 303)


@router.post("/offsite/settings")
def offsite_settings(req: Request, schedule_hours: str = Form(""),
                     retain_versions: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    try:
        hours = int(str(schedule_hours).strip())
    except (TypeError, ValueError):
        hours = -1
    try:
        retain = int(str(retain_versions).strip())
    except (TypeError, ValueError):
        retain = -1
    if not 0 <= hours <= 720 or not 0 <= retain <= 10:
        audit("offsite_settings_reject", f"hours={schedule_hours[:10]}, retain={retain_versions[:10]}")
        return RedirectResponse("/offsite?err=val", 303)
    s = _load_settings()
    s["schedule_hours"], s["retain_versions"] = hours, retain
    ok = _save_settings(s)
    audit("offsite_settings", f"hours={hours}, retain={retain}" + ("" if ok else " (fail)"))
    return RedirectResponse(f"/offsite?{'set=1' if ok else 'err=val'}", 303)
