#!/usr/bin/env python3
"""LocalHub v2 — каталог моделей Ollama Library: фільтри, пошук, pull з live-прогресом,
серверний пошук по Hugging Face + Ollama Library, перевірка HF-репозиторіїв."""
import json, re, textwrap, time, uuid, urllib.request
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import (DATA, HOST_IP, audit, e, fmt_size, head, ollama_api, page,
                    read_json_compat, run_cmd, session_ok, set_ip)
from app_models import MODEL_NAME_RE, POLL_JS, _pull_worker, pull_jobs
from app_installer import (INSTALLS_DIR, NAME_RE, _do_deploy, _load_index,
                           validate_compose)


# ---------- i18n: ключі модуля catalog (реєстрація на рівні імпорту) ----------
# Описи позицій каталогу (desc/why у CATALOG_SEED і SERVICES_SEED) — контент,
# не перекладаються (рішення власника) і лишаються сирими в даних.
_i18n.register("catalog", {
    "cat_chat": {"uk": "чат", "en": "chat", "zh": "聊天", "hi": "चैट",
                 "es": "Chat", "fr": "Chat", "ar": "دردشة", "pt": "Chat",
                 "de": "Chat", "ja": "チャット"},
    "cat_coder": {"uk": "код", "en": "code", "zh": "代码", "hi": "कोड",
                  "es": "Código", "fr": "Code", "ar": "الكود", "pt": "Código",
                  "de": "Code", "ja": "コード"},
    "cat_reasoning": {"uk": "reasoning", "en": "reasoning", "zh": "reasoning", "hi": "reasoning",
                      "es": "reasoning", "fr": "reasoning", "ar": "reasoning", "pt": "reasoning",
                      "de": "reasoning", "ja": "reasoning"},
    "cat_embedding": {"uk": "embedding", "en": "embedding", "zh": "embedding", "hi": "embedding",
                      "es": "embedding", "fr": "embedding", "ar": "embedding", "pt": "embedding",
                      "de": "embedding", "ja": "embedding"},
    "cat_vision": {"uk": "vision", "en": "vision", "zh": "vision", "hi": "vision",
                   "es": "vision", "fr": "vision", "ar": "vision", "pt": "vision",
                   "de": "vision", "ja": "vision"},
    "cat_uncensored": {"uk": "необмежені", "en": "uncensored", "zh": "无审查", "hi": "असेंसर्ड",
                       "es": "sin censura", "fr": "sans censure", "ar": "غير مقيّدة",
                       "pt": "sem censura", "de": "unzensiert", "ja": "無検閲"},
    "svc_cat_media": {"uk": "Медіа", "en": "Media", "zh": "媒体", "hi": "मीडिया",
                      "es": "Medios", "fr": "Médias", "ar": "وسائط", "pt": "Media",
                      "de": "Medien", "ja": "メディア"},
    "svc_cat_files": {"uk": "Файли", "en": "Files", "zh": "文件", "hi": "फ़ाइलें",
                      "es": "Archivos", "fr": "Fichiers", "ar": "الملفات", "pt": "Ficheiros",
                      "de": "Dateien", "ja": "ファイル"},
    "svc_cat_net": {"uk": "Мережа і безпека", "en": "Network and security", "zh": "网络与安全",
                    "hi": "नेटवर्क और सुरक्षा", "es": "Red y seguridad", "fr": "Réseau et sécurité",
                    "ar": "الشبكة والأمان", "pt": "Rede e segurança",
                    "de": "Netzwerk und Sicherheit", "ja": "ネットワークとセキュリティ"},
    "svc_cat_dev": {"uk": "Розробка", "en": "Development", "zh": "开发", "hi": "विकास",
                    "es": "Desarrollo", "fr": "Développement", "ar": "التطوير",
                    "pt": "Desenvolvimento", "de": "Entwicklung", "ja": "開発"},
    "svc_why": {"uk": "Коли варто:", "en": "When it helps:", "zh": "何时值得：", "hi": "कब उपयोगी है:",
                "es": "Cuándo merece la pena:", "fr": "Quand c'est utile :", "ar": "متى يكون مفيدًا:",
                "pt": "Quando vale a pena:", "de": "Wann es sich lohnt:", "ja": "いつ有用か："},
    "svc_site": {"uk": "Сайт", "en": "Website", "zh": "网站", "hi": "वेबसाइट",
                 "es": "Sitio web", "fr": "Site", "ar": "الموقع", "pt": "Site",
                 "de": "Website", "ja": "サイト"},
    "svc_port": {"uk": " · порт <b>{port}</b> на {ip}</p>",
                 "en": " · port <b>{port}</b> on {ip}</p>",
                 "zh": " · 端口 <b>{port}</b> 于 {ip}</p>",
                 "hi": " · पोर्ट <b>{port}</b> {ip} पर</p>",
                 "es": " · puerto <b>{port}</b> en {ip}</p>",
                 "fr": " · port <b>{port}</b> sur {ip}</p>",
                 "ar": " · المنفذ <b>{port}</b> على {ip}</p>",
                 "pt": " · porta <b>{port}</b> em {ip}</p>",
                 "de": " · Port <b>{port}</b> auf {ip}</p>",
                 "ja": " · ポート <b>{port}</b> {ip} 上</p>"},
    "svc_compose": {"uk": "docker-compose (готовий)", "en": "docker-compose (ready)",
                    "zh": "docker-compose（现成）", "hi": "docker-compose (तैयार)",
                    "es": "docker-compose (listo)", "fr": "docker-compose (prêt)",
                    "ar": "docker-compose (جاهز)", "pt": "docker-compose (pronto)",
                    "de": "docker-compose (fertig)", "ja": "docker-compose（完成済み）"},
    "svc_installed_tip": {"uk": "Сервіс із таким slug уже є у DATA/installs/index.json",
                          "en": "A service with this slug is already in DATA/installs/index.json",
                          "zh": "具有此 slug 的服务已存在于 DATA/installs/index.json",
                          "hi": "इस slug वाली सेवा पहले से DATA/installs/index.json में है",
                          "es": "Ya hay un servicio con este slug en DATA/installs/index.json",
                          "fr": "Un service avec ce slug est déjà dans DATA/installs/index.json",
                          "ar": "توجد خدمة بهذا الـ slug بالفعل في DATA/installs/index.json",
                          "pt": "Já existe um serviço com este slug em DATA/installs/index.json",
                          "de": "Ein Dienst mit diesem Slug ist bereits in DATA/installs/index.json",
                          "ja": "この slug のサービスは DATA/installs/index.json に既にあります"},
    "svc_installed": {"uk": "встановлено", "en": "installed", "zh": "已安装", "hi": "स्थापित",
                      "es": "instalado", "fr": "installé", "ar": "مُثبَّت", "pt": "instalado",
                      "de": "installiert", "ja": "インストール済み"},
    # текст іде в confirm('...') — без апострофів у перекладах (ламає JS-рядок)
    "svc_install_confirm": {"uk": "Встановити «{name}»? docker compose -p {slug} up -d (до 300 с).",
                            "en": "Install «{name}»? docker compose -p {slug} up -d (up to 300 s).",
                            "zh": "安装「{name}」？docker compose -p {slug} up -d（最多 300 秒）。",
                            "hi": "«{name}» इंस्टॉल करें? docker compose -p {slug} up -d (300 सेकंड तक)।",
                            "es": "¿Instalar «{name}»? docker compose -p {slug} up -d (hasta 300 s).",
                            "fr": "Installer « {name} » ? docker compose -p {slug} up -d (300 s max).",
                            "ar": "تثبيت «{name}»؟ docker compose -p {slug} up -d (حتى 300 ثانية).",
                            "pt": "Instalar «{name}»? docker compose -p {slug} up -d (até 300 s).",
                            "de": "„{name}“ installieren? docker compose -p {slug} up -d (bis 300 s).",
                            "ja": "「{name}」をインストールしますか？docker compose -p {slug} up -d（最大 300 秒）。"},
    "svc_install_btn": {"uk": "Встановити", "en": "Install", "zh": "安装", "hi": "इंस्टॉल करें",
                        "es": "Instalar", "fr": "Installer", "ar": "تثبيت", "pt": "Instalar",
                        "de": "Installieren", "ja": "インストール"},
    "pill_all": {"uk": "всі ({n})", "en": "all ({n})", "zh": "全部（{n}）", "hi": "सभी ({n})",
                 "es": "todos ({n})", "fr": "tous ({n})", "ar": "الكل ({n})", "pt": "todos ({n})",
                 "de": "alle ({n})", "ja": "すべて（{n}）"},
    "svc_empty": {"uk": "Каталог порожній.", "en": "The catalog is empty.", "zh": "目录为空。",
                  "hi": "कैटलॉग खाली है।", "es": "El catálogo está vacío.", "fr": "Le catalogue est vide.",
                  "ar": "الكتالوج فارغ.", "pt": "O catálogo está vazio.", "de": "Der Katalog ist leer.",
                  "ja": "カタログは空です。"},
    "svc_h2": {"uk": "Рекомендовані сервіси", "en": "Recommended services", "zh": "推荐服务",
               "hi": "अनुशंसित सेवाएँ", "es": "Servicios recomendados", "fr": "Services recommandés",
               "ar": "الخدمات الموصى بها", "pt": "Serviços recomendados",
               "de": "Empfohlene Dienste", "ja": "おすすめサービス"},
    "svc_intro": {"uk": "Готові мінімальні docker-compose для популярних self-hosted сервісів: "
                        "порти на {ip}, named volumes, офіційні образи. Встановлення — "
                        "docker compose -p &lt;slug&gt; up -d у ~/infra/installs "
                        "(керує списком на сторінці «Встановлення»).",
                  "en": "Ready-made minimal docker-compose files for popular self-hosted services: "
                        "ports on {ip}, named volumes, official images. Install — "
                        "docker compose -p &lt;slug&gt; up -d in ~/infra/installs "
                        "(managed by the list on the «Install» page).",
                  "zh": "为热门自托管服务准备的现成最小 docker-compose：端口在 {ip}，named volumes，官方镜像。"
                        "安装 — 在 ~/infra/installs 中执行 docker compose -p &lt;slug&gt; up -d"
                        "（由「安装」页面的列表管理）。",
                  "hi": "लोकप्रिय सेल्फ-होस्टेड सेवाओं के लिए तैयार न्यूनतम docker-compose: "
                        "पोर्ट {ip} पर, named volumes, आधिकारिक इमेज। इंस्टॉल — ~/infra/installs में "
                        "docker compose -p &lt;slug&gt; up -d («इंस्टॉल» पृष्ठ की सूची द्वारा प्रबंधित)।",
                  "es": "docker-compose mínimos listos para servicios self-hosted populares: "
                        "puertos en {ip}, named volumes, imágenes oficiales. Instalación — "
                        "docker compose -p &lt;slug&gt; up -d en ~/infra/installs "
                        "(gestionado por la lista de la página «Instalar»).",
                  "fr": "docker-compose minimaux prêts à l'emploi pour des services self-hosted "
                        "populaires : ports sur {ip}, named volumes, images officielles. Installation — "
                        "docker compose -p &lt;slug&gt; up -d dans ~/infra/installs "
                        "(géré par la liste de la page « Installation »).",
                  "ar": "ملفات docker-compose جاهزة وبسيطة للخدمات المستضافة ذاتيًا الشهيرة: "
                        "المنافذ على {ip}، named volumes، صور رسمية. التثبيت — "
                        "docker compose -p &lt;slug&gt; up -d في ~/infra/installs "
                        "(يديره القائمة في صفحة «التثبيت»).",
                  "pt": "docker-compose mínimos prontos para serviços self-hosted populares: "
                        "portas em {ip}, named volumes, imagens oficiais. Instalação — "
                        "docker compose -p &lt;slug&gt; up -d em ~/infra/installs "
                        "(gerido pela lista na página «Instalar»).",
                  "de": "Fertige minimale docker-compose-Dateien für beliebte self-hosted Dienste: "
                        "Ports auf {ip}, named Volumes, offizielle Images. Installation — "
                        "docker compose -p &lt;slug&gt; up -d in ~/infra/installs "
                        "(verwaltet durch die Liste auf der Seite „Installation“).",
                  "ja": "人気のセルフホストサービス向けの完成済み最小 docker-compose：ポートは {ip}、"
                        "named volumes、公式イメージ。インストール — ~/infra/installs で "
                        "docker compose -p &lt;slug&gt; up -d（「インストール」ページのリストで管理）。"},
    "svc_note_err": {"uk": "Невідомий сервіс каталогу.", "en": "Unknown catalog service.",
                     "zh": "未知的服务目录项。", "hi": "अज्ञात कैटलॉग सेवा।",
                     "es": "Servicio de catálogo desconocido.", "fr": "Service du catalogue inconnu.",
                     "ar": "خدمة غير معروفة في الكتالوج.", "pt": "Serviço de catálogo desconhecido.",
                     "de": "Unbekannter Katalog-Dienst.", "ja": "カタログにないサービスです。"},
    "svc_note_bad": {"uk": "Compose відхилено валідацією (заборонені host-шляхи). Повідомте про це — дані каталогу фіксовані.",
                     "en": "Compose rejected by validation (host paths are forbidden). Please report this — the catalog data is fixed.",
                     "zh": "Compose 未通过校验（禁止 host 路径）。请报告此问题——目录数据是固定的。",
                     "hi": "Compose सत्यापन में अस्वीकृत (host पथ मनाही हैं)। कृपया इसकी रिपोर्ट करें — कैटलॉग डेटा निश्चित है।",
                     "es": "Compose rechazado por la validación (rutas host prohibidas). Repórtelo — los datos del catálogo son fijos.",
                     "fr": "Compose rejeté par la validation (chemins host interdits). Signalez-le — les données du catalogue sont fixes.",
                     "ar": "تم رفض Compose بواسطة التحقق (مسارات host ممنوعة). أبلغ عن هذا — بيانات الكتالوج ثابتة.",
                     "pt": "Compose rejeitado pela validação (caminhos host proibidos). Comunique isto — os dados do catálogo são fixos.",
                     "de": "Compose bei der Validierung abgelehnt (Host-Pfade verboten). Bitte melden — die Katalogdaten sind fest.",
                     "ja": "Compose が検証で拒否されました（host パスは禁止）。ご報告ください——カタログデータは固定です。"},
    "svc_note_dup": {"uk": "Цей сервіс уже є у списку встановлених (/install).",
                     "en": "This service is already in the installed list (/install).",
                     "zh": "此服务已在已安装列表中（/install）。",
                     "hi": "यह सेवा पहले से इंस्टॉल सूची में है (/install)।",
                     "es": "Este servicio ya está en la lista de instalados (/install).",
                     "fr": "Ce service est déjà dans la liste des services installés (/install).",
                     "ar": "هذه الخدمة موجودة بالفعل في قائمة المثبتة (/install).",
                     "pt": "Este serviço já está na lista de instalados (/install).",
                     "de": "Dieser Dienst ist bereits in der Installationsliste (/install).",
                     "ja": "このサービスは既にインストール済みリストにあります（/install）。"},
    "svc_note_ok": {"uk": "«{name}» встановлено (docker compose -p {slug} up -d). Порт — в описі сервісу вище.",
                    "en": "«{name}» installed (docker compose -p {slug} up -d). The port is in the service description above.",
                    "zh": "「{name}」已安装（docker compose -p {slug} up -d）。端口见上方服务描述。",
                    "hi": "«{name}» स्थापित हुआ (docker compose -p {slug} up -d)। पोर्ट ऊपर सेवा विवरण में है।",
                    "es": "«{name}» instalado (docker compose -p {slug} up -d). El puerto está en la descripción del servicio de arriba.",
                    "fr": "« {name} » installé (docker compose -p {slug} up -d). Le port est dans la description du service ci-dessus.",
                    "ar": "تم تثبيت «{name}» (docker compose -p {slug} up -d). المنفذ في وصف الخدمة أعلاه.",
                    "pt": "«{name}» instalado (docker compose -p {slug} up -d). A porta está na descrição do serviço acima.",
                    "de": "«{name}» installiert (docker compose -p {slug} up -d). Der Port steht in der Dienstbeschreibung oben.",
                    "ja": "「{name}」をインストールしました（docker compose -p {slug} up -d）。ポートは上のサービス説明にあります。"},
    "svc_note_fail": {"uk": "Помилка встановлення «{name}» (статус: {status}). Подробиці — у docker виводі на сторінці «Встановлення».",
                      "en": "Error installing «{name}» (status: {status}). Details — in the docker output on the «Install» page.",
                      "zh": "安装「{name}」出错（状态：{status}）。详情见「安装」页面的 docker 输出。",
                      "hi": "«{name}» इंस्टॉल में त्रुटि (स्थिति: {status})। विवरण — «इंस्टॉल» पृष्ठ पर docker आउटपुट में।",
                      "es": "Error al instalar «{name}» (estado: {status}). Detalles — en la salida de docker en la página «Instalar».",
                      "fr": "Erreur d'installation de « {name} » (statut : {status}). Détails — dans la sortie docker sur la page « Installation ».",
                      "ar": "خطأ في تثبيت «{name}» (الحالة: {status}). التفاصيل — في مخرجات docker في صفحة «التثبيت».",
                      "pt": "Erro ao instalar «{name}» (estado: {status}). Detalhes — na saída do docker na página «Instalar».",
                      "de": "Fehler bei der Installation von «{name}» (Status: {status}). Details — in der Docker-Ausgabe auf der Seite „Installation“.",
                      "ja": "「{name}」のインストールでエラー（状態：{status}）。詳細は「インストール」ページの docker 出力を参照。"},
    "hf_cdn_note": {"uk": "Файловий CDN Hugging Face заблокований на цьому сервері — завантаж "
                          "потрібний файл на своєму ПК з hf.co і імпортуй на сторінці "
                          "<a href='/models'>Моделі</a> через «Імпорт GGUF».",
                    "en": "The Hugging Face file CDN is blocked on this server — download the needed "
                          "file to your PC from hf.co and import it on the <a href='/models'>Models</a> "
                          "page via «Import GGUF».",
                    "zh": "Hugging Face 文件 CDN 在此服务器上被封锁——请从 hf.co 把所需文件下载到自己的电脑，"
                          "然后在 <a href='/models'>模型</a> 页面通过「导入 GGUF」导入。",
                    "hi": "इस सर्वर पर Hugging Face फ़ाइल CDN अवरोधित है — आवश्यक फ़ाइल अपने PC पर hf.co से "
                          "डाउनलोड करें और <a href='/models'>मॉडल</a> पृष्ठ पर «GGUF आयात» से आयात करें।",
                    "es": "El CDN de archivos de Hugging Face está bloqueado en este servidor — descarga "
                          "el archivo necesario en tu PC desde hf.co e impórtalo en la página "
                          "<a href='/models'>Modelos</a> mediante «Importar GGUF».",
                    "fr": "Le CDN de fichiers de Hugging Face est bloqué sur ce serveur — téléchargez le "
                          "fichier nécessaire sur votre PC depuis hf.co et importez-le sur la page "
                          "<a href='/models'>Modèles</a> via « Import GGUF ».",
                    "ar": "CDN ملفات Hugging Face محجوب على هذا الخادم — نزّل الملف المطلوب على حاسوبك من "
                          "hf.co واستورده في صفحة <a href='/models'>النماذج</a> عبر «استيراد GGUF».",
                    "pt": "O CDN de ficheiros do Hugging Face está bloqueado neste servidor — descarregue "
                          "o ficheiro necessário no seu PC a partir de hf.co e importe-o na página "
                          "<a href='/models'>Modelos</a> via «Importar GGUF».",
                    "de": "Das Hugging Face-Datei-CDN ist auf diesem Server blockiert — laden Sie die "
                          "benötigte Datei von hf.co auf Ihren PC und importieren Sie sie auf der Seite "
                          "<a href='/models'>Modelle</a> über „GGUF-Import“.",
                    "ja": "このサーバーでは Hugging Face のファイル CDN がブロックされています — 必要なファイルを "
                          "hf.co から自分の PC にダウンロードし、<a href='/models'>モデル</a>ページの"
                          "「GGUF インポート」から取り込んでください。"},
    "card_installed": {"uk": "встановлена", "en": "installed", "zh": "已安装", "hi": "स्थापित",
                       "es": "instalada", "fr": "installée", "ar": "مُثبَّتة", "pt": "instalada",
                       "de": "installiert", "ja": "インストール済み"},
    "card_unc_tip": {"uk": "Модель без відмов-цензури", "en": "Model without refusal-censorship",
                     "zh": "无拒绝审查的模型", "hi": "बिना इनकार-सेंसरशिप वाला मॉडल",
                     "es": "Modelo sin negativas ni censura", "fr": "Modèle sans refus ni censure",
                     "ar": "نموذج بدون رفض أو رقابة", "pt": "Modelo sem recusas nem censura",
                     "de": "Modell ohne Verweigerungs-Zensur", "ja": "拒否・検閲なしのモデル"},
    "tip_tag": {"uk": "Тег кванту/розміру", "en": "Quant/size tag", "zh": "量化/大小标签",
                "hi": "क्वांट/आकार टैग", "es": "Etiqueta de cuantización/tamaño",
                "fr": "Étiquette de quant/taille", "ar": "وسم التكميم/الحجم",
                "pt": "Etiqueta de quant/tamanho", "de": "Quantisierungs-/Größen-Tag",
                "ja": "量子化/サイズタグ"},
    "tip_pull": {"uk": "ollama pull у фоні; прогрес — угорі сторінки",
                 "en": "ollama pull in the background; progress at the top of the page",
                 "zh": "后台 ollama pull；进度在页面顶部",
                 "hi": "ollama pull बैकग्राउंड में; प्रगति पृष्ठ के ऊपर",
                 "es": "ollama pull en segundo plano; el progreso arriba en la página",
                 "fr": "ollama pull en arrière-plan ; la progression en haut de la page",
                 "ar": "ollama pull في الخلفية؛ التقدم أعلى الصفحة",
                 "pt": "ollama pull em segundo plano; o progresso no topo da página",
                 "de": "ollama pull im Hintergrund; Fortschritt oben auf der Seite",
                 "ja": "ollama pull をバックグラウンドで実行。進行状況はページ上部"},
    "ollama_no_reply": {"uk": "ollama.com не відповів (curl порожній)",
                        "en": "ollama.com did not respond (empty curl output)",
                        "zh": "ollama.com 无响应（curl 输出为空）",
                        "hi": "ollama.com ने जवाब नहीं दिया (curl आउटपुट खाली)",
                        "es": "ollama.com no respondió (curl vacío)",
                        "fr": "ollama.com n'a pas répondu (curl vide)",
                        "ar": "ollama.com لم يرد (مخرجات curl فارغة)",
                        "pt": "ollama.com não respondeu (curl vazio)",
                        "de": "ollama.com hat nicht geantwortet (curl leer)",
                        "ja": "ollama.com が応答しません（curl 出力が空）"},
    "err_name": {"uk": "Некоректне імʼя моделі.", "en": "Invalid model name.", "zh": "模型名称无效。",
                 "hi": "अमान्य मॉडल नाम।", "es": "Nombre de modelo no válido.", "fr": "Nom de modèle invalide.",
                 "ar": "اسم النموذج غير صالح.", "pt": "Nome de modelo inválido.", "de": "Ungültiger Modellname.",
                 "ja": "モデル名が不正です。"},
    "title_all": {"uk": "Всі моделі ({n}) · сторінка {pg} з {pages}",
                  "en": "All models ({n}) · page {pg} of {pages}",
                  "zh": "全部模型（{n}）· 第 {pg} 页，共 {pages} 页",
                  "hi": "सभी मॉडल ({n}) · पृष्ठ {pg} / {pages}",
                  "es": "Todos los modelos ({n}) · página {pg} de {pages}",
                  "fr": "Tous les modèles ({n}) · page {pg} sur {pages}",
                  "ar": "جميع النماذج ({n}) · صفحة {pg} من {pages}",
                  "pt": "Todos os modelos ({n}) · página {pg} de {pages}",
                  "de": "Alle Modelle ({n}) · Seite {pg} von {pages}",
                  "ja": "すべてのモデル（{n}）· {pages} ページ中 {pg} ページ"},
    "page_prev": {"uk": "Попередня", "en": "Previous", "zh": "上一页", "hi": "पिछला",
                  "es": "Anterior", "fr": "Précédente", "ar": "السابق", "pt": "Anterior",
                  "de": "Vorherige", "ja": "前へ"},
    "page_next": {"uk": "Наступна", "en": "Next", "zh": "下一页", "hi": "अगला",
                  "es": "Siguiente", "fr": "Suivante", "ar": "التالي", "pt": "Seguinte",
                  "de": "Nächste", "ja": "次へ"},
    # лічильник у заголовку — span#q-n: клієнтський фільтр #q (filterCards
    # у CAT_JS) оновлює його за фактично видимими картками
    "title_rec": {"uk": "Рекомендовані для 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "en": "Recommended for 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "zh": "推荐用于 11GB VRAM（<span id='q-n'>{n}</span>）",
                  "hi": "11GB VRAM के लिए अनुशंसित (<span id='q-n'>{n}</span>)",
                  "es": "Recomendados para 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "fr": "Recommandés pour 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "ar": "موصى بها لـ 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "pt": "Recomendados para 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "de": "Empfohlen für 11GB VRAM (<span id='q-n'>{n}</span>)",
                  "ja": "11GB VRAM 向けのおすすめ（<span id='q-n'>{n}</span>）"},
    "empty_cat": {"uk": "Немає моделей у цій категорії.", "en": "No models in this category.",
                  "zh": "该类别中没有模型。", "hi": "इस श्रेणी में कोई मॉडल नहीं।",
                  "es": "No hay modelos en esta categoría.", "fr": "Aucun modèle dans cette catégorie.",
                  "ar": "لا توجد نماذج في هذه الفئة.", "pt": "Não há modelos nesta categoria.",
                  "de": "Keine Modelle in dieser Kategorie.", "ja": "このカテゴリにモデルはありません。"},
    "show_all": {"uk": "Показати всі ({n})", "en": "Show all ({n})", "zh": "显示全部（{n}）",
                 "hi": "सभी दिखाएँ ({n})", "es": "Mostrar todos ({n})", "fr": "Tout afficher ({n})",
                 "ar": "إظهار الكل ({n})", "pt": "Mostrar todos ({n})", "de": "Alle anzeigen ({n})",
                 "ja": "すべて表示（{n}）"},
    "ph_search": {"uk": "Пошук в інтернеті: Hugging Face + Ollama Library…",
                  "en": "Web search: Hugging Face + Ollama Library…",
                  "zh": "网络搜索：Hugging Face + Ollama Library…",
                  "hi": "वेब खोज: Hugging Face + Ollama Library…",
                  "es": "Búsqueda web: Hugging Face + Ollama Library…",
                  "fr": "Recherche web : Hugging Face + Ollama Library…",
                  "ar": "بحث في الويب: Hugging Face + Ollama Library…",
                  "pt": "Pesquisa na web: Hugging Face + Ollama Library…",
                  "de": "Websuche: Hugging Face + Ollama Library…",
                  "ja": "ウェブ検索：Hugging Face + Ollama Library…"},
    "btn_search": {"uk": "Шукати", "en": "Search", "zh": "搜索", "hi": "खोजें",
                   "es": "Buscar", "fr": "Rechercher", "ar": "بحث", "pt": "Pesquisar",
                   "de": "Suchen", "ja": "検索"},
    "hf_h2": {"uk": "Імпорт з Hugging Face", "en": "Import from Hugging Face",
              "zh": "从 Hugging Face 导入", "hi": "Hugging Face से आयात",
              "es": "Importar de Hugging Face", "fr": "Importer depuis Hugging Face",
              "ar": "استيراد من Hugging Face", "pt": "Importar do Hugging Face",
              "de": "Import aus Hugging Face", "ja": "Hugging Face からインポート"},
    "tip_hf_url": {"uk": "Посилання на модель або репозиторій hf.co / huggingface.co",
                   "en": "Link to a model or repository on hf.co / huggingface.co",
                   "zh": "模型或仓库链接（hf.co / huggingface.co）",
                   "hi": "hf.co / huggingface.co पर मॉडल या रिपॉज़िटरी का लिंक",
                   "es": "Enlace a un modelo o repositorio de hf.co / huggingface.co",
                   "fr": "Lien vers un modèle ou dépôt hf.co / huggingface.co",
                   "ar": "رابط نموذج أو مستودع على hf.co / huggingface.co",
                   "pt": "Ligação para um modelo ou repositório hf.co / huggingface.co",
                   "de": "Link zu einem Modell oder Repository auf hf.co / huggingface.co",
                   "ja": "hf.co / huggingface.co のモデルまたはリポジトリへのリンク"},
    "btn_check": {"uk": "Перевірити", "en": "Check", "zh": "检查", "hi": "जाँचें",
                  "es": "Comprobar", "fr": "Vérifier", "ar": "تحقق", "pt": "Verificar",
                  "de": "Prüfen", "ja": "確認"},
    "hf_check_note": {"uk": "Перевірка через HF API: назва, завантаження, GGUF-файли з розмірами. "
                            "Для ollama-імен користуйтесь пошуком і pull-кнопками.",
                      "en": "Check via the HF API: name, downloads, GGUF files with sizes. "
                            "For ollama names use the search and pull buttons.",
                      "zh": "通过 HF API 检查：名称、下载量、GGUF 文件及大小。ollama 名称请使用搜索和 pull 按钮。",
                      "hi": "HF API द्वारा जाँच: नाम, डाउनलोड, आकार सहित GGUF फ़ाइलें। "
                            "ollama नामों के लिए खोज और pull बटन का उपयोग करें।",
                      "es": "Comprobación vía HF API: nombre, descargas, archivos GGUF con tamaños. "
                            "Para nombres de ollama use la búsqueda y los botones de pull.",
                      "fr": "Vérification via l'API HF : nom, téléchargements, fichiers GGUF avec tailles. "
                            "Pour les noms ollama, utilisez la recherche et les boutons pull.",
                      "ar": "تحقق عبر HF API: الاسم، التنزيلات، ملفات GGUF مع الأحجام. "
                            "لأسماء ollama استخدم البحث وأزرار pull.",
                      "pt": "Verificação via HF API: nome, downloads, ficheiros GGUF com tamanhos. "
                            "Para nomes ollama use a pesquisa e os botões pull.",
                      "de": "Prüfung über die HF-API: Name, Downloads, GGUF-Dateien mit Größen. "
                            "Für Ollama-Namen die Suche und Pull-Schaltflächen verwenden.",
                      "ja": "HF API による確認：名称、ダウンロード数、サイズ付き GGUF ファイル。"
                            "ollama 名には検索と pull ボタンを使用してください。"},
    # заголовок/слоган сторінки: вона веде з «Рекомендованих сервісів»,
    # тож шапка більше не лише про завантаження моделей
    "head_title": {"uk": "Каталог моделей і сервісів", "en": "Model and service catalog",
                   "zh": "模型与服务目录", "hi": "मॉडल और सेवा कैटलॉग",
                   "es": "Catálogo de modelos y servicios", "fr": "Catalogue de modèles et services",
                   "ar": "كتالوج النماذج والخدمات", "pt": "Catálogo de modelos e serviços",
                   "de": "Modell- und Dienstekatalog", "ja": "モデル・サービスカタログ"},
    "head_sub": {"uk": "Рекомендовані self-hosted сервіси та Ollama Library: "
                       "встановіть сервіс або завантажте модель на сервер",
                 "en": "Recommended self-hosted services and the Ollama Library: "
                       "install a service or download a model to the server",
                 "zh": "推荐的自托管服务与 Ollama Library：安装服务，或将模型下载到服务器",
                 "hi": "अनुशंसित सेल्फ-होस्टेड सेवाएँ और Ollama Library: सेवा इंस्टॉल करें "
                       "या मॉडल सर्वर पर डाउनलोड करें",
                 "es": "Servicios self-hosted recomendados y Ollama Library: instale un "
                       "servicio o descargue un modelo al servidor",
                 "fr": "Services self-hosted recommandés et Ollama Library : installez un "
                       "service ou téléchargez un modèle sur le serveur",
                 "ar": "خدمات مستضافة ذاتيًا موصى بها ومكتبة Ollama: ثبّت خدمة أو نزّل نموذجًا على الخادم",
                 "pt": "Serviços self-hosted recomendados e Ollama Library: instale um "
                       "serviço ou descarregue um modelo para o servidor",
                 "de": "Empfohlene self-hosted-Dienste und Ollama Library: Dienst installieren "
                       "oder Modell auf den Server herunterladen",
                 "ja": "おすすめのセルフホストサービスと Ollama Library：サービスをインストール、"
                       "またはモデルをサーバーにダウンロード"},
    "q_reset": {"uk": "Скинути фільтр", "en": "Reset filter", "zh": "重置筛选",
                "hi": "फ़िल्टर हटाएँ", "es": "Restablecer el filtro", "fr": "Réinitialiser le filtre",
                "ar": "إعادة تعيين التصفية", "pt": "Repor o filtro", "de": "Filter zurücksetzen",
                "ja": "フィルターをリセット"},
    "ph_filter": {"uk": "Фільтр списку: назва, опис, параметри…",
                  "en": "Filter the list: name, description, parameters…",
                  "zh": "列表过滤：名称、描述、参数…",
                  "hi": "सूची फ़िल्टर: नाम, विवरण, पैरामीटर…",
                  "es": "Filtrar la lista: nombre, descripción, parámetros…",
                  "fr": "Filtrer la liste : nom, description, paramètres…",
                  "ar": "تصفية القائمة: الاسم، الوصف، المعاملات…",
                  "pt": "Filtrar a lista: nome, descrição, parâmetros…",
                  "de": "Liste filtern: Name, Beschreibung, Parameter…",
                  "ja": "リスト絞り込み：名称、説明、パラメータ…"},
    "status_starting": {"uk": "запуск…", "en": "starting", "zh": "启动中…", "hi": "शुरू हो रहा है…",
                        "es": "iniciando…", "fr": "démarrage…", "ar": "جارٍ البدء…",
                        "pt": "a iniciar…", "de": "Start…", "ja": "起動中…"},
    "search_title": {"uk": "Пошук моделей", "en": "Model search", "zh": "模型搜索",
                     "hi": "मॉडल खोज", "es": "Búsqueda de modelos", "fr": "Recherche de modèles",
                     "ar": "البحث عن النماذج", "pt": "Pesquisa de modelos", "de": "Modellsuche",
                     "ja": "モデル検索"},
    "search_sub": {"uk": "Серверний пошук «{q}» по Hugging Face і Ollama Library",
                   "en": "Server-side search for «{q}» on Hugging Face and Ollama Library",
                   "zh": "对「{q}」的服务器端搜索：Hugging Face 和 Ollama Library",
                   "hi": "«{q}» का सर्वर-साइड खोज: Hugging Face और Ollama Library",
                   "es": "Búsqueda en el servidor de «{q}» en Hugging Face y Ollama Library",
                   "fr": "Recherche côté serveur de « {q} » sur Hugging Face et Ollama Library",
                   "ar": "بحث من جهة الخادم عن «{q}» في Hugging Face و Ollama Library",
                   "pt": "Pesquisa no servidor por «{q}» no Hugging Face e Ollama Library",
                   "de": "Serverseitige Suche nach «{q}» auf Hugging Face und Ollama Library",
                   "ja": "「{q}」のサーバー側検索：Hugging Face と Ollama Library"},
    "ph_query": {"uk": "Пошуковий запит…", "en": "Search query…", "zh": "搜索查询…",
                 "hi": "खोज क्वेरी…", "es": "Consulta de búsqueda…", "fr": "Requête de recherche…",
                 "ar": "استعلام البحث…", "pt": "Consulta de pesquisa…", "de": "Suchanfrage…",
                 "ja": "検索クエリ…"},
    "search_empty": {"uk": "Порожній запит — введіть назву моделі.",
                     "en": "Empty query — enter a model name.",
                     "zh": "查询为空——请输入模型名称。",
                     "hi": "खाली क्वेरी — मॉडल का नाम दर्ज करें।",
                     "es": "Consulta vacía — escriba el nombre de un modelo.",
                     "fr": "Requête vide — entrez un nom de modèle.",
                     "ar": "استعلام فارغ — أدخل اسم النموذج.",
                     "pt": "Consulta vazia — insira o nome de um modelo.",
                     "de": "Leere Anfrage — Modellnamen eingeben.",
                     "ja": "空のクエリ — モデル名を入力してください。"},
    "back_catalog": {"uk": "До каталогу", "en": "Back to the catalog", "zh": "返回目录",
                     "hi": "कैटलॉग पर वापस", "es": "Volver al catálogo", "fr": "Retour au catalogue",
                     "ar": "العودة إلى الكتالوج", "pt": "Voltar ao catálogo", "de": "Zurück zum Katalog",
                     "ja": "カタログへ戻る"},
    "hf_empty": {"uk": "Нічого не знайдено на Hugging Face.", "en": "Nothing found on Hugging Face.",
                 "zh": "在 Hugging Face 上未找到任何内容。", "hi": "Hugging Face पर कुछ नहीं मिला।",
                 "es": "No se encontró nada en Hugging Face.", "fr": "Rien trouvé sur Hugging Face.",
                 "ar": "لم يُعثر على شيء في Hugging Face.", "pt": "Nada encontrado no Hugging Face.",
                 "de": "Auf Hugging Face nichts gefunden.", "ja": "Hugging Face では何も見つかりませんでした。"},
    "th_author": {"uk": "Автор", "en": "Author", "zh": "作者", "hi": "लेखक",
                  "es": "Autor", "fr": "Auteur", "ar": "المؤلف", "pt": "Autor",
                  "de": "Autor", "ja": "作者"},
    "th_downloads": {"uk": "Завантаження", "en": "Downloads", "zh": "下载量", "hi": "डाउनलोड",
                     "es": "Descargas", "fr": "Téléchargements", "ar": "التنزيلات",
                     "pt": "Downloads", "de": "Downloads", "ja": "ダウンロード"},
    "th_likes": {"uk": "Вподобання", "en": "Likes", "zh": "点赞", "hi": "लाइक",
                 "es": "Me gusta", "fr": "J'aime", "ar": "الإعجابات", "pt": "Curtidas",
                 "de": "Likes", "ja": "いいね"},
    "th_type": {"uk": "Тип", "en": "Type", "zh": "类型", "hi": "प्रकार",
                "es": "Tipo", "fr": "Type", "ar": "النوع", "pt": "Tipo",
                "de": "Art", "ja": "種類"},
    "hf_err": {"uk": "Hugging Face API недоступний: {err}. Показано лише результати Ollama.",
               "en": "Hugging Face API unavailable: {err}. Only Ollama results are shown.",
               "zh": "Hugging Face API 不可用：{err}。仅显示 Ollama 的结果。",
               "hi": "Hugging Face API अनुपलब्ध: {err}। केवल Ollama के परिणाम दिखाए गए।",
               "es": "API de Hugging Face no disponible: {err}. Solo se muestran los resultados de Ollama.",
               "fr": "API Hugging Face indisponible : {err}. Seuls les résultats Ollama sont affichés.",
               "ar": "واجهة Hugging Face API غير متاحة: {err}. تُعرض نتائج Ollama فقط.",
               "pt": "API do Hugging Face indisponível: {err}. Apenas os resultados do Ollama são mostrados.",
               "de": "Hugging Face-API nicht verfügbar: {err}. Nur Ollama-Ergebnisse werden angezeigt.",
               "ja": "Hugging Face API が利用できません：{err}。Ollama の結果のみ表示します。"},
    "ol_empty": {"uk": "Нічого не знайдено в Ollama Library.", "en": "Nothing found in Ollama Library.",
                 "zh": "在 Ollama Library 中未找到任何内容。", "hi": "Ollama Library में कुछ नहीं मिला।",
                 "es": "No se encontró nada en Ollama Library.", "fr": "Rien trouvé dans Ollama Library.",
                 "ar": "لم يُعثر على شيء في Ollama Library.", "pt": "Nada encontrado na Ollama Library.",
                 "de": "In der Ollama Library nichts gefunden.", "ja": "Ollama Library では何も見つかりませんでした。"},
    "ph_tag": {"uk": "тег", "en": "tag", "zh": "标签", "hi": "टैग",
               "es": "etiqueta", "fr": "étiquette", "ar": "وسم", "pt": "etiqueta",
               "de": "Tag", "ja": "タグ"},
    "tip_tag_hint": {"uk": "Тег кванту/розміру, напр. 7b (порожньо = latest)",
                     "en": "Quant/size tag, e.g. 7b (empty = latest)",
                     "zh": "量化/大小标签，例如 7b（留空 = latest）",
                     "hi": "क्वांट/आकार टैग, जैसे 7b (खाली = latest)",
                     "es": "Etiqueta de cuantización/tamaño, p. ej. 7b (vacío = latest)",
                     "fr": "Étiquette de quant/taille, p. ex. 7b (vide = latest)",
                     "ar": "وسم التكميم/الحجم، مثال 7b (فارغ = latest)",
                     "pt": "Etiqueta de quant/tamanho, ex. 7b (vazio = latest)",
                     "de": "Quantisierungs-/Größen-Tag, z. B. 7b (leer = latest)",
                     "ja": "量子化/サイズタグ、例: 7b（空 = latest）"},
    "ol_err": {"uk": "Ollama Library недоступна: {err}.", "en": "Ollama Library unavailable: {err}.",
               "zh": "Ollama Library 不可用：{err}。", "hi": "Ollama Library अनुपलब्ध: {err}।",
               "es": "Ollama Library no disponible: {err}.", "fr": "Ollama Library indisponible : {err}.",
               "ar": "Ollama Library غير متاحة: {err}.", "pt": "Ollama Library indisponível: {err}.",
               "de": "Ollama Library nicht verfügbar: {err}.", "ja": "Ollama Library が利用できません：{err}。"},
    "hf_check_sub": {"uk": "Перевірка репозиторію перед імпортом", "en": "Repository check before import",
                     "zh": "导入前的仓库检查", "hi": "आयात से पहले रिपॉज़िटरी जाँच",
                     "es": "Comprobación del repositorio antes de importar",
                     "fr": "Vérification du dépôt avant import",
                     "ar": "فحص المستودع قبل الاستيراد", "pt": "Verificação do repositório antes de importar",
                     "de": "Repository-Prüfung vor dem Import", "ja": "インポート前のリポジトリ確認"},
    "err_url": {"uk": "Некоректний URL.", "en": "Invalid URL.", "zh": "URL 无效。", "hi": "अमान्य URL।",
                "es": "URL no válido.", "fr": "URL invalide.", "ar": "عنوان URL غير صالح.",
                "pt": "URL inválido.", "de": "Ungültige URL.", "ja": "URL が不正です。"},
    "err_host": {"uk": "Ця сторінка підтримує лише ollama-імена моделей (пошук і pull у каталозі) "
                      "або посилання на репозиторій Hugging Face (hf.co / huggingface.co).",
                 "en": "This page only supports ollama model names (search and pull in the catalog) "
                       "or a link to a Hugging Face repository (hf.co / huggingface.co).",
                 "zh": "此页面仅支持 ollama 模型名称（在目录中搜索和 pull）或 Hugging Face 仓库链接"
                       "（hf.co / huggingface.co）。",
                 "hi": "यह पृष्ठ केवल ollama मॉडल नाम (कैटलॉग में खोज और pull) या Hugging Face "
                       "रिपॉज़िटरी का लिंक (hf.co / huggingface.co) स्वीकार करता है।",
                 "es": "Esta página solo admite nombres de modelos de ollama (búsqueda y pull en el "
                       "catálogo) o un enlace a un repositorio de Hugging Face (hf.co / huggingface.co).",
                 "fr": "Cette page ne prend en charge que les noms de modèles ollama (recherche et pull "
                       "dans le catalogue) ou un lien vers un dépôt Hugging Face (hf.co / huggingface.co).",
                 "ar": "هذه الصفحة تدعم فقط أسماء نماذج ollama (البحث و pull في الكتالوج) أو رابط "
                       "مستودع Hugging Face (hf.co / huggingface.co).",
                 "pt": "Esta página suporta apenas nomes de modelos ollama (pesquisa e pull no catálogo) "
                       "ou uma ligação para um repositório Hugging Face (hf.co / huggingface.co).",
                 "de": "Diese Seite unterstützt nur Ollama-Modellnamen (Suche und Pull im Katalog) "
                       "oder einen Link zu einem Hugging Face-Repository (hf.co / huggingface.co).",
                 "ja": "このページがサポートするのは ollama モデル名（カタログ内の検索と pull）または "
                       "Hugging Face リポジトリへのリンク（hf.co / huggingface.co）のみです。"},
    "err_need_url": {"uk": "Вкажіть повне посилання на репозиторій, напр. "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "en": "Provide the full repository link, e.g. "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "zh": "请提供完整的仓库链接，例如 https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "hi": "पूर्ण रिपॉज़िटरी लिंक दर्ज करें, जैसे "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "es": "Indique el enlace completo al repositorio, p. ej. "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "fr": "Indiquez le lien complet du dépôt, p. ex. "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "ar": "أدخل الرابط الكامل للمستودع، مثال "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "pt": "Indique a ligação completa para o repositório, ex. "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "de": "Vollständigen Repository-Link angeben, z. B. "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF",
                     "ja": "リポジトリへの完全なリンクを指定してください。例: "
                           "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF"},
    "hf_api_err": {"uk": "Не вдалося отримати дані з HF API: {err}. Перевірте, що репозиторій існує і доступний.",
                   "en": "Could not fetch data from the HF API: {err}. Check that the repository exists and is accessible.",
                   "zh": "无法从 HF API 获取数据：{err}。请确认仓库存在且可访问。",
                   "hi": "HF API से डेटा प्राप्त नहीं हुआ: {err}। जाँचें कि रिपॉज़िटरी मौजूद और सुलभ है।",
                   "es": "No se pudieron obtener datos de la API de HF: {err}. Compruebe que el repositorio existe y es accesible.",
                   "fr": "Impossible de récupérer les données de l'API HF : {err}. Vérifiez que le dépôt existe et est accessible.",
                   "ar": "تعذر جلب البيانات من HF API: {err}. تأكد من وجود المستودع وإمكانية الوصول إليه.",
                   "pt": "Não foi possível obter dados da API HF: {err}. Verifique se o repositório existe e está acessível.",
                   "de": "Daten konnten nicht von der HF-API abgerufen werden: {err}. Prüfen Sie, ob das Repository existiert und zugänglich ist.",
                   "ja": "HF API からデータを取得できませんでした：{err}。リポジトリが存在しアクセス可能か確認してください。"},
    "no_gguf": {"uk": "GGUF-файлів у репозиторії не знайдено.", "en": "No GGUF files found in the repository.",
                "zh": "仓库中未找到 GGUF 文件。", "hi": "रिपॉज़िटरी में GGUF फ़ाइलें नहीं मिलीं।",
                "es": "No se encontraron archivos GGUF en el repositorio.",
                "fr": "Aucun fichier GGUF trouvé dans le dépôt.",
                "ar": "لم تُعثر على ملفات GGUF في المستودع.",
                "pt": "Não foram encontrados ficheiros GGUF no repositório.",
                "de": "Keine GGUF-Dateien im Repository gefunden.",
                "ja": "リポジトリに GGUF ファイルが見つかりません。"},
    "gguf_more": {"uk": ", показано перші 40", "en": ", first 40 shown", "zh": "，仅显示前 40 个",
                  "hi": ", पहले 40 दिखाए गए", "es": ", se muestran los primeros 40",
                  "fr": ", les 40 premiers affichés", "ar": "، يُعرض أول 40",
                  "pt": ", mostrados os primeiros 40", "de": ", erste 40 angezeigt",
                  "ja": "、最初の 40 件を表示"},
    "hf_found_sub": {"uk": "Репозиторій знайдено через HF API", "en": "Repository found via the HF API",
                     "zh": "通过 HF API 找到仓库", "hi": "HF API द्वारा रिपॉज़िटरी मिला",
                     "es": "Repositorio encontrado vía la API de HF", "fr": "Dépôt trouvé via l'API HF",
                     "ar": "تم العثور على المستودع عبر HF API", "pt": "Repositório encontrado via API HF",
                     "de": "Repository über die HF-API gefunden", "ja": "HF API でリポジトリが見つかりました"},
    "kv_repo": {"uk": "Репозиторій", "en": "Repository", "zh": "仓库", "hi": "रिपॉज़िटरी",
                "es": "Repositorio", "fr": "Dépôt", "ar": "المستودع", "pt": "Repositório",
                "de": "Repository", "ja": "リポジトリ"},
    "kv_dl_likes": {"uk": "Завантаження / вподобання", "en": "Downloads / likes",
                    "zh": "下载量 / 点赞", "hi": "डाउनलोड / लाइक", "es": "Descargas / me gusta",
                    "fr": "Téléchargements / j'aime", "ar": "التنزيلات / الإعجابات",
                    "pt": "Downloads / curtidas", "de": "Downloads / Likes",
                    "ja": "ダウンロード / いいね"},
    "h_gguf": {"uk": "GGUF-файли ({n}{extra})", "en": "GGUF files ({n}{extra})",
               "zh": "GGUF 文件（{n}{extra}）", "hi": "GGUF फ़ाइलें ({n}{extra})",
               "es": "Archivos GGUF ({n}{extra})", "fr": "Fichiers GGUF ({n}{extra})",
               "ar": "ملفات GGUF ({n}{extra})", "pt": "Ficheiros GGUF ({n}{extra})",
               "de": "GGUF-Dateien ({n}{extra})", "ja": "GGUF ファイル（{n}{extra}）"},
    "th_file": {"uk": "Файл", "en": "File", "zh": "文件", "hi": "फ़ाइल",
                "es": "Archivo", "fr": "Fichier", "ar": "الملف", "pt": "Ficheiro",
                "de": "Datei", "ja": "ファイル"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                "de": "Größe", "ja": "サイズ"},
    # empty-state каталогу: 0 результатів пошуку/фільтра і порожній список моделей
    "empty_search": {"uk": "За цим запитом нічого не знайдено. Змініть запит або імпортуйте модель з Hugging Face вище.",
                     "en": "Nothing found for this query. Change the query or import a model from Hugging Face above.",
                     "zh": "此查询没有找到任何结果。请修改查询，或从上方的 Hugging Face 导入模型。",
                     "hi": "इस क्वेरी के लिए कुछ नहीं मिला। क्वेरी बदलें या ऊपर Hugging Face से मॉडल आयात करें।",
                     "es": "No se encontró nada para esta consulta. Cambie la consulta o importe un modelo de Hugging Face arriba.",
                     "fr": "Rien trouvé pour cette requête. Modifiez la requête ou importez un modèle depuis Hugging Face ci-dessus.",
                     "ar": "لم يُعثر على شيء لهذا الاستعلام. غيّر الاستعلام أو استورد نموذجًا من Hugging Face أعلاه.",
                     "pt": "Nada encontrado para esta consulta. Mude a consulta ou importe um modelo do Hugging Face acima.",
                     "de": "Für diese Anfrage wurde nichts gefunden. Ändern Sie die Anfrage oder importieren Sie oben ein Modell von Hugging Face.",
                     "ja": "このクエリでは何も見つかりませんでした。クエリを変更するか、上の Hugging Face からインポートしてください。"},
    "empty_list": {"uk": "У каталозі поки немає моделей. Скористайтеся пошуком вище або імпортуйте модель з Hugging Face.",
                   "en": "The catalog has no models yet. Use the search above or import a model from Hugging Face.",
                   "zh": "目录中暂时没有模型。请使用上方的搜索，或从 Hugging Face 导入模型。",
                   "hi": "कैटलॉग में अभी कोई मॉडल नहीं है। ऊपर खोज का उपयोग करें या Hugging Face से मॉडल आयात करें।",
                   "es": "El catálogo aún no tiene modelos. Use la búsqueda de arriba o importe un modelo de Hugging Face.",
                   "fr": "Le catalogue n'a pas encore de modèles. Utilisez la recherche ci-dessus ou importez un modèle depuis Hugging Face.",
                   "ar": "لا توجد نماذج في الكتالوج بعد. استخدم البحث أعلاه أو استورد نموذجًا من Hugging Face.",
                   "pt": "O catálogo ainda não tem modelos. Use a pesquisa acima ou importe um modelo do Hugging Face.",
                   "de": "Der Katalog enthält noch keine Modelle. Nutzen Sie die Suche oben oder importieren Sie ein Modell von Hugging Face.",
                   "ja": "カタログにはまだモデルがありません。上の検索を使うか、Hugging Face からモデルをインポートしてください。"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)
CATALOG_FILE = DATA / "catalog.json"

# мітки категорій моделей — ключі перекладу catalog.*, значення підставляє _i18n.tr
CAT_LABELS = {"chat": "catalog.cat_chat", "coder": "catalog.cat_coder",
              "reasoning": "catalog.cat_reasoning", "embedding": "catalog.cat_embedding",
              "vision": "catalog.cat_vision"}

# {name, family, params, sizes (теги-кванти), desc (укр), category, uncensored}
CATALOG_SEED = [
    {"name": "qwen3", "family": "qwen3", "params": "0.6B–235B",
     "sizes": ["0.6b", "1.7b", "4b", "8b", "14b", "32b", "30b-a3b", "235b-a22b"],
     "desc": "Гібридне мислення (thinking/non-thinking), найкращий баланс якості й розміру, укр. мова непогана.",
     "category": "chat", "uncensored": False},
    {"name": "qwen2.5", "family": "qwen2", "params": "0.5B–72B",
     "sizes": ["0.5b", "1.5b", "3b", "7b", "14b", "32b", "72b"],
     "desc": "Універсальна модель попереднього покоління, стабільна й швидка у середніх розмірах.",
     "category": "chat", "uncensored": False},
    {"name": "llama4", "family": "llama4", "params": "109B / 400B (MoE)",
     "sizes": ["scout", "maverick"],
     "desc": "Llama 4 Scout і Maverick — MoE-моделі Meta з великим контекстом.",
     "category": "chat", "uncensored": False},
    {"name": "llama3.3", "family": "llama3", "params": "70B",
     "sizes": ["70b"],
     "desc": "70B-модель Meta: якість 405B попереднього покоління в компактному вигляді.",
     "category": "chat", "uncensored": False},
    {"name": "llama3.2", "family": "llama3", "params": "1B–3B",
     "sizes": ["1b", "3b"],
     "desc": "Маленькі моделі Meta для слабкого заліза та швидких відповідей.",
     "category": "chat", "uncensored": False},
    {"name": "gemma3", "family": "gemma3", "params": "1B–27B",
     "sizes": ["1b", "4b", "12b", "27b"],
     "desc": "Google Gemma 3: мультимодальність (зображення), 128K контекст, укр. мова в 12b/27b.",
     "category": "chat", "uncensored": False},
    {"name": "deepseek-v3", "family": "deepseek", "params": "671B (MoE)",
     "sizes": ["671b"],
     "desc": "Величезна MoE-модель DeepSeek: найвища якість, потрібні сотні ГБ RAM/VRAM.",
     "category": "chat", "uncensored": False},
    {"name": "mistral", "family": "mistral", "params": "7B",
     "sizes": ["7b", "latest"],
     "desc": "Класична швидка модель Mistral 7B — хороша база для слабкого заліза.",
     "category": "chat", "uncensored": False},
    {"name": "mistral-nemo", "family": "mistral", "params": "12B",
     "sizes": ["12b"],
     "desc": "Mistral Nemo 12B: спільна робота Mistral і NVIDIA, 128K контекст.",
     "category": "chat", "uncensored": False},
    {"name": "mistral-small3.1", "family": "mistral", "params": "24B",
     "sizes": ["24b"],
     "desc": "Mistral Small 3.1: мультимодальна, 128K контекст, швидка для 24B.",
     "category": "chat", "uncensored": False},
    {"name": "phi4", "family": "phi3", "params": "14B",
     "sizes": ["14b"],
     "desc": "Microsoft Phi-4 14B: сильні логіка і математика для свого розміру.",
     "category": "chat", "uncensored": False},
    {"name": "phi4-mini", "family": "phi3", "params": "3.8B",
     "sizes": ["3.8b"],
     "desc": "Компактний Phi-4 Mini: несподівано сильний для 3.8B.",
     "category": "chat", "uncensored": False},
    {"name": "granite3.3", "family": "granite", "params": "2B / 8B",
     "sizes": ["2b", "8b"],
     "desc": "IBM Granite 3.3 для бізнес-задач, ліцензія Apache 2.0.",
     "category": "chat", "uncensored": False},
    {"name": "aya-expanse", "family": "aya", "params": "8B / 32B",
     "sizes": ["8b", "32b"],
     "desc": "Cohere Aya Expanse: спеціалізована на мультилінгвальності (23 мови).",
     "category": "chat", "uncensored": False},
    {"name": "command-r", "family": "command-r", "params": "35B",
     "sizes": ["35b"],
     "desc": "Cohere Command R: RAG-орієнтована, цитування джерел.",
     "category": "chat", "uncensored": False},
    {"name": "command-r-plus", "family": "command-r", "params": "104B",
     "sizes": ["104b"],
     "desc": "Cohere Command R+: велика RAG-модель з інструментами.",
     "category": "chat", "uncensored": False},
    {"name": "command-r7b", "family": "command-r", "params": "7B",
     "sizes": ["7b"],
     "desc": "Cohere Command R 7B: швидка RAG-модель для слабкого заліза.",
     "category": "chat", "uncensored": False},
    {"name": "smollm2", "family": "smollm2", "params": "360M–1.7B",
     "sizes": ["360m", "1.7b"],
     "desc": "HuggingFace SmolLM2: дуже мала, але пристойна для простих задач.",
     "category": "chat", "uncensored": False},
    {"name": "glm4", "family": "glm", "params": "9B",
     "sizes": ["9b"],
     "desc": "Zhipu GLM-4 9B: сильна китайсько-англійська модель, 1M контекст.",
     "category": "chat", "uncensored": False},
    {"name": "qwen3-coder", "family": "qwen3", "params": "30B / 480B",
     "sizes": ["30b", "480b"],
     "desc": "Кодер від Qwen: агентне програмування, репозиторії, tool-calling.",
     "category": "coder", "uncensored": False},
    {"name": "qwen2.5-coder", "family": "qwen2", "params": "0.5B–32B",
     "sizes": ["0.5b", "1.5b", "3b", "7b", "14b", "32b"],
     "desc": "Найпопулярніший локальний кодер: 7b/14b — солодка точка для автодоповнення.",
     "category": "coder", "uncensored": False},
    {"name": "codellama", "family": "llama", "params": "7B–70B",
     "sizes": ["7b", "13b", "34b", "70b"],
     "desc": "Meta Code Llama: класика для коду на базі Llama 2.",
     "category": "coder", "uncensored": False},
    {"name": "starcoder2", "family": "starcoder2", "params": "3B–15B",
     "sizes": ["3b", "7b", "15b"],
     "desc": "BigCode StarCoder2: навчена на 600+ мовах програмування.",
     "category": "coder", "uncensored": False},
    {"name": "deepseek-coder-v2", "family": "deepseek", "params": "16B / 236B",
     "sizes": ["16b", "236b"],
     "desc": "DeepSeek Coder V2: MoE, 338 мов програмування, сильний у заповненні коду.",
     "category": "coder", "uncensored": False},
    {"name": "codegemma", "family": "codegemma", "params": "2B / 7B",
     "sizes": ["2b", "7b"],
     "desc": "Google CodeGemma: заповнення по центру (FIM), швидке автодоповнення.",
     "category": "coder", "uncensored": False},
    {"name": "devstral", "family": "mistral", "params": "24B",
     "sizes": ["24b"],
     "desc": "Mistral Devstral: спеціалізована на агентних задачах розробки (SWE-bench).",
     "category": "coder", "uncensored": False},
    {"name": "codestral", "family": "mistral", "params": "22B",
     "sizes": ["22b"],
     "desc": "Mistral Codestral 22B: 80+ мов програмування, FIM-підтримка.",
     "category": "coder", "uncensored": False},
    {"name": "deepseek-r1", "family": "deepseek", "params": "1.5B–671B",
     "sizes": ["1.5b", "7b", "8b", "14b", "32b", "70b", "671b"],
     "desc": "DeepSeek R1: reasoning-модель, показує ланцюжок думок перед відповіддю.",
     "category": "reasoning", "uncensored": False},
    {"name": "qwq", "family": "qwen2", "params": "32B",
     "sizes": ["32b"],
     "desc": "Alibaba QwQ-32B: reasoning-модель, яка «міркує вголос».",
     "category": "reasoning", "uncensored": False},
    {"name": "openthinker", "family": "qwen3", "params": "7B / 32B",
     "sizes": ["7b", "32b"],
     "desc": "Arcee OpenThinker: відкритий reasoning-моделі на базі Qwen.",
     "category": "reasoning", "uncensored": False},
    {"name": "llava", "family": "llama", "params": "7B–34B",
     "sizes": ["7b", "13b", "34b"],
     "desc": "LLaVA: розпізнавання зображень і відповіді на запитання по картинці.",
     "category": "vision", "uncensored": False},
    {"name": "llama3.2-vision", "family": "llama", "params": "11B / 90B",
     "sizes": ["11b", "90b"],
     "desc": "Llama 3.2 Vision: опис зображень, OCR, діаграми.",
     "category": "vision", "uncensored": False},
    {"name": "moondream", "family": "moondream", "params": "1.8B",
     "sizes": ["1.8b"],
     "desc": "Moondream 2: крихітна vision-модель, працює навіть на CPU.",
     "category": "vision", "uncensored": False},
    {"name": "minicpm-v", "family": "minicpm", "params": "8B",
     "sizes": ["8b"],
     "desc": "MiniCPM-V 2.6: сильна OCR і розуміння відео для 8B.",
     "category": "vision", "uncensored": False},
    {"name": "qwen2.5vl", "family": "qwen2", "params": "3B–72B",
     "sizes": ["3b", "7b", "32b", "72b"],
     "desc": "Qwen2.5-VL: зображення, документи, відео; точні координати об'єктів.",
     "category": "vision", "uncensored": False},
    {"name": "nomic-embed-text", "family": "nomic-bert", "params": "137M",
     "sizes": ["latest"],
     "desc": "Embedding-модель для RAG/пошуку: 8192 токени контексту.",
     "category": "embedding", "uncensored": False},
    {"name": "bge-m3", "family": "bge", "params": "560M",
     "sizes": ["latest"],
     "desc": "BGE-M3: dense/sparse/colbert у одній моделі, 100+ мов.",
     "category": "embedding", "uncensored": False},
    {"name": "mxbai-embed-large", "family": "bert", "params": "335M",
     "sizes": ["latest"],
     "desc": "Mixedbread embeddings: топ-якість для семантичного пошуку.",
     "category": "embedding", "uncensored": False},
    {"name": "snowflake-arctic-embed", "family": "bert", "params": "22M–335M",
     "sizes": ["s", "m", "l", "latest"],
     "desc": "Snowflake Arctic Embed: серія розмірів s/m/l для retrieval.",
     "category": "embedding", "uncensored": False},
    {"name": "all-minilm", "family": "bert", "params": "23M",
     "sizes": ["latest"],
     "desc": "all-MiniLM-L6-v2: найлегший embeddings — працює скрізь.",
     "category": "embedding", "uncensored": False},
    {"name": "huihui_ai/qwen3-abliterated", "family": "qwen3", "params": "8B–32B",
     "sizes": ["8b", "14b", "32b"],
     "desc": "Qwen3 Abliterated: без відмов-цензури. Використовуйте відповідально.",
     "category": "chat", "uncensored": True},
    {"name": "huihui_ai/qwen3-coder-abliterated", "family": "qwen3", "params": "30B",
     "sizes": ["30b"],
     "desc": "Qwen3-Coder Abliterated: кодер без відмов.",
     "category": "coder", "uncensored": True},
    {"name": "huihui_ai/qwen2.5-coder-abliterate", "family": "qwen2", "params": "7B–32B",
     "sizes": ["7b", "14b", "32b"],
     "desc": "Qwen2.5-Coder Abliterate: кодер без цензури.",
     "category": "coder", "uncensored": True},
    {"name": "dagbs/qwen2.5-coder-14b-instruct-abliterated", "family": "qwen2", "params": "14B",
     "sizes": ["latest"],
     "desc": "Ще один abliterated-варіант Qwen2.5-Coder 14B від dagbs.",
     "category": "coder", "uncensored": True},
]


def get_catalog() -> list:
    """Каталог: генерується з CATALOG_SEED у data/catalog.json при першому запуску."""
    if not CATALOG_FILE.exists():
        try:
            CATALOG_FILE.write_text(
                json.dumps(CATALOG_SEED, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            return CATALOG_SEED
    try:
        # read_json_compat: строгий UTF-8, у разі UnicodeDecodeError — legacy
        # cp1251 (Windows-записи до фікса кодування); невідомі байти (0x98)
        # дають виняток і seed нижче, як і невалідний JSON.
        return json.loads(read_json_compat(CATALOG_FILE))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return CATALOG_SEED


# ---------- Рекомендовані self-hosted сервіси ----------
SERVICES_CATALOG_FILE = DATA / "services_catalog.json"
# мітки категорій сервісів — ключі перекладу catalog.*, значення підставляє _i18n.tr
SERV_CATS = {"media": "catalog.svc_cat_media", "files": "catalog.svc_cat_files",
             "net": "catalog.svc_cat_net", "dev": "catalog.svc_cat_dev"}


def _y(text):
    """dedent для вбудованих compose-YAML рядків."""
    return textwrap.dedent(text).strip("\n") + "\n"


# {name, site, github, slug, desc (укр), why (коли варто), category, port,
#  compose_yaml (готовий мінімальний docker-compose; офіційні образи, named volumes,
#  порти на HOST_IP). Валідація — та сама, що в app_installer (host-шляхи лише під ~).}
SERVICES_SEED = [
    {"name": "Jellyfin", "slug": "jellyfin", "category": "media", "port": 8096,
     "site": "https://jellyfin.org", "github": "https://github.com/jellyfin/jellyfin",
     "desc": "Медіасервер: фільми, серіали, музика з трансляцією на TV/телефони (аналог Plex без підписок).",
     "why": "Хочете власну медіатеку з доступом з усіх пристроїв домашньої мережі.",
     "compose_yaml": _y(f"""
        services:
          jellyfin:
            image: jellyfin/jellyfin:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8096:8096"
            volumes:
              - jellyfin-config:/config
              - jellyfin-cache:/cache
        volumes:
          jellyfin-config:
          jellyfin-cache:
        """)},
    {"name": "Navidrome", "slug": "navidrome", "category": "media", "port": 4533,
     "site": "https://www.navidrome.org", "github": "https://github.com/navidrome/navidrome",
     "desc": "Сервер музики: власна аудіотека з веб-інтерфейсом і підтримкою Subsonic-клієнтів.",
     "why": "Є колекція MP3/FLAC у ~/music і хочете слухати її з телефона.",
     "compose_yaml": _y(f"""
        services:
          navidrome:
            image: deluan/navidrome:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:4533:4533"
            environment:
              ND_SCANSCHEDULE: 1h
            volumes:
              - navidrome-data:/data
              - ~/music:/music:ro
        volumes:
          navidrome-data:
        """)},
    {"name": "Immich", "slug": "immich", "category": "media", "port": 2283,
     "site": "https://immich.app", "github": "https://github.com/immich-app/immich",
     "desc": "Самохостед Google Photos: авто-бекап фото з телефонів, пошук по особах, спільні альбоми.",
     "why": "Хочете зберігати фото й відео сімʼї на своєму сервері без хмар.",
     "compose_yaml": _y(f"""
        services:
          immich:
            image: ghcr.io/immich-app/immich-server:release
            restart: unless-stopped
            ports:
              - "{HOST_IP}:2283:2283"
            environment:
              DB_HOSTNAME: database
              DB_USERNAME: immich
              DB_PASSWORD: change-me-immich
              DB_DATABASE_NAME: immich
            volumes:
              - immich-upload:/usr/src/app/upload
            depends_on:
              - redis
              - database
          redis:
            image: redis:7
            restart: unless-stopped
          database:
            image: ghcr.io/immich-app/postgres:14-release
            restart: unless-stopped
            environment:
              POSTGRES_USER: immich
              POSTGRES_PASSWORD: change-me-immich
              POSTGRES_DB: immich
            volumes:
              - immich-db:/var/lib/postgresql/data
        volumes:
          immich-upload:
          immich-db:
        """)},
    {"name": "PhotoPrism", "slug": "photoprism", "category": "media", "port": 2342,
     "site": "https://www.photoprism.app", "github": "https://github.com/photoprism/photoprism",
     "desc": "Каталогізація фото: AI-теги, розпізнавання облич, гео-мапи, пошук дублікатів.",
     "why": "Великий архів фотографій, який треба розібрати й легко шукати.",
     "compose_yaml": _y(f"""
        services:
          photoprism:
            image: photoprism/photoprism:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:2342:2342"
            environment:
              PHOTOPRISM_ADMIN_PASSWORD: change-me
              PHOTOPRISM_SITE_URL: http://{HOST_IP}:2342/
              PHOTOPRISM_STORAGE_PATH: /photoprism/storage
              PHOTOPRISM_ORIGINALS_PATH: /photoprism/originals
            volumes:
              - photoprism-storage:/photoprism/storage
              - photoprism-originals:/photoprism/originals
        volumes:
          photoprism-storage:
          photoprism-originals:
        """)},
    {"name": "Nextcloud", "slug": "nextcloud", "category": "files", "port": 8088,
     "site": "https://nextcloud.com", "github": "https://github.com/nextcloud/server",
     "desc": "Особиста хмара: файли, календар, контакти, синхронізація, обмін посиланнями.",
     "why": "Потрібна заміна Google Drive/Dropbox з даними на власному диску.",
     "compose_yaml": _y(f"""
        services:
          nextcloud:
            image: nextcloud:apache
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8088:80"
            volumes:
              - nextcloud-html:/var/www/html
        volumes:
          nextcloud-html:
        """)},
    {"name": "FileBrowser", "slug": "filebrowser", "category": "files", "port": 8095,
     "site": "https://filebrowser.org", "github": "https://github.com/filebrowser/filebrowser",
     "desc": "Легкий веб-файловий менеджер: перегляд, завантаження й правки файлів у браузері.",
     "why": "Швидко дати доступ до папки на сервері без повноцінної хмари.",
     "compose_yaml": _y(f"""
        services:
          filebrowser:
            image: filebrowser/filebrowser:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8095:80"
            volumes:
              - filebrowser-db:/database
              - filebrowser-srv:/srv
        volumes:
          filebrowser-db:
          filebrowser-srv:
        """)},
    {"name": "Syncthing", "slug": "syncthing", "category": "files", "port": 8384,
     "site": "https://syncthing.net", "github": "https://github.com/syncthing/syncthing",
     "desc": "Децентралізована синхронізація папок між пристроями напряму, без хмари.",
     "why": "Потрібна двостороння синхронізація каталогів між ПК і телефоном.",
     "compose_yaml": _y(f"""
        services:
          syncthing:
            image: syncthing/syncthing:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8384:8384"
              - "{HOST_IP}:22000:22000/tcp"
              - "{HOST_IP}:22000:22000/udp"
            environment:
              PUID: 1000
              PGID: 1000
            volumes:
              - syncthing-data:/var/syncthing
        volumes:
          syncthing-data:
        """)},
    {"name": "Vaultwarden", "slug": "vaultwarden", "category": "net", "port": 8222,
     "site": "https://github.com/dani-garcia/vaultwarden",
     "github": "https://github.com/dani-garcia/vaultwarden",
     "desc": "Легкий сервер Bitwarden: менеджер паролів з офіційними клієнтами на всіх платформах.",
     "why": "Хочете свій менеджер паролів замість хмарних сервісів.",
     "compose_yaml": _y(f"""
        services:
          vaultwarden:
            image: vaultwarden/server:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8222:80"
            environment:
              SIGNUPS_ALLOWED: "true"
            volumes:
              - vaultwarden-data:/data
        volumes:
          vaultwarden-data:
        """)},
    {"name": "wg-easy", "slug": "wg-easy", "category": "net", "port": 51821,
     "site": "https://wg-easy.github.io", "github": "https://github.com/wg-easy/wg-easy",
     "desc": "WireGuard VPN з простим веб-інтерфейсом: клієнти, QR-коди, статистика трафіку.",
     "why": "Потрібен безпечний доступ до домашньої мережі ззовні.",
     "compose_yaml": _y(f"""
        services:
          wg-easy:
            image: ghcr.io/wg-easy/wg-easy:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:51821:51821/tcp"
              - "{HOST_IP}:51820:51820/udp"
            environment:
              WG_HOST: {HOST_IP}
            cap_add:
              - NET_ADMIN
            sysctls:
              - net.ipv4.ip_forward=1
            volumes:
              - wg-easy-config:/etc/wireguard
        volumes:
          wg-easy-config:
        """)},
    {"name": "Home Assistant", "slug": "home-assistant", "category": "net", "port": 8123,
     "site": "https://www.home-assistant.io", "github": "https://github.com/home-assistant/core",
     "desc": "Хаб розумного дому: автоматизації й інтеграції з тисяч пристроїв.",
     "why": "Є розумні пристрої, які хочете обʼєднати й автоматизувати локально.",
     "compose_yaml": _y(f"""
        services:
          homeassistant:
            image: ghcr.io/home-assistant/home-assistant:stable
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8123:8123"
            volumes:
              - ha-config:/config
        volumes:
          ha-config:
        """)},
    {"name": "Pi-hole", "slug": "pi-hole", "category": "net", "port": 8093,
     "site": "https://pi-hole.net", "github": "https://github.com/pi-hole/pi-hole",
     "desc": "Мережевий DNS з блокуванням реклами та трекерів для всіх пристроїв дому.",
     "why": "Хочете прибрати рекламу на всіх гаджетах одразу (вкажіть сервер як DNS).",
     "compose_yaml": _y(f"""
        services:
          pihole:
            image: pihole/pi-hole:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8093:80/tcp"
              - "{HOST_IP}:53:53/tcp"
              - "{HOST_IP}:53:53/udp"
            environment:
              TZ: Europe/Kyiv
              FTLCONF_webserver_api_password: change-me
            volumes:
              - pihole-config:/etc/pihole
        volumes:
          pihole-config:
        """)},
    {"name": "Gitea", "slug": "gitea", "category": "dev", "port": 3002,
     "site": "https://gitea.com", "github": "https://github.com/go-gitea/gitea",
     "desc": "Легкий self-hosted Git-сервер з pull request'ами, issues та Actions.",
     "why": "Свої приватні репозиторії без залежності від GitHub.",
     "compose_yaml": _y(f"""
        services:
          gitea:
            image: gitea/gitea:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:3002:3000"
            environment:
              USER_UID: 1000
              USER_GID: 1000
            volumes:
              - gitea-data:/data
        volumes:
          gitea-data:
        """)},
    {"name": "Uptime Kuma", "slug": "uptime-kuma", "category": "dev", "port": 3101,
     "site": "https://uptime.kuma.pet", "github": "https://github.com/louislam/uptime-kuma",
     "desc": "Моніторинг аптайму сайтів і сервісів зі сповіщеннями та статус-сторінкою.",
     "why": "Треба знати, що ваші сервіси живі, і отримувати сигнали про збій.",
     "compose_yaml": _y(f"""
        services:
          uptime-kuma:
            image: louislam/uptime-kuma:1
            restart: unless-stopped
            ports:
              - "{HOST_IP}:3101:3001"
            volumes:
              - kuma-data:/app/data
        volumes:
          kuma-data:
        """)},
    {"name": "ntfy", "slug": "ntfy", "category": "dev", "port": 8077,
     "site": "https://ntfy.sh", "github": "https://github.com/binwiederhier/ntfy",
     "desc": "Push-сповіщення на телефон через простий HTTP API (теми, без реєстрації).",
     "why": "Слідкувати за подіями на сервері: скрипти, бекапи, моніторинг шлють push.",
     "compose_yaml": _y(f"""
        services:
          ntfy:
            image: binwiederhier/ntfy:latest
            restart: unless-stopped
            command: serve
            ports:
              - "{HOST_IP}:8077:80"
            volumes:
              - ntfy-cache:/var/cache/ntfy
        volumes:
          ntfy-cache:
        """)},
    {"name": "changedetection.io", "slug": "changedetection", "category": "dev", "port": 5005,
     "site": "https://changedetection.io",
     "github": "https://github.com/dgtlmoon/changedetection.io",
     "desc": "Стеження за змінами на веб-сторінках: ціни, наявність, оновлення.",
     "why": "Треба дізнаватися, коли на сайті щось змінилося.",
     "compose_yaml": _y(f"""
        services:
          changedetection:
            image: ghcr.io/dgtlmoon/changedetection.io:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:5005:5000"
            volumes:
              - cd-datastore:/datastore
        volumes:
          cd-datastore:
        """)},
    {"name": "Portainer", "slug": "portainer", "category": "dev", "port": 9443,
     "site": "https://www.portainer.io", "github": "https://github.com/portainer/portainer",
     "desc": "Веб-керування Docker: стеки, контейнери, логи, томи. УВАГА: для керування "
             "контейнерами треба вручну додати у volumes рядок "
             "'- /var/run/docker.sock:/var/run/docker.sock' (на панелі заборонені host-шляхи "
             "поза ~, тому сокет не вшитий у готовий compose).",
     "why": "Зручніше керувати контейнерами графічно, ніж з консолі.",
     "compose_yaml": _y(f"""
        services:
          portainer:
            image: portainer/portainer-ce:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:9443:9443"
            volumes:
              - portainer-data:/data
        volumes:
          portainer-data:
        """)},
    {"name": "Dozzle", "slug": "dozzle", "category": "dev", "port": 8085,
     "site": "https://dozzle.dev", "github": "https://github.com/amir20/dozzle",
     "desc": "Легкий перегляд логів контейнерів у реальному часі у браузері. УВАГА: потрібен "
             "доступ до Docker — вручну додайте у volumes рядок "
             "'- /var/run/docker.sock:/var/run/docker.sock'.",
     "why": "Швидко подивитися, що пишуть контейнери, не заходячи в консоль.",
     "compose_yaml": _y(f"""
        services:
          dozzle:
            image: amir20/dozzle:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8085:8080"
            volumes:
              - dozzle-data:/data
        volumes:
          dozzle-data:
        """)},
    {"name": "IT-Tools", "slug": "it-tools", "category": "dev", "port": 8086,
     "site": "https://it-tools.tech", "github": "https://github.com/CorentinTh/it-tools",
     "desc": "Колекція інструментів розробника: конвертери, JSON, хеші, кріпто, текст.",
     "why": "Під рукою десятки дрібних утиліт без зовнішніх сайтів.",
     "compose_yaml": _y(f"""
        services:
          it-tools:
            image: corentinth/it-tools:latest
            restart: unless-stopped
            ports:
              - "{HOST_IP}:8086:80"
        """)},
]


def get_services_catalog() -> list:
    """Каталог сервісів: генерується з SERVICES_SEED у data/services_catalog.json при першому запуску."""
    if not SERVICES_CATALOG_FILE.exists():
        try:
            SERVICES_CATALOG_FILE.write_text(
                json.dumps(SERVICES_SEED, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            return SERVICES_SEED
    try:
        return json.loads(read_json_compat(SERVICES_CATALOG_FILE))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return SERVICES_SEED


def _svc_details(s, installed_slugs):
    """<details> одного сервісу: summary = назва + категорія; усередині опис, посилання, дія."""
    ins = s.get("slug") in installed_slugs
    cat_lbl = _i18n.tr(SERV_CATS.get(s.get("category"), s.get("category", "")))
    port = s.get("port")
    body = (f"<p style='margin:8px 0 2px'>{e(s.get('desc', ''))}</p>"
            f"<p style='margin:2px 0'><b>{e(_i18n.tr('catalog.svc_why'))}</b> {e(s.get('why', ''))}</p>"
            f"<p style='margin:2px 0'><a href='{e(s.get('site', ''))}' target='_blank' rel='noopener'>"
            f"{e(_i18n.tr('catalog.svc_site'))}</a>"
            f" · <a href='{e(s.get('github', ''))}' target='_blank' rel='noopener'>GitHub</a>"
            + _i18n.tr('catalog.svc_port').format(port=e(str(port)) if port else '—', ip=e(HOST_IP))
            + f"<details style='margin:6px 0'><summary class='mut' style='cursor:pointer;font-size:12px'>"
            f"{e(_i18n.tr('catalog.svc_compose'))}</summary>"
            f"<pre style='margin-top:6px'>{e(s.get('compose_yaml', ''))}</pre></details>")
    if ins:
        act = ("<span class='badge ok' data-tip='" + e(_i18n.tr('catalog.svc_installed_tip'))
               + "'>" + e(_i18n.tr('catalog.svc_installed')) + "</span>")
    else:
        # текст підтвердження готуємо окремо: .format всередині onclick-атрибута
        cfrm = e(_i18n.tr('catalog.svc_install_confirm').format(
            name=e(s.get('name', '')), slug=e(s.get('slug', ''))))
        act = (f"<form class='inline' method='post' action='/catalog/service-install' "
               f"style='margin-top:6px'>"
               f"<input type='hidden' name='slug' value='{e(s.get('slug', ''))}'>"
               f"<button onclick=\"return confirm('{cfrm}')\">"
               f"{e(_i18n.tr('catalog.svc_install_btn'))}</button></form>")
    return (f"<details data-cat='{e(s.get('category', ''))}' "
            f"style='border:1px solid #262c38;border-radius:10px;padding:8px 12px;margin:6px 0'>"
            f"<summary style='cursor:pointer'><b>{e(s.get('name', ''))}</b> "
            f"<span class='badge'>{e(cat_lbl)}</span></summary>"
            f"<div style='margin-top:4px'>{body}{act}</div></details>")


def _svc_block(installed_slugs):
    """Секція «Рекомендовані сервіси»: pill-фільтр по категоріях + <details> списком."""
    svcs = get_services_catalog()
    counts = {"all": len(svcs)}
    for s in svcs:
        c = s.get("category", "media")
        counts[c] = counts.get(c, 0) + 1
    pills = (f"<span class='badge svcpill on' data-p='all' onclick=\"svcFilter('all')\" "
             f"style='cursor:pointer;padding:5px 12px;margin:0 4px 4px 0'>"
             f"{e(_i18n.tr('catalog.pill_all').format(n=counts['all']))}</span>")
    for c, lbl in SERV_CATS.items():
        pills += (f"<span class='badge svcpill' data-p='{e(c)}' onclick=\"svcFilter('{e(c)}')\" "
                  f"style='cursor:pointer;padding:5px 12px;margin:0 4px 4px 0'>"
                  f"{e(_i18n.tr(lbl))} ({counts.get(c, 0)})</span>")
    items = ("".join(_svc_details(s, installed_slugs) for s in svcs)
             or f"<p class='mut'>{e(_i18n.tr('catalog.svc_empty'))}</p>")
    # CSS із фігурними дужками — сирим рядком, поза f-рядком
    pill_css = "<style>.svcpill.on{background:#20304d;color:#fff}</style>"
    svc_intro = _i18n.tr('catalog.svc_intro').format(ip=e(HOST_IP))
    # компактно: секція згорнута в <details> — 18 карток не з'їдають 2+ екрани
    # скролу перед пошуком моделей; pills/встановлення всередині не змінюються
    return (pill_css
            + "<details style='margin-top:16px'>"
            + "<summary style='cursor:pointer;font-size:18px;font-weight:bold'>"
            + f"{e(_i18n.tr('catalog.svc_h2'))} ({counts['all']})</summary>"
            + "<div class='card' style='margin-top:8px'><p class='mut' style='font-size:12px'>"
            + svc_intro + "</p>"
            + f"<div id='svcpills'>{pills}</div><div id='svclist'>{items}</div></div></details>")


def _svc_note(q):
    """top-note з результатом встановлення сервісу з каталогу (?svc=...)."""
    m = re.search(r"(?:^|&)svc=([A-Za-z0-9_.-]{1,40})", q)
    if not m:
        return ""
    st = m.group(1)
    if st == "err":
        return ("<div class='top-note'><span class='err'>"
                + e(_i18n.tr('catalog.svc_note_err')) + "</span></div>")
    if st == "bad":
        return ("<div class='top-note'><span class='err'>"
                + e(_i18n.tr('catalog.svc_note_bad')) + "</span></div>")
    if st == "dup":
        return ("<div class='top-note'><span class='warn'>"
                + e(_i18n.tr('catalog.svc_note_dup')) + "</span></div>")
    rec = next((x for x in _load_index() if x.get("name") == st), None)
    name = next((s.get("name") for s in get_services_catalog() if s.get("slug") == st),
                (rec or {}).get("name") or st)
    if rec and rec.get("status") == "deployed":
        return ("<div class='top-note'><span class='ok'>"
                + _i18n.tr('catalog.svc_note_ok').format(name=e(name), slug=e(st))
                + "</span></div>")
    return ("<div class='top-note'><span class='err'>"
            + _i18n.tr('catalog.svc_note_fail').format(
                name=e(name), status=e((rec or {}).get('status') or '?'))
            + "</span></div>")


SERV_JS = """
function svcFilter(cat){
  document.querySelectorAll('#svclist [data-cat]').forEach(function(el){
    el.style.display = (cat === 'all' || el.getAttribute('data-cat') === cat) ? '' : 'none';
  });
  document.querySelectorAll('#svcpills .svcpill').forEach(function(el){
    el.classList.toggle('on', el.getAttribute('data-p') === cat);
  });
}
"""


# Рекомендовані для 11GB VRAM: (імʼя в каталозі, тег за замовчуванням).
# llama3.1:8b не входить — такого запису немає в каталозі (є llama3.2/llama3.3/llama4).
RECOMMENDED = [
    ("qwen3", "8b"), ("qwen3-coder", "30b"), ("qwen2.5-coder", "7b"),
    ("deepseek-r1", "8b"), ("gemma3", "4b"), ("phi4", "14b"),
    ("mistral", "7b"), ("nomic-embed-text", "latest"),
    ("huihui_ai/qwen3-abliterated", "8b"),
    ("huihui_ai/qwen3-coder-abliterated", "30b"),
    ("huihui_ai/qwen2.5-coder-abliterate", "7b"),
    ("dagbs/qwen2.5-coder-14b-instruct-abliterated", "latest"),
]

OL_HREF_RE = re.compile(r'href="(/(?:library|user)/[A-Za-z0-9._/-]+)"')


def _num(n):
    """1234567 -> '1 234 567' (для лічильників завантажень/вподобань)."""
    try:
        return f"{int(n):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


def _card(m, installed, preset=""):
    """HTML-картка моделі каталогу; preset — рекомендований тег (позначається selected)."""
    installed_badge = (f"<span class='badge ok'>{e(_i18n.tr('catalog.card_installed'))}</span>"
                       if m["name"] in installed else "")
    unc = ("<span class='badge warn' data-tip='" + e(_i18n.tr('catalog.card_unc_tip'))
           + "'>uncensored</span>" if m.get("uncensored") else "")
    catb = f"<span class='badge'>{e(_i18n.tr(CAT_LABELS.get(m['category'], m['category'])))}</span>"
    opts = ""
    for t in m["sizes"]:
        sel = " selected" if t == preset else ""
        opts += f"<option value='{e(t)}'{sel}>{e(t)}</option>"
    if preset and preset not in m["sizes"]:
        opts += f"<option value='{e(preset)}' selected>{e(preset)}</option>"
    pull = (f"<form class='inline' method='post' action='/catalog/pull' "
            f"style='display:flex;gap:6px;align-items:center;margin-top:6px'>"
            f"<input type='hidden' name='name' value='{e(m['name'])}'>"
            f"<select name='tag' data-tip='{e(_i18n.tr('catalog.tip_tag'))}' "
            f"style='padding:5px 8px'>{opts}</select>"
            f"<button data-tip='{e(_i18n.tr('catalog.tip_pull'))}'>"
            f"{e(_i18n.tr('ui.download'))}</button></form>")
    search = e((m["name"] + " " + m["family"] + " " + m["desc"] + " " + m["params"]).lower())
    return (f"<div class='card' data-search='{search}'>"
            f"<b>{e(m['name'])}</b> {installed_badge} {unc} {catb}<br>"
            f"<span class='mut' style='font-size:12px'>{e(m['family'])} · {e(m['params'])}</span>"
            f"<p style='margin:6px 0 2px;font-size:13px'>{e(m['desc'])}</p>"
            f"{pull}</div>")


def _hf_search(q):
    """Серверний пошук по HuggingFace API (text-generation, сорт за завантаженнями)."""
    url = ("https://huggingface.co/api/models?search=" + quote(q)
           + "&filter=text-generation&sort=downloads&limit=20")
    with urllib.request.urlopen(url, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    out = []
    for m in data if isinstance(data, list) else []:
        mid = str(m.get("id", "")).strip()
        if not mid:
            continue
        out.append({"id": mid,
                    "author": mid.split("/")[0] if "/" in mid else "—",
                    "dl": _num(m.get("downloads") or 0),
                    "lk": _num(m.get("likes") or 0),
                    "gguf": "gguf" in mid.lower(),
                    "tag": str(m.get("pipeline_tag") or "")})
    return out


def _ollama_search(q):
    """Грубий парс сторінки пошуку ollama.com: назви моделей із /library/ та /user/."""
    page_html = run_cmd(["curl", "-s", "--max-time", "10",
                         "https://ollama.com/search?q=" + quote(q)], timeout=15)
    if not page_html:
        raise RuntimeError(_i18n.tr('catalog.ollama_no_reply'))
    names, seen = [], set()
    for m in OL_HREF_RE.finditer(page_html):
        path = m.group(1).strip("/")
        if "/tags" in path or "/blob" in path:
            continue
        kind, _, rest = path.partition("/")
        rest = rest.strip("/")
        if not rest:
            continue
        if kind == "user" and "/" not in rest:
            continue  # /user/<імʼя> — профіль автора, не модель
        if not MODEL_NAME_RE.match(rest) or rest.lower() in seen:
            continue
        seen.add(rest.lower())
        names.append(rest)
        if len(names) >= 15:
            break
    return names


CAT_JS = """
document.getElementById('q').addEventListener('input', filterCards);
var qN0 = null;
function filterCards(){
  const q = document.getElementById('q').value.toLowerCase().trim();
  let vis = 0;
  document.querySelectorAll('[data-search]').forEach(el => {
    const show = (!q || el.getAttribute('data-search').includes(q));
    el.style.display = show ? '' : 'none';
    if (show) vis++;
  });
  // 0 результатів пошуку: empty-state картка замість голих заголовків секцій
  const emp = document.getElementById('cat-empty');
  if (emp) emp.style.display = (q && !vis) ? '' : 'none';
  // чесний лічильник у заголовку «Рекомендовані ... (N)»: кількість видимих карток
  const nEl = document.getElementById('q-n');
  if (nEl) {
    if (qN0 === null) qN0 = nEl.textContent;
    nEl.textContent = q ? String(vis) : qN0;
  }
  // 0 збігів: лінк скидання фільтра
  const rst = document.getElementById('q-reset');
  if (rst) rst.style.display = (q && !vis) ? '' : 'none';
}
"""

# Картка jobs майже завжди порожня — ховаємо її, поки pollJobs (POLL_JS із
# app_models, сам display не керує) не покладе туди прогрес pull-задань.
JOBS_JS = """
(function(){
  var box = document.getElementById('jobs');
  if (!box || typeof MutationObserver === 'undefined') return;
  new MutationObserver(function(){
    box.style.display = box.childElementCount ? '' : 'none';
  }).observe(box, {childList: true});
})();
"""


@router.get("/catalog", response_class=HTMLResponse)
def catalog(req: Request):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    cat = get_catalog()
    q = req.url.query
    cat_filter = ""
    for c in list(CAT_LABELS) + ["uncensored"]:
        if f"cat={c}" in q:
            cat_filter = c
    show_all = "all=1" in q
    try:
        pg = max(1, int(re.search(r"(?:^|&)page=(\d+)", q).group(1)))
    except (AttributeError, ValueError):
        pg = 1

    tags = ollama_api("/api/tags") or {}
    installed = {m.get("name", "").split(":")[0] for m in tags.get("models", [])}

    err_note = (f"<p class='err'>{e(_i18n.tr('catalog.err_name'))}</p>"
                if "err=name" in q else "")
    by_name = {m["name"]: m for m in cat}
    svc_installed = {x.get("name", "") for x in _load_index()}

    all_href = "/catalog" if (show_all or cat_filter) else "/catalog?all=1"
    pills = (f"<a href='{all_href}'><span class='badge "
             f"{'ok' if show_all or cat_filter else ''}' "
             f"style='padding:5px 12px;margin:0 4px 4px 0'>"
             f"{e(_i18n.tr('catalog.pill_all').format(n=len(cat)))}</span></a>")
    for c, lbl in list(CAT_LABELS.items()) + [("uncensored", "catalog.cat_uncensored")]:
        n = len([m for m in cat if m.get("category") == c or (c == "uncensored" and m.get("uncensored"))])
        on = "ok" if cat_filter == c else ""
        pills += (f"<a href='/catalog?cat={c}'><span class='badge {on}' "
                  f"style='padding:5px 12px;margin:0 4px 4px 0'>"
                  f"{e(_i18n.tr(lbl))} ({n})</span></a>")

    if cat_filter:
        items = [m for m in cat
                 if (cat_filter == "uncensored" and m.get("uncensored"))
                 or m.get("category") == cat_filter]
        list_title = (f"{e(_i18n.tr(CAT_LABELS.get(cat_filter, 'catalog.cat_uncensored')))}"
                      f" ({len(items)})")
        cards = "".join(_card(m, installed) for m in items)
    elif show_all:
        per = 12
        pages = max(1, (len(cat) + per - 1) // per)
        pg = min(pg, pages)
        items = cat[(pg - 1) * per: pg * per]
        list_title = _i18n.tr('catalog.title_all').format(n=len(cat), pg=pg, pages=pages)
        nav = ""
        if pg > 1:
            nav += f"<a href='/catalog?all=1&page={pg - 1}'>{e(_i18n.tr('catalog.page_prev'))}</a> "
        if pg < pages:
            nav += f"<a href='/catalog?all=1&page={pg + 1}'>{e(_i18n.tr('catalog.page_next'))}</a>"
        if nav:
            list_title += f" <span class='mut' style='font-size:12px'>{nav}</span>"
        cards = "".join(_card(m, installed) for m in items)
    else:
        rec = [(by_name[n], t) for n, t in RECOMMENDED if n in by_name]
        list_title = _i18n.tr('catalog.title_rec').format(n=len(rec))
        cards = "".join(_card(m, installed, t) for m, t in rec)
    if not cards:
        # 0 результатів: empty-state картка з підказкою замість голих заголовків
        cards = ("<div class='card' style='grid-column:1/-1'>"
                 f"<p class='mut'>{e(_i18n.tr('catalog.empty_list'))}</p></div>")

    show_all_btn = "" if (show_all or cat_filter) else (
        f" <a href='/catalog?all=1'><span class='badge ok' "
        f"style='padding:4px 12px;font-size:12px'>"
        f"{e(_i18n.tr('catalog.show_all').format(n=len(cat)))}</span></a>")

    search_form = ("<div class='card'><form method='get' action='/catalog/search' "
                   "style='display:flex;gap:10px;flex-wrap:wrap'>"
                   f"<input name='q' placeholder='{e(_i18n.tr('catalog.ph_search'))}' "
                   "style='flex:1;min-width:240px'>"
                   f"<button>{e(_i18n.tr('catalog.btn_search'))}</button></form></div>")

    hf_block = (f"<h2>{e(_i18n.tr('catalog.hf_h2'))}</h2>"
                "<div class='card'><form method='post' action='/catalog/hf-check' "
                "style='display:flex;gap:10px;flex-wrap:wrap'>"
                "<input name='url' placeholder='https://hf.co/owner/repo' style='flex:1;min-width:260px' "
                f"data-tip='{e(_i18n.tr('catalog.tip_hf_url'))}'>"
                f"<button class='gray'>{e(_i18n.tr('catalog.btn_check'))}</button></form>"
                "<p class='mut' style='font-size:12px'>"
                + e(_i18n.tr('catalog.hf_check_note')) + "</p></div>")

    body = (head(e(_i18n.tr('catalog.head_title')), e(_i18n.tr('catalog.head_sub')))
            + err_note
            + _svc_note(q)
            + _svc_block(svc_installed)
            + "<div class='card' id='jobs' style='display:none'></div>"
            + search_form
            + hf_block
            + "<div class='card'><div class='row'>"
              f"<input id='q' placeholder='{e(_i18n.tr('catalog.ph_filter'))}' style='flex:1;min-width:220px'>"
              "</div><br>" + pills + "</div>"
            + f"<h2 style='margin-top:16px'>{list_title}{show_all_btn}"
              f"<a id='q-reset' href='/catalog' style='display:none;margin-left:10px;font-size:13px'>"
              f"{e(_i18n.tr('catalog.q_reset'))}</a></h2>"
            + f"<div class='grid' style='margin-top:12px'>{cards}</div>"
            # прихований empty-state: CAT_JS показує його, коли фільтр сховав усі картки
            + ("<div class='card' id='cat-empty' style='display:none;margin-top:12px'>"
               f"<p class='mut'>{e(_i18n.tr('catalog.empty_search'))}</p></div>")
            + f"<script>{POLL_JS}</script><script>{CAT_JS}</script>"
              f"<script>{JOBS_JS}</script><script>{SERV_JS}</script>")
    return page(_i18n.tr('nav.catalog'), body, "/catalog")


@router.post("/catalog/service-install")
def catalog_service_install(req: Request, slug: str = Form("")):
    """Встановлення сервісу з «Рекомендованих»: готовий compose -> валідація -> docker compose up -d."""
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    slug = slug.strip()
    svc = next((s for s in get_services_catalog() if s.get("slug") == slug), None)
    if not svc or not NAME_RE.match(slug):
        audit("service_catalog_install_reject", slug[:60])
        return RedirectResponse("/catalog?svc=err", 303)
    if any(x.get("name") == slug for x in _load_index()):
        audit("service_catalog_install_reject", f"{slug}: уже встановлено")
        return RedirectResponse("/catalog?svc=dup", 303)
    ok, msg = validate_compose(svc.get("compose_yaml") or "")
    if not ok:
        audit("service_catalog_install_reject", f"{slug}: {msg[:120]}")
        return RedirectResponse("/catalog?svc=bad", 303)
    try:
        d = INSTALLS_DIR / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "compose.yaml").write_text(svc["compose_yaml"])
    except OSError as ex:
        audit("service_catalog_install_reject", f"{slug}: {ex}")
        return RedirectResponse("/catalog?svc=bad", 303)
    audit("service_catalog_install", slug)
    _do_deploy(slug, "catalog")  # копіює в ~/infra/installs, up -d (timeout 300), index.json
    return RedirectResponse(f"/catalog?svc={slug}", 303)


@router.post("/catalog/pull")
def catalog_pull(req: Request, name: str = Form(""), tag: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    name = name.strip()
    tag = tag.strip()
    full = f"{name}:{tag}" if tag else name
    if ":" not in full:
        full = f"{full}:latest"
    if not MODEL_NAME_RE.match(full):
        audit("catalog_pull_reject", full[:80])
        return RedirectResponse("/catalog?err=name", 303)
    job_id = uuid.uuid4().hex[:12]
    pull_jobs[job_id] = {"name": full, "status": _i18n.tr('catalog.status_starting'),
                         "done": 0, "total": 0, "err": "", "t0": time.time()}
    now = time.time()
    for jid in [j for j, v in pull_jobs.items()
                if v["status"] in ("done", "error") and now - v["t0"] > 3600]:
        pull_jobs.pop(jid, None)
    import threading
    threading.Thread(target=_pull_worker, args=(job_id, full), daemon=True).start()
    audit("catalog_pull", full)
    return RedirectResponse("/catalog", 303)


@router.get("/catalog/search", response_class=HTMLResponse)
def catalog_search(req: Request, q: str = ""):
    """Серверний пошук по двох джерелах: HF API + грубий парс ollama.com."""
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = q.strip()
    audit("catalog_search", q[:120])
    top = head(e(_i18n.tr('catalog.search_title')),
               _i18n.tr('catalog.search_sub').format(q=e(q)))
    form = ("<div class='card'><form method='get' action='/catalog/search' "
            "style='display:flex;gap:10px;flex-wrap:wrap'>"
            f"<input name='q' value='{e(q)}' placeholder='{e(_i18n.tr('catalog.ph_query'))}' "
            f"style='flex:1;min-width:240px'>"
            f"<button>{e(_i18n.tr('catalog.btn_search'))}</button></form></div>")
    if not q:
        body = (top + form
                + f"<div class='card'><p class='mut'>{e(_i18n.tr('catalog.search_empty'))}</p></div>"
                + f"<p><a href='/catalog'>{e(_i18n.tr('catalog.back_catalog'))}</a></p>")
        return page(_i18n.tr('catalog.search_title'), body, "/catalog")

    hf_html = ""
    try:
        rows = _hf_search(q)
        if not rows:
            hf_html = f"<p class='mut'>{e(_i18n.tr('catalog.hf_empty'))}</p>"
        else:
            trs = ""
            for it in rows:
                badges = ""
                if it["gguf"]:
                    badges += "<span class='badge warn'>GGUF</span> "
                if it["tag"]:
                    badges += f"<span class='badge'>{e(it['tag'])}</span>"
                trs += (f"<tr><td><a href='https://huggingface.co/{e(it['id'])}' "
                        f"target='_blank' rel='noopener'><b>{e(it['id'])}</b></a></td>"
                        f"<td>{e(it['author'])}</td><td>{it['dl']}</td>"
                        f"<td>{it['lk']}</td><td>{badges}</td></tr>")
            hf_html = ("<table><tr>"
                       f"<th>{e(_i18n.tr('sys.th_model'))}</th>"
                       f"<th>{e(_i18n.tr('catalog.th_author'))}</th>"
                       f"<th>{e(_i18n.tr('catalog.th_downloads'))}</th>"
                       f"<th>{e(_i18n.tr('catalog.th_likes'))}</th>"
                       f"<th>{e(_i18n.tr('catalog.th_type'))}</th></tr>" + trs + "</table>")
    except Exception as ex:
        hf_html = f"<p class='err'>{_i18n.tr('catalog.hf_err').format(err=e(str(ex)[:200]))}</p>"

    ol_html = ""
    try:
        names = _ollama_search(q)
        if not names:
            ol_html = f"<p class='mut'>{e(_i18n.tr('catalog.ol_empty'))}</p>"
        else:
            trs = ""
            for n in names:
                link = f"https://ollama.com/{n}" if "/" in n else f"https://ollama.com/library/{n}"
                pull = (f"<form class='inline' method='post' action='/catalog/pull' "
                        f"style='display:flex;gap:6px;align-items:center'>"
                        f"<input type='hidden' name='name' value='{e(n)}'>"
                        f"<input name='tag' placeholder='{e(_i18n.tr('catalog.ph_tag'))}' "
                        f"style='width:95px;padding:5px 8px' "
                        f"data-tip='{e(_i18n.tr('catalog.tip_tag_hint'))}'>"
                        f"<button>{e(_i18n.tr('ui.download'))}</button></form>")
                trs += (f"<tr><td><a href='{e(link)}' target='_blank' rel='noopener'>"
                        f"<b>{e(n)}</b></a></td><td>{pull}</td></tr>")
            ol_html = (f"<table><tr><th>{e(_i18n.tr('sys.th_model'))}</th>"
                       f"<th>{e(_i18n.tr('ui.actions'))}</th></tr>" + trs + "</table>")
    except Exception as ex:
        ol_html = f"<p class='err'>{_i18n.tr('catalog.ol_err').format(err=e(str(ex)[:200]))}</p>"

    body = (top + form
            + "<h2 style='margin-top:16px'>Hugging Face</h2><div class='card'>" + hf_html + "</div>"
            + "<h2>Ollama Library</h2><div class='card'>" + ol_html + "</div>"
            + f"<p><a href='/catalog'>{e(_i18n.tr('catalog.back_catalog'))}</a></p>")
    return page(_i18n.tr('catalog.search_title'), body, "/catalog")


@router.post("/catalog/hf-check")
def catalog_hf_check(req: Request, url: str = Form("")):
    """Перевірка HF-репозиторію через API (файловий CDN заблокований — лише метадані)."""
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    u = url.strip()
    audit("catalog_hf_check", u[:200])

    def _err(msg):
        body = (head(e(_i18n.tr('catalog.hf_h2')), e(_i18n.tr('catalog.hf_check_sub')))
                + f"<div class='card'><p class='err'>{msg}</p></div>"
                + f"<p><a href='/catalog'>{e(_i18n.tr('catalog.back_catalog'))}</a></p>")
        return page(_i18n.tr('catalog.hf_h2'), body, "/catalog")

    try:
        parsed = urlparse(u)
    except Exception:
        return _err(e(_i18n.tr('catalog.err_url')))
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in ("hf.co", "huggingface.co"):
        return _err(e(_i18n.tr('catalog.err_host')))
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[0] == "models" and len(parts) >= 3:
        parts = parts[1:]
    if len(parts) < 2:
        return _err(e(_i18n.tr('catalog.err_need_url')))
    owner, repo = parts[0], parts[1]
    api = f"https://huggingface.co/api/models/{quote(owner)}/{quote(repo)}?blobs=true"
    try:
        with urllib.request.urlopen(api, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as ex:
        return _err(_i18n.tr('catalog.hf_api_err').format(err=e(str(ex)[:200])))
    mid = str(info.get("id") or f"{owner}/{repo}")
    downloads = _num(info.get("downloads") or 0)
    likes = _num(info.get("likes") or 0)
    gguf = []
    for s in info.get("siblings") or []:
        fn = str(s.get("rfilename", ""))
        if fn.lower().endswith(".gguf"):
            gguf.append((fn, s.get("size")))
    gguf.sort()
    frows = ""
    for fn, size in gguf[:40]:
        sz = fmt_size(size) if isinstance(size, (int, float)) and size > 0 else "—"
        frows += f"<tr><td>{e(fn)}</td><td>{sz}</td></tr>"
    if not frows:
        frows = f"<tr><td colspan='2' class='mut'>{e(_i18n.tr('catalog.no_gguf'))}</td></tr>"
    extra = _i18n.tr('catalog.gguf_more') if len(gguf) > 40 else ""
    gguf_title = _i18n.tr('catalog.h_gguf').format(n=len(gguf), extra=extra)
    body = (head(e(_i18n.tr('catalog.hf_h2')), e(_i18n.tr('catalog.hf_found_sub')))
            + f"<div class='top-note'><b>{_i18n.tr('catalog.hf_cdn_note')}</b></div>"
            + "<div class='card'>"
              + f"<div class='kv'><span>{e(_i18n.tr('catalog.kv_repo'))}</span><span>"
                f"<a href='https://huggingface.co/{e(mid)}' target='_blank' rel='noopener'><b>{e(mid)}</b></a></span></div>"
              + f"<div class='kv'><span>{e(_i18n.tr('catalog.kv_dl_likes'))}</span>"
                f"<span>{downloads} · {likes}</span></div>"
              + "</div>"
            + f"<h2>{e(gguf_title)}</h2>"
            + ("<div class='card'><table><tr>"
               f"<th>{e(_i18n.tr('catalog.th_file'))}</th>"
               f"<th>{e(_i18n.tr('catalog.th_size'))}</th></tr>{frows}</table></div>")
            + f"<p><a href='/catalog'>{e(_i18n.tr('catalog.back_catalog'))}</a></p>")
    return page(_i18n.tr('catalog.hf_h2'), body, "/catalog")
