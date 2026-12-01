#!/usr/bin/env python3
"""LocalHub v2 — резервні копії: tar.gz ~/localhub/data на диск даних, restore, cron."""
import json, os, re, shlex, shutil, subprocess, sys, tarfile, tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, HOME, IS_LINUX, IS_WINDOWS, audit, e, fmt_size, head,
                    page, read_json_compat, session_ok, set_ip)

# ---------- i18n: ключі модуля backup (реєстрація на рівні імпорту) ----------
# uk-значення — дослівні рядки сторінки /backup; nav.backup вже у спільному i18n.py.
# Навмисно НЕ мігрується (легітимні залишки для allowlist гейта): вбудований
# шаблон WORKER_SRC (зовнішній скрипт backup_worker.py для cron, не UI панелі).
_i18n.register("backup", {
    "sched_hourly": {"uk": "Щогодини (на початку години)", "en": "Hourly (at the top of the hour)",
                     "zh": "每小时（整点时）", "hi": "हर घंटे (घंटे की शुरुआत पर)",
                     "es": "Cada hora (al comienzo de la hora)", "fr": "Toutes les heures (au début de l'heure)",
                     "ar": "كل ساعة (في بداية الساعة)", "pt": "De hora em hora (no início da hora)",
                     "de": "Stündlich (zur vollen Stunde)", "ja": "毎時（毎時0分）"},
    "sched_daily": {"uk": "Щодня о 04:30", "en": "Daily at 04:30",
                    "zh": "每天 04:30", "hi": "रोज़ 04:30 बजे",
                    "es": "Todos los días a las 04:30", "fr": "Tous les jours à 04:30",
                    "ar": "يوميًا في 04:30", "pt": "Todos os dias às 04:30",
                    "de": "Täglich um 04:30", "ja": "毎日 04:30"},
    "sched_twice": {"uk": "Двічі на день (04:30 і 16:30)", "en": "Twice a day (04:30 and 16:30)",
                    "zh": "每天两次（04:30 和 16:30）", "hi": "दिन में दो बार (04:30 और 16:30)",
                    "es": "Dos veces al día (04:30 y 16:30)", "fr": "Deux fois par jour (04:30 et 16:30)",
                    "ar": "مرتان يوميًا (04:30 و16:30)", "pt": "Duas vezes ao dia (04:30 e 16:30)",
                    "de": "Zweimal täglich (04:30 und 16:30)", "ja": "1日2回（04:30 と 16:30）"},
    "sched_weekly": {"uk": "Щонеділі о 04:30", "en": "Sundays at 04:30",
                     "zh": "每周日 04:30", "hi": "रविवार को 04:30 बजे",
                     "es": "Los domingos a las 04:30", "fr": "Le dimanche à 04:30",
                     "ar": "الأحد في 04:30", "pt": "Aos domingos às 04:30",
                     "de": "Sonntags um 04:30", "ja": "日曜日 04:30"},
    "sched_monthly": {"uk": "Щомісяця, 1-го числа о 04:30", "en": "Monthly, on the 1st, at 04:30",
                      "zh": "每月 1 日 04:30", "hi": "हर महीने की 1 तारीख़ को 04:30 बजे",
                      "es": "Cada mes, el día 1, a las 04:30", "fr": "Chaque mois, le 1er, à 04:30",
                      "ar": "شهريًا في الأول من الشهر عند 04:30", "pt": "Todos os meses, no dia 1, às 04:30",
                      "de": "Monatlich am 1. um 04:30", "ja": "毎月1日の 04:30"},
    "flash_created": {"uk": "Бекап створено.", "en": "Backup created.",
                      "zh": "备份已创建。", "hi": "बैकअप बनाया गया।",
                      "es": "Copia de seguridad creada.", "fr": "Sauvegarde créée.",
                      "ar": "تم إنشاء النسخة الاحتياطية.", "pt": "Cópia de segurança criada.",
                      "de": "Backup erstellt.", "ja": "バックアップを作成しました。"},
    "flash_cron_on": {"uk": "Автобекап додано в crontab ({sched}).", "en": "Auto-backup added to crontab ({sched}).",
                      "zh": "自动备份已添加到 crontab（{sched}）。", "hi": "ऑटो-बैकअप crontab में जोड़ा गया ({sched})।",
                      "es": "Copia automática añadida a crontab ({sched}).", "fr": "Sauvegarde automatique ajoutée à crontab ({sched}).",
                      "ar": "تمت إضافة النسخ الاحتياطي التلقائي إلى crontab ({sched}).", "pt": "Cópia automática adicionada ao crontab ({sched}).",
                      "de": "Automatik-Backup zu crontab hinzugefügt ({sched}).", "ja": "自動バックアップを crontab に追加しました（{sched}）。"},
    "flash_cron_off": {"uk": "Автобекап прибрано з crontab.", "en": "Auto-backup removed from crontab.",
                       "zh": "已从 crontab 移除自动备份。", "hi": "ऑटो-बैकअप crontab से हटा दिया गया।",
                       "es": "Copia automática eliminada de crontab.", "fr": "Sauvegarde automatique retirée de crontab.",
                       "ar": "تمت إزالة النسخ الاحتياطي التلقائي من crontab.", "pt": "Cópia automática removida do crontab.",
                       "de": "Automatik-Backup aus crontab entfernt.", "ja": "自動バックアップを crontab から削除しました。"},
    "flash_set_ok": {"uk": "Налаштування автобекапу збережено.", "en": "Auto-backup settings saved.",
                     "zh": "自动备份设置已保存。", "hi": "ऑटो-बैकअप सेटिंग्स सहेज ली गईं।",
                     "es": "Ajustes de copia automática guardados.", "fr": "Paramètres de la sauvegarde automatique enregistrés.",
                     "ar": "تم حفظ إعدادات النسخ الاحتياطي التلقائي.", "pt": "Definições da cópia automática guardadas.",
                     "de": "Einstellungen des Automatik-Backups gespeichert.", "ja": "自動バックアップの設定を保存しました。"},
    "flash_restored_t": {"uk": "Відновлення виконано:", "en": "Restore completed:",
                         "zh": "恢复已完成：", "hi": "पुनर्स्थापना पूरी हुई:",
                         "es": "Restauración completada:", "fr": "Restauration terminée :",
                         "ar": "تمت الاستعادة:", "pt": "Restauro concluído:",
                         "de": "Wiederherstellung abgeschlossen:", "ja": "復元が完了しました："},
    "flash_restored_b": {"uk": "файли даних перезаписані з архіву (крім auth.json і audit.jsonl — пароль і журнал лишаються поточні).",
                         "en": "data files have been overwritten from the archive (except auth.json and audit.jsonl — the password and the log keep their current state).",
                         "zh": "数据文件已被存档覆盖（auth.json 和 audit.jsonl 除外——密码和日志保持当前状态）。",
                         "hi": "डेटा फ़ाइलें आर्काइव से ओवरराइट कर दी गई हैं (auth.json और audit.jsonl को छोड़कर — पासवर्ड और लॉग वर्तमान ही रहेंगे)।",
                         "es": "los archivos de datos se sobrescribieron desde el archivo (excepto auth.json y audit.jsonl — la contraseña y el registro conservan los valores actuales).",
                         "fr": "les fichiers de données ont été écrasés depuis l'archive (sauf auth.json et audit.jsonl — le mot de passe et le journal restent inchangés).",
                         "ar": "تمت إعادة كتابة ملفات البيانات من الأرشيف (باستثناء auth.json و audit.jsonl — كلمة المرور والسجل يبقيان الحاليين).",
                         "pt": "os ficheiros de dados foram reescritos a partir do arquivo (exceto auth.json e audit.jsonl — a palavra-passe e o registo mantêm-se atuais).",
                         "de": "die Datendateien wurden aus dem Archiv überschrieben (außer auth.json und audit.jsonl — Passwort und Protokoll bleiben im aktuellen Stand).",
                         "ja": "データファイルはアーカイブから上書きされました（auth.json と audit.jsonl を除く — パスワードとログは現在の状態のままです）。"},
    "flash_restored_warn": {"uk": "Для повного застосування потрібен рестарт панелі.", "en": "A panel restart is required to fully apply this.",
                            "zh": "需要重启面板才能完全生效。", "hi": "पूरी तरह लागू करने के लिए पैनल का रीस्टार्ट ज़रूरी है।",
                            "es": "Se necesita reiniciar el panel para aplicarlo por completo.", "fr": "Un redémarrage du panneau est nécessaire pour une application complète.",
                            "ar": "مطلوب إعادة تشغيل اللوحة لتطبيق التغييرات بالكامل.", "pt": "É preciso reiniciar o painel para aplicar por completo.",
                            "de": "Für die vollständige Anwendung ist ein Neustart des Panels nötig.", "ja": "完全に適用するにはパネルの再起動が必要です。"},
    "err_cron": {"uk": "Не вдалося змінити crontab.", "en": "Failed to change crontab.",
                 "zh": "无法修改 crontab。", "hi": "crontab बदलने में विफल।",
                 "es": "No se pudo modificar crontab.", "fr": "Impossible de modifier crontab.",
                 "ar": "فشل تغيير crontab.", "pt": "Não foi possível alterar o crontab.",
                 "de": "crontab konnte nicht geändert werden.", "ja": "crontab を変更できませんでした。"},
    "err_set": {"uk": "Некоректні налаштування: розклад має бути зі списку, кількість копій — ціле число 5–90, шлях — без спецсимволів.",
                "en": "Invalid settings: the schedule must be from the list, the number of copies — an integer 5–90, the path — without special characters.",
                "zh": "设置无效：计划必须取自列表，副本数量 — 5–90 的整数，路径 — 不含特殊字符。",
                "hi": "अमान्य सेटिंग्स: शेड्यूल सूची से होना चाहिए, प्रतियों की संख्या — 5–90 पूर्णांक, पथ — विशेष वर्णों के बिना।",
                "es": "Ajustes no válidos: el horario debe ser de la lista, el número de copias — un entero 5–90, la ruta — sin caracteres especiales.",
                "fr": "Paramètres non valides : le planning doit venir de la liste, le nombre de copies — un entier 5–90, le chemin — sans caractères spéciaux.",
                "ar": "إعدادات غير صالحة: يجب أن يكون الجدول من القائمة، وعدد النسخ — عدد صحيح 5–90، والمسار — بدون رموز خاصة.",
                "pt": "Definições inválidas: o agendamento tem de ser da lista, o número de cópias — um inteiro 5–90, o caminho — sem caracteres especiais.",
                "de": "Ungültige Einstellungen: der Zeitplan muss aus der Liste stammen, die Anzahl der Kopien — eine ganze Zahl 5–90, der Pfad — ohne Sonderzeichen.",
                "ja": "設定が無効です：スケジュールはリストから、コピー数は 5–90 の整数、パスは特殊文字なしで指定してください。"},
    "err_name": {"uk": "Некоректне ім'я файлу.", "en": "Invalid file name.",
                 "zh": "文件名无效。", "hi": "फ़ाइल नाम अमान्य है।",
                 "es": "Nombre de archivo no válido.", "fr": "Nom de fichier non valide.",
                 "ar": "اسم الملف غير صالح.", "pt": "Nome de ficheiro inválido.",
                 "de": "Ungültiger Dateiname.", "ja": "ファイル名が無効です。"},
    "err_nf": {"uk": "Файл не знайдено.", "en": "File not found.",
               "zh": "未找到文件。", "hi": "फ़ाइल नहीं मिली।",
               "es": "Archivo no encontrado.", "fr": "Fichier introuvable.",
               "ar": "الملف غير موجود.", "pt": "Ficheiro não encontrado.",
               "de": "Datei nicht gefunden.", "ja": "ファイルが見つかりません。"},
    "err_restore": {"uk": "Помилка відновлення: архів пошкоджений або недоступний.", "en": "Restore error: the archive is corrupted or unavailable.",
                    "zh": "恢复错误：存档已损坏或不可访问。", "hi": "पुनर्स्थापना त्रुटि: आर्काइव दूषित या अनुपलब्ध है।",
                    "es": "Error de restauración: el archivo está dañado o no disponible.", "fr": "Erreur de restauration : l'archive est corrompue ou inaccessible.",
                    "ar": "خطأ في الاستعادة: الأرشيف تالف أو غير متاح.", "pt": "Erro de restauro: o arquivo está corrompido ou indisponível.",
                    "de": "Wiederherstellungsfehler: Das Archiv ist beschädigt oder nicht verfügbar.", "ja": "復元エラー：アーカイブが破損しているか、利用できません。"},
    "tip_restore": {"uk": "Розпакувати в ~/localhub/data/ (крім auth.json і audit.jsonl)", "en": "Extract to ~/localhub/data/ (except auth.json and audit.jsonl)",
                    "zh": "解压到 ~/localhub/data/（auth.json 和 audit.jsonl 除外）", "hi": "~/localhub/data/ में निकालें (auth.json और audit.jsonl को छोड़कर)",
                    "es": "Extraer en ~/localhub/data/ (excepto auth.json y audit.jsonl)", "fr": "Extraire dans ~/localhub/data/ (sauf auth.json et audit.jsonl)",
                    "ar": "فك الضغط في ~/localhub/data/ (باستثناء auth.json و audit.jsonl)", "pt": "Extrair para ~/localhub/data/ (exceto auth.json e audit.jsonl)",
                    "de": "Nach ~/localhub/data/ entpacken (außer auth.json und audit.jsonl)", "ja": "~/localhub/data/ に展開します（auth.json と audit.jsonl を除く）"},
    "btn_restore": {"uk": "Відновити", "en": "Restore", "zh": "恢复", "hi": "पुनर्स्थापित करें",
                    "es": "Restaurar", "fr": "Restaurer", "ar": "استعادة", "pt": "Restaurar",
                    "de": "Wiederherstellen", "ja": "復元"},
    "btn_download": {"uk": "Завантажити", "en": "Download", "zh": "下载", "hi": "डाउनलोड करें",
                     "es": "Descargar", "fr": "Télécharger", "ar": "تنزيل", "pt": "Descarregar",
                     "de": "Herunterladen", "ja": "ダウンロード"},
    "empty": {"uk": "Бекапів ще немає — створіть перший.", "en": "No backups yet — create the first one.",
              "zh": "还没有备份——请创建第一个。", "hi": "अभी कोई बैकअप नहीं है — पहला बनाएँ।",
              "es": "Aún no hay copias de seguridad — cree la primera.", "fr": "Aucune sauvegarde pour l'instant — créez la première.",
              "ar": "لا توجد نسخ احتياطية بعد — أنشئ الأولى.", "pt": "Ainda não há cópias de segurança — crie a primeira.",
              "de": "Noch keine Backups — erstellen Sie das erste.", "ja": "バックアップはまだありません — 最初のものを作成してください。"},
    "state_on": {"uk": "увімкнено", "en": "on", "zh": "已启用", "hi": "चालू",
                 "es": "activado", "fr": "activé", "ar": "مُفعّل", "pt": "ativado",
                 "de": "aktiviert", "ja": "有効"},
    "state_off": {"uk": "вимкнено", "en": "off", "zh": "已停用", "hi": "बंद",
                  "es": "desactivado", "fr": "désactivé", "ar": "مُعطّل", "pt": "desativado",
                  "de": "deaktiviert", "ja": "無効"},
    "btn_cron_off": {"uk": "Вимкнути автобекап", "en": "Disable auto-backup",
                     "zh": "停用自动备份", "hi": "ऑटो-बैकअप बंद करें",
                     "es": "Desactivar copia automática", "fr": "Désactiver la sauvegarde automatique",
                     "ar": "تعطيل النسخ الاحتياطي التلقائي", "pt": "Desativar cópia automática",
                     "de": "Automatik-Backup deaktivieren", "ja": "自動バックアップを無効にする"},
    "btn_cron_on": {"uk": "Увімкнути автобекап", "en": "Enable auto-backup",
                    "zh": "启用自动备份", "hi": "ऑटो-बैकअप चालू करें",
                    "es": "Activar copia automática", "fr": "Activer la sauvegarde automatique",
                    "ar": "تفعيل النسخ الاحتياطي التلقائي", "pt": "Ativar cópia automática",
                    "de": "Automatik-Backup aktivieren", "ja": "自動バックアップを有効にする"},
    "sub": {"uk": "Бекап ~/localhub/data/ у tar.gz на диск даних; відновлення без перезапису пароля і журналу",
            "en": "Backup of ~/localhub/data/ as tar.gz onto the data disk; restore without overwriting the password and the log",
            "zh": "将 ~/localhub/data/ 备份为 tar.gz 到数据盘；恢复时不覆盖密码和日志",
            "hi": "~/localhub/data/ का tar.gz बैकअप डेटा डिस्क पर; पासवर्ड और लॉग को ओवरराइट किए बिना पुनर्स्थापना",
            "es": "Copia de ~/localhub/data/ en tar.gz al disco de datos; restauración sin sobrescribir la contraseña ni el registro",
            "fr": "Sauvegarde de ~/localhub/data/ en tar.gz sur le disque de données ; restauration sans écraser le mot de passe ni le journal",
            "ar": "نسخ احتياطي لـ ~/localhub/data/ بصيغة tar.gz على قرص البيانات؛ استعادة دون الكتابة فوق كلمة المرور والسجل",
            "pt": "Cópia de ~/localhub/data/ em tar.gz para o disco de dados; restauro sem reescrever a palavra-passe nem o registo",
            "de": "Backup von ~/localhub/data/ als tar.gz auf die Datenfestplatte; Wiederherstellung ohne Überschreiben von Passwort und Protokoll",
            "ja": "~/localhub/data/ を tar.gz でデータディスクへバックアップ；復元時もパスワードとログは上書きしません"},
    "h2_existing": {"uk": "Існуючі бекапи", "en": "Existing backups",
                    "zh": "现有备份", "hi": "मौजूदा बैकअप",
                    "es": "Copias existentes", "fr": "Sauvegardes existantes",
                    "ar": "النسخ الاحتياطية الموجودة", "pt": "Cópias existentes",
                    "de": "Vorhandene Backups", "ja": "既存のバックアップ"},
    "th_file": {"uk": "Файл / розташування", "en": "File / location",
                "zh": "文件 / 位置", "hi": "फ़ाइल / स्थान",
                "es": "Archivo / ubicación", "fr": "Fichier / emplacement",
                "ar": "الملف / الموقع", "pt": "Ficheiro / localização",
                "de": "Datei / Speicherort", "ja": "ファイル / 場所"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                "de": "Größe", "ja": "サイズ"},
    "th_date": {"uk": "Дата", "en": "Date", "zh": "日期", "hi": "तारीख",
                "es": "Fecha", "fr": "Date", "ar": "التاريخ", "pt": "Data",
                "de": "Datum", "ja": "日付"},
    "create_now": {"uk": "Створити бекап зараз", "en": "Create a backup now",
                   "zh": "立即创建备份", "hi": "अभी बैकअप बनाएँ",
                   "es": "Crear copia ahora", "fr": "Créer une sauvegarde maintenant",
                   "ar": "إنشاء نسخة احتياطية الآن", "pt": "Criar cópia agora",
                   "de": "Jetzt Backup erstellen", "ja": "今すぐバックアップを作成"},
    "create_hint": {"uk": "архівує ~/localhub/data/ (моделі-датасети, сервіси, каталог, налаштування)",
                    "en": "archives ~/localhub/data/ (model datasets, services, catalog, settings)",
                    "zh": "归档 ~/localhub/data/（模型数据集、服务、目录、设置）",
                    "hi": "~/localhub/data/ का संग्रह बनाता है (मॉडल-डेटासेट, सेवाएँ, कैटलॉग, सेटिंग्स)",
                    "es": "archiva ~/localhub/data/ (datasets de modelos, servicios, catálogo, ajustes)",
                    "fr": "archive ~/localhub/data/ (datasets de modèles, services, catalogue, paramètres)",
                    "ar": "يؤرشف ~/localhub/data/ (مجموعات بيانات النماذج، الخدمات، الكتالوج، الإعدادات)",
                    "pt": "arquiva ~/localhub/data/ (datasets de modelos, serviços, catálogo, definições)",
                    "de": "archiviert ~/localhub/data/ (Modell-Datasets, Dienste, Katalog, Einstellungen)",
                    "ja": "~/localhub/data/ をアーカイブします（モデルデータセット、サービス、カタログ、設定）"},
    "h2_cron": {"uk": "Автоматизація (cron)", "en": "Automation (cron)",
                "zh": "自动化（cron）", "hi": "स्वचालन (cron)",
                "es": "Automatización (cron)", "fr": "Automatisation (cron)",
                "ar": "الأتمتة (cron)", "pt": "Automatização (cron)",
                "de": "Automatisierung (cron)", "ja": "自動化（cron）"},
    "kv_auto": {"uk": "Автобекап: {sched} (backup_worker.py + чистка старше {keep} днів)",
                "en": "Auto-backup: {sched} (backup_worker.py + pruning older than {keep} days)",
                "zh": "自动备份：{sched}（backup_worker.py + 清理超过 {keep} 天的旧备份）",
                "hi": "ऑटो-बैकअप: {sched} (backup_worker.py + {keep} दिनों से पुराने की सफ़ाई)",
                "es": "Copia automática: {sched} (backup_worker.py + limpieza de lo anterior a {keep} días)",
                "fr": "Sauvegarde automatique : {sched} (backup_worker.py + nettoyage au-delà de {keep} jours)",
                "ar": "نسخ تلقائي: {sched} (backup_worker.py + تنظيف ما هو أقدم من {keep} يومًا)",
                "pt": "Cópia automática: {sched} (backup_worker.py + limpeza do que tem mais de {keep} dias)",
                "de": "Automatik-Backup: {sched} (backup_worker.py + Aufräumen älter als {keep} Tage)",
                "ja": "自動バックアップ：{sched}（backup_worker.py + {keep} 日より古いものを整理）"},
    "kv_auto_plain": {"uk": "Автобекап за розкладом", "en": "Scheduled auto-backup",
                      "zh": "按计划自动备份", "hi": "शेड्यूल के अनुसार ऑटो-बैकअप",
                      "es": "Copia automática programada", "fr": "Sauvegarde automatique planifiée",
                      "ar": "نسخ احتياطي تلقائي مجدول", "pt": "Cópia automática agendada",
                      "de": "Geplantes Automatik-Backup", "ja": "スケジュール済みの自動バックアップ"},
    "state_unavailable": {"uk": "недоступно на цій платформі", "en": "unavailable on this platform",
                          "zh": "此平台不可用", "hi": "इस प्लेटफ़ॉर्म पर उपलब्ध नहीं",
                          "es": "no disponible en esta plataforma", "fr": "indisponible sur cette plateforme",
                          "ar": "غير متاح على هذه المنصة", "pt": "indisponível nesta plataforma",
                          "de": "auf dieser Plattform nicht verfügbar", "ja": "このプラットフォームでは利用できません"},
    "cron_nolinux": {"uk": "Планувальник cron є лише на Linux; на цій платформі автозапуск налаштовується засобами ОС (Планувальник завдань / launchd), який періодично запускає backup_worker.py зі скрипту панелі.",
                     "en": "The cron scheduler exists only on Linux; on this platform scheduled runs are set up with OS tools (Task Scheduler / launchd), which periodically runs backup_worker.py from the panel's script.",
                     "zh": "cron 调度器仅在 Linux 上可用；在此平台上，自动运行通过操作系统工具（任务计划程序 / launchd）配置，由其定期运行面板脚本中的 backup_worker.py。",
                     "hi": "cron शेड्यूलर केवल Linux पर होता है; इस प्लेटफ़ॉर्म पर ऑटो-रन OS टूल्स (Task Scheduler / launchd) से सेट किया जाता है, जो पैनल की स्क्रिप्ट से backup_worker.py को समय-समय पर चलाता है।",
                     "es": "El planificador cron solo existe en Linux; en esta plataforma el arranque automático se configura con herramientas del SO (Programador de tareas / launchd), que ejecuta periódicamente backup_worker.py desde el script del panel.",
                     "fr": "Le planificateur cron n'existe que sur Linux ; sur cette plateforme, le lancement automatique se configure avec les outils de l'OS (Planificateur de tâches / launchd), qui exécute périodiquement backup_worker.py depuis le script du panneau.",
                     "ar": "مجدول cron موجود على Linux فقط؛ على هذه المنصة يُضبط التشغيل التلقائي بأدوات النظام (مجدول المهام / launchd)، الذي يشغّل backup_worker.py من سكربت اللوحة دوريًا.",
                     "pt": "O agendador cron só existe em Linux; nesta plataforma o arranque automático configura-se com ferramentas do SO (Agendador de tarefas / launchd), que executa periodicamente o backup_worker.py a partir do script do painel.",
                     "de": "Den cron-Scheduler gibt es nur unter Linux; auf dieser Plattform wird der Autostart mit OS-Mitteln eingerichtet (Aufgabenplanung / launchd), das periodisch backup_worker.py aus dem Panel-Skript startet.",
                     "ja": "cron スケジューラは Linux にしかありません。このプラットフォームでは、OS の機能（タスクスケジューラ / launchd）で自動実行を設定し、パネルのスクリプトから backup_worker.py を定期的に実行します。"},
    "h2_settings": {"uk": "Налаштування автоматизації", "en": "Automation settings",
                    "zh": "自动化设置", "hi": "स्वचालन सेटिंग्स",
                    "es": "Ajustes de automatización", "fr": "Paramètres d'automatisation",
                    "ar": "إعدادات الأتمتة", "pt": "Definições de automatização",
                    "de": "Automatisierungseinstellungen", "ja": "自動化の設定"},
    "kv_schedule": {"uk": "Розклад автобекапу", "en": "Auto-backup schedule",
                    "zh": "自动备份计划", "hi": "ऑटो-बैकअप शेड्यूल",
                    "es": "Horario de copia automática", "fr": "Planning de la sauvegarde automatique",
                    "ar": "جدول النسخ الاحتياطي التلقائي", "pt": "Agenda da cópia automática",
                    "de": "Zeitplan für das Automatik-Backup", "ja": "自動バックアップのスケジュール"},
    "kv_keep": {"uk": "Скільки копій зберігати (5–90)", "en": "How many copies to keep (5–90)",
                "zh": "保留副本数量（5–90）", "hi": "कितनी प्रतियाँ रखनी हैं (5–90)",
                "es": "Cuántas copias conservar (5–90)", "fr": "Nombre de copies à conserver (5–90)",
                "ar": "كم نسخة تُحفظ (5–90)", "pt": "Quantas cópias guardar (5–90)",
                "de": "Wie viele Kopien aufbewahren (5–90)", "ja": "保持するコピー数（5–90）"},
    "kv_dest": {"uk": "Шлях для бекапів", "en": "Backup path",
                "zh": "备份路径", "hi": "बैकअप पथ",
                "es": "Ruta para las copias", "fr": "Chemin des sauvegardes",
                "ar": "مسار النسخ الاحتياطية", "pt": "Caminho das cópias",
                "de": "Pfad für Backups", "ja": "バックアップのパス"},
    "btn_save": {"uk": "Зберегти налаштування", "en": "Save settings",
                 "zh": "保存设置", "hi": "सेटिंग्स सहेजें",
                 "es": "Guardar ajustes", "fr": "Enregistrer les paramètres",
                 "ar": "حفظ الإعدادات", "pt": "Guardar definições",
                 "de": "Einstellungen speichern", "ja": "設定を保存"},
    "save_hint": {"uk": "якщо автобекап увімкнений — crontab перезаписується з новим розкладом",
                  "en": "if auto-backup is enabled — crontab is rewritten with the new schedule",
                  "zh": "如果自动备份已启用 — crontab 将以新计划重写",
                  "hi": "यदि ऑटो-बैकअप चालू है — crontab नए शेड्यूल के साथ दोबारा लिखा जाता है",
                  "es": "si la copia automática está activada — crontab se reescribe con el nuevo horario",
                  "fr": "si la sauvegarde automatique est activée — crontab est réécrit avec le nouveau planning",
                  "ar": "إذا كان النسخ التلقائي مفعّلاً — يُعاد كتابة crontab بالجدول الجديد",
                  "pt": "se a cópia automática estiver ativada — o crontab é reescrito com a nova agenda",
                  "de": "wenn das Automatik-Backup aktiviert ist — crontab wird mit dem neuen Zeitplan überschrieben",
                  "ja": "自動バックアップが有効な場合 — crontab が新しいスケジュールで書き換えられます"},
    "h2_recommended": {"uk": "Рекомендовані налаштування", "en": "Recommended settings",
                       "zh": "推荐设置", "hi": "अनुशंसित सेटिंग्स",
                       "es": "Ajustes recomendados", "fr": "Paramètres recommandés",
                       "ar": "الإعدادات الموصى بها", "pt": "Definições recomendadas",
                       "de": "Empfohlene Einstellungen", "ja": "推奨設定"},
    "rec_lead": {"uk": "Для домашнього сервера:", "en": "For a home server:",
                 "zh": "家用服务器：", "hi": "घरेलू सर्वर के लिए:",
                 "es": "Para un servidor doméstico:", "fr": "Pour un serveur domestique :",
                 "ar": "لخادم منزلي:", "pt": "Para um servidor doméstico:",
                 "de": "Für einen Heimserver:", "ja": "ホームサーバー向け："},
    "rec_body": {"uk": "щодня о 04:30, зберігати 14 копій на диску даних (<code>{dest}</code>).",
                 "en": "daily at 04:30, keep 14 copies on the data disk (<code>{dest}</code>).",
                 "zh": "每天 04:30，在数据盘上保留 14 份副本（<code>{dest}</code>）。",
                 "hi": "रोज़ 04:30 बजे, डेटा डिस्क पर 14 प्रतियाँ रखें (<code>{dest}</code>)।",
                 "es": "todos los días a las 04:30, conservar 14 copias en el disco de datos (<code>{dest}</code>).",
                 "fr": "tous les jours à 04:30, conserver 14 copies sur le disque de données (<code>{dest}</code>).",
                 "ar": "يوميًا في 04:30، مع حفظ 14 نسخة على قرص البيانات (<code>{dest}</code>).",
                 "pt": "todos os dias às 04:30, guardar 14 cópias no disco de dados (<code>{dest}</code>).",
                 "de": "täglich um 04:30, 14 Kopien auf der Datenfestplatte aufbewahren (<code>{dest}</code>).",
                 "ja": "毎日 04:30、データディスクに 14 コピーを保持します（<code>{dest}</code>）。"},
    "rec_note": {"uk": "Нічний бекап не заважає роботі сервера, а 14 копій — це двотижнева історія: можна відкотити дані на будь-який день останніх двох тижнів.",
                 "en": "A nightly backup does not interfere with the server, and 14 copies make a two-week history: you can roll the data back to any day of the last two weeks.",
                 "zh": "夜间备份不影响服务器运行，14 份副本构成两周的历史：可将数据回滚到最近两周内的任意一天。",
                 "hi": "रात का बैकअप सर्वर के काम में बाधा नहीं डालता, और 14 प्रतियाँ दो सप्ताह का इतिहास बनाती हैं: डेटा को पिछले दो हफ़्तों के किसी भी दिन पर वापस ले जाया जा सकता है।",
                 "es": "La copia nocturna no molesta al servidor, y 14 copias son dos semanas de historial: se pueden revertir los datos a cualquier día de las últimas dos semanas.",
                 "fr": "La sauvegarde nocturne ne gêne pas le serveur, et 14 copies font deux semaines d'historique : on peut ramener les données à n'importe quel jour des deux dernières semaines.",
                 "ar": "النسخ الليلي لا يعيق عمل الخادم، و14 نسخة تعني سجلًّا لأسبوعين: يمكن التراجع بالبيانات إلى أي يوم من الأسبوعين الأخيرين.",
                 "pt": "A cópia noturna não atrapalha o servidor, e 14 cópias são duas semanas de histórico: pode repor os dados em qualquer dia das últimas duas semanas.",
                 "de": "Das nächtliche Backup stört den Serverbetrieb nicht, und 14 Kopien ergeben eine Zweiwochen-Historie: Die Daten lassen sich auf jeden Tag der letzten zwei Wochen zurücksetzen.",
                 "ja": "夜間バックアップはサーバーの動作を妨げません。14 コピーは2週間分の履歴になり、直近2週間の任意の日にデータを戻せます。"},
    "btn_apply_rec": {"uk": "Застосувати рекомендоване", "en": "Apply recommended",
                      "zh": "应用推荐设置", "hi": "अनुशंसित लागू करें",
                      "es": "Aplicar lo recomendado", "fr": "Appliquer les recommandations",
                      "ar": "تطبيق الموصى به", "pt": "Aplicar o recomendado",
                      "de": "Empfohlenes anwenden", "ja": "推奨設定を適用"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

PRIMARY = Path(os.environ.get("LOCALHUB_BACKUP_DIR") or HOME / "localhub_backups")
FALLBACK = HOME / "localhub_backups"
NAME_RE = re.compile(r"^localhub-[0-9-]+\.tar\.gz$")
CRON_MARKER = "# localhub-backup"
RESTORE_SKIP = {"auth.json", "audit.jsonl", "INITIAL_PASSWORD.txt"}

SETTINGS_FILE = DATA / "backup_settings.json"
# Другий елемент кортежу — ключ i18n опису розкладу (backup.sched_*); у JSON
# сідає лише сам ключ розкладу, опис існує тільки в UI (мітки та <option>).
SCHEDULES = {
    "hourly":  ("0 * * * *",     "backup.sched_hourly"),
    "daily":   ("30 4 * * *",    "backup.sched_daily"),
    "twice":   ("30 4,16 * * *", "backup.sched_twice"),
    "weekly":  ("30 4 * * 0",    "backup.sched_weekly"),
    "monthly": ("30 4 1 * *",    "backup.sched_monthly"),
}
DEFAULT_SCHEDULE = "daily"
DEFAULT_KEEP = 14
DEFAULT_DEST = str(HOME / "localhub_backups")
DEST_RE = re.compile(r"^[/\w .-]+$")
# Windows-шляхи виду C:\backups або D:/localhub_backups — приймаються лише не на Linux
WIN_DEST_RE = re.compile(r"^[A-Za-z]:[\\/][\w .\\/-]{0,200}$")


def _dest_ok(dest: str) -> bool:
    """Шлях призначення: unix-правило скрізь, Windows-диски (літера + двокрапка) — тільки не на Linux."""
    return bool(DEST_RE.match(dest)) or (not IS_LINUX and bool(WIN_DEST_RE.match(dest)))


def _tar_bin():
    """Який tar використовувати: на Windows — лише вбудований tar.exe із System32
    (bsdtar розуміє літери дисків; GNU/MSYS tar з PATH трактує 'C:шлях' як host:path),
    на Linux/macOS — tar із PATH. None -> фолбек make_archive."""
    if IS_WINDOWS:
        sys_tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
        return str(sys_tar) if sys_tar.is_file() else None
    return shutil.which("tar")

WORKER_SRC = r'''#!/usr/bin/env python3
"""LocalHub — автономний бекап-воркер (cron): tar data/ + чистка за keep днів."""
import json, os, re, shutil, subprocess, tarfile, time
from datetime import datetime
from pathlib import Path

HOME = Path.home()
DATA = Path(os.environ.get("LOCALHUB_DATA_DIR") or HOME / "localhub" / "data")
SETTINGS = DATA / "backup_settings.json"
DEFAULT_DEST = str(HOME / "localhub_backups")
DEFAULT_KEEP = 14
# B7: секрети не мають потрапляти в архів — auth.json (хеш пароля + HMAC-секрет
# сесій) і INITIAL_PASSWORD.txt (відкритий початковий пароль). Після рестору
# без auth.json панель сама згенерує нові (логіка першого запуску load_auth).
SECRET_MEMBERS = ("localhub/data/auth.json",
                  "localhub/data/INITIAL_PASSWORD.txt")
EXCLUDES = ("--exclude=localhub/data/auth.json",
            "--exclude=localhub/data/INITIAL_PASSWORD.txt")
DEST_RE = re.compile(r"^[/\w .-]+$")
WIN_DEST_RE = re.compile(r"^[A-Za-z]:[\\/][\w .\\/-]{0,200}$")


def load_settings():
    s = {}
    try:
        raw = SETTINGS.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1251")
        s = json.loads(text)
    except Exception:
        pass
    if not isinstance(s, dict):
        s = {}
    keep = s.get("keep", DEFAULT_KEEP)
    if not isinstance(keep, int) or isinstance(keep, bool) or not 5 <= keep <= 90:
        keep = DEFAULT_KEEP
    dest = s.get("dest", DEFAULT_DEST)
    if not isinstance(dest, str) or not (DEST_RE.match(dest) or
            (os.name == "nt" and WIN_DEST_RE.match(dest))):
        dest = DEFAULT_DEST
    return keep, dest


def backup_dir(dest):
    try:
        d = Path(dest)
        d.mkdir(parents=True, exist_ok=True)
        probe = d / ".lh_write_test"
        probe.write_text("ok")
        probe.unlink()
        return d
    except OSError:
        fallback = HOME / "localhub_backups"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


def _tar_bin():
    """tar: на Windows — лише вбудований tar.exe із System32 (bsdtar), інакше з PATH."""
    if os.name == "nt":
        p = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
        return str(p) if p.is_file() else None
    return shutil.which("tar")


def main():
    keep, dest = load_settings()
    d = backup_dir(dest)
    name = "localhub-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".tar.gz"
    out = d / name
    fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    ok, err = False, ""
    tar = _tar_bin()
    if tar and DATA == HOME / "localhub" / "data":
        r = subprocess.run([tar, "-czf", str(out), *EXCLUDES,
                            "-C", str(HOME), "localhub/data"],
                           capture_output=True, text=True, timeout=900)
        ok = r.returncode == 0 and out.is_file() and out.stat().st_size > 0
        err = (r.stderr or "").strip()[:300]
    else:
        # tar відсутній — фолбек tarfile з тим самим фільтром секретів
        try:
            base = DATA
            with tarfile.open(out, "w:gz") as tf:
                if base.is_dir():
                    for p in sorted(base.rglob("*")):
                        rel = "localhub/data/" + p.relative_to(base).as_posix()
                        if rel in SECRET_MEMBERS:
                            continue
                        tf.add(p, arcname=rel, recursive=False)
            ok = out.is_file() and out.stat().st_size > 0
        except Exception as ex:
            err = str(ex)[:300]
    if not ok:
        try:
            out.unlink(missing_ok=True)
        except OSError:
            pass
        print("backup_worker: tar failed:", err or "unknown error")
        return
    print("backup_worker: ok ->", out)
    cutoff = time.time() - keep * 86400
    for folder in (d, HOME / "localhub_backups"):
        if not folder.is_dir():
            continue
        for f in folder.glob("localhub-*.tar.gz"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    print("backup_worker: pruned", f)
            except OSError:
                pass


if __name__ == "__main__":
    main()
'''

WORKER_FILE = (HOME / "localhub" / "backup_worker.py"
               if DATA == HOME / "localhub" / "data" else DATA / "backup_worker.py")


def _ensure_worker():
    """Створюємо/оновлюємо backup_worker.py: читає backup_settings.json (keep, dest)."""
    try:
        source = WORKER_SRC.replace(
            'DATA = Path(os.environ.get("LOCALHUB_DATA_DIR") or HOME / "localhub" / "data")',
            f'DATA = Path({str(DATA)!r})')
        if not WORKER_FILE.exists() or WORKER_FILE.read_text(encoding="utf-8") != source:
            WORKER_FILE.parent.mkdir(parents=True, exist_ok=True)
            WORKER_FILE.write_text(source, encoding="utf-8")
    except OSError:
        pass


if IS_LINUX:          # backup_worker.py потрібен лише для cron на Linux-сервері
    _ensure_worker()


# ---------- helpers ----------
def _backup_dir() -> Path:
    """Диск даних (Linux), якщо доступний для запису, інакше ~/localhub_backups/."""
    if IS_LINUX:
        try:
            PRIMARY.mkdir(parents=True, exist_ok=True)
            probe = PRIMARY / ".lh_write_test"
            probe.write_text("ok")
            probe.unlink()
            return PRIMARY
        except OSError:
            pass
    FALLBACK.mkdir(parents=True, exist_ok=True)
    return FALLBACK


# ---------- секрети, які НІКОЛИ не потрапляють в архів (B7) ----------
# data/auth.json = pbkdf2-хеш адмін-пароля + HMAC-секрет сесій;
# data/INITIAL_PASSWORD.txt = відкритий початковий пароль. Архів складають
# на спільний диск — ці два файли в ньому означають викрадення секретів.
# Після рестору такого архіву перший же load_auth() відтворює початковий
# стан: генерує нові auth.json і INITIAL_PASSWORD.txt (див. common.load_auth).
_SECRET_MEMBERS = ("localhub/data/auth.json", "localhub/data/INITIAL_PASSWORD.txt")


def _tar_secret_args() -> list:
    """Аргументи --exclude для tar (однаково працюють для GNU tar і bsdtar)."""
    return [f"--exclude={m}" for m in _SECRET_MEMBERS]


def _py_tar_gz(home: Path, dest: Path, data_dir=None) -> None:
    """Фолбек без зовнішнього tar: tarfile з тим самим фільтром секретів.
    Імена членів — завжди з forward-slash (as_posix), як їх зберігає tar."""
    base = Path(data_dir) if data_dir is not None else home / "localhub" / "data"
    with tarfile.open(dest, "w:gz") as tf:
        if not base.is_dir():
            return
        for p in sorted(base.rglob("*")):
            rel = "localhub/data/" + p.relative_to(base).as_posix()
            if rel in _SECRET_MEMBERS:
                continue
            tf.add(p, arcname=rel, recursive=False)


def _build_backup_archive(home: Path, dest: Path, data_dir=None) -> tuple:
    """Архів home/localhub/data -> dest (tar.gz) без секретних файлів; (ok, err)."""
    fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    tar = _tar_bin()
    if tar and (data_dir is None or Path(data_dir) == home / "localhub" / "data"):
        # tar є (Linux завжди, Windows 10+ має tar.exe у System32)
        r = subprocess.run([tar, "-czf", str(dest), *_tar_secret_args(),
                            "-C", str(home), "localhub/data"],
                           capture_output=True, text=True, timeout=900)
        ok = r.returncode == 0 and dest.is_file() and dest.stat().st_size > 0
        return ok, ((r.stderr or "").strip() or "tar failed")[:120]
    try:
        _py_tar_gz(home, dest, data_dir)
        ok = dest.is_file() and dest.stat().st_size > 0
        return ok, "" if ok else "python tar failed"
    except Exception as ex:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        return False, str(ex)[:120]


def _make_backup():
    d = _backup_dir()
    name = "localhub-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".tar.gz"
    dest = d / name
    try:
        ok, err = _build_backup_archive(HOME, dest, DATA)
    except Exception as ex:
        ok, err = False, str(ex)[:120]
    if not ok:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        return False, err
    return True, name


def _list_backups():
    """Існуючі бекапи з обох місць: [(name, size, mtime, dir_label)]."""
    items = {}
    for d in (PRIMARY, FALLBACK):
        if not d.is_dir():
            continue
        for f in d.glob("localhub-*.tar.gz"):
            try:
                st = f.stat()
            except OSError:
                continue
            prev = items.get(f.name)
            if prev is None or st.st_mtime > prev[2]:
                items[f.name] = (f.name, st.st_size, st.st_mtime, str(d))
    return sorted(items.values(), key=lambda x: -x[2])


def _find_backup(name: str):
    for d in (PRIMARY, FALLBACK):
        p = d / name
        if p.is_file():
            return p
    return None


# ---------- налаштування ----------
def _load_settings() -> dict:
    """backup_settings.json з валідацією та дефолтами: enabled, schedule, keep, dest."""
    s = {}
    try:
        s = json.loads(read_json_compat(SETTINGS_FILE))
    except Exception:
        s = {}
    if not isinstance(s, dict):
        s = {}
    schedule = s.get("schedule", DEFAULT_SCHEDULE)
    if schedule not in SCHEDULES:
        schedule = DEFAULT_SCHEDULE
    keep = s.get("keep", DEFAULT_KEEP)
    if not isinstance(keep, int) or isinstance(keep, bool) or not 5 <= keep <= 90:
        keep = DEFAULT_KEEP
    dest = s.get("dest", DEFAULT_DEST)
    if not isinstance(dest, str) or not _dest_ok(dest):
        dest = DEFAULT_DEST
    return {"enabled": bool(s.get("enabled", False)), "schedule": schedule,
            "keep": keep, "dest": dest}


def _save_settings(s: dict) -> bool:
    try:
        SETTINGS_FILE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except OSError:
        return False


def _cron_line(schedule: str) -> str:
    expr = SCHEDULES.get(schedule, SCHEDULES[DEFAULT_SCHEDULE])[0]
    return f"{expr} {shlex.quote(sys.executable)} {shlex.quote(str(WORKER_FILE))} {CRON_MARKER}"


# ---------- cron ----------
def _crontab_read() -> str:
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10)
    return r.stdout if r.returncode == 0 else ""


def _crontab_write(text: str) -> bool:
    r = subprocess.run(["crontab", "-"], input=text, text=True,
                       capture_output=True, timeout=10)
    return r.returncode == 0


def cron_enabled() -> bool:
    try:
        return CRON_MARKER in _crontab_read()
    except Exception:
        return False


def cron_set(enabled: bool, schedule: str = DEFAULT_SCHEDULE) -> bool:
    """Перезаписуємо cron-рядок (grep -v localhub-backup) з вибраним розкладом."""
    try:
        lines = [l for l in _crontab_read().splitlines() if CRON_MARKER not in l]
        if enabled:
            lines.append(_cron_line(schedule))
        return _crontab_write("\n".join(lines) + ("\n" if lines else ""))
    except Exception:
        return False


# ---------- сторінка ----------
@router.get("/backup", response_class=HTMLResponse)
def backup_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    s = _load_settings()
    sched_desc = _i18n.tr(SCHEDULES[s["schedule"]][1])
    q = req.url.query
    note = ""
    if "ok=1" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('backup.flash_created'))}</div>"
    elif "cron=on" in q:
        note = (f"<div class='top-note ok'>"
                f"{_i18n.tr('backup.flash_cron_on').format(sched=e(sched_desc.lower()))}</div>")
    elif "cron=off" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('backup.flash_cron_off'))}</div>"
    elif "set=1" in q:
        note = f"<div class='top-note ok'>{e(_i18n.tr('backup.flash_set_ok'))}</div>"
    elif "restored=1" in q:
        note = (f"<div class='top-note'><b>{e(_i18n.tr('backup.flash_restored_t'))}</b> "
                f"{e(_i18n.tr('backup.flash_restored_b'))} "
                f"<span style='color:var(--warn)'>{e(_i18n.tr('backup.flash_restored_warn'))}</span></div>")
    elif "err=cron" in q:
        note = f"<p class='err'>{e(_i18n.tr('backup.err_cron'))}</p>"
    elif "err=set" in q:
        note = f"<p class='err'>{e(_i18n.tr('backup.err_set'))}</p>"
    elif "err=name" in q:
        note = f"<p class='err'>{e(_i18n.tr('backup.err_name'))}</p>"
    elif "err=nf" in q:
        note = f"<p class='err'>{e(_i18n.tr('backup.err_nf'))}</p>"
    elif "err=restore" in q:
        note = f"<p class='err'>{e(_i18n.tr('backup.err_restore'))}</p>"

    rows = ""
    for name, size, mtime, loc in _list_backups():
        when = datetime.fromtimestamp(mtime).strftime("%d.%m.%Y %H:%M")
        rows += (f"<tr><td><code>{e(name)}</code><br><span class='mut' style='font-size:11.5px'>{e(loc)}</span></td>"
                 f"<td>{fmt_size(size)}</td><td>{when}</td>"
                 f"<td><form class='inline' method='post' action='/backup/restore'>"
                 f"<input type='hidden' name='filename' value='{e(name)}'>"
                 f"<button class='gray' data-tip='{e(_i18n.tr('backup.tip_restore'))}'>"
                 f"{e(_i18n.tr('backup.btn_restore'))}</button></form> "
                 f"<a href='/backup/download?name={e(name)}'><button class='gray'>{e(_i18n.tr('backup.btn_download'))}</button></a></td></tr>")
    if not rows:
        rows = f"<tr><td colspan='4' class='mut'>{e(_i18n.tr('backup.empty'))}</td></tr>"

    cron_on = cron_enabled() if IS_LINUX else False
    cron_expr = SCHEDULES[s["schedule"]][0]
    cron_state = (f"<span class='badge ok'>{e(_i18n.tr('backup.state_on'))} ({e(sched_desc.lower())}, "
                  f"cron: <code>{e(cron_expr)}</code>)</span>" if cron_on
                  else f"<span class='badge'>{e(_i18n.tr('backup.state_off'))}</span>")
    cron_btn = (f"<button class='gray'>{e(_i18n.tr('backup.btn_cron_off'))}</button>"
                if cron_on else f"<button>{e(_i18n.tr('backup.btn_cron_on'))}</button>")

    body = (head(e(_i18n.tr("nav.backup")), e(_i18n.tr("backup.sub")))
            + note
            + f"<h2>{e(_i18n.tr('backup.h2_existing'))}</h2>"
              f"<div class='card'><table><tr><th>{e(_i18n.tr('backup.th_file'))}</th><th>{e(_i18n.tr('backup.th_size'))}</th>"
              f"<th>{e(_i18n.tr('backup.th_date'))}</th><th></th></tr>{rows}</table></div>"
            + f"<h2>{e(_i18n.tr('backup.create_now'))}</h2><div class='card'>"
              f"<form method='post' action='/backup/create'><button>{e(_i18n.tr('backup.create_now'))}</button> "
              f"<span class='mut'>{e(_i18n.tr('backup.create_hint'))}</span></form></div>"
            + (f"<h2>{e(_i18n.tr('backup.h2_cron'))}</h2><div class='card'>"
               f"<div class='kv'><span>{_i18n.tr('backup.kv_auto').format(sched=e(sched_desc), keep=s['keep'])}</span>"
               f"{cron_state}</div><br>"
               f"<form method='post' action='/backup/cron'>"
               f"<input type='hidden' name='enabled' value='{'off' if cron_on else 'on'}'>{cron_btn}</form></div>"
               if IS_LINUX else
               f"<h2>{e(_i18n.tr('backup.h2_cron'))}</h2><div class='card'>"
               f"<div class='kv'><span>{e(_i18n.tr('backup.kv_auto_plain'))}</span>"
               f"<span class='badge'>{e(_i18n.tr('backup.state_unavailable'))}</span></div>"
               f"<p class='mut'>{e(_i18n.tr('backup.cron_nolinux'))}</p></div>")
            + f"<h2>{e(_i18n.tr('backup.h2_settings'))}</h2><div class='card'>"
              f"<form method='post' action='/backup/settings'>"
              f"<div class='kv'><span>{e(_i18n.tr('backup.kv_schedule'))}</span>"
              f"<select name='schedule' style='min-width:280px'>"
              + "".join(f"<option value='{k}'{' selected' if k == s['schedule'] else ''}>{e(_i18n.tr(v[1]))}</option>"
                        for k, v in SCHEDULES.items())
              + "</select></div>"
              f"<div class='kv'><span>{e(_i18n.tr('backup.kv_keep'))}</span>"
              f"<input name='keep' type='number' min='5' max='90' value='{s['keep']}' style='width:120px'></div>"
              f"<div class='kv'><span>{e(_i18n.tr('backup.kv_dest'))}</span>"
              f"<input name='dest' value='{e(s['dest'])}' style='width:360px'></div><br>"
              f"<button>{e(_i18n.tr('backup.btn_save'))}</button> "
              f"<span class='mut'>{e(_i18n.tr('backup.save_hint'))}</span></form></div>"
            + f"<h2>{e(_i18n.tr('backup.h2_recommended'))}</h2><div class='card'>"
              f"<b>{e(_i18n.tr('backup.rec_lead'))}</b> {_i18n.tr('backup.rec_body').format(dest=e(DEFAULT_DEST))}<br>"
              f"<span class='mut'>{e(_i18n.tr('backup.rec_note'))}</span><br><br>"
              f"<form method='post' action='/backup/settings'>"
              f"<input type='hidden' name='schedule' value='{DEFAULT_SCHEDULE}'>"
              f"<input type='hidden' name='keep' value='{DEFAULT_KEEP}'>"
              f"<input type='hidden' name='dest' value='{e(DEFAULT_DEST)}'>"
              f"<button class='gray'>{e(_i18n.tr('backup.btn_apply_rec'))}</button></form></div>")
    return page(_i18n.tr("nav.backup"), body, "/backup")


@router.post("/backup/create")
def backup_create(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    ok, msg = _make_backup()
    audit("backup_create", msg if ok else f"fail: {msg}")
    return RedirectResponse(f"/backup?{'ok=1' if ok else 'err=restore'}", 303)


@router.post("/backup/restore")
def backup_restore(req: Request, filename: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = filename.strip()
    if not NAME_RE.match(name):
        audit("backup_restore_reject", name[:60])
        return RedirectResponse("/backup?err=name", 303)
    src = _find_backup(name)
    if src is None:
        audit("backup_restore_reject", f"{name}: не знайдено")
        return RedirectResponse("/backup?err=nf", 303)
    tmp = Path(tempfile.mkdtemp(prefix="lh_restore_"))
    try:
        try:
            with tarfile.open(src, "r:gz") as tf:
                tf.extractall(tmp, filter="data")
        except (tarfile.TarError, OSError) as ex:
            audit("backup_restore_fail", f"{name}: {ex}")
            return RedirectResponse("/backup?err=restore", 303)
        copied = 0
        for f in tmp.rglob("*"):
            if not f.is_file() or f.name in RESTORE_SKIP:
                continue
            rel = f.relative_to(tmp)
            parts = rel.parts
            if parts[:2] == ("localhub", "data"):
                rel = Path(*parts[2:])
            if not rel.parts:
                continue
            dest = DATA / rel
            if DATA.resolve() not in dest.resolve().parents:
                continue  # traversal-захист
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dest)
            copied += 1
        audit("backup_restore", f"{name}: {copied} файлів")
        return RedirectResponse("/backup?restored=1", 303)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.get("/backup/download")
def backup_download(req: Request, name: str = ""):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = name.strip()
    if not NAME_RE.match(name):
        audit("backup_download_reject", name[:60])
        return RedirectResponse("/backup?err=name", 303)
    src = _find_backup(name)
    if src is None:
        audit("backup_download_reject", f"{name}: не знайдено")
        return RedirectResponse("/backup?err=nf", 303)
    audit("backup_download", name)
    return FileResponse(src, media_type="application/gzip", filename=name)


@router.post("/backup/settings")
def backup_settings(req: Request, schedule: str = Form(""),
                    keep: str = Form(""), dest: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    schedule = schedule.strip()
    if schedule not in SCHEDULES:
        audit("backup_settings_reject", f"schedule: {schedule[:40]}")
        return RedirectResponse("/backup?err=set", 303)
    try:
        keep_n = int(str(keep).strip())
    except (ValueError, TypeError):
        keep_n = -1
    if not 5 <= keep_n <= 90:
        audit("backup_settings_reject", f"keep: {str(keep)[:20]}")
        return RedirectResponse("/backup?err=set", 303)
    dest = dest.strip()
    if not _dest_ok(dest):
        audit("backup_settings_reject", f"dest: {dest[:60]}")
        return RedirectResponse("/backup?err=set", 303)
    s = _load_settings()
    s["schedule"], s["keep"], s["dest"] = schedule, keep_n, dest
    ok = _save_settings(s)
    cron_ok = True
    s["enabled"] = cron_enabled() if IS_LINUX else False
    if s["enabled"]:
        # перезаписуємо cron-рядок з вибраним розкладом
        cron_ok = cron_set(True, schedule)
        s["enabled"] = cron_ok
        _save_settings(s)
    audit("backup_settings", f"{schedule}, keep={keep_n}, dest={dest}"
          + ("" if ok and cron_ok else " (fail)"))
    return RedirectResponse(f"/backup?{'set=1' if ok and cron_ok else 'err=cron'}", 303)


@router.post("/backup/cron")
def backup_cron(req: Request, enabled: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    if not IS_LINUX:
        # cron існує лише на Linux — на інших платформах кнопка й не показується
        audit("backup_cron_reject", "cron недоступний на цій платформі")
        return RedirectResponse("/backup?err=cron", 303)
    on = enabled.strip().lower() == "on"
    s = _load_settings()
    ok = cron_set(on, s["schedule"])
    if ok:
        s["enabled"] = on
        _save_settings(s)
    audit("backup_cron", ("on" if on else "off") + ("" if ok else " (fail)"))
    return RedirectResponse(f"/backup?{'cron=on' if ok and on else 'cron=off' if ok else 'err=cron'}", 303)
