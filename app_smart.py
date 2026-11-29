#!/usr/bin/env python3
"""LocalHub v2 — здоров'я дисків (Scrutiny-style) без root: sysfs + best-effort smartctl."""
import json, os, re, subprocess, threading, time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import common                       # IS_LINUX/_psutil/PLATFORM_NAME — крос-платформені прапори
import i18n as _i18n
from common import DATA, audit, e, head, page, run_cmd, session_ok, set_ip

# ---------- i18n: ключі модуля smart (реєстрація на рівні імпорту; uk — дослівно з коду) ----------
_i18n.register('smart', {
    "title":       {"uk": "Здоров'я дисків", "en": "Disk health", "zh": "磁盘健康", "hi": "डिस्क स्वास्थ्य",
                    "es": "Salud de los discos", "fr": "Santé des disques", "ar": "صحة الأقراص",
                    "pt": "Saúde dos discos", "de": "Festplattenzustand", "ja": "ディスクの健康状態"},
    "sub":         {"uk": "SMART-моніторинг без root: sysfs + smartctl (якщо доступний), історія температур 24 год",
                    "en": "SMART monitoring without root: sysfs + smartctl (if available), 24 h temperature history",
                    "zh": "无需 root 的 SMART 监控：sysfs + smartctl（如可用），24 小时温度历史",
                    "hi": "root के बिना SMART मॉनिटरिंग: sysfs + smartctl (यदि उपलब्ध), 24 घंटे का तापमान इतिहास",
                    "es": "Monitorización SMART sin root: sysfs + smartctl (si está disponible), historial de temperaturas de 24 h",
                    "fr": "Supervision SMART sans root : sysfs + smartctl (si disponible), historique des températures sur 24 h",
                    "ar": "مراقبة SMART بدون root: sysfs + smartctl (إن كانت متاحة)، سجل درجات الحرارة لآخر 24 ساعة",
                    "pt": "Monitorização SMART sem root: sysfs + smartctl (se disponível), histórico de temperaturas de 24 h",
                    "de": "SMART-Überwachung ohne root: sysfs + smartctl (falls verfügbar), Temperaturverlauf 24 Std.",
                    "ja": "root不要のSMART監視：sysfs + smartctl（利用可能な場合）、24時間の温度履歴"},
    "sub_nolinux": {"uk": "Моніторинг дисків цієї машини", "en": "Disk monitoring for this machine",
                    "zh": "本机磁盘监控", "hi": "इस मशीन का डिस्क मॉनिटरिंग",
                    "es": "Monitorización de discos de esta máquina", "fr": "Supervision des disques de cette machine",
                    "ar": "مراقبة أقراص هذا الجهاز", "pt": "Monitorização dos discos desta máquina",
                    "de": "Festplattenüberwachung dieser Maschine", "ja": "このマシンのディスク監視"},
    "no_disks_platform": {"uk": "Диски недоступні на цій платформі", "en": "Disks are not available on this platform",
                          "zh": "此平台上无法访问磁盘", "hi": "इस प्लेटफ़ॉर्म पर डिस्क उपलब्ध नहीं हैं",
                          "es": "Los discos no están disponibles en esta plataforma",
                          "fr": "Les disques ne sont pas disponibles sur cette plateforme",
                          "ar": "الأقراص غير متاحة على هذه المنصة",
                          "pt": "Os discos não estão disponíveis nesta plataforma",
                          "de": "Festplatten sind auf dieser Plattform nicht verfügbar",
                          "ja": "このプラットフォームではディスクを利用できません"},
    "only_linux":  {"uk": "({name}) — зчитування SMART (sysfs, smartctl) працює лише на Linux.",
                    "en": "({name}) — SMART reading (sysfs, smartctl) works on Linux only.",
                    "zh": "（{name}）— SMART 读取（sysfs、smartctl）仅在 Linux 上可用。",
                    "hi": "({name}) — SMART पढ़ना (sysfs, smartctl) केवल Linux पर काम करता है।",
                    "es": "({name}) — la lectura SMART (sysfs, smartctl) solo funciona en Linux.",
                    "fr": "({name}) — la lecture SMART (sysfs, smartctl) ne fonctionne que sous Linux.",
                    "ar": "({name}) — قراءة SMART (sysfs, smartctl) تعمل على لينكس فقط.",
                    "pt": "({name}) — a leitura SMART (sysfs, smartctl) funciona apenas em Linux.",
                    "de": "({name}) — SMART-Auslesen (sysfs, smartctl) funktioniert nur unter Linux.",
                    "ja": "（{name}）— SMART の読み取り（sysfs、smartctl）は Linux でのみ動作します。"},
    "hint_psutil": {"uk": "Можна встановити psutil (<code>pip install psutil</code>) — тоді панель покаже розділи та заповненість дисків.",
                    "en": "You can install psutil (<code>pip install psutil</code>) — then the panel will show partitions and disk usage.",
                    "zh": "可以安装 psutil（<code>pip install psutil</code>）— 之后面板会显示分区和磁盘使用情况。",
                    "hi": "आप psutil इंस्टॉल कर सकते हैं (<code>pip install psutil</code>) — तब पैनल पार्टीशन और डिस्क उपयोग दिखाएगा।",
                    "es": "Puedes instalar psutil (<code>pip install psutil</code>) — entonces el panel mostrará las particiones y el uso de los discos.",
                    "fr": "Vous pouvez installer psutil (<code>pip install psutil</code>) — le panneau affichera alors les partitions et le remplissage des disques.",
                    "ar": "يمكنك تثبيت psutil (<code>pip install psutil</code>) — عندها سيعرض اللوحة الأقسام وامتلاء الأقراص.",
                    "pt": "Pode instalar o psutil (<code>pip install psutil</code>) — então o painel mostrará as partições e a utilização dos discos.",
                    "de": "Sie können psutil installieren (<code>pip install psutil</code>) — dann zeigt das Panel Partitionen und Festplattenauslastung.",
                    "ja": "psutil をインストールできます（<code>pip install psutil</code>）— するとパネルにパーティションとディスク使用率が表示されます。"},
    "blocked_t":   {"uk": "Повні SMART-дані без root недоступні", "en": "Full SMART data is unavailable without root",
                    "zh": "无 root 无法获取完整 SMART 数据", "hi": "root के बिना पूरा SMART डेटा उपलब्ध नहीं है",
                    "es": "Los datos SMART completos no están disponibles sin root",
                    "fr": "Les données SMART complètes sont indisponibles sans root",
                    "ar": "بيانات SMART الكاملة غير متاحة بدون root",
                    "pt": "Os dados SMART completos não estão disponíveis sem root",
                    "de": "Vollständige SMART-Daten sind ohne root nicht verfügbar",
                    "ja": "rootなしでは完全なSMARTデータを取得できません"},
    "blocked_b":   {"uk": "(smartctl: Permission denied). Найкращий шлях — додати user у групу disk (<b>один раз</b>, після цього smartctl працює без sudo):",
                    "en": "(smartctl: Permission denied). The best way is to add the user to the disk group (<b>once</b>; after that smartctl works without sudo):",
                    "zh": "（smartctl：Permission denied）。最好的办法是把 user 加入 disk 组（<b>一次</b>，之后 smartctl 无需 sudo 即可工作）：",
                    "hi": "(smartctl: Permission denied)। सबसे अच्छा तरीका — user को disk समूह में जोड़ना (<b>एक बार</b>, इसके बाद smartctl बिना sudo के काम करता है):",
                    "es": "(smartctl: Permission denied). Lo mejor es añadir el usuario al grupo disk (<b>una vez</b>; después smartctl funciona sin sudo):",
                    "fr": "(smartctl : Permission denied). Le mieux est d'ajouter l'utilisateur au groupe disk (<b>une seule fois</b> ; ensuite smartctl fonctionne sans sudo) :",
                    "ar": "(smartctl: Permission denied). أفضل طريق هو إضافة المستخدم إلى مجموعة disk (<b>مرة واحدة</b>، بعدها يعمل smartctl بدون sudo):",
                    "pt": "(smartctl: Permission denied). O melhor caminho é adicionar o utilizador ao grupo disk (<b>uma vez</b>; depois o smartctl funciona sem sudo):",
                    "de": "(smartctl: Permission denied). Am besten fügen Sie den Benutzer zur Gruppe disk hinzu (<b>einmalig</b>; danach arbeitet smartctl ohne sudo):",
                    "ja": "(smartctl: Permission denied)。最善の方法は user を disk グループに追加することです（<b>一度だけ</b>、以降は smartctl が sudo なしで動作します）："},
    "relogin_hint": {"uk": "Після цього вийди з системи і зайди знову (або перезавантаж сервер) та перезапусти панель — сторінка покаже health, перерозподілені сектори, наробіток і температуру всіх дисків.",
                     "en": "After that, log out and back in (or reboot the server) and restart the panel — the page will show health, reallocated sectors, power-on hours and temperature of all disks.",
                     "zh": "之后请退出并重新登录（或重启服务器），再重启面板 — 页面将显示所有磁盘的健康状态、重映射扇区、通电时长和温度。",
                     "hi": "इसके बाद सिस्टम से लॉग आउट करके फिर से लॉग इन करें (या सर्वर रीबूट करें) और पैनल पुनः प्रारंभ करें — पेज सभी डिस्क का स्वास्थ्य, रीअलोकेटेड सेक्टर, ऑन-टाइम और तापमान दिखाएगा।",
                     "es": "Después, cierra la sesión y vuelve a entrar (o reinicia el servidor) y reinicia el panel — la página mostrará el estado, los sectores reasignados, las horas de funcionamiento y la temperatura de todos los discos.",
                     "fr": "Ensuite, déconnecte-toi et reconnecte-toi (ou redémarre le serveur), puis relance le panneau — la page affichera l'état, les secteurs réalloués, les heures de fonctionnement et la température de tous les disques.",
                     "ar": "بعد ذلك اخرج من النظام وادخل من جديد (أو أعد تشغيل الخادم) وأعد تشغيل اللوحة — ستعرض الصفحة الحالة، والقطاعات المعاد تخصيصها، وساعات التشغيل، ودرجة حرارة جميع الأقراص.",
                     "pt": "Depois disso, termina a sessão e volta a entrar (ou reinicia o servidor) e reinicia o painel — a página mostrará o estado, os setores realocados, as horas de funcionamento e a temperatura de todos os discos.",
                     "de": "Danach ab- und wieder anmelden (oder den Server neu starten) und das Panel neu starten — die Seite zeigt dann Zustand, reallokierte Sektoren, Betriebsstunden und Temperatur aller Festplatten.",
                     "ja": "その後、ログアウトして再度ログインする（またはサーバーを再起動する）か、パネルを再起動してください — ページには全ディスクの健康状態、再割り当てセクタ、稼働時間、温度が表示されます。"},
    "manual_view": {"uk": "Разові перегляди вручну (потрібен sudo):", "en": "One-off manual checks (sudo required):",
                    "zh": "手动单次查看（需要 sudo）：", "hi": "एक बार के लिए मैन्युअल जाँच (sudo आवश्यक):",
                    "es": "Consultas manuales puntuales (se necesita sudo):", "fr": "Consultations manuelles ponctuelles (sudo requis) :",
                    "ar": "عمليات عرض يدوية لمرة واحدة (يلزم sudo):", "pt": "Consultas manuais pontuais (é preciso sudo):",
                    "de": "Einmalige manuelle Abrufe (sudo erforderlich):", "ja": "手動での個別確認（sudo が必要）："},
    "warnings":    {"uk": "Попередження", "en": "Warnings", "zh": "警告", "hi": "चेतावनियाँ",
                    "es": "Avisos", "fr": "Avertissements", "ar": "تحذيرات",
                    "pt": "Avisos", "de": "Warnungen", "ja": "警告"},
    "unknown":     {"uk": "невідомо", "en": "unknown", "zh": "未知", "hi": "अज्ञात",
                    "es": "desconocido", "fr": "inconnu", "ar": "غير معروف",
                    "pt": "desconhecido", "de": "unbekannt", "ja": "不明"},
    "model":       {"uk": "Модель", "en": "Model", "zh": "型号", "hi": "मॉडल",
                    "es": "Modelo", "fr": "Modèle", "ar": "الطراز",
                    "pt": "Modelo", "de": "Modell", "ja": "モデル"},
    "serial":      {"uk": "Серійник", "en": "Serial", "zh": "序列号", "hi": "सीरियल",
                    "es": "N.º de serie", "fr": "N° de série", "ar": "الرقم التسلسلي",
                    "pt": "N.º de série", "de": "Seriennummer", "ja": "シリアル"},
    "tip_serial":  {"uk": "SATA-серійник читається лише через smartctl (потрібен root)",
                    "en": "The SATA serial number is readable only via smartctl (root required)",
                    "zh": "SATA 序列号只能通过 smartctl 读取（需要 root）",
                    "hi": "SATA सीरियल केवल smartctl से पढ़ा जा सकता है (root आवश्यक)",
                    "es": "El número de serie SATA solo se lee con smartctl (se necesita root)",
                    "fr": "Le n° de série SATA ne se lit que via smartctl (root requis)",
                    "ar": "الرقم التسلسلي لـ SATA يُقرأ فقط عبر smartctl (يلزم root)",
                    "pt": "O n.º de série SATA só se lê via smartctl (é preciso root)",
                    "de": "Die SATA-Seriennummer ist nur über smartctl lesbar (root erforderlich)",
                    "ja": "SATAのシリアルはsmartctl経由でのみ読み取れます（rootが必要）"},
    "no_access":   {"uk": "немає доступу", "en": "no access", "zh": "无权限", "hi": "कोई पहुँच नहीं",
                    "es": "sin acceso", "fr": "pas d'accès", "ar": "لا وصول",
                    "pt": "sem acesso", "de": "kein Zugriff", "ja": "アクセス不可"},
    "size":        {"uk": "Розмір", "en": "Size", "zh": "容量", "hi": "आकार",
                    "es": "Tamaño", "fr": "Taille", "ar": "الحجم",
                    "pt": "Tamanho", "de": "Größe", "ja": "容量"},
    "type":        {"uk": "Тип", "en": "Type", "zh": "类型", "hi": "प्रकार",
                    "es": "Tipo", "fr": "Type", "ar": "النوع",
                    "pt": "Tipo", "de": "Typ", "ja": "種類"},
    "hdd":         {"uk": "HDD (обертовий)", "en": "HDD (spinning)", "zh": "HDD（机械）", "hi": "HDD (घूर्णन)",
                    "es": "HDD (giratorio)", "fr": "HDD (rotatif)", "ar": "HDD (دوّار)",
                    "pt": "HDD (rotativo)", "de": "HDD (rotierend)", "ja": "HDD（回転式）"},
    "ssd":         {"uk": "SSD/NVMe", "en": "SSD/NVMe", "zh": "SSD/NVMe", "hi": "SSD/NVMe",
                    "es": "SSD/NVMe", "fr": "SSD/NVMe", "ar": "SSD/NVMe",
                    "pt": "SSD/NVMe", "de": "SSD/NVMe", "ja": "SSD/NVMe"},
    "temp":        {"uk": "Температура", "en": "Temperature", "zh": "温度", "hi": "तापमान",
                    "es": "Temperatura", "fr": "Température", "ar": "درجة الحرارة",
                    "pt": "Temperatura", "de": "Temperatur", "ja": "温度"},
    "mount":       {"uk": "Точка монтування", "en": "Mount point", "zh": "挂载点", "hi": "माउंट पॉइंट",
                    "es": "Punto de montaje", "fr": "Point de montage", "ar": "نقطة التركيب",
                    "pt": "Ponto de montagem", "de": "Einhängepunkt", "ja": "マウントポイント"},
    "fstype":      {"uk": "Файлова система", "en": "File system", "zh": "文件系统", "hi": "फ़ाइल सिस्टम",
                    "es": "Sistema de archivos", "fr": "Système de fichiers", "ar": "نظام الملفات",
                    "pt": "Sistema de ficheiros", "de": "Dateisystem", "ja": "ファイルシステム"},
    "filled":      {"uk": "Заповнення", "en": "Usage", "zh": "已用", "hi": "उपयोग",
                    "es": "Ocupación", "fr": "Remplissage", "ar": "الامتلاء",
                    "pt": "Utilização", "de": "Belegung", "ja": "使用率"},
    "realloc_label": {"uk": "Reallocated-сектори", "en": "Reallocated sectors", "zh": "重映射扇区", "hi": "रीअलोकेटेड सेक्टर",
                      "es": "Sectores reasignados", "fr": "Secteurs réalloués", "ar": "قطاعات معاد تخصيصها",
                      "pt": "Setores realocados", "de": "Reallokierte Sektoren", "ja": "再割り当てセクタ"},
    "pending_label": {"uk": "Pending-сектори", "en": "Pending sectors", "zh": "待定扇区", "hi": "पेंडिंग सेक्टर",
                      "es": "Sectores pendientes", "fr": "Secteurs en attente", "ar": "قطاعات قيد الانتظار",
                      "pt": "Setores pendentes", "de": "Pending-Sektoren", "ja": "保留セクタ"},
    "wear":        {"uk": "Знос (Percentage Used)", "en": "Wear (Percentage Used)", "zh": "磨损（Percentage Used）",
                    "hi": "घिसाव (Percentage Used)", "es": "Desgaste (Percentage Used)",
                    "fr": "Usure (Percentage Used)", "ar": "التآكل (Percentage Used)",
                    "pt": "Desgaste (Percentage Used)", "de": "Verschleiß (Percentage Used)",
                    "ja": "摩耗（Percentage Used）"},
    "poh":         {"uk": "Наробіток", "en": "Power-on hours", "zh": "通电时长", "hi": "चालू घंटे",
                    "es": "Horas de funcionamiento", "fr": "Heures de fonctionnement", "ar": "ساعات التشغيل",
                    "pt": "Horas de funcionamento", "de": "Betriebsstunden", "ja": "稼働時間"},
    "hours":       {"uk": "{n} год", "en": "{n} h", "zh": "{n} 小时", "hi": "{n} घंटे",
                    "es": "{n} h", "fr": "{n} h", "ar": "{n} ساعة",
                    "pt": "{n} h", "de": "{n} Std.", "ja": "{n} 時間"},
    "temp_hdd":    {"uk": "Температура HDD", "en": "HDD temperature", "zh": "HDD 温度", "hi": "HDD तापमान",
                    "es": "Temperatura del HDD", "fr": "Température du HDD", "ar": "درجة حرارة القرص الصلب",
                    "pt": "Temperatura do HDD", "de": "HDD-Temperatur", "ja": "HDDの温度"},
    "tip_drivetemp": {"uk": "Без root температура SATA-дисків недоступна. Вирішення: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — після цього температура з’явиться у hwmon автоматично",
                      "en": "Without root, SATA disk temperatures are unavailable. Fix: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — afterwards the temperature appears in hwmon automatically",
                      "zh": "无 root 时无法获取 SATA 磁盘温度。解决方法：sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — 之后温度会自动出现在 hwmon 中",
                      "hi": "root के बिना SATA डिस्क का तापमान उपलब्ध नहीं। समाधान: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — इसके बाद तापमान hwmon में स्वतः दिखेगा",
                      "es": "Sin root no hay temperatura de los discos SATA. Solución: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — después la temperatura aparecerá en hwmon automáticamente",
                      "fr": "Sans root, pas de température des disques SATA. Solution : sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — ensuite la température apparaît automatiquement dans hwmon",
                      "ar": "بدون root لا تتوفر درجة حرارة أقراص SATA. الحل: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — بعدها تظهر درجة الحرارة تلقائيًا في hwmon",
                      "pt": "Sem root não há temperatura dos discos SATA. Solução: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — depois a temperatura aparece no hwmon automaticamente",
                      "de": "Ohne root ist die Temperatur von SATA-Festplatten nicht verfügbar. Lösung: sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — danach erscheint die Temperatur automatisch in hwmon",
                      "ja": "rootがないとSATAディスクの温度は取得できません。対策：sudo modprobe drivetemp && echo drivetemp | sudo tee /etc/modules — その後、温度はhwmonに自動的に現れます"},
    "need_drivetemp": {"uk": "потрібен drivetemp", "en": "drivetemp required", "zh": "需要 drivetemp",
                       "hi": "drivetemp आवश्यक", "es": "se necesita drivetemp", "fr": "drivetemp requis",
                       "ar": "يلزم drivetemp", "pt": "é preciso drivetemp", "de": "drivetemp erforderlich",
                       "ja": "drivetempが必要"},
    "raw_summary": {"uk": "Повний вивід smartctl -a /dev/{dev}", "en": "Full smartctl -a /dev/{dev} output",
                    "zh": "smartctl -a /dev/{dev} 完整输出", "hi": "smartctl -a /dev/{dev} का पूरा आउटपुट",
                    "es": "Salida completa de smartctl -a /dev/{dev}", "fr": "Sortie complète de smartctl -a /dev/{dev}",
                    "ar": "المخرجات الكاملة لـ smartctl -a /dev/{dev}", "pt": "Saída completa do smartctl -a /dev/{dev}",
                    "de": "Vollständige Ausgabe von smartctl -a /dev/{dev}", "ja": "smartctl -a /dev/{dev} の完全な出力"},
    "warn_realloc": {"uk": "<b>{dev}</b>: перерозподілені сектори = {n} — диск уже замінив дефектні ділянки резервними; число, що зростає, — ознака деградації поверхні.",
                     "en": "<b>{dev}</b>: reallocated sectors = {n} — the disk has already replaced defective areas with spares; a growing number is a sign of surface degradation.",
                     "zh": "<b>{dev}</b>：重映射扇区 = {n} — 磁盘已用备用区域替换缺陷区域；数字不断增长是盘面退化的迹象。",
                     "hi": "<b>{dev}</b>: रीअलोकेटेड सेक्टर = {n} — डिस्क दोषपूर्ण क्षेत्रों को रिज़र्व से बदल चुका है; बढ़ता संख्या सतह की गिरावट का संकेत है।",
                     "es": "<b>{dev}</b>: sectores reasignados = {n} — el disco ya sustituyó las zonas defectuosas por reservas; una cifra creciente es señal de degradación de la superficie.",
                     "fr": "<b>{dev}</b> : secteurs réalloués = {n} — le disque a déjà remplacé les zones défectueuses par des réserves ; un nombre croissant est un signe de dégradation de la surface.",
                     "ar": "<b>{dev}</b>: القطاعات المعاد تخصيصها = {n} — القرص استبدل بالفعل المناطق المعيوبة باحتياطية؛ زيادة العدد علامة على تدهور السطح.",
                     "pt": "<b>{dev}</b>: setores realocados = {n} — o disco já substituiu as zonas defeituosas por reservas; um número crescente é sinal de degradação da superfície.",
                     "de": "<b>{dev}</b>: reallokierte Sektoren = {n} — die Festplatte hat defekte Bereiche bereits durch Reserven ersetzt; eine wachsende Zahl ist ein Zeichen für Oberflächendegradation.",
                     "ja": "<b>{dev}</b>：再割り当てセクタ = {n} — ディスクはすでに不良領域を予備で置き換えています。数値が増え続けるのは表面劣化の兆候です。"},
    "warn_pending": {"uk": "<b>{dev}</b>: сектори під очікуванням = {n} — читання нестабільне, диск може невдовзі перерозподілити їх; слідкуй за динамікою.",
                     "en": "<b>{dev}</b>: pending sectors = {n} — reads are unstable, the disk may reallocate them soon; watch the dynamics.",
                     "zh": "<b>{dev}</b>：待定扇区 = {n} — 读取不稳定，磁盘可能很快将其重映射；请关注变化趋势。",
                     "hi": "<b>{dev}</b>: पेंडिंग सेक्टर = {n} — पढ़ना अस्थिर है, डिस्क जल्द ही उन्हें रीअलोकेट कर सकता है; गतिशीलता पर नज़र रखें।",
                     "es": "<b>{dev}</b>: sectores pendientes = {n} — la lectura es inestable, el disco puede reasignarlos pronto; vigila la dinámica.",
                     "fr": "<b>{dev}</b> : secteurs en attente = {n} — la lecture est instable, le disque pourrait bientôt les réallouer ; surveille la dynamique.",
                     "ar": "<b>{dev}</b>: القطاعات قيد الانتظار = {n} — القراءة غير مستقرة، وقد يعيد القرص تخصيصها قريبًا؛ راقب التطور.",
                     "pt": "<b>{dev}</b>: setores pendentes = {n} — a leitura está instável, o disco pode realocá-los em breve; acompanha a evolução.",
                     "de": "<b>{dev}</b>: Pending-Sektoren = {n} — das Lesen ist instabil, die Festplatte wird sie vielleicht bald reallokieren; Entwicklung beobachten.",
                     "ja": "<b>{dev}</b>：保留セクタ = {n} — 読み出しが不安定で、まもなく再割り当てされる可能性があります。推移に注意してください。"},
    "warn_temp":   {"uk": "<b>{dev}</b>: температура {n} °C — перегрів скорочує ресурс; перевір вентиляцію корпусу.",
                    "en": "<b>{dev}</b>: temperature {n} °C — overheating shortens the lifespan; check the case ventilation.",
                    "zh": "<b>{dev}</b>：温度 {n} °C — 过热会缩短寿命；请检查机箱通风。",
                    "hi": "<b>{dev}</b>: तापमान {n} °C — अधिक गर्मी आयु घटाती है; केस की वेंटिलेशन जाँचें।",
                    "es": "<b>{dev}</b>: temperatura {n} °C — el sobrecalentamiento acorta la vida útil; revisa la ventilación de la caja.",
                    "fr": "<b>{dev}</b> : température {n} °C — la surchauffe réduit la durée de vie ; vérifie la ventilation du boîtier.",
                    "ar": "<b>{dev}</b>: درجة الحرارة {n} °C — الحرارة الزائدة تقصّر العمر الافتراضي؛ تحقق من تهوية الهيكل.",
                    "pt": "<b>{dev}</b>: temperatura {n} °C — o sobreaquecimento reduz a vida útil; verifica a ventilação da caixa.",
                    "de": "<b>{dev}</b>: Temperatur {n} °C — Überhitzung verkürzt die Lebensdauer; Gehäuselüftung prüfen.",
                    "ja": "<b>{dev}</b>：温度 {n} °C — 過熱は寿命を縮めます。筐体の通風を確認してください。"},
    "warn_failed": {"uk": "<b>{dev}</b>: SMART-статус FAILED — диск вважає себе несправним, негайно зроби резервну копію.",
                    "en": "<b>{dev}</b>: SMART status FAILED — the disk considers itself faulty, back up immediately.",
                    "zh": "<b>{dev}</b>：SMART 状态 FAILED — 磁盘自认故障，请立即备份。",
                    "hi": "<b>{dev}</b>: SMART स्थिति FAILED — डिस्क खुद को खराब मानता है, तुरंत बैकअप लें।",
                    "es": "<b>{dev}</b>: estado SMART FAILED — el disco se considera averiado, haz una copia de seguridad de inmediato.",
                    "fr": "<b>{dev}</b> : statut SMART FAILED — le disque se considère défectueux, fais immédiatement une sauvegarde.",
                    "ar": "<b>{dev}</b>: حالة SMART FAILED — القرص يعتبر نفسه معطلاً، انسخ احتياطيًا فورًا.",
                    "pt": "<b>{dev}</b>: estado SMART FAILED — o disco considera-se avariado, faz imediatamente uma cópia de segurança.",
                    "de": "<b>{dev}</b>: SMART-Status FAILED — die Festplatte hält sich für defekt, sofort ein Backup anlegen.",
                    "ja": "<b>{dev}</b>：SMART ステータス FAILED — ディスクは自分を故障と判断しています。直ちにバックアップを取ってください。"},
    "warn_critical": {"uk": "<b>{dev}</b>: критичні попередження NVMe (0x{h}).",
                      "en": "<b>{dev}</b>: critical NVMe warnings (0x{h}).",
                      "zh": "<b>{dev}</b>：NVMe 严重警告（0x{h}）。",
                      "hi": "<b>{dev}</b>: गंभीर NVMe चेतावनियाँ (0x{h})।",
                      "es": "<b>{dev}</b>: avisos críticos de NVMe (0x{h}).",
                      "fr": "<b>{dev}</b> : avertissements critiques NVMe (0x{h}).",
                      "ar": "<b>{dev}</b>: تحذيرات NVMe الحرجة (0x{h}).",
                      "pt": "<b>{dev}</b>: avisos críticos de NVMe (0x{h}).",
                      "de": "<b>{dev}</b>: kritische NVMe-Warnungen (0x{h}).",
                      "ja": "<b>{dev}</b>：NVMe の重大な警告（0x{h}）。"},
    "temp24h":     {"uk": "Температура {dev} — 24 год", "en": "Temperature {dev} — 24 h",
                    "zh": "{dev} 温度 — 24 小时", "hi": "तापमान {dev} — 24 घंटे",
                    "es": "Temperatura {dev} — 24 h", "fr": "Température {dev} — 24 h",
                    "ar": "درجة حرارة {dev} — 24 ساعة", "pt": "Temperatura {dev} — 24 h",
                    "de": "Temperatur {dev} — 24 Std.", "ja": "{dev} の温度 — 24時間"},
    "refresh":     {"uk": "Оновити дані", "en": "Refresh data", "zh": "刷新数据", "hi": "डेटा रिफ्रेश करें",
                    "es": "Actualizar datos", "fr": "Actualiser les données", "ar": "تحديث البيانات",
                    "pt": "Atualizar dados", "de": "Daten aktualisieren", "ja": "データを更新"},
    "disks_n":     {"uk": "Диски ({n})", "en": "Disks ({n})", "zh": "磁盘（{n}）", "hi": "डिस्क ({n})",
                    "es": "Discos ({n})", "fr": "Disques ({n})", "ar": "الأقراص ({n})",
                    "pt": "Discos ({n})", "de": "Festplatten ({n})", "ja": "ディスク（{n}）"},
    "none":        {"uk": "Дисків не знайдено", "en": "No disks found", "zh": "未找到磁盘", "hi": "कोई डिस्क नहीं मिली",
                    "es": "No se encontraron discos", "fr": "Aucun disque trouvé", "ar": "لم يتم العثور على أقراص",
                    "pt": "Não foram encontrados discos", "de": "Keine Festplatten gefunden", "ja": "ディスクが見つかりません"},
    "not_enough":  {"uk": "Поки недостатньо даних — снапшот робиться при відкритті сторінки та кожні 15 хв (24 год ≈ 96 точок).",
                    "en": "Not enough data yet — a snapshot is taken when the page opens and every 15 min (24 h ≈ 96 points).",
                    "zh": "数据还不够 — 打开页面时以及每 15 分钟生成一次快照（24 小时 ≈ 96 个点）。",
                    "hi": "अभी पर्याप्त डेटा नहीं — पेज खोलने पर और हर 15 मिनट में स्नैपशॉट लिया जाता है (24 घंटे ≈ 96 बिंदु)।",
                    "es": "Aún no hay datos suficientes — la instantánea se toma al abrir la página y cada 15 min (24 h ≈ 96 puntos).",
                    "fr": "Pas encore assez de données — un instantané est pris à l'ouverture de la page et toutes les 15 min (24 h ≈ 96 points).",
                    "ar": "البيانات غير كافية بعد — تُؤخذ لقطة عند فتح الصفحة وكل 15 دقيقة (24 ساعة ≈ 96 نقطة).",
                    "pt": "Ainda não há dados suficientes — o instantâneo é feito ao abrir a página e a cada 15 min (24 h ≈ 96 pontos).",
                    "de": "Noch nicht genug Daten — ein Snapshot wird beim Öffnen der Seite und alle 15 Min. erstellt (24 Std. ≈ 96 Punkte).",
                    "ja": "まだデータが不足しています — ページを開いた時点と15分ごとにスナップショットが取られます（24時間 ≈ 96点）。"},
    "aria_temp24": {"uk": "температура за 24 години", "en": "temperature over 24 hours", "zh": "24 小时内的温度",
                    "hi": "24 घंटों का तापमान", "es": "temperatura de 24 horas", "fr": "température sur 24 heures",
                    "ar": "درجة الحرارة خلال 24 ساعة", "pt": "temperatura de 24 horas",
                    "de": "Temperatur über 24 Stunden", "ja": "24時間の温度"},
    "avg_max_t":   {"uk": "сер {avg}{unit} · макс {mx}{unit}", "en": "avg {avg}{unit} · max {mx}{unit}",
                    "zh": "平均 {avg}{unit} · 最高 {mx}{unit}", "hi": "औसत {avg}{unit} · अधिकतम {mx}{unit}",
                    "es": "med {avg}{unit} · máx {mx}{unit}", "fr": "moy {avg}{unit} · max {mx}{unit}",
                    "ar": "متوسط {avg}{unit} · أقصى {mx}{unit}", "pt": "méd {avg}{unit} · máx {mx}{unit}",
                    "de": "Ø {avg}{unit} · max {mx}{unit}", "ja": "平均 {avg}{unit} · 最大 {mx}{unit}"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

HIST_FILE = DATA / "smart_history.jsonl"
MAX_LINES = 3000
INTERVAL_S = 900          # фон: раз на 15 хв
WINDOW_S = 24 * 3600

_lock = threading.Lock()
_started = [False]
_last_audit = [0.0]


# ---------- збір даних ----------
def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def _glob(pattern):
    """Глоб під /sys: 'class/block/*' тощо (відносно /sys)."""
    return sorted(str(p) for p in Path("/sys").glob(pattern))


def _hwmon_for(dev_real: str):
    """hwmon-каталог, прив'язаний до диска (drivetemp для sdX, nvme-ctl для nvmeXnY)."""
    for h in _glob("class/hwmon/hwmon*"):
        link = h + "/device"
        hreal = os.path.realpath(link) if os.path.exists(link) else ""
        if hreal and (hreal in dev_real or dev_real in hreal):
            t1 = _read(f"{h}/temp1_input")
            if t1:
                try:
                    return int(t1) / 1000.0
                except ValueError:
                    pass
    return None


def _smartctl(args):
    """run_cmd-подібно, але tolerant до кодів виходу smartctl (2 = permission denied)."""
    try:
        r = subprocess.run(["smartctl"] + args, capture_output=True, text=True,
                           timeout=15, stderr=subprocess.DEVNULL)
        return r.stdout or ""
    except Exception:
        return ""


_REALLOC_RE = re.compile(r"^\s*5\s+Reallocated_Sector_Ct\s+\S+\s+(\d+)", re.M)
_PENDING_RE = re.compile(r"^\s*197\s+Current_Pending_Sector\s+\S+\s+(\d+)", re.M)
_TEMP_RE = re.compile(r"Temperature[^\d\n]*(\d+)", re.I)
_PCT_RE = re.compile(r"Percentage Used:\s*(\d+)", re.I)
_POH_RE = re.compile(r"Power On Hours[^\d\n]*([\d,.\s]+?)\s*$", re.M)
_HEALTH_RE = re.compile(r"overall-health self-assessment test result:\s*(\S+)")


def _parse_smart(out: str):
    d = {}
    m = _HEALTH_RE.search(out)
    if m:
        d["health"] = "PASSED" if "PASSED" in m.group(1).upper() else (
            "FAILED" if "FAIL" in m.group(1).upper() else m.group(1))
    m = _REALLOC_RE.search(out)
    if m: d["reallocated"] = int(m.group(1))
    m = _PENDING_RE.search(out)
    if m: d["pending"] = int(m.group(1))
    m = _PCT_RE.search(out)
    if m: d["wear"] = int(m.group(1))
    m = _POH_RE.search(out)
    if m:
        try: d["poh"] = int(m.group(1).replace(",", "").replace(".", "").replace(" ", ""))
        except ValueError: pass
    m = _TEMP_RE.search(out)
    if m: d["temp"] = int(m.group(1))
    m = re.search(r"Critical Warning:\s*0x([0-9a-fA-F]+)", out)
    if m and int(m.group(1), 16): d["critical"] = int(m.group(1), 16)
    return d


def _scan_psutil():
    """Універсальний шлях (не Linux): psutil.disk_partitions + disk_usage — розділи та заповненість."""
    disks = []
    for p in common._psutil.disk_partitions(all=False):
        try:
            u = common._psutil.disk_usage(p.mountpoint)
        except Exception:
            continue                 # недоступний розділ (порожній CD-ROM тощо) — пропускаємо
        disks.append({
            "dev": (p.device or p.mountpoint).rstrip("\\/") or p.mountpoint,
            "model": "",
            "serial": "",
            "size": u.total,
            "rota": None,            # тип носія (HDD/SSD) через psutil невідомий
            "temp": None,
            "smart": {},
            "smart_raw": "",
            "mount": p.mountpoint,
            "fstype": p.fstype or "",
            "used": u.used,
        })
    return disks


def scan_disks():
    """Список дисків: Linux — sysfs + smartctl (як зараз); інші платформи — psutil (якщо є)."""
    if not common.IS_LINUX:
        # Не Linux: sysfs/smartctl недоступні — універсальний шлях через psutil.
        # Linux-гілка нижче лишається без змін (на сервері працює як працювало).
        if common._psutil is None:
            return []
        try:
            return _scan_psutil()
        except Exception:
            return []
    disks = []
    for b in _glob("class/block/*"):
        dev = os.path.basename(b)
        if not re.match(r"^(sd[a-z]+|nvme\d+n\d+|mmcblk\d+)$", dev):
            continue
        dev_real = os.path.realpath(b)
        d = {
            "dev": dev,
            "model": _read(f"{dev_real}/device/model").strip() or _read(f"{dev_real}/model").strip(),
            "serial": _read(f"{dev_real}/device/serial").strip() or _read(f"{dev_real}/serial").strip(),
            "size": int(_read(f"{dev_real}/size") or 0) * 512,
            "rota": _read(f"{dev_real}/queue/rotational") == "1",
            "temp": _hwmon_for(dev_real),
        }
        out = _smartctl(["-a", "/dev/" + dev])
        if out and "Permission denied" not in out:
            d["smart"] = _parse_smart(out)
            d["smart_raw"] = out
            if d.get("temp") is None and d["smart"].get("temp") is not None:
                d["temp"] = d["smart"]["temp"]
        else:
            d["smart"], d["smart_raw"] = {}, ""
        disks.append(d)
    return disks


# ---------- історія ----------
def _append(rec):
    with _lock:
        try:
            lines = HIST_FILE.read_text().splitlines() if HIST_FILE.exists() else []
            lines.append(json.dumps(rec, ensure_ascii=False))
            if len(lines) > MAX_LINES:
                lines = lines[-MAX_LINES:]
            HIST_FILE.write_text("\n".join(lines) + "\n")
        except OSError:
            pass


def snapshot():
    rec = {"t": int(time.time()), "disks": {}}
    try:
        for d in scan_disks():
            if d.get("temp") is not None:
                rec["disks"][d["dev"]] = round(d["temp"], 1)
    except Exception:
        pass
    _append(rec)
    return rec


def _loop():
    while True:
        try:
            snapshot()
        except Exception:
            pass
        time.sleep(INTERVAL_S)


def _start_thread():
    if _started[0]:
        return
    _started[0] = True
    threading.Thread(target=_loop, daemon=True, name="lh-smart").start()


_start_thread()


def _read_history():
    try:
        out = []
        for line in HIST_FILE.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except (ValueError, TypeError):
                continue
        return out
    except OSError:
        return []


# ---------- спарклайн (компактна копія зі app_stats, шкала температур) ----------
def _spark(points, unit="°C"):
    """points = [(t, v)]; SVG за останні 24 год з лініями 45/55 °C."""
    now = time.time()
    pts = [(t, v) for t, v in points if isinstance(v, (int, float)) and t > now - WINDOW_S]
    if len(pts) < 2:
        return f"<p class='mut'>{_i18n.tr('smart.not_enough')}</p>"
    W, H, PAD = 720, 140, 10
    t0, t1 = pts[0][0], pts[-1][0]
    span = max(t1 - t0, 1)
    vals = [v for _, v in pts]
    lo, hi = min(vals), max(vals)
    if hi - lo < 5:
        mid = (hi + lo) / 2
        lo, hi = mid - 5, mid + 5
    lo, hi = min(lo, 44), max(hi, 56)  # щоб пороги 45/55 завжди вміщались

    def xy(t, v):
        x = PAD + (t - t0) / span * (W - 2 * PAD)
        y = H - PAD - (max(lo, min(hi, v)) - lo) / (hi - lo) * (H - 2 * PAD)
        return x, y

    def gy(v):
        return H - PAD - (v - lo) / (hi - lo) * (H - 2 * PAD)

    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(t, v) for t, v in pts))
    last_x, last_y = xy(*pts[-1])
    t0_hm = datetime.fromtimestamp(t0).strftime("%H:%M")
    t1_hm = datetime.fromtimestamp(t1).strftime("%d.%m %H:%M")
    avg = round(sum(vals) / len(vals), 1)
    mx = max(vals)
    avg_s, mx_s = f"{avg}", f"{mx:g}"  # те саме форматування, що в старому f-рядку ({avg} і {mx:g})
    guides = "".join(
        f"<line x1='{PAD}' y1='{gy(v):.1f}' x2='{W - PAD}' y2='{gy(v):.1f}' "
        f"stroke='{'#f85149' if v == 55 else '#e3b341'}' stroke-dasharray='3 5' stroke-width='1' opacity='.55'/>"
        f"<text x='{W - PAD - 2}' y='{gy(v) - 3:.1f}' fill='{'#f37' if v == 55 else '#e3b341'}' "
        f"font-size='10' text-anchor='end'>{v}°C</text>"
        for v in (45, 55) if lo <= v <= hi)
    return f"""
<svg viewBox='0 0 {W} {H}' style='width:100%;max-width:{W}px;height:auto;display:block' role='img'
     aria-label='{e(_i18n.tr('smart.aria_temp24'))}'>
  <rect x='0' y='0' width='{W}' height='{H}' rx='10' fill='#12151c'/>
  <line x1='{PAD}' y1='{H - PAD}' x2='{W - PAD}' y2='{H - PAD}' stroke='#262c38'/>
  <line x1='{PAD}' y1='{PAD}' x2='{PAD}' y2='{H - PAD}' stroke='#262c38'/>
  {guides}
  <polyline points='{poly}' fill='none' stroke='#5b8cff' stroke-width='2'
            stroke-linejoin='round' stroke-linecap='round'/>
  <circle cx='{last_x:.1f}' cy='{last_y:.1f}' r='3.5' fill='#5b8cff'/>
  <text x='{PAD + 4}' y='{PAD + 12}' fill='#8b94a6' font-size='11'>{hi:.0f}{unit}</text>
  <text x='{PAD + 4}' y='{H - PAD - 4}' fill='#8b94a6' font-size='11'>{lo:.0f}{unit}</text>
  <text x='{PAD + 4}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t0_hm}</text>
  <text x='{W - PAD - 90}' y='{H - 2}' fill='#8b94a6' font-size='11'>{t1_hm}</text>
  <text x='{W - PAD}' y='{PAD + 12}' fill='#8b94a6' font-size='11' text-anchor='end'>{_i18n.tr('smart.avg_max_t').format(avg=avg_s, mx=mx_s, unit=unit)}</text>
</svg>"""


# ---------- форматування ----------
def _fmt_size(b):
    if b >= 2**40:
        return f"{b / 2**40:.2f} {_i18n.tr('unit.tb')}"
    return f"{b / 2**30:.1f} {_i18n.tr('unit.gb')}"


def _badge(temp):
    if temp is None:
        return "<span class='mut'>—</span>"
    cls = "ok" if temp <= 45 else ("warn" if temp <= 55 else "bad")
    return f"<span class='badge {cls}'>{temp:.1f} °C</span>"


def _cnt_badge(label, n):
    if n is None:
        return (f"<div class='kv'><span>{label}</span>"
                f"<span class='mut'>{_i18n.tr('smart.unknown')}</span></div>")
    cls = "ok" if n == 0 else ("warn" if n <= 100 else "bad")
    return f"<div class='kv'><span>{label}</span><span class='badge {cls}'>{n}</span></div>"


# ---------- сторінка ----------
@router.get("/disks", response_class=HTMLResponse)
def disks_page(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    now = time.time()
    if now - _last_audit[0] > 60:  # дедуп: не спамити audit при кожному refresh
        _last_audit[0] = now
        audit("smart_view")

    disks = scan_disks()
    if not common.IS_LINUX and not disks:
        # Не-Linux платформа без даних про диски: акуратний блок замість падіння/порожніх карток
        hint = (f"<p class='mut'>{_i18n.tr('smart.hint_psutil')}</p>"
                if common._psutil is None else "")
        body = (head(_i18n.tr('smart.title'), _i18n.tr('smart.sub_nolinux'))
                + f"<div class='top-note'><b>{_i18n.tr('smart.no_disks_platform')}</b> "
                  f"{_i18n.tr('smart.only_linux').format(name=e(common.PLATFORM_NAME))}"
                + hint + "</div>")
        return page(_i18n.tr('nav.disks'), body, "/disks")
    snapshot()  # знімок при кожному відкритті сторінки
    hist = [r for r in _read_history() if isinstance(r, dict) and isinstance(r.get("t"), (int, float))]

    # --- top-note: доступ до smartctl ---
    blocked = not any(d.get("smart_raw") for d in disks)
    smart_note = ""
    if blocked and common.IS_LINUX:  # порада про групу disk/smartctl — тільки Linux
        devs = "\n".join(f"sudo smartctl -a /dev/{d['dev']}" for d in disks) or "sudo smartctl -a /dev/sda"
        smart_note = (f"<div class='top-note'><b>{_i18n.tr('smart.blocked_t')}</b> "
                      f"{_i18n.tr('smart.blocked_b')}"
                      f"<pre>sudo usermod -aG disk user</pre>"
                      f"<span class='mut'>{_i18n.tr('smart.relogin_hint')}</span>"
                      f"<p class='mut' style='margin:8px 0 2px'>{_i18n.tr('smart.manual_view')}</p>"
                      f"<pre>{e(devs)}</pre></div>")
    # --- попередження по дисках ---
    warns = ""
    warn_cards = ""
    for d in disks:
        s = d.get("smart", {})
        msgs = []
        lvl = "warn"
        if s.get("reallocated", 0) > 0:
            msgs.append(_i18n.tr('smart.warn_realloc')
                        .format(dev=e(d['dev']), n=s['reallocated']))
        if s.get("pending", 0) > 0:
            msgs.append(_i18n.tr('smart.warn_pending')
                        .format(dev=e(d['dev']), n=s['pending']))
        if d.get("temp") is not None and d["temp"] > 55:
            lvl = "bad"
            msgs.append(_i18n.tr('smart.warn_temp')
                        .format(dev=e(d['dev']), n=f"{d['temp']:.0f}"))
        if s.get("health") == "FAILED":
            lvl = "bad"
            msgs.append(_i18n.tr('smart.warn_failed').format(dev=e(d['dev'])))
        if s.get("critical"):
            lvl = "bad"
            msgs.append(_i18n.tr('smart.warn_critical')
                        .format(dev=e(d['dev']), h=f"{s['critical']:x}"))
        if msgs:
            warn_cards += "".join(f"<div class='top-note {lvl}'>{m}</div>" for m in msgs)
    if warn_cards:
        warns = f"<h2>{_i18n.tr('smart.warnings')}</h2>" + warn_cards

    # --- картки ---
    cards = ""
    for d in disks:
        s = d.get("smart", {})
        hcls = {"PASSED": "ok", "FAILED": "bad"}.get(s.get("health"), "")
        htxt = s.get("health") or _i18n.tr('smart.unknown')
        if d["rota"]:
            type_txt = _i18n.tr('smart.hdd')
        elif d["rota"] is not None:
            type_txt = _i18n.tr('smart.ssd')
        else:
            type_txt = _i18n.tr('smart.unknown')
        if d["serial"]:
            serial_cell = e(d["serial"])
        else:
            # підказка в атрибуті — через e(); решта вставляється сирою
            serial_cell = (f"<span class=mut>— <i data-tip=\"{e(_i18n.tr('smart.tip_serial'))}\">"
                           f"{_i18n.tr('smart.no_access')}</i></span>")
        rows = (f"<div class='kv'><span>{_i18n.tr('smart.model')}</span><b>{e(d['model'] or '—')}</b></div>"
                f"<div class='kv'><span>{_i18n.tr('smart.serial')}</span>"
                f"<b>{serial_cell}</b></div>"
                f"<div class='kv'><span>{_i18n.tr('smart.size')}</span><b>{_fmt_size(d['size']) if d['size'] else '—'}</b></div>"
                f"<div class='kv'><span>{_i18n.tr('smart.type')}</span><span class='mut'>{type_txt}</span></div>"
                f"<div class='kv'><span>{_i18n.tr('smart.temp')}</span>{_badge(d.get('temp'))}</div>")
        if d.get("mount"):   # psutil-шлях: точка монтування, ФС і заповненість
            rows += (f"<div class='kv'><span>{_i18n.tr('smart.mount')}</span><b>{e(d['mount'])}</b></div>"
                     f"<div class='kv'><span>{_i18n.tr('smart.fstype')}</span>"
                     f"<span class='mut'>{e(d.get('fstype') or '—')}</span></div>"
                     f"<div class='kv'><span>{_i18n.tr('smart.filled')}</span>"
                     f"<b>{_fmt_size(d.get('used') or 0)} / {_fmt_size(d.get('size') or 0)}</b></div>")
        rows += _cnt_badge(_i18n.tr('smart.realloc_label'), s.get("reallocated"))
        rows += _cnt_badge(_i18n.tr('smart.pending_label'), s.get("pending"))
        if s.get("wear") is not None:
            rows += (f"<div class='kv'><span>{_i18n.tr('smart.wear')}</span>"
                     f"<span class='badge {'ok' if s['wear'] <= 80 else ('warn' if s['wear'] <= 95 else 'bad')}'>{s['wear']}%</span></div>")
        if s.get("poh") is not None:
            poh_s = f"{s['poh']:,}".replace(",", " ")  # роздільник тисяч замінюється на пробіл, як раніше
            rows += (f"<div class='kv'><span>{_i18n.tr('smart.poh')}</span>"
                     f"<b>{_i18n.tr('smart.hours').format(n=poh_s)}</b></div>")
        if d["rota"] and d.get("temp") is None:
            rows += (f"<div class='kv'><span>{_i18n.tr('smart.temp_hdd')}</span>"
                     f"<span class='mut' data-tip='{e(_i18n.tr('smart.tip_drivetemp'))}'>"
                     f"{_i18n.tr('smart.need_drivetemp')}</span></div>")
        details = ""
        if d.get("smart_raw"):
            details = (f"<details style='margin-top:8px'><summary class='mut' style='cursor:pointer'>"
                       f"{_i18n.tr('smart.raw_summary').format(dev=e(d['dev']))}</summary>"
                       f"<pre style='max-height:420px;overflow-y:auto'>{e(d['smart_raw'])}</pre></details>")
        cards += f"<div class='card stat'><div class='kv' style='border:none'><b>{e(d['dev'])}</b>" \
                 f"<span class='badge {hcls}'>{htxt}</span></div>{rows}{details}</div>"

    # --- спарклайни по кожному диску ---
    sparks = ""
    for d in disks:
        pts = [(r["t"], (r.get("disks") or {}).get(d["dev"]))
               for r in hist if isinstance(r.get("disks"), dict)]
        pts = [(t, v) for t, v in pts if v is not None]
        sparks += (f"<h2>{_i18n.tr('smart.temp24h').format(dev=e(d['dev']))}</h2>"
                   f"<div class='card'>{_spark(pts)}</div>")

    upd = (f"<form method='get' action='/disks' style='margin:12px 0 0'>"
           f"<button>{_i18n.tr('smart.refresh')}</button></form>")
    empty = f"<p class=mut>{_i18n.tr('smart.none')}</p>"
    body = (head(_i18n.tr('smart.title'), _i18n.tr('smart.sub'))
            + smart_note + upd + warns
            + f"<h2>{_i18n.tr('smart.disks_n').format(n=len(disks))}</h2><div class='grid'>{cards or empty}</div>"
            + sparks)
    return page(_i18n.tr('nav.disks'), body, "/disks")
