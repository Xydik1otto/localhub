#!/usr/bin/env python3
"""LocalHub v2 — моделі Ollama та датасети: сторінки, pull з прогресом, створення моделей."""
import json, re, subprocess, threading, time, uuid
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

import i18n as _i18n
import storage_core as SC
from common import (DATA, DATASETS_DIR, OLLAMA, audit, e, fmt_size, head,
                    ollama_api, page, session_ok, set_ip)

# ---------- i18n: ключі модуля models (реєстрація на рівні імпорту) ----------
# uk-значення — дослівні попередні hardcoded-рядки. Статус/помилка фонових задач
# (job_starting, job_conn_lost) потрапляють у JSON-стан /models/jobs — переклад
# у момент створення задачі, як у app_datasets. audit()-рядки не мігруємо.
_i18n.register("models", {
    "subtitle":       {"uk": "Керування Ollama: завантаження у памʼять, pull нових, створення з датасетів",
                       "en": "Ollama management: loading into memory, pulling new models, creating from datasets",
                       "zh": "管理 Ollama：载入内存、拉取新模型、从数据集创建",
                       "hi": "Ollama प्रबंधन: मेमोरी में लोड करना, नए मॉडल पुल करना, डेटासेट से बनाना",
                       "es": "Gestión de Ollama: cargar en memoria, pull de modelos nuevos, crear desde datasets",
                       "fr": "Gestion Ollama : chargement en mémoire, pull de nouveaux modèles, création depuis des datasets",
                       "ar": "إدارة Ollama: التحميل إلى الذاكرة، سحب نماذج جديدة، الإنشاء من مجموعات البيانات",
                       "pt": "Gestão Ollama: carregar em memória, pull de modelos novos, criar a partir de datasets",
                       "de": "Ollama-Verwaltung: Laden in den Speicher, Pull neuer Modelle, Erstellung aus Datasets",
                       "ja": "Ollama 管理：メモリへの読み込み、新規モデルの pull、データセットからの作成"},
    "note_gguf_ok":   {"uk": "GGUF-модель успішно імпортовано в Ollama.",
                       "en": "GGUF model imported into Ollama successfully.",
                       "zh": "GGUF 模型已成功导入 Ollama。", "hi": "GGUF मॉडल सफलतापूर्वक Ollama में आयात हुआ।",
                       "es": "Modelo GGUF importado correctamente en Ollama.", "fr": "Modèle GGUF importé avec succès dans Ollama.",
                       "ar": "تم استيراد نموذج GGUF إلى Ollama بنجاح.", "pt": "Modelo GGUF importado com sucesso para o Ollama.",
                       "de": "GGUF-Modell erfolgreich in Ollama importiert.", "ja": "GGUF モデルを Ollama に正常にインポートしました。"},
    "note_gguf_fail": {"uk": "Імпорт GGUF не вдався — деталі в аудиті. .gguf-файл залишено в DATA/gguf: можна повторити спробу або взяти інше імʼя.",
                       "en": "GGUF import failed — details are in the audit. The .gguf file was left in DATA/gguf: you can retry or pick a different name.",
                       "zh": "GGUF 导入失败——详情见审计。.gguf 文件保留在 DATA/gguf：可以重试或换一个名字。",
                       "hi": "GGUF आयात विफल — विवरण ऑडिट में है। .gguf फ़ाइल DATA/gguf में छोड़ी गई है: पुनः प्रयास करें या दूसरा नाम चुनें।",
                       "es": "La importación GGUF falló — los detalles están en la auditoría. El archivo .gguf se dejó en DATA/gguf: puedes reintentar o elegir otro nombre.",
                       "fr": "L'import GGUF a échoué — les détails sont dans l'audit. Le fichier .gguf a été laissé dans DATA/gguf : vous pouvez réessayer ou choisir un autre nom.",
                       "ar": "فشل استيراد GGUF — التفاصيل في التدقيق. تُرك ملف .gguf في DATA/gguf: يمكنك إعادة المحاولة أو اختيار اسم آخر.",
                       "pt": "A importação GGUF falhou — os detalhes estão na auditoria. O ficheiro .gguf ficou em DATA/gguf: pode repetir a tentativa ou escolher outro nome.",
                       "de": "GGUF-Import fehlgeschlagen — Details im Audit. Die .gguf-Datei blieb in DATA/gguf: neuer Versuch oder anderer Name möglich.",
                       "ja": "GGUF インポートに失敗しました — 詳細は監査ログにあります。.gguf ファイルは DATA/gguf に残っています：再試行するか別の名前を使えます。"},
    "note_gguf_name": {"uk": "Імпорт GGUF: потрібне коректне імʼя моделі (літери, цифри, _ . -) та файл із розширенням .gguf.",
                       "en": "GGUF import: a valid model name (letters, digits, _ . -) and a file with the .gguf extension are required.",
                       "zh": "GGUF 导入：需要正确的模型名（字母、数字、_ . -）和 .gguf 扩展名的文件。",
                       "hi": "GGUF आयात: मान्य मॉडल नाम (अक्षर, अंक, _ . -) और .gguf एक्सटेंशन वाली फ़ाइल आवश्यक है।",
                       "es": "Importación GGUF: se necesita un nombre de modelo válido (letras, dígitos, _ . -) y un archivo con extensión .gguf.",
                       "fr": "Import GGUF : il faut un nom de modèle valide (lettres, chiffres, _ . -) et un fichier avec l'extension .gguf.",
                       "ar": "استيراد GGUF: يلزم اسم نموذج صحيح (حروف، أرقام، _ . -) وملف بامتداد .gguf.",
                       "pt": "Importação GGUF: é preciso um nome de modelo válido (letras, dígitos, _ . -) e um ficheiro com extensão .gguf.",
                       "de": "GGUF-Import: ein gültiger Modellname (Buchstaben, Ziffern, _ . -) und eine Datei mit der Endung .gguf sind erforderlich.",
                       "ja": "GGUF インポート：有効なモデル名（英数字、_ . -）と .gguf 拡張子のファイルが必要です。"},
    "note_gguf_size": {"uk": "GGUF-файл більший за 40 ГБ — видалено.",
                       "en": "GGUF file is larger than 40 GB — deleted.",
                       "zh": "GGUF 文件超过 40 GB——已删除。", "hi": "GGUF फ़ाइल 40 GB से बड़ी है — हटा दी गई।",
                       "es": "El archivo GGUF supera los 40 GB — eliminado.", "fr": "Le fichier GGUF dépasse 40 Go — supprimé.",
                       "ar": "ملف GGUF أكبر من 40 غيغابايت — تم حذفه.", "pt": "O ficheiro GGUF excede 40 GB — eliminado.",
                       "de": "GGUF-Datei ist größer als 40 GB — gelöscht.", "ja": "GGUF ファイルが 40 GB を超えています — 削除しました。"},
    "note_gguf_file": {"uk": "Такого .gguf файлу немає в DATA/gguf.",
                       "en": "No such .gguf file in DATA/gguf.",
                       "zh": "DATA/gguf 中没有这样的 .gguf 文件。", "hi": "DATA/gguf में ऐसी .gguf फ़ाइल नहीं है।",
                       "es": "No existe ese archivo .gguf en DATA/gguf.", "fr": "Un tel fichier .gguf n'existe pas dans DATA/gguf.",
                       "ar": "لا يوجد ملف .gguf كهذا في DATA/gguf.", "pt": "Não existe esse ficheiro .gguf em DATA/gguf.",
                       "de": "Eine solche .gguf-Datei gibt es in DATA/gguf nicht.", "ja": "そのような .gguf ファイルは DATA/gguf にありません。"},
    "h2_gguf_dl":    {"uk": "Завантажити ваги за URL",
                      "en": "Download weights by URL", "zh": "按 URL 下载权重",
                      "hi": "URL से वज़न डाउनलोड करें", "es": "Descargar pesos por URL",
                      "fr": "Télécharger les poids par URL", "ar": "تنزيل الأوزان عبر رابط",
                      "pt": "Baixar pesos por URL", "de": "Gewichte per URL laden",
                      "ja": "URL から重み取得"},
    "ph_gguf_url":   {"uk": "https://…/model-Q4_K_M.gguf", "en": "https://…/model-Q4_K_M.gguf",
                      "zh": "https://…/model-Q4_K_M.gguf", "hi": "https://…/model-Q4_K_M.gguf",
                      "es": "https://…/model-Q4_K_M.gguf", "fr": "https://…/model-Q4_K_M.gguf",
                      "ar": "https://…/model-Q4_K_M.gguf", "pt": "https://…/model-Q4_K_M.gguf",
                      "de": "https://…/model-Q4_K_M.gguf", "ja": "https://…/model-Q4_K_M.gguf"},
    "ph_gguf_filename": {"uk": "імʼя файлу (необовʼязково)",
                         "en": "file name (optional)", "zh": "文件名（可选）",
                         "hi": "फ़ाइल नाम (वैकल्पिक)", "es": "nombre de archivo (opcional)",
                         "fr": "nom du fichier (facultatif)", "ar": "اسم الملف (اختياري)",
                         "pt": "nome do ficheiro (opcional)", "de": "Dateiname (optional)",
                         "ja": "ファイル名（任意）"},
    "btn_gguf_dl":   {"uk": "Завантажити", "en": "Download", "zh": "下载", "hi": "डाउनलोड",
                      "es": "Descargar", "fr": "Télécharger", "ar": "تنزيل",
                      "pt": "Baixar", "de": "Laden", "ja": "取得"},
    "dl_hint":       {"uk": "Файл іде в DATA/gguf потоком (ліміт 40 ГБ). "
                            "Далі — «Імпорт» в Ollama або «Анцензор».",
                      "en": "The file streams into DATA/gguf (40 GB limit). "
                            "Then import it into Ollama or open it in Uncensor.",
                      "zh": "文件流式写入 DATA/gguf（上限 40 GB）。之后导入 Ollama 或 Анцензор。",
                      "hi": "फ़ाइल DATA/gguf में धारा-लेखन से (40 GB सीमा)। फिर Ollama में "
                            "आयात करें या Uncensor में खोलें।",
                      "es": "El archivo se guarda en DATA/gguf (límite 40 GB). Luego "
                            "impórtalo a Ollama o ábrelo en Uncensor.",
                      "fr": "Le fichier est écrit dans DATA/gguf (limite 40 Go). Ensuite "
                            "importe vers Ollama ou ouvre dans Uncensor.",
                      "ar": "يُنزل الملف إلى DATA/gguf (حد 40 غيغابايت). ثم استورده إلى "
                            "Ollama أو افتحه في Uncensor.",
                      "pt": "O ficheiro é gravado em DATA/gguf (limite 40 GB). Depois "
                            "importe no Ollama ou abra no Uncensor.",
                      "de": "Die Datei wird in DATA/gguf gestreamt (Limit 40 GB). Danach "
                            "in Ollama importieren oder in Uncensor öffnen.",
                      "ja": "ファイルは DATA/gguf へストリーム保存（上限 40 GB）。"
                            "その後 Ollama にインポートか Uncensor で開く。"},
    "err_dl_url":    {"uk": "Потрібне http(s)-посилання на .gguf.",
                      "en": "An http(s) link to a .gguf file is required.",
                      "zh": "需要指向 .gguf 的 http(s) 链接。", "hi": ".gguf के लिए http(s) लिंक आवश्यक।",
                      "es": "Se necesita un enlace http(s) a un .gguf.",
                      "fr": "Un lien http(s) vers un .gguf est requis.",
                      "ar": "مطلوب رابط http(s) إلى ملف .gguf.",
                      "pt": "É necessário uma ligação http(s) para um .gguf.",
                      "de": "Ein http(s)-Link zu einer .gguf-Datei ist erforderlich.",
                      "ja": ".gguf への http(s) リンクが必要。"},
    "err_dl_exists": {"uk": "Такий файл уже є в DATA/gguf.",
                      "en": "That file already exists in DATA/gguf.",
                      "zh": "该文件已存在于 DATA/gguf。", "hi": "वह फ़ाइल DATA/gguf में पहले से है।",
                      "es": "Ese archivo ya existe en DATA/gguf.",
                      "fr": "Ce fichier existe déjà dans DATA/gguf.",
                      "ar": "الملف موجود مسبقاً في DATA/gguf.",
                      "pt": "Esse ficheiro já existe em DATA/gguf.",
                      "de": "Diese Datei existiert bereits in DATA/gguf.",
                      "ja": "そのファイルは DATA/gguf に既に存在。"},
    "btn_gguf_uncensor": {"uk": "Анцензор", "en": "Uncensor", "zh": "Анцензор",
                          "hi": "Uncensor", "es": "Uncensor", "fr": "Uncensor",
                          "ar": "Uncensor", "pt": "Uncensor", "de": "Uncensor",
                          "ja": "Uncensor"},
    "tip_gguf_uncensor": {"uk": "Відкрити файл у панелі «Анцензор» (той самий каталог ваг)",
                          "en": "Open the file in the Uncensor panel (same weights directory)",
                          "zh": "在 Анцензор 面板中打开（同一权重目录）",
                          "hi": "Uncensor पैनल में खोलें (वही वज़न डायरेक्टरी)",
                          "es": "Abrir en el panel Uncensor (mismo directorio de pesos)",
                          "fr": "Ouvrir dans le panneau Uncensor (même répertoire de poids)",
                          "ar": "افتح في لوحة Uncensor (نفس مجلد الأوزان)",
                          "pt": "Abrir no painel Uncensor (mesmo diretório de pesos)",
                          "de": "Im Uncensor-Panel öffnen (gleiches Gewichte-Verzeichnis)",
                          "ja": "Uncensor パネルで開く（同じ重みディレクトリ）"},
    "h2_loaded":      {"uk": "Завантажено в памʼять", "en": "Loaded into memory",
                       "zh": "已载入内存", "hi": "मेमोरी में लोड",
                       "es": "Cargados en memoria", "fr": "Chargés en mémoire",
                       "ar": "محملة في الذاكرة", "pt": "Carregados em memória",
                       "de": "Im Speicher geladen", "ja": "メモリに読み込み済み"},
    "badge_loaded":   {"uk": "в памʼяті", "en": "in memory", "zh": "已驻留内存", "hi": "मेमोरी में",
                       "es": "en memoria", "fr": "en mémoire", "ar": "في الذاكرة", "pt": "em memória",
                       "de": "im Speicher", "ja": "メモリ内"},
    "badge_not_loaded": {"uk": "не в памʼяті", "en": "not in memory", "zh": "不在内存中", "hi": "मेमोरी में नहीं",
                         "es": "no está en memoria", "fr": "pas en mémoire",
                         "ar": "ليس في الذاكرة", "pt": "fora da memória",
                         "de": "nicht im Speicher", "ja": "メモリ外"},
    "tip_empty_loaded": {"uk": "Використайте «Завантажити», щоб помістити модель у памʼять",
                         "en": "Use «Load» to put the model into memory",
                         "zh": "用「载入」把模型放入内存", "hi": "मॉडल को मेमोरी में रखने के लिए «लोड» का उपयोग करें",
                         "es": "Usa «Cargar» para poner el modelo en memoria", "fr": "Utilisez « Charger » pour placer le modèle en mémoire",
                         "ar": "استخدم «تحميل» لوضع النموذج في الذاكرة", "pt": "Use «Carregar» para colocar o modelo em memória",
                         "de": "Verwenden Sie «Laden», um das Modell in den Speicher zu legen", "ja": "「読み込み」でモデルをメモリに載せてください"},
    "empty_loaded":   {"uk": "Нічого не завантажено в памʼять.",
                       "en": "Nothing is loaded into memory.",
                       "zh": "内存中没有加载任何模型。", "hi": "मेमोरी में कुछ भी लोड नहीं हुआ।",
                       "es": "No hay nada cargado en memoria.", "fr": "Rien n'est chargé en mémoire.",
                       "ar": "لا شيء محمّل في الذاكرة.", "pt": "Nada carregado em memória.",
                       "de": "Nichts in den Speicher geladen.", "ja": "メモリには何も読み込まれていません。"},
    "h2_all":         {"uk": "Всі моделі", "en": "All models", "zh": "所有模型", "hi": "सभी मॉडल",
                       "es": "Todos los modelos", "fr": "Tous les modèles", "ar": "كل النماذج", "pt": "Todos os modelos",
                       "de": "Alle Modelle", "ja": "すべてのモデル"},
    "th_model":       {"uk": "Модель", "en": "Model", "zh": "模型", "hi": "मॉडल",
                       "es": "Modelo", "fr": "Modèle", "ar": "النموذج", "pt": "Modelo",
                       "de": "Modell", "ja": "モデル"},
    "th_size":        {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                       "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                       "de": "Größe", "ja": "サイズ"},
    "th_file":        {"uk": "Файл", "en": "File", "zh": "文件", "hi": "फ़ाइल",
                       "es": "Archivo", "fr": "Fichier", "ar": "ملف", "pt": "Ficheiro",
                       "de": "Datei", "ja": "ファイル"},
    "btn_load":       {"uk": "Завантажити", "en": "Load", "zh": "载入", "hi": "लोड",
                       "es": "Cargar", "fr": "Charger", "ar": "تحميل", "pt": "Carregar",
                       "de": "Laden", "ja": "読み込み"},
    "btn_unload":     {"uk": "Вивантажити", "en": "Unload", "zh": "卸载", "hi": "अनलोड",
                       "es": "Descargar", "fr": "Décharger", "ar": "إلغاء التحميل", "pt": "Descarregar",
                       "de": "Entladen", "ja": "アンロード"},
    "tip_load":       {"uk": "Помістити модель у памʼять (keep_alive 2 години)",
                       "en": "Put the model into memory (keep_alive 2 hours)",
                       "zh": "把模型放入内存（keep_alive 2 小时）", "hi": "मॉडल को मेमोरी में रखें (keep_alive 2 घंटे)",
                       "es": "Poner el modelo en memoria (keep_alive 2 horas)", "fr": "Placer le modèle en mémoire (keep_alive 2 heures)",
                       "ar": "وضع النموذج في الذاكرة (keep_alive ساعتان)", "pt": "Colocar o modelo em memória (keep_alive 2 horas)",
                       "de": "Modell in den Speicher legen (keep_alive 2 Stunden)", "ja": "モデルをメモリに載せる（keep_alive 2 時間）"},
    "tip_unload":     {"uk": "Вивільнити модель із памʼяті (keep_alive 0)",
                       "en": "Release the model from memory (keep_alive 0)",
                       "zh": "从内存释放模型（keep_alive 0）", "hi": "मॉडल को मेमोरी से मुक्त करें (keep_alive 0)",
                       "es": "Liberar el modelo de la memoria (keep_alive 0)", "fr": "Libérer le modèle de la mémoire (keep_alive 0)",
                       "ar": "تحرير النموذج من الذاكرة (keep_alive 0)", "pt": "Libertar o modelo da memória (keep_alive 0)",
                       "de": "Modell aus dem Speicher freigeben (keep_alive 0)", "ja": "モデルをメモリから解放（keep_alive 0）"},
    "tip_delete":     {"uk": "Безповоротно видалити модель з диска",
                       "en": "Delete the model from disk irreversibly",
                       "zh": "不可逆地从磁盘删除模型", "hi": "मॉडल को डिस्क से अपरिवर्तनीय रूप से हटाएँ",
                       "es": "Eliminar el modelo del disco de forma irreversible", "fr": "Supprimer irréversiblement le modèle du disque",
                       "ar": "حذف النموذج من القرص نهائيًا", "pt": "Eliminar o modelo do disco de forma irreversível",
                       "de": "Modell unwiderruflich von der Platte löschen", "ja": "モデルをディスクから元に戻せない形で削除"},
    "empty_models":   {"uk": "Моделей немає. Завантажте першу через форму pull нижче.",
                       "en": "No models yet. Pull the first one via the pull form below.",
                       "zh": "还没有模型。请通过下方的 pull 表单拉取第一个。",
                       "hi": "अभी कोई मॉडल नहीं है। नीचे pull फ़ॉर्म से पहला मॉडल लाएँ।",
                       "es": "No hay modelos. Descarga el primero con el formulario pull de abajo.",
                       "fr": "Aucun modèle. Téléchargez le premier via le formulaire pull ci-dessous.",
                       "ar": "لا توجد نماذج. اسحب الأول عبر نموذج pull أدناه.",
                       "pt": "Não há modelos. Obtenha o primeiro através do formulário pull abaixo.",
                       "de": "Keine Modelle vorhanden. Ziehen Sie das erste über das Pull-Formular unten.",
                       "ja": "モデルがありません。下の pull フォームで最初のモデルを取得してください。"},
    "h2_pull":        {"uk": "Завантажити нову модель (pull)", "en": "Pull a new model",
                       "zh": "拉取新模型 (pull)", "hi": "नई मॉडल पुल करें (pull)",
                       "es": "Descargar un modelo nuevo (pull)", "fr": "Télécharger un nouveau modèle (pull)",
                       "ar": "سحب نموذج جديد (pull)", "pt": "Obter um modelo novo (pull)",
                       "de": "Neues Modell laden (Pull)", "ja": "新しいモデルを取得 (pull)"},
    "ph_pull":        {"uk": "напр. llama3.2:3b або qwen2.5-coder:7b", "en": "e.g. llama3.2:3b or qwen2.5-coder:7b",
                       "zh": "例如 llama3.2:3b 或 qwen2.5-coder:7b", "hi": "जैसे llama3.2:3b या qwen2.5-coder:7b",
                       "es": "p. ej. llama3.2:3b o qwen2.5-coder:7b", "fr": "p. ex. llama3.2:3b ou qwen2.5-coder:7b",
                       "ar": "مثل llama3.2:3b أو qwen2.5-coder:7b", "pt": "ex.: llama3.2:3b ou qwen2.5-coder:7b",
                       "de": "z. B. llama3.2:3b oder qwen2.5-coder:7b", "ja": "例: llama3.2:3b または qwen2.5-coder:7b"},
    "tip_pull":       {"uk": "Імʼя моделі в реєстрі Ollama (library.ollama.com). Теги через двокрапку, напр. llama3.2:3b",
                       "en": "Model name in the Ollama registry (library.ollama.com). Tags after a colon, e.g. llama3.2:3b",
                       "zh": "Ollama 注册库中的模型名 (library.ollama.com)。标签用冒号，例如 llama3.2:3b",
                       "hi": "Ollama रजिस्ट्री (library.ollama.com) में मॉडल नाम। टैग कोलोन से, जैसे llama3.2:3b",
                       "es": "Nombre del modelo en el registro de Ollama (library.ollama.com). Etiquetas tras dos puntos, p. ej. llama3.2:3b",
                       "fr": "Nom du modèle dans le registre Ollama (library.ollama.com). Tags après deux-points, p. ex. llama3.2:3b",
                       "ar": "اسم النموذج في سجل Ollama (library.ollama.com). الوسوم بعد النقطتين، مثل llama3.2:3b",
                       "pt": "Nome do modelo no registo Ollama (library.ollama.com). Tags após dois-pontos, ex.: llama3.2:3b",
                       "de": "Modellname in der Ollama-Registrierung (library.ollama.com). Tags nach Doppelpunkt, z. B. llama3.2:3b",
                       "ja": "Ollama レジストリのモデル名 (library.ollama.com)。タグはコロン後に、例: llama3.2:3b"},
    "btn_pull":       {"uk": "Завантажити з реєстру", "en": "Pull from registry",
                       "zh": "从注册库拉取", "hi": "रजिस्ट्री से पुल करें",
                       "es": "Descargar del registro", "fr": "Télécharger du registre",
                       "ar": "سحب من السجل", "pt": "Obter do registo",
                       "de": "Aus der Registrierung laden", "ja": "レジストリから取得"},
    "pull_hint":      {"uk": "Прогрес оновлюється кожні 2 секунди нижче.",
                       "en": "Progress refreshes every 2 seconds below.",
                       "zh": "进度在下方每 2 秒刷新一次。", "hi": "प्रगति नीचे हर 2 सेकंड में अपडेट होती है।",
                       "es": "El progreso se actualiza cada 2 segundos abajo.", "fr": "La progression s'actualise toutes les 2 secondes ci-dessous.",
                       "ar": "يتحدث التقدم كل ثانيتين أدناه.", "pt": "O progresso é atualizado a cada 2 segundos abaixo.",
                       "de": "Der Fortschritt unten aktualisiert sich alle 2 Sekunden.", "ja": "進捗は下に 2 秒ごとに更新されます。"},
    "job_starting":   {"uk": "запуск…", "en": "starting…", "zh": "启动中…", "hi": "शुरू हो रहा है…",
                       "es": "iniciando…", "fr": "démarrage…", "ar": "جارٍ البدء…", "pt": "a iniciar…",
                       "de": "startet…", "ja": "開始中…"},
    "job_conn_lost":  {"uk": "з'єднання обірвалось", "en": "connection dropped", "zh": "连接中断", "hi": "कनेक्शन टूट गया",
                       "es": "se perdió la conexión", "fr": "connexion perdue", "ar": "انقطع الاتصال", "pt": "ligação perdida",
                       "de": "Verbindung abgebrochen", "ja": "接続が切れました"},
    "h2_create":      {"uk": "Створити модель з датасету", "en": "Create a model from a dataset",
                       "zh": "从数据集创建模型", "hi": "डेटासेट से मॉडल बनाएँ",
                       "es": "Crear un modelo desde un dataset", "fr": "Créer un modèle depuis un dataset",
                       "ar": "إنشاء نموذج من مجموعة بيانات", "pt": "Criar um modelo a partir de um dataset",
                       "de": "Modell aus einem Dataset erstellen", "ja": "データセットからモデルを作成"},
    "tip_base":       {"uk": "Базова модель, від якої успадковуються ваги",
                       "en": "Base model whose weights are inherited",
                       "zh": "作为权重继承来源的基础模型", "hi": "आधार मॉडल जिससे वेट विरासत में मिलते हैं",
                       "es": "Modelo base del que se heredan los pesos", "fr": "Modèle de base dont les poids sont hérités",
                       "ar": "النموذج الأساسي الذي تُورَث أوزانه", "pt": "Modelo base de que os pesos são herdados",
                       "de": "Basismodell, dessen Gewichte geerbt werden", "ja": "重みを継承するベースモデル"},
    "opt_no_models":  {"uk": "— немає моделей —", "en": "— no models —", "zh": "— 没有模型 —", "hi": "— कोई मॉडल नहीं —",
                       "es": "— no hay modelos —", "fr": "— aucun modèle —", "ar": "— لا نماذج —", "pt": "— sem modelos —",
                       "de": "— keine Modelle —", "ja": "— モデルなし —"},
    "tip_dataset":    {"uk": "JSONL-датасет із розділу «Датасети»",
                       "en": "JSONL dataset from the «Datasets» section",
                       "zh": "「数据集」部分中的 JSONL 数据集", "hi": "«डेटासेट» अनुभाग का JSONL डेटासेट",
                       "es": "Dataset JSONL de la sección «Datasets»", "fr": "Dataset JSONL de la section « Datasets »",
                       "ar": "مجموعة بيانات JSONL من قسم «مجموعات البيانات»", "pt": "Dataset JSONL da secção «Datasets»",
                       "de": "JSONL-Dataset aus dem Bereich «Datasets»", "ja": "「データセット」セクションの JSONL データセット"},
    "opt_no_datasets": {"uk": "— немає датасетів —", "en": "— no datasets —", "zh": "— 没有数据集 —", "hi": "— कोई डेटासेट नहीं —",
                        "es": "— no hay datasets —", "fr": "— aucun dataset —", "ar": "— لا مجموعات بيانات —", "pt": "— sem datasets —",
                        "de": "— keine Datasets —", "ja": "— データセットなし —"},
    "ph_create_name": {"uk": "нове ім'я, напр. my-assistant", "en": "new name, e.g. my-assistant",
                       "zh": "新名称，例如 my-assistant", "hi": "नया नाम, जैसे my-assistant",
                       "es": "nombre nuevo, p. ej. my-assistant", "fr": "nouveau nom, p. ex. my-assistant",
                       "ar": "اسم جديد، مثل my-assistant", "pt": "nome novo, ex.: my-assistant",
                       "de": "neuer Name, z. B. my-assistant", "ja": "新しい名前、例: my-assistant"},
    "tip_create_name": {"uk": "Імʼя нової моделі: літери, цифри, _ . - (до 40 символів)",
                        "en": "Name of the new model: letters, digits, _ . - (up to 40 chars)",
                        "zh": "新模型的名称：字母、数字、_ . -（最多 40 个字符）",
                        "hi": "नए मॉडल का नाम: अक्षर, अंक, _ . - (अधिकतम 40 वर्ण)",
                        "es": "Nombre del nuevo modelo: letras, dígitos, _ . - (hasta 40 caracteres)",
                        "fr": "Nom du nouveau modèle : lettres, chiffres, _ . - (jusqu'à 40 caractères)",
                        "ar": "اسم النموذج الجديد: حروف، أرقام، _ . - (حتى 40 حرفًا)",
                        "pt": "Nome do novo modelo: letras, dígitos, _ . - (até 40 caracteres)",
                        "de": "Name des neuen Modells: Buchstaben, Ziffern, _ . - (bis 40 Zeichen)",
                        "ja": "新しいモデルの名前：英数字、_ . -（最大 40 文字）"},
    "tip_count":      {"uk": "Скільки пар прикладів із датасету вшити в Modelfile (обрізання зверху вниз)",
                       "en": "How many example pairs from the dataset to stitch into the Modelfile (trimmed top-down)",
                       "zh": "从数据集嵌入 Modelfile 的示例对数量（自上而下截断）",
                       "hi": "डेटासेट से Modelfile में कितनी उदाहरण जोड़ियाँ शामिल करें (ऊपर से नीचे ट्रिम)",
                       "es": "Cuántos pares de ejemplos del dataset incrustar en el Modelfile (recorte de arriba abajo)",
                       "fr": "Combien de paires d'exemples du dataset intégrer au Modelfile (rognage de haut en bas)",
                       "ar": "كم زوج أمثلة من مجموعة البيانات تُدمج في Modelfile (قص من الأعلى للأسفل)",
                       "pt": "Quantos pares de exemplos do dataset incorporar no Modelfile (corte de cima para baixo)",
                       "de": "Wie viele Beispielpaare aus dem Dataset in die Modelfile einnähen (von oben abgeschnitten)",
                       "ja": "データセットから Modelfile に組み込む例ペアの数（上から切り詰め）"},
    "opt_ex4":        {"uk": "4 приклади", "en": "4 examples", "zh": "4 个示例", "hi": "4 उदाहरण",
                       "es": "4 ejemplos", "fr": "4 exemples", "ar": "4 أمثلة", "pt": "4 exemplos",
                       "de": "4 Beispiele", "ja": "4 例"},
    "opt_ex8":        {"uk": "8 прикладів", "en": "8 examples", "zh": "8 个示例", "hi": "8 उदाहरण",
                       "es": "8 ejemplos", "fr": "8 exemples", "ar": "8 أمثلة", "pt": "8 exemplos",
                       "de": "8 Beispiele", "ja": "8 例"},
    "opt_ex12":       {"uk": "12 прикладів", "en": "12 examples", "zh": "12 个示例", "hi": "12 उदाहरण",
                       "es": "12 ejemplos", "fr": "12 exemples", "ar": "12 مثالًا", "pt": "12 exemplos",
                       "de": "12 Beispiele", "ja": "12 例"},
    "opt_ex24":       {"uk": "24 приклади", "en": "24 examples", "zh": "24 个示例", "hi": "24 उदाहरण",
                       "es": "24 ejemplos", "fr": "24 exemples", "ar": "24 مثالًا", "pt": "24 exemplos",
                       "de": "24 Beispiele", "ja": "24 例"},
    "tip_temperature": {"uk": "Temperature 0.0–2.0 (крок 0.1): нижче — точніші/детермінованіші відповіді",
                        "en": "Temperature 0.0–2.0 (step 0.1): lower — more precise/deterministic answers",
                        "zh": "Temperature 0.0–2.0（步长 0.1）：越低回答越精确/确定",
                        "hi": "Temperature 0.0–2.0 (चरण 0.1): कम — अधिक सटीक/नियतात्मक उत्तर",
                        "es": "Temperature 0.0–2.0 (paso 0.1): más bajo — respuestas más precisas/deterministas",
                        "fr": "Temperature 0.0–2.0 (pas 0.1) : plus bas — réponses plus précises/déterministes",
                        "ar": "Temperature 0.0–2.0 (خطوة 0.1): أقل — إجابات أكثر دقة/تحديدًا",
                        "pt": "Temperature 0.0–2.0 (passo 0.1): mais baixo — respostas mais precisas/deterministas",
                        "de": "Temperature 0.0–2.0 (Schritt 0.1): niedriger — präzisere/deterministischere Antworten",
                        "ja": "Temperature 0.0–2.0（ステップ 0.1）：低いほど正確で決定論的な回答"},
    "lbl_examples_temp": {"uk": "прикладів · temperature", "en": "examples · temperature",
                          "zh": "个示例 · temperature", "hi": "उदाहरण · temperature",
                          "es": "ejemplos · temperature", "fr": "exemples · temperature",
                          "ar": "أمثلة · temperature", "pt": "exemplos · temperature",
                          "de": "Beispiele · temperature", "ja": "例 · temperature"},
    "ph_system_create": {"uk": "Системна інструкція (необовʼязково), напр.: Ти — стислий помічник, відповідай українською.",
                         "en": "System instruction (optional), e.g.: You are a concise assistant, answer in Ukrainian.",
                         "zh": "系统指令（可选），例如：你是一个简洁的助手，请用乌克兰语回答。",
                         "hi": "सिस्टम निर्देश (वैकल्पिक), जैसे: आप एक संक्षिप्त सहायक हैं, यूक्रेनियन में उत्तर दें।",
                         "es": "Instrucción de sistema (opcional), p. ej.: Eres un asistente conciso, responde en ucraniano.",
                         "fr": "Instruction système (facultatif), p. ex. : Tu es un assistant concis, réponds en ukrainien.",
                         "ar": "تعليمات النظام (اختيارية)، مثل: أنت مساعد مختصر، أجب بالأوكرانية.",
                         "pt": "Instrução de sistema (opcional), ex.: És um assistente conciso, responde em ucraniano.",
                         "de": "Systemanweisung (optional), z. B.: Du bist ein prägnanter Assistent, antworte auf Ukrainisch.",
                         "ja": "システム指示（任意）、例：あなたは簡潔なアシスタントです。ウクライナ語で答えてください。"},
    "btn_create":     {"uk": "Створити модель", "en": "Create model", "zh": "创建模型", "hi": "मॉडल बनाएँ",
                       "es": "Crear modelo", "fr": "Créer le modèle", "ar": "إنشاء النموذج", "pt": "Criar modelo",
                       "de": "Modell erstellen", "ja": "モデルを作成"},
    "create_note":    {"uk": "Обрані пари прикладів вшиваються в Modelfile (MESSAGE USER/ASSISTANT) разом із PARAMETER temperature.",
                       "en": "The selected example pairs are stitched into the Modelfile (MESSAGE USER/ASSISTANT) together with PARAMETER temperature.",
                       "zh": "选中的示例对会连同 PARAMETER temperature 一起嵌入 Modelfile（MESSAGE USER/ASSISTANT）。",
                       "hi": "चुने गए उदाहरण जोड़े PARAMETER temperature के साथ Modelfile (MESSAGE USER/ASSISTANT) में शामिल होते हैं।",
                       "es": "Los pares de ejemplos seleccionados se incrustan en el Modelfile (MESSAGE USER/ASSISTANT) junto con PARAMETER temperature.",
                       "fr": "Les paires d'exemples sélectionnées sont intégrées au Modelfile (MESSAGE USER/ASSISTANT) avec PARAMETER temperature.",
                       "ar": "أزواج الأمثلة المختارة تُدمج في Modelfile (MESSAGE USER/ASSISTANT) مع PARAMETER temperature.",
                       "pt": "Os pares de exemplos selecionados são incorporados ao Modelfile (MESSAGE USER/ASSISTANT) juntamente com PARAMETER temperature.",
                       "de": "Die ausgewählten Beispielpaare werden zusammen mit PARAMETER temperature in die Modelfile eingenäht (MESSAGE USER/ASSISTANT).",
                       "ja": "選択した例ペアは、PARAMETER temperature とともに Modelfile（MESSAGE USER/ASSISTANT）に組み込まれます。"},
    "gguf_import":    {"uk": "Імпорт GGUF файлу", "en": "Import GGUF file", "zh": "导入 GGUF 文件", "hi": "GGUF फ़ाइल आयात करें",
                       "es": "Importar archivo GGUF", "fr": "Importer un fichier GGUF", "ar": "استيراد ملف GGUF",
                       "pt": "Importar ficheiro GGUF", "de": "GGUF-Datei importieren", "ja": "GGUF ファイルをインポート"},
    "ph_gguf_name":   {"uk": "нове ім'я моделі, напр. my-qwen", "en": "new model name, e.g. my-qwen",
                       "zh": "新模型名，例如 my-qwen", "hi": "नया मॉडल नाम, जैसे my-qwen",
                       "es": "nombre nuevo del modelo, p. ej. my-qwen", "fr": "nouveau nom de modèle, p. ex. my-qwen",
                       "ar": "اسم نموذج جديد، مثل my-qwen", "pt": "nome novo do modelo, ex.: my-qwen",
                       "de": "neuer Modellname, z. B. my-qwen", "ja": "新しいモデル名、例: my-qwen"},
    "tip_gguf_name":  {"uk": "Імʼя нової моделі в Ollama: літери, цифри, _ . - (до 40 символів)",
                       "en": "Name of the new model in Ollama: letters, digits, _ . - (up to 40 chars)",
                       "zh": "Ollama 中新模型的名称：字母、数字、_ . -（最多 40 个字符）",
                       "hi": "Ollama में नए मॉडल का नाम: अक्षर, अंक, _ . - (अधिकतम 40 वर्ण)",
                       "es": "Nombre del nuevo modelo en Ollama: letras, dígitos, _ . - (hasta 40 caracteres)",
                       "fr": "Nom du nouveau modèle dans Ollama : lettres, chiffres, _ . - (jusqu'à 40 caractères)",
                       "ar": "اسم النموذج الجديد في Ollama: حروف، أرقام، _ . - (حتى 40 حرفًا)",
                       "pt": "Nome do novo modelo no Ollama: letras, dígitos, _ . - (até 40 caracteres)",
                       "de": "Name des neuen Modells in Ollama: Buchstaben, Ziffern, _ . - (bis 40 Zeichen)",
                       "ja": "Ollama での新しいモデルの名前：英数字、_ . -（最大 40 文字）"},
    "tip_gguf_file":  {"uk": "Завантаж .gguf на своєму ПК з huggingface.co (там CDN доступний) і передай файлом по LAN. Ліміт 40 ГБ",
                       "en": "Download the .gguf on your PC from huggingface.co (the CDN is available there) and pass it as a file over LAN. Limit 40 GB",
                       "zh": "在你的电脑上从 huggingface.co 下载 .gguf（那里 CDN 可用），然后通过 LAN 以文件方式传过来。上限 40 GB",
                       "hi": "अपने PC पर huggingface.co से .gguf डाउनलोड करें (वहाँ CDN उपलब्ध है) और LAN पर फ़ाइल भेजें। सीमा 40 GB",
                       "es": "Descarga el .gguf en tu PC desde huggingface.co (allí el CDN está disponible) y pásalo como archivo por LAN. Límite 40 GB",
                       "fr": "Téléchargez le .gguf sur votre PC depuis huggingface.co (le CDN y est accessible) et transmettez-le en fichier via le LAN. Limite 40 Go",
                       "ar": "نزّل ملف .gguf على حاسوبك من huggingface.co (شبكة CDN متاحة هناك) ومرّره كملف عبر الشبكة المحلية. الحد 40 غيغابايت",
                       "pt": "Descarregue o .gguf no seu PC de huggingface.co (aí o CDN está acessível) e passe-o como ficheiro por LAN. Limite 40 GB",
                       "de": "Lade die .gguf auf deinem PC von huggingface.co herunter (dort ist das CDN erreichbar) und übermittle sie als Datei über das LAN. Limit 40 GB",
                       "ja": "PC で huggingface.co から .gguf をダウンロードし（CDN はそちらで利用可能）、LAN 経由でファイルとして送ってください。上限 40 GB"},
    "ph_template":    {"uk": "template: chatml (qwen) / llama3 — або порожньо",
                       "en": "template: chatml (qwen) / llama3 — or empty",
                       "zh": "template: chatml (qwen) / llama3 — 或留空", "hi": "template: chatml (qwen) / llama3 — या खाली",
                       "es": "template: chatml (qwen) / llama3 — o vacío", "fr": "template: chatml (qwen) / llama3 — ou vide",
                       "ar": "template: chatml (qwen) / llama3 — أو فارغ", "pt": "template: chatml (qwen) / llama3 — ou vazio",
                       "de": "template: chatml (qwen) / llama3 — oder leer", "ja": "template: chatml (qwen) / llama3 — または空欄"},
    "tip_template":   {"uk": "Template: chatml для qwen, llama3 для llama — або залиш порожнім (Ollama спробує взяти шаблон із метаданих GGUF)",
                       "en": "Template: chatml for qwen, llama3 for llama — or leave empty (Ollama will try to take the template from GGUF metadata)",
                       "zh": "Template：qwen 用 chatml，llama 用 llama3 — 或留空（Ollama 会尝试从 GGUF 元数据取模板）",
                       "hi": "Template: qwen के लिए chatml, llama के लिए llama3 — या खाली छोड़ें (Ollama GGUF मेटाडेटा से टेम्पलेट लेने की कोशिश करेगा)",
                       "es": "Template: chatml para qwen, llama3 para llama — o déjalo vacío (Ollama intentará tomar la plantilla de los metadatos GGUF)",
                       "fr": "Template : chatml pour qwen, llama3 pour llama — ou laissez vide (Ollama essaiera de prendre le modèle dans les métadonnées GGUF)",
                       "ar": "Template: chatml لـ qwen، llama3 لـ llama — أو اتركه فارغًا (سيحاول Ollama أخذ القالب من بيانات GGUF الوصفية)",
                       "pt": "Template: chatml para qwen, llama3 para llama — ou deixe vazio (o Ollama tentará tirar o template dos metadados GGUF)",
                       "de": "Template: chatml für qwen, llama3 für llama — oder leer lassen (Ollama versucht, das Template aus den GGUF-Metadaten zu übernehmen)",
                       "ja": "Template：qwen には chatml、llama には llama3 — または空欄（Ollama は GGUF メタデータからテンプレートを取得しようとします）"},
    "ph_system_gguf": {"uk": "Системна інструкція (необовʼязково), напр.: Ти — стислий помічник, відповідай українською.",
                       "en": "System prompt (optional), e.g.: You are a concise assistant, answer in Ukrainian.",
                       "zh": "系统指令（可选），例如：你是一个简洁的助手，请用乌克兰语回答。",
                       "hi": "सिस्टम निर्देश (वैकल्पिक), जैसे: आप एक संक्षिप्त सहायक हैं, यूक्रेनियन में उत्तर दें।",
                       "es": "Instrucción de sistema (opcional), p. ej.: Eres un asistente conciso, responde en ucraniano.",
                       "fr": "Instruction système (facultatif), p. ex. : Tu es un assistant concis, réponds en ukrainien.",
                       "ar": "تعليمات النظام (اختيارية)، مثل: أنت مساعد مختصر، أجب بالأوكرانية.",
                       "pt": "Instrução de sistema (opcional), ex.: És um assistente conciso, responde em ucraniano.",
                       "de": "Systemanweisung (optional), z. B.: Du bist ein prägnanter Assistent, antworte auf Ukrainisch.",
                       "ja": "システム指示（任意）、例：あなたは簡潔なアシスタントです。ウクライナ語で答えてください。"},
    "gguf_note":      {"uk": "Файловий CDN huggingface.co заблокований на сервері, тому модель не можна pullʼнути звідси напряму.\nЗавантаж .gguf на своєму ПК з huggingface.co (там CDN доступний) і передай файлом по LAN.\nІмпорт 5ГБ файлу займає ~1-2 хв по LAN + ~2 хв на імпорт в Ollama.",
                       "en": "The file CDN of huggingface.co is blocked on the server, so the model cannot be pulled from here directly.\nDownload the .gguf on your PC from huggingface.co (the CDN is available there) and pass it as a file over LAN.\nImporting a 5 GB file takes ~1-2 min over LAN + ~2 min to import into Ollama.",
                       "zh": "服务器屏蔽了 huggingface.co 的文件 CDN，因此无法从这里直接 pull 模型。\n在你的电脑上从 huggingface.co 下载 .gguf（那里 CDN 可用），然后通过 LAN 以文件方式传过来。\n导入 5 GB 文件约需 LAN 上 1-2 分钟 + Ollama 导入约 2 分钟。",
                       "hi": "सर्वर पर huggingface.co का फ़ाइल CDN ब्लॉक है, इसलिए मॉडल यहाँ से सीधे pull नहीं हो सकता।\nअपने PC पर huggingface.co से .gguf डाउनलोड करें (वहाँ CDN उपलब्ध है) और LAN पर फ़ाइल भेजें।\n5 GB फ़ाइल के आयात में LAN पर ~1-2 मिनट + Ollama में आयात के लिए ~2 मिनट लगते हैं।",
                       "es": "El CDN de archivos de huggingface.co está bloqueado en el servidor, así que el modelo no se puede descargar (pull) directamente desde aquí.\nDescarga el .gguf en tu PC desde huggingface.co (allí el CDN está disponible) y pásalo como archivo por LAN.\nImportar un archivo de 5 GB lleva ~1-2 min por LAN + ~2 min de importación en Ollama.",
                       "fr": "Le CDN de fichiers de huggingface.co est bloqué sur le serveur, donc le modèle ne peut pas être récupéré directement d'ici.\nTéléchargez le .gguf sur votre PC depuis huggingface.co (le CDN y est accessible) et transmettez-le en fichier via le LAN.\nL'import d'un fichier de 5 Go prend ~1-2 min via le LAN + ~2 min d'import dans Ollama.",
                       "ar": "شبكة CDN للملفات في huggingface.co محجوبة على الخادم، لذا لا يمكن سحب النموذج من هنا مباشرة.\nنزّل ملف .gguf على حاسوبك من huggingface.co (شبكة CDN متاحة هناك) ومرّره كملف عبر الشبكة المحلية.\nاستيراد ملف 5 غيغابايت يستغرق ~1-2 دقيقة عبر الشبكة + ~2 دقيقة للاستيراد في Ollama.",
                       "pt": "O CDN de ficheiros do huggingface.co está bloqueado no servidor, por isso não é possível fazer pull do modelo directamente daqui.\nDescarregue o .gguf no seu PC de huggingface.co (aí o CDN está acessível) e passe-o como ficheiro por LAN.\nImportar um ficheiro de 5 GB leva ~1-2 min por LAN + ~2 min de importação no Ollama.",
                       "de": "Der Datei-CDN von huggingface.co ist auf dem Server blockiert, daher kann das Modell nicht direkt von hier gezogen werden.\nLade die .gguf auf deinem PC von huggingface.co herunter (dort ist das CDN erreichbar) und übermittle sie als Datei über das LAN.\nDer Import einer 5-GB-Datei dauert ~1-2 Min. über LAN + ~2 Min. für den Import in Ollama.",
                       "ja": "サーバーでは huggingface.co のファイル CDN がブロックされているため、ここから直接モデルを pull できません。\nPC で huggingface.co から .gguf をダウンロードし（CDN はそちらで利用可能）、LAN 経由でファイルとして送ってください。\n5 GB ファイルのインポートは LAN で約 1-2 分 + Ollama への取り込みに約 2 分かかります。"},
    "h2_gguf_files":  {"uk": "Завантажені .gguf файли", "en": "Downloaded .gguf files",
                       "zh": "已下载的 .gguf 文件", "hi": "डाउनलोड की गई .gguf फ़ाइलें",
                       "es": "Archivos .gguf descargados", "fr": "Fichiers .gguf téléchargés",
                       "ar": "ملفات .gguf المنزّلة", "pt": "Ficheiros .gguf descarregados",
                       "de": "Heruntergeladene .gguf-Dateien", "ja": "ダウンロード済みの .gguf ファイル"},
    "ph_gguf_name_short": {"uk": "імʼя моделі", "en": "model name", "zh": "模型名称", "hi": "मॉडल नाम",
                           "es": "nombre del modelo", "fr": "nom du modèle", "ar": "اسم النموذج", "pt": "nome do modelo",
                           "de": "Modellname", "ja": "モデル名"},
    "tip_gguf_name_short": {"uk": "Нове імʼя моделі в Ollama (літери, цифри, _ . -)",
                            "en": "New model name in Ollama (letters, digits, _ . -)",
                            "zh": "Ollama 中的新模型名（字母、数字、_ . -）", "hi": "Ollama में नया मॉडल नाम (अक्षर, अंक, _ . -)",
                            "es": "Nombre nuevo del modelo en Ollama (letras, dígitos, _ . -)",
                            "fr": "Nouveau nom de modèle dans Ollama (lettres, chiffres, _ . -)",
                            "ar": "اسم نموذج جديد في Ollama (حروف، أرقام، _ . -)", "pt": "Nome novo do modelo no Ollama (letras, dígitos, _ . -)",
                            "de": "Neuer Modellname in Ollama (Buchstaben, Ziffern, _ . -)", "ja": "Ollama での新しいモデル名（英数字、_ . -）"},
    "tip_template_short": {"uk": "Template: chatml для qwen, llama3 для llama — або залиш порожнім",
                           "en": "Template: chatml for qwen, llama3 for llama — or leave empty",
                           "zh": "Template：qwen 用 chatml，llama 用 llama3 — 或留空",
                           "hi": "Template: qwen के लिए chatml, llama के लिए llama3 — या खाली छोड़ें",
                           "es": "Template: chatml para qwen, llama3 para llama — o déjalo vacío",
                           "fr": "Template : chatml pour qwen, llama3 pour llama — ou laissez vide",
                           "ar": "Template: chatml لـ qwen، llama3 لـ llama — أو اتركه فارغًا",
                           "pt": "Template: chatml para qwen, llama3 para llama — ou deixe vazio",
                           "de": "Template: chatml für qwen, llama3 für llama — oder leer lassen",
                           "ja": "Template：qwen には chatml、llama には llama3 — または空欄"},
    "btn_import":     {"uk": "Імпортувати", "en": "Import", "zh": "导入", "hi": "आयात करें",
                       "es": "Importar", "fr": "Importer", "ar": "استيراد", "pt": "Importar",
                       "de": "Importieren", "ja": "インポート"},
    "tip_gguf_import": {"uk": "Створити модель Ollama з уже завантаженого .gguf",
                        "en": "Create an Ollama model from an already downloaded .gguf",
                        "zh": "用已下载的 .gguf 创建 Ollama 模型", "hi": "पहले से डाउनलोड की गई .gguf से Ollama मॉडल बनाएँ",
                        "es": "Crear un modelo de Ollama a partir de un .gguf ya descargado",
                        "fr": "Créer un modèle Ollama à partir d'un .gguf déjà téléchargé",
                        "ar": "إنشاء نموذج Ollama من ملف .gguf منزّل مسبقًا",
                        "pt": "Criar um modelo Ollama a partir de um .gguf já descarregado",
                        "de": "Ein Ollama-Modell aus einer bereits heruntergeladenen .gguf erstellen",
                        "ja": "ダウンロード済みの .gguf から Ollama モデルを作成"},
    "tip_delete_gguf": {"uk": "Видалити .gguf — напр. якщо upload обірвався або файл непотрібний",
                        "en": "Delete the .gguf — e.g. if the upload was interrupted or the file is unneeded",
                        "zh": "删除 .gguf — 例如上传中断或文件不再需要时",
                        "hi": ".gguf हटाएँ — जैसे upload अधूरा रह गया या फ़ाइल अनावश्यक हो",
                        "es": "Eliminar el .gguf — p. ej. si la subida se interrumpió o el archivo no se necesita",
                        "fr": "Supprimer le .gguf — p. ex. si l'upload a été interrompu ou si le fichier est inutile",
                        "ar": "حذف ملف .gguf — مثلًا إذا انقطع الرفع أو لم يعد الملف مطلوبًا",
                        "pt": "Eliminar o .gguf — ex. se o upload foi interrompido ou o ficheiro não é necessário",
                        "de": ".gguf löschen — z. B. wenn der Upload abbrach oder die Datei nicht mehr gebraucht wird",
                        "ja": ".gguf を削除 — 例：アップロードが途切れた場合やファイルが不要な場合"},
    "empty_gguf":     {"uk": "Файлів .gguf у DATA/gguf немає.",
                       "en": "No .gguf files in DATA/gguf.",
                       "zh": "DATA/gguf 中没有 .gguf 文件。", "hi": "DATA/gguf में कोई .gguf फ़ाइल नहीं है।",
                       "es": "No hay archivos .gguf en DATA/gguf.", "fr": "Aucun fichier .gguf dans DATA/gguf.",
                       "ar": "لا توجد ملفات .gguf في DATA/gguf.", "pt": "Não há ficheiros .gguf em DATA/gguf.",
                       "de": "Keine .gguf-Dateien in DATA/gguf.", "ja": "DATA/gguf に .gguf ファイルはありません。"},
    "h2_storage_gguf": {"uk": "GGUF з Сховища", "en": "GGUF from Storage",
                        "zh": "存储中的 GGUF", "hi": "स्टोरेज से GGUF",
                        "es": "GGUF del Almacén", "fr": "GGUF du Stockage",
                        "ar": "GGUF من التخزين", "pt": "GGUF do Armazenamento",
                        "de": "GGUF aus dem Speicher", "ja": "ストレージの GGUF"},
    "tip_storage_gguf": {"uk": "Створити модель Ollama з файлу в корені Сховища — Ollama скопіює ваги у своє сховище",
                         "en": "Create an Ollama model from a file in a Storage root — Ollama copies the weights into its own store",
                         "zh": "用存储根中的文件创建 Ollama 模型——Ollama 会把权重复制到自己的存储",
                         "hi": "स्टोरेज रूट से फ़ाइल लेकर Ollama मॉडल बनाएँ — Ollama वज़न अपने स्टोर में कॉपी करेगा",
                         "es": "Crear un modelo Ollama desde un archivo en una raíz del Almacén — Ollama copia los pesos a su propio almacén",
                         "fr": "Créer un modèle Ollama depuis un fichier d'une racine du Stockage — Ollama copie les poids dans son propre stockage",
                         "ar": "إنشاء نموذج Ollama من ملف في جذر تخزين — سينسخ Ollama الأوزان إلى مخزنه",
                         "pt": "Criar um modelo Ollama a partir de um arquivo numa raiz do Armazenamento — o Ollama copia os pesos para o seu próprio armazenamento",
                         "de": "Ollama-Modell aus einer Datei in einer Wurzel des Speichers erstellen — Ollama kopiert die Gewichte in seinen eigenen Speicher",
                         "ja": "ストレージのルートからファイルで Ollama モデルを作成 — Ollama は重みを自分のストアにコピーする"},
    "storage_gguf_empty": {"uk": "У Сховища немає .gguf файлів поза DATA/gguf.",
                           "en": "No .gguf files in Storage outside DATA/gguf.",
                           "zh": "DATA/gguf 之外的存储中没有 GGUF 文件。",
                           "hi": "DATA/gguf के बाहर स्टोरेज में कोई .gguf नहीं।",
                           "es": "No hay archivos .gguf en el Almacén fuera de DATA/gguf.",
                           "fr": "Aucun fichier .gguf dans le Stockage hors DATA/gguf.",
                           "ar": "لا ملفات .gguf في التخزين خارج DATA/gguf.",
                           "pt": "Não há ficheiros .gguf no Armazenamento fora de DATA/gguf.",
                           "de": "Keine .gguf-Dateien im Speicher außer DATA/gguf.",
                           "ja": "DATA/gguf 以外のストレージに .gguf ファイルはありません。"},
    "note_gguf_path": {"uk": "Імпорт зі Сховища: файл не знайдено або шлях поза коренями Сховища.",
                       "en": "Storage import: file not found or path outside the Storage roots.",
                       "zh": "存储导入：未找到文件，或路径在存储根之外。",
                       "hi": "स्टोरेज आयात: फ़ाइल नहीं मिली, या पथ स्टोरेज रूटों के बाहर है।",
                       "es": "Importar del Almacén: archivo no encontrado o ruta fuera de las raíces del Almacén.",
                       "fr": "Import depuis le Stockage : fichier introuvable ou chemin hors des racines du Stockage.",
                       "ar": "استيراد من التخزين: الملف غير موجود أو المسار خارج جذور التخزين.",
                       "pt": "Importar do Armazenamento: ficheiro não encontrado ou caminho fora das raízes do Armazenamento.",
                       "de": "Import aus dem Speicher: Datei nicht gefunden oder Pfad außerhalb der Speicherwurzeln.",
                       "ja": "ストレージからのインポート：ファイルがないか、ストレージのルート外です。"},
    "confirm_delete": {"uk": "Видалити {name}?", "en": "Delete {name}?", "zh": "删除 {name}？",
                       "hi": "{name} हटाएँ?", "es": "¿Eliminar {name}?", "fr": "Supprimer {name} ?",
                       "ar": "حذف {name}؟", "pt": "Eliminar {name}?", "de": "{name} löschen?",
                       "ja": "{name} を削除しますか？"},
    "h2_all_weights": {"uk": "Всі ваги на диску", "en": "All weights on disk",
                       "zh": "磁盘上所有权重", "hi": "डस्क पर सभी वेट्स",
                       "es": "Todos los pesos en disco", "fr": "Tous les poids sur le disque",
                       "ar": "كل الأوزان على القرص", "pt": "Todos os pesos no disco",
                       "de": "Alle Gewichte auf der Disk", "ja": "ディスク上の全ウェイト"},
    "all_weights_hint": {"uk": "Агреговано через Сховище (спільний індекс коренів): теки з вагами по всьому диску. Клік відкриває їх у Провіднику.",
                         "en": "Aggregated via Storage (the shared roots index): folders with weights across the whole disk. Click opens them in the Explorer.",
                         "zh": "经存储聚合（共享根索引）：全磁盘的权重文件夹。点击在资源管理器中打开。",
                         "hi": "स्टोरेज से एकत्रित (साझा रूट्स इंडेक्स): पूरे डिस्क पर वेट्स फ़ोल्डर। क्लिक एक्सप्लोरर में खोलता है।",
                         "es": "Agregado vía Almacén (índice compartido de raíces): carpetas con pesos en todo el disco. El clic las abre en el Explorador.",
                         "fr": "Agrégé via Stockage (index partagé des racines) : dossiers avec poids sur tout le disque. Un clic les ouvre dans l'Explorateur.",
                         "ar": "مُجمَّع عبر المخزن (فهرس الجذور المشترك): مجلدات الأوزان في القرص بأكمله. النقر يفتحها في المستكشف.",
                         "pt": "Agregado via Armazém (índice compartilhado de raízes): pastas com pesos no disco todo. O clique abre no Explorador.",
                         "de": "Über Speicher aggregiert (gemeinsamer Wurzelindex): Ordner mit Gewichten auf der ganzen Disk. Klick öffnet sie im Explorer.",
                         "ja": "ストレージ経由で集約（共有ルート索引）：ディスク全体のウェイトフォルダ。クリックでエクスプローラーが開く。"},
    "weight_empty": {"uk": "Жодної теки з вагами не знайдено — перескануй у Сховищі.",
                     "en": "No weight folders found — rescan in Storage.",
                     "zh": "未找到权重文件夹——在存储中重新扫描。",
                     "hi": "कोई वेट्स फ़ोल्डर नहीं मिला — स्टोरेज में फिर स्कैन करें।",
                     "es": "No se hallaron carpetas de pesos — reescanea en Almacén.",
                     "fr": "Aucun dossier de poids — rescanner dans Stockage.",
                     "ar": "لا مجلدات أوزان — أعد الفحص في المخزن.",
                     "pt": "Nenhuma pasta de pesos — reescaneia no Armazém.",
                     "de": "Keine Gewichte-Ordner gefunden — im Speicher erneut scannen.",
                     "ja": "ウェイトフォルダなし — ストレージで再スキャン。"},
    "th_dir": {"uk": "Тека", "en": "Folder", "zh": "文件夹", "hi": "फ़ोल्डर", "es": "Carpeta",
               "fr": "Dossier", "ar": "مجلد", "pt": "Pasta", "de": "Ordner", "ja": "フォルダ"},
    "th_files": {"uk": "Файлів", "en": "Files", "zh": "文件", "hi": "फ़ाइलें", "es": "Archivos",
                 "fr": "Fichiers", "ar": "ملفات", "pt": "Arquivos", "de": "Dateien", "ja": "ファイル"},
    "th_samples": {"uk": "Приклади", "en": "Samples", "zh": "示例", "hi": "नमूने",
                   "es": "Ejemplos", "fr": "Exemples", "ar": "عينات", "pt": "Amostras",
                   "de": "Beispiele", "ja": "サンプル"},
})

# частина 2: детальна сторінка моделі
_i18n.register("models", {
    "kv_state":       {"uk": "Стан", "en": "State", "zh": "状态", "hi": "स्थिति",
                       "es": "Estado", "fr": "État", "ar": "الحالة", "pt": "Estado",
                       "de": "Zustand", "ja": "状態"},
    "kv_name":        {"uk": "Імʼя", "en": "Name", "zh": "名称", "hi": "नाम",
                       "es": "Nombre", "fr": "Nom", "ar": "الاسم", "pt": "Nome",
                       "de": "Name", "ja": "名前"},
    "kv_modified":    {"uk": "Дата модифікації", "en": "Modified at", "zh": "修改时间", "hi": "संशोधन तिथि",
                       "es": "Fecha de modificación", "fr": "Date de modification", "ar": "تاريخ التعديل",
                       "pt": "Data de modificação", "de": "Änderungsdatum", "ja": "更新日時"},
    "kv_family":      {"uk": "Сімейство", "en": "Family", "zh": "家族", "hi": "परिवार",
                       "es": "Familia", "fr": "Famille", "ar": "العائلة", "pt": "Família",
                       "de": "Familie", "ja": "ファミリー"},
    "kv_params":      {"uk": "Параметри", "en": "Parameters", "zh": "参数", "hi": "पैरामीटर",
                       "es": "Parámetros", "fr": "Paramètres", "ar": "المعاملات", "pt": "Parâmetros",
                       "de": "Parameter", "ja": "パラメータ"},
    "kv_quant":       {"uk": "Квантизація", "en": "Quantization", "zh": "量化", "hi": "क्वांटिज़ेशन",
                       "es": "Cuantización", "fr": "Quantification", "ar": "التكميم", "pt": "Quantização",
                       "de": "Quantisierung", "ja": "量子化"},
    "h2_test":        {"uk": "Тестовий запит", "en": "Test query", "zh": "测试请求", "hi": "परीक्षण क्वेरी",
                       "es": "Consulta de prueba", "fr": "Requête de test", "ar": "استعلام تجريبي",
                       "pt": "Consulta de teste", "de": "Testanfrage", "ja": "テストリクエスト"},
    "ph_test_prompt": {"uk": "Промпт для перевірки моделі, напр.: Привіт, хто ти?",
                       "en": "Prompt to test the model, e.g.: Hi, who are you?",
                       "zh": "用于测试模型的提示词，例如：你好，你是谁？",
                       "hi": "मॉडल परीक्षण के लिए प्रॉम्प्ट, जैसे: नमस्ते, तुम कौन हो?",
                       "es": "Prompt para probar el modelo, p. ej.: Hola, ¿quién eres?",
                       "fr": "Prompt pour tester le modèle, p. ex. : Salut, qui es-tu ?",
                       "ar": "مطالبة لاختبار النموذج، مثل: مرحبًا، من أنت؟",
                       "pt": "Prompt para testar o modelo, ex.: Olá, quem és?",
                       "de": "Prompt zum Testen des Modells, z. B.: Hallo, wer bist du?",
                       "ja": "モデル確認用のプロンプト、例：こんにちは、あなたは誰？"},
    "btn_test":       {"uk": "Надати запит", "en": "Submit query", "zh": "发送请求", "hi": "क्वेरी भेजें",
                       "es": "Enviar consulta", "fr": "Envoyer la requête", "ar": "إرسال الاستعلام",
                       "pt": "Enviar consulta", "de": "Anfrage senden", "ja": "リクエスト送信"},
    "test_stream_hint": {"uk": "stream: false — відповідь і швидкість (tok/s) зʼявляться вгорі сторінки.",
                         "en": "stream: false — the answer and speed (tok/s) will appear at the top of the page.",
                         "zh": "stream: false — 回答和速度 (tok/s) 会显示在页面顶部。",
                         "hi": "stream: false — उत्तर और गति (tok/s) पृष्ठ के ऊपर दिखेंगे।",
                         "es": "stream: false — la respuesta y la velocidad (tok/s) aparecerán arriba en la página.",
                         "fr": "stream: false — la réponse et la vitesse (tok/s) apparaîtront en haut de la page.",
                         "ar": "stream: false — الإجابة والسرعة (tok/s) ستظهران أعلى الصفحة.",
                         "pt": "stream: false — a resposta e a velocidade (tok/s) aparecerão no topo da página.",
                         "de": "stream: false — Antwort und Geschwindigkeit (tok/s) erscheinen oben auf der Seite.",
                         "ja": "stream: false — 回答と速度 (tok/s) がページ上部に表示されます。"},
    "detail_title":   {"uk": "Модель: {name}", "en": "Model: {name}", "zh": "模型：{name}",
                       "hi": "मॉडल: {name}", "es": "Modelo: {name}", "fr": "Modèle : {name}",
                       "ar": "النموذج: {name}", "pt": "Modelo: {name}", "de": "Modell: {name}",
                       "ja": "モデル: {name}"},
    "detail_sub":     {"uk": "Детальна інформація з /api/show та /api/ps: license, template, parameters, стан памʼяті",
                       "en": "Detailed info from /api/show and /api/ps: license, template, parameters, memory state",
                       "zh": "来自 /api/show 和 /api/ps 的详细信息：license、template、parameters、内存状态",
                       "hi": "/api/show और /api/ps से विस्तृत जानकारी: license, template, parameters, मेमोरी स्थिति",
                       "es": "Información detallada de /api/show y /api/ps: license, template, parameters, estado de memoria",
                       "fr": "Informations détaillées de /api/show et /api/ps : license, template, parameters, état mémoire",
                       "ar": "معلومات مفصلة من /api/show و /api/ps: license، template، parameters، حالة الذاكرة",
                       "pt": "Informação detalhada de /api/show e /api/ps: license, template, parameters, estado da memória",
                       "de": "Detailinfos aus /api/show und /api/ps: license, template, parameters, Speicherzustand",
                       "ja": "/api/show と /api/ps からの詳細情報：license、template、parameters、メモリ状態"},
    "link_back_models": {"uk": "До списку моделей", "en": "Back to the model list",
                         "zh": "返回模型列表", "hi": "मॉडल सूची पर वापस",
                         "es": "Volver a la lista de modelos", "fr": "Retour à la liste des modèles",
                         "ar": "العودة إلى قائمة النماذج", "pt": "Voltar à lista de modelos",
                         "de": "Zurück zur Modellliste", "ja": "モデル一覧に戻る"},
    "test_note_err":  {"uk": "<b>Тестовий запит:</b> <span class='err'>помилка Ollama: {err}</span>",
                       "en": "<b>Test query:</b> <span class='err'>Ollama error: {err}</span>",
                       "zh": "<b>测试请求：</b><span class='err'>Ollama 错误：{err}</span>",
                       "hi": "<b>परीक्षण क्वेरी:</b> <span class='err'>Ollama त्रुटि: {err}</span>",
                       "es": "<b>Consulta de prueba:</b> <span class='err'>error de Ollama: {err}</span>",
                       "fr": "<b>Requête de test :</b> <span class='err'>erreur Ollama : {err}</span>",
                       "ar": "<b>استعلام تجريبي:</b> <span class='err'>خطأ Ollama: {err}</span>",
                       "pt": "<b>Consulta de teste:</b> <span class='err'>erro do Ollama: {err}</span>",
                       "de": "<b>Testanfrage:</b> <span class='err'>Ollama-Fehler: {err}</span>",
                       "ja": "<b>テストリクエスト：</b><span class='err'>Ollama エラー：{err}</span>"},
    "test_note_noresp": {"uk": "<b>Тестовий запит:</b> <span class='err'>Ollama не відповіла.</span>",
                         "en": "<b>Test query:</b> <span class='err'>Ollama did not respond.</span>",
                         "zh": "<b>测试请求：</b><span class='err'>Ollama 没有响应。</span>",
                         "hi": "<b>परीक्षण क्वेरी:</b> <span class='err'>Ollama ने जवाब नहीं दिया।</span>",
                         "es": "<b>Consulta de prueba:</b> <span class='err'>Ollama no respondió.</span>",
                         "fr": "<b>Requête de test :</b> <span class='err'>Ollama n'a pas répondu.</span>",
                         "ar": "<b>استعلام تجريبي:</b> <span class='err'>لم يجب Ollama.</span>",
                         "pt": "<b>Consulta de teste:</b> <span class='err'>Ollama não respondeu.</span>",
                         "de": "<b>Testanfrage:</b> <span class='err'>Ollama hat nicht geantwortet.</span>",
                         "ja": "<b>テストリクエスト：</b><span class='err'>Ollama が応答しませんでした。</span>"},
    "test_note_for":  {"uk": "<b>Тестовий запит до {name}:</b>", "en": "<b>Test query to {name}:</b>",
                       "zh": "<b>对 {name} 的测试请求：</b>", "hi": "<b>{name} को परीक्षण क्वेरी:</b>",
                       "es": "<b>Consulta de prueba a {name}:</b>", "fr": "<b>Requête de test vers {name} :</b>",
                       "ar": "<b>استعلام تجريبي إلى {name}:</b>", "pt": "<b>Consulta de teste a {name}:</b>",
                       "de": "<b>Testanfrage an {name}:</b>", "ja": "<b>{name} へのテストリクエスト：</b>"},
    "test_tokens":    {"uk": " · {cnt} токенів за {secs} с", "en": " · {cnt} tokens in {secs} s",
                       "zh": " · {cnt} 个 token 用时 {secs} 秒", "hi": " · {cnt} टोकन {secs} सेकंड में",
                       "es": " · {cnt} tokens en {secs} s", "fr": " · {cnt} jetons en {secs} s",
                       "ar": " · {cnt} رمزًا في {secs} ث", "pt": " · {cnt} tokens em {secs} s",
                       "de": " · {cnt} Token in {secs} s", "ja": " · {cnt} トークン / {secs} 秒"},
    "pre_truncated":  {"uk": "\n… (обрізано, всього {n} символів)",
                       "en": "\n… (truncated, {n} chars in total)",
                       "zh": "\n…（已截断，共 {n} 个字符）",
                       "hi": "\n… (काटा गया, कुल {n} वर्ण)",
                       "es": "\n… (recortado, {n} caracteres en total)",
                       "fr": "\n… (rogné, {n} caractères au total)",
                       "ar": "\n… (مقتطع، {n} حرفًا إجمالًا)",
                       "pt": "\n… (cortado, {n} caracteres no total)",
                       "de": "\n… (gekürzt, insgesamt {n} Zeichen)",
                       "ja": "\n…（切り詰め、全部で {n} 文字）"},
})

router = APIRouter()

MODEL_NAME_RE = re.compile(r"^[\w./:-]+$")
DATASET_FILE_RE = re.compile(r"^[\w-]+\.jsonl$")
GGUF_CHUNK = 8 * 2**20   # 8 МБ — потоковий запис GGUF
GGUF_MAX = 40 * 2**30    # ліміт розміру GGUF-файлу (40 ГБ)
GGUF_DIR = DATA / "gguf"
GGUF_FILE_RE = re.compile(r"^[\w.-]+\.gguf$")
GGUF_DIR.mkdir(exist_ok=True)

# {job_id: {"name","status","done","total","err","t0"}}
pull_jobs = {}
# {job_id: {...}} — фонове завантаження .gguf за URL (ті самі поля, що pull_jobs)
DL_JOBS = {}


# ---------- парсинг прикладів датасету ----------
def dataset_examples(text):
    """JSONL-текст -> [(user, assistant), ...]. Підтримувані формати рядка:
    {"messages":[{role, content}, ...]}, {instruction, input?, output},
    {prompt, response|answer|completion}. Невалідні рядки пропускаються."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if not isinstance(d, dict):
            continue
        user = assistant = None
        msgs = d.get("messages")
        if isinstance(msgs, list):
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                role, content = m.get("role"), m.get("content")
                if not isinstance(content, str) or not content.strip():
                    continue
                if role == "user":
                    user = content.strip()
                elif role == "assistant":
                    assistant = content.strip()
        elif isinstance(d.get("instruction"), str) and isinstance(d.get("output"), str):
            user = d["instruction"].strip()
            if isinstance(d.get("input"), str) and d["input"].strip():
                user += "\n" + d["input"].strip()
            assistant = d["output"].strip()
        elif isinstance(d.get("prompt"), str):
            ans = d.get("response") or d.get("answer") or d.get("completion")
            if isinstance(ans, str):
                user = d["prompt"].strip()
                assistant = ans.strip()
        if user and assistant:
            out.append((user, assistant))
    return out


# ---------- фонова pull-задача ----------
def _pull_worker(job_id, name):
    job = pull_jobs[job_id]
    body = json.dumps({"model": name, "stream": True}).encode()
    req = _Req(OLLAMA + "/api/pull", data=body, method="POST",
               headers={"Content-Type": "application/json"})
    try:
        with _urlopen(req, timeout=600) as resp:
            for raw in resp:
                line = raw.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("error"):
                    job["status"], job["err"] = "error", str(ev["error"])
                    return
                st = str(ev.get("status", ""))
                if ev.get("total"):
                    job["total"] = int(ev["total"])
                    job["done"] = int(ev.get("completed", job["done"]) or 0)
                job["status"] = st
                if st == "success":
                    job["status"], job["done"], job["total"] = "done", job["total"], job["total"]
                    return
        job["status"], job["err"] = "error", _i18n.tr("models.job_conn_lost")
    except Exception as ex:
        job["status"], job["err"] = "error", str(ex)[:300]


POLL_JS = """
async function pollJobs(){
  try{
    const r = await fetch('/models/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const ids = Object.keys(d.jobs);
    const box = document.getElementById('jobs');
    if(!ids.length){ box.innerHTML = ''; box.style.display='none'; return; }
    let h = '';
    for(const id of ids){
      const j = d.jobs[id];
      const pct = j.total ? Math.min(100, Math.round(j.done/j.total*100)) : 0;
      const cls = j.status==='done' ? 'g' : (j.status==='error' ? 'b' : '');
      h += "<div class='kv'><span>"+j.name+"</span><span>"+pct+"% · "+j.status+
           (j.err ? " <span class='err'>"+j.err+"</span>" : "")+"</span></div>"+
           "<div class='bar "+cls+"'><i style='width:"+pct+"%'></i></div>";
    }
    box.innerHTML = h;
    box.style.display='';
    if(ids.some(k => d.jobs[k].status==='done' || d.jobs[k].status==='error'))
      setTimeout(()=>location.reload(), 4000);
  }catch(err){}
}
setInterval(pollJobs, 2000); pollJobs();
"""


# ---------- фонова задача: завантаження .gguf за URL ----------
def _dl_worker(job_id, url, fname):
    """Потічкове завантаження у GGUF_DIR/<fname>.part з прогресом у job,
    потім атомарний rename. Ліміт — GGUF_MAX за Content-Length (до старту)."""
    job = DL_JOBS.get(job_id)
    if job is None:
        return
    part = GGUF_DIR / (fname + ".part")
    got = 0
    try:
        req = _Req(url, headers={"User-Agent": "LocalHub"})
        with _urlopen(req, timeout=300) as resp:
            total = 0
            cl = resp.headers.get("Content-Length")
            if cl:
                try:
                    total = int(cl)
                except ValueError:
                    total = 0
            job["total"] = total
            if total and total > GGUF_MAX:
                job["status"], job["err"] = "error", _i18n.tr("models.note_gguf_size")
                return
            with open(part, "wb") as fh:
                while True:
                    chunk = resp.read(GGUF_CHUNK)
                    if not chunk:
                        break
                    got += len(chunk)
                    fh.write(chunk)
                    job["done"] = got
        part.replace(GGUF_DIR / fname)
        job["status"] = "done"
        job["done"] = got
    except Exception as ex:
        job["status"], job["err"] = "error", str(ex)[:300]
        try:
            part.unlink()
        except OSError:
            pass


# ---------- /models ----------
@router.get("/models", response_class=HTMLResponse)
def models_page(req: Request, ok: str = "", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ps = ollama_api("/api/ps") or {}
    tags = ollama_api("/api/tags") or {}

    note = ""
    if ok == "gguf":
        note = f"<div class='top-note'>{e(_i18n.tr('models.note_gguf_ok'))}</div>"
    elif err == "gguf":
        note = f"<div class='top-note'>{e(_i18n.tr('models.note_gguf_fail'))}</div>"
    elif err == "gguf_name":
        note = f"<div class='top-note'>{e(_i18n.tr('models.note_gguf_name'))}</div>"
    elif err == "gguf_size":
        note = f"<div class='top-note'>{e(_i18n.tr('models.note_gguf_size'))}</div>"
    elif err == "gguf_file":
        note = f"<div class='top-note'>{e(_i18n.tr('models.note_gguf_file'))}</div>"
    elif err == "gguf_path":
        note = f"<div class='top-note'>{e(_i18n.tr('models.note_gguf_path'))}</div>"
    elif err == "dl_url":
        note = f"<div class='top-note'>{e(_i18n.tr('models.err_dl_url'))}</div>"
    elif err == "dl_exists":
        note = f"<div class='top-note'>{e(_i18n.tr('models.err_dl_exists'))}</div>"

    loaded = ""
    for m in ps.get("models", []):
        size = m.get("size") or 0
        vram = m.get("size_vram") or 0
        pct = round(vram / size * 100) if size else 0
        loaded += (f"<div class='kv'><span><b>{e(m.get('name', '?'))}</b></span>"
                   f"<span><span class='badge ok'>{e(_i18n.tr('models.badge_loaded'))}</span> · {pct}% GPU · "
                   f"{fmt_size(vram)}</span></div>")
    if not loaded:
        loaded = (f"<p class='mut' data-tip='{e(_i18n.tr('models.tip_empty_loaded'))}'>"
                  f"{e(_i18n.tr('models.empty_loaded'))}</p>")

    allm = ""
    for m in tags.get("models", []):
        name = e(m.get("name", "?"))
        det = m.get("details") or {}
        btn = (lambda act, lbl, cls, tip:
               f"<form class='inline' method='post' action='/models/{act}'>"
               f"<input type='hidden' name='name' value='{name}'>"
               f"<button class='{cls}' data-tip='{tip}'>{lbl}</button></form>")
        allm += (f"<tr><td><a href='/models/detail?name={name}'><b>{name}</b></a>"
                 f"<br><span class='mut'>{e(det.get('family', '—'))} · "
                 f"{e(det.get('parameter_size', '—'))}</span></td>"
                 f"<td>{fmt_size(m.get('size', 0))}</td>"
                 f"<td>{btn('load', e(_i18n.tr('models.btn_load')), 'gray', e(_i18n.tr('models.tip_load')))}"
                 f" {btn('unload', e(_i18n.tr('models.btn_unload')), 'gray', e(_i18n.tr('models.tip_unload')))}"
                 f" {btn('delete', e(_i18n.tr('ui.delete')), 'danger', e(_i18n.tr('models.tip_delete')))}</td></tr>")
    if not allm:
        allm = f"<tr><td colspan='3'>{e(_i18n.tr('models.empty_models'))}</td></tr>"

    datasets = sorted(DATASETS_DIR.glob("*.jsonl"))
    ds_opts = "".join(f"<option value='{e(p.name)}'>{e(p.name)}</option>" for p in datasets)
    base_opts = "".join(f"<option value='{e(m.get('name', ''))}'>{e(m.get('name', ''))}</option>"
                        for m in tags.get("models", []))

    gguf_rows = ""
    for p in sorted(GGUF_DIR.glob("*.gguf")):
        fname = e(p.name)
        try:
            sz = fmt_size(p.stat().st_size)
        except OSError:
            sz = "?"
        imp = (f"<form class='inline' method='post' action='/models/import-gguf-raw'>"
               f"<input type='hidden' name='filename' value='{fname}'>"
               f"<input name='name' placeholder=\"{e(_i18n.tr('models.ph_gguf_name_short'))}\" required style='width:170px' "
               f"data-tip='{e(_i18n.tr('models.tip_gguf_name_short'))}'>"
               f"<input name='template' placeholder='chatml / llama3' style='width:150px' "
               f"data-tip='{e(_i18n.tr('models.tip_template_short'))}'>"
               f"<button class='gray' data-tip='{e(_i18n.tr('models.tip_gguf_import'))}'>{e(_i18n.tr('models.btn_import'))}</button></form>")
        # текст підтвердження формуємо окремо: .format всередині f-рядка погано читається
        cfr = e(_i18n.tr("models.confirm_delete").format(name=p.name))
        dele = (f"<form class='inline' method='post' action='/models/delete-gguf' "
                f"onsubmit=\"return confirm('{cfr}')\">"
                f"<input type='hidden' name='filename' value='{fname}'>"
                f"<button class='danger' data-tip='{e(_i18n.tr('models.tip_delete_gguf'))}'>{e(_i18n.tr('ui.delete'))}</button></form>")
        unc = (f"<form class='inline' method='get' action='/uncensor'>"
               f"<button class='gray' data-tip='{e(_i18n.tr('models.tip_gguf_uncensor'))}'>"
               f"{e(_i18n.tr('models.btn_gguf_uncensor'))}</button></form>")
        gguf_rows += f"<tr><td><b>{fname}</b></td><td>{sz}</td><td>{imp} {unc} {dele}</td></tr>"
    if not gguf_rows:
        gguf_rows = f"<tr><td colspan='3'>{e(_i18n.tr('models.empty_gguf'))}</td></tr>"

    # Усі ваги на диску — спільний індекс Сховища (демон або py-фолбек)
    weight_rows = ""
    try:
        for d in (SC.models_scan() or {}).get("dirs") or []:
            dpath = str(d.get("dir") or "")
            if not dpath:
                continue
            cnt = int(d.get("count") or 0)
            sz = fmt_size(int(d.get("total_size") or 0))
            samples = ", ".join(str(s) for s in (d.get("samples") or [])[:3])
            try:
                shown = Path(dpath).name or dpath
            except (ValueError, OSError):
                shown = dpath
            weight_rows += (
                f"<tr><td><a href='/storage?dir={quote(dpath)}'><b>{e(shown)}</b></a>"
                f" <span class='mut'>{e(dpath)}</span></td>"
                f"<td>{cnt}</td><td>{e(sz)}</td><td class='mut'>{e(samples)}</td></tr>")
    except Exception:
        pass
    if not weight_rows:
        weight_rows = f"<tr><td colspan='4'>{e(_i18n.tr('models.weight_empty'))}</td></tr>"

    # .gguf з коренів Сховища (поза DATA/gguf) — прямий імпорт у Ollama без копіювання
    storage_gguf_rows = ""
    try:
        hits = sorted((SC.search(q="", ext="gguf", limit=300) or {}).get("files") or [],
                      key=lambda f: -int(f.get("size") or 0))
        for f in hits:
            fp = str(f.get("path") or "")
            if not fp:
                continue
            try:
                if Path(fp).parent == GGUF_DIR:
                    continue
            except OSError:
                pass
            imp = (f"<form class='inline' method='post' action='/models/import-gguf-raw'>"
                   f"<input type='hidden' name='path' value='{e(fp)}'>"
                   f"<input name='name' placeholder=\"{e(_i18n.tr('models.ph_gguf_name_short'))}\" required style='width:170px' "
                   f"data-tip='{e(_i18n.tr('models.tip_storage_gguf'))}'>"
                   f"<input name='template' placeholder='chatml / llama3' style='width:150px' "
                   f"data-tip='{e(_i18n.tr('models.tip_template_short'))}'>"
                   f"<button class='gray'>{e(_i18n.tr('models.btn_import'))}</button></form>")
            storage_gguf_rows += (
                f"<tr><td><b>{e(str(f.get('name') or '?'))}</b>"
                f" <span class='mut'>{e(fp)}</span></td>"
                f"<td>{e(fmt_size(int(f.get('size') or 0)))}</td><td>{imp}</td></tr>")
    except Exception:
        pass
    if not storage_gguf_rows:
        storage_gguf_rows = f"<tr><td colspan='3'>{e(_i18n.tr('models.storage_gguf_empty'))}</td></tr>"

    opt_no_models = f"<option value=''>{e(_i18n.tr('models.opt_no_models'))}</option>"
    opt_no_datasets = f"<option value=''>{e(_i18n.tr('models.opt_no_datasets'))}</option>"

    body = f"""
{head(e(_i18n.tr('nav.models')), e(_i18n.tr('models.subtitle')))}
{note}
<div class='card' id='jobs' style='display:none'></div>
<h2>{e(_i18n.tr('models.h2_loaded'))}</h2>
<div class='card'>{loaded}</div>
<h2>{e(_i18n.tr('models.h2_all'))} <span class='mut' style='font-size:12px'>({len(tags.get('models', []))})</span></h2>
<div class='card'><table><tr><th>{e(_i18n.tr('models.th_model'))}</th><th>{e(_i18n.tr('models.th_size'))}</th><th>{e(_i18n.tr('ui.actions'))}</th></tr>{allm}</table></div>
<h2>{e(_i18n.tr('models.h2_pull'))}</h2>
<div class='card'>
<form method='post' action='/models/pull' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='name' placeholder='{e(_i18n.tr('models.ph_pull'))}' style='flex:1;min-width:260px'
       data-tip='{e(_i18n.tr('models.tip_pull'))}'>
<button>{e(_i18n.tr('models.btn_pull'))}</button></form>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('models.pull_hint'))}</p>
</div>
<h2>{e(_i18n.tr('models.h2_gguf_dl'))}</h2>
<div class='card'>
<form method='post' action='/models/download-gguf' style='display:flex;gap:10px;flex-wrap:wrap'>
<input name='url' placeholder='{e(_i18n.tr('models.ph_gguf_url'))}' style='flex:1;min-width:320px' required>
<input name='filename' placeholder='{e(_i18n.tr('models.ph_gguf_filename'))}' style='width:240px'>
<button>{e(_i18n.tr('models.btn_gguf_dl'))}</button></form>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('models.dl_hint'))}</p>
</div>
<h2>{e(_i18n.tr('models.h2_create'))}</h2>
<div class='card'>
<form method='post' action='/models/create'>
<div class='row'>
<select name='base' data-tip='{e(_i18n.tr('models.tip_base'))}'> {base_opts or opt_no_models}</select>
<select name='dataset' data-tip='{e(_i18n.tr('models.tip_dataset'))}'>{ds_opts or opt_no_datasets}</select>
<input name='name' placeholder='{e(_i18n.tr('models.ph_create_name'))}' data-tip='{e(_i18n.tr('models.tip_create_name'))}'>
</div>
<div class='row' style='margin-top:10px'>
<select name='count' data-tip='{e(_i18n.tr('models.tip_count'))}'>
<option value='4'>{e(_i18n.tr('models.opt_ex4'))}</option>
<option value='8'>{e(_i18n.tr('models.opt_ex8'))}</option>
<option value='12' selected>{e(_i18n.tr('models.opt_ex12'))}</option>
<option value='24'>{e(_i18n.tr('models.opt_ex24'))}</option>
</select>
<input name='temperature' type='number' min='0' max='2' step='0.1' value='0.7' style='width:130px'
       data-tip='{e(_i18n.tr('models.tip_temperature'))}'>
<span class='mut' style='align-self:center'>{e(_i18n.tr('models.lbl_examples_temp'))}</span>
</div>
<br><textarea name='system' rows='3' placeholder='{e(_i18n.tr('models.ph_system_create'))}'></textarea>
<br><br><button>{e(_i18n.tr('models.btn_create'))}</button>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('models.create_note'))}</p>
</form></div>
<h2>{e(_i18n.tr('models.gguf_import'))}</h2>
<div class='card'>
<form method='post' action='/models/import-gguf' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder='{e(_i18n.tr('models.ph_gguf_name'))}' required
       data-tip='{e(_i18n.tr('models.tip_gguf_name'))}'>
<input type='file' name='file' accept='.gguf' required
       data-tip='{e(_i18n.tr('models.tip_gguf_file'))}'>
<input name='template' placeholder='{e(_i18n.tr('models.ph_template'))}'
       data-tip='{e(_i18n.tr('models.tip_template'))}'>
</div>
<br><textarea name='system' rows='2' placeholder='{e(_i18n.tr('models.ph_system_gguf'))}'></textarea>
<br><br><button>{e(_i18n.tr('models.gguf_import'))}</button>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('models.gguf_note'))}</p>
</form></div>
<h2>{e(_i18n.tr('models.h2_gguf_files'))} <span class='mut' style='font-size:12px'>(DATA/gguf)</span></h2>
<div class='card'><table><tr><th>{e(_i18n.tr('models.th_file'))}</th><th>{e(_i18n.tr('models.th_size'))}</th><th>{e(_i18n.tr('ui.actions'))}</th></tr>{gguf_rows}</table></div>
<h2>{e(_i18n.tr('models.h2_storage_gguf'))}</h2>
<div class='card'><table><tr><th>{e(_i18n.tr('models.th_file'))}</th><th>{e(_i18n.tr('models.th_size'))}</th><th>{e(_i18n.tr('ui.actions'))}</th></tr>{storage_gguf_rows}</table>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('models.tip_storage_gguf'))}</p></div>
<h2>{e(_i18n.tr('models.h2_all_weights'))}</h2>
<div class='card'><table><tr><th>{e(_i18n.tr('models.th_dir'))}</th><th>{e(_i18n.tr('models.th_files'))}</th>
<th>{e(_i18n.tr('models.th_size'))}</th><th>{e(_i18n.tr('models.th_samples'))}</th></tr>{weight_rows}</table>
<p class='mut' style='font-size:12px'>{e(_i18n.tr('models.all_weights_hint'))}</p></div>
<script>{POLL_JS}</script>"""
    return page(_i18n.tr("nav.models"), body, active="/models")


@router.get("/models/jobs")
def models_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    return JSONResponse({"jobs": {**pull_jobs, **DL_JOBS}})


@router.post("/models/pull")
async def models_pull(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    name = name.strip()
    if not MODEL_NAME_RE.match(name):
        audit("model_pull_reject", name[:80])
        return RedirectResponse("/models?err=name", 303)
    job_id = uuid.uuid4().hex[:12]
    pull_jobs[job_id] = {"name": name, "status": _i18n.tr("models.job_starting"), "done": 0,
                         "total": 0, "err": "", "t0": time.time()}
    # тримаємо словник компактним: прибираємо завершені задачі старші за 1 год
    now = time.time()
    for jid in [j for j, v in pull_jobs.items()
                if v["status"] in ("done", "error") and now - v["t0"] > 3600]:
        pull_jobs.pop(jid, None)
    threading.Thread(target=_pull_worker, args=(job_id, name), daemon=True).start()
    audit("model_pull_start", name)
    return RedirectResponse("/models", 303)


@router.post("/models/download-gguf")
def models_download_gguf(req: Request, url: str = Form(""), filename: str = Form("")):
    """Скачати .gguf за http(s)-посиланням у DATA/gguf (фонова задача з прогресом)."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        audit("gguf_dl_reject", url[:100])
        return RedirectResponse("/models?err=dl_url", 303)
    fname = re.sub(r"[^\w.-]+", "_", filename.strip())[:120]
    if not (fname and fname.endswith(".gguf")):
        guess = re.sub(r"[^\w.-]+", "_", url.split("?", 1)[0].rsplit("/", 1)[-1])[:120]
        fname = guess if guess.endswith(".gguf") else "model.gguf"
    if not GGUF_FILE_RE.match(fname):
        return RedirectResponse("/models?err=dl_url", 303)
    if (GGUF_DIR / fname).is_file() or (GGUF_DIR / (fname + ".part")).is_file():
        return RedirectResponse("/models?err=dl_exists", 303)
    job_id = "dl" + uuid.uuid4().hex[:10]
    now = time.time()
    for jid in [j for j, v in DL_JOBS.items()
                if v["status"] in ("done", "error") and now - v["t0"] > 3600]:
        DL_JOBS.pop(jid, None)
    DL_JOBS[job_id] = {"name": fname, "status": _i18n.tr("models.job_starting"),
                       "done": 0, "total": 0, "err": "", "t0": now}
    threading.Thread(target=_dl_worker, args=(job_id, url, fname), daemon=True).start()
    audit("gguf_dl_start", f"{fname} <- {url[:120]}")
    return RedirectResponse("/models", 303)


@router.post("/models/load")
def models_load(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ollama_api("/api/generate", "POST", {"model": name, "keep_alive": "2h"}, timeout=600)
    audit("model_load", name)
    return RedirectResponse("/models", 303)


@router.post("/models/unload")
def models_unload(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ollama_api("/api/generate", "POST", {"model": name, "keep_alive": 0}, timeout=60)
    audit("model_unload", name)
    return RedirectResponse("/models", 303)


@router.post("/models/delete")
def models_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    ollama_api("/api/delete", "DELETE", {"model": name}, timeout=30)
    audit("model_delete", name)
    return RedirectResponse("/models", 303)


# ---------- створення моделі з датасету ----------
@router.post("/models/create")
def models_create(req: Request, base: str = Form(""), dataset: str = Form(""),
                  name: str = Form(""), system: str = Form(""),
                        count: int = Form(12), temperature: float = Form(0.7)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not MODEL_NAME_RE.match(base) or not DATASET_FILE_RE.match(dataset) or not name.strip():
        audit("model_create_reject", f"{base} / {dataset} / {name[:40]}")
        return RedirectResponse("/models?err=create", 303)
    if not (1 <= count <= 24):
        count = 12
    temperature = round(min(2.0, max(0.0, temperature)), 2)
    safe_name = re.sub(r"[^\w.-]", "_", name.strip())[:40]
    path = DATASETS_DIR / dataset
    if not path.is_file():
        audit("model_create_reject", f"немає датасету {dataset}")
        return RedirectResponse("/models?err=create", 303)
    examples = dataset_examples(path.read_text(errors="replace"))[:count]

    lines = [f"FROM {base}"]
    system = system.strip()
    if system:
        lines.append(f'SYSTEM """{system.replace(chr(34) * 3, chr(39) * 3)}"""')
    lines.append(f"PARAMETER temperature {temperature}")
    for user, assistant in examples:
        u = user[:1500].replace('"""', "'''")
        a = assistant[:2500].replace('"""', "'''")
        lines.append(f'MESSAGE user """{u}"""')
        lines.append(f'MESSAGE assistant """{a}"""')

    mf = DATA / f"modelfile_{safe_name}.tmp"
    try:
        mf.write_text("\n".join(lines) + "\n")
        try:
            proc = subprocess.run(["ollama", "create", safe_name, "-f", str(mf)],
                                  timeout=300, capture_output=True, text=True)
            ok = proc.returncode == 0
            # audit не мігрується — деталі лишаються дослівними
            audit("model_create" if ok else "model_create_fail",
                  (f"{safe_name} з {dataset} ({len(examples)} пар, T={temperature})" if ok
                   else f"{safe_name}: {proc.stderr[-200:]}"))
        except Exception as ex:
            audit("model_create_fail", f"{safe_name}: {ex}")
    finally:
        try:
            mf.unlink()
        except OSError:
            pass
    return RedirectResponse("/models", 303)


# ---------- імпорт GGUF файлом (HF-CDN заблокований на сервері -> LAN-upload) ----------
# named templates для популярних сімейств: повний текст підставляється в Modelfile
_GGUF_TEMPLATES = {
    "chatml": "{{ if .System }}<|im_start|>system\n{{ .System }}<|im_end|>\n{{ end }}"
              "{{ if .Prompt }}<|im_start|>user\n{{ .Prompt }}<|im_end|>\n{{ end }}"
              "<|im_start|>assistant\n{{ .Response }}<|im_end|>\n",
    "llama3": "{{- if .System }}<|start_header_id|>system<|end_header_id|>\n\n{{ .System }}<|eot_id|>{{ end }}"
              "{{- if .Prompt }}<|start_header_id|>user<|end_header_id|>\n\n{{ .Prompt }}<|eot_id|>{{ end }}"
              "<|start_header_id|>assistant<|end_header_id|>\n\n{{ .Response }}<|eot_id|>\n",
}


def _gguf_ollama_create(gguf_path, safe_name, system="", template=""):
    """Modelfile FROM <абсолютний шлях до .gguf> (+ SYSTEM/TEMPLATE + temperature,
    стиль /models/create) -> `ollama create` з великим таймаутом (файли до 40 ГБ).
    True у разі успіху; при помилці — audit('gguf_import_fail', stderr)."""
    lines = [f"FROM {gguf_path.resolve()}"]
    system = system.strip()
    if system:
        lines.append(f'SYSTEM """{system.replace(chr(34) * 3, chr(39) * 3)}"""')
    tpl = template.strip()
    if tpl:
        tpl = _GGUF_TEMPLATES.get(tpl.lower(), tpl)
        if "{{" in tpl:
            lines.append(f'TEMPLATE """{tpl.replace(chr(34) * 3, chr(39) * 3)}"""')
    lines.append("PARAMETER temperature 0.7")
    mf = DATA / f"modelfile_{safe_name}.gguf.tmp"
    try:
        mf.write_text("\n".join(lines) + "\n")
        try:
            proc = subprocess.run(["ollama", "create", safe_name, "-f", str(mf)],
                                  timeout=1800, capture_output=True, text=True)
            if proc.returncode == 0:
                return True
            audit("gguf_import_fail", f"{safe_name}: ollama create: {(proc.stderr or '')[-300:]}")
        except Exception as ex:
            audit("gguf_import_fail", f"{safe_name}: {ex}")
    finally:
        try:
            mf.unlink()
        except OSError:
            pass
    return False


@router.post("/models/import-gguf")
async def models_import_gguf(req: Request, name: str = Form(""), system: str = Form(""),
                             template: str = Form(""), file: UploadFile = File(None)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe_name = re.sub(r"[^\w.-]", "_", name.strip())[:40]
    fname = (file.filename if file else "") or ""
    if not safe_name or not fname.lower().endswith(".gguf"):
        audit("gguf_import_fail", f"reject: {name[:40]} / {fname[:80]}")
        return RedirectResponse("/models?err=gguf_name", 303)
    dest = GGUF_DIR / f"{safe_name}.gguf"
    total = 0
    try:
        # потоковий запис: 8 МБ chunks з UploadFile.file, НЕ читаємо все в памʼять
        with dest.open("wb") as out:
            while chunk := await file.read(GGUF_CHUNK):
                total += len(chunk)
                out.write(chunk)
    except Exception as ex:
        audit("gguf_import_fail", f"{safe_name}: запис: {ex}")
        return RedirectResponse("/models?err=gguf", 303)
    if total > GGUF_MAX:
        try:
            dest.unlink()
        except OSError:
            pass
        audit("gguf_import_fail", f"{safe_name}: {fmt_size(total)} > 40 ГБ — файл видалено")
        return RedirectResponse("/models?err=gguf_size", 303)
    if _gguf_ollama_create(dest, safe_name, system, template):
        audit("gguf_import", f"{safe_name}: {fmt_size(total)} (ollama копіює blob у своє сховище)")
        try:
            dest.unlink()  # ollama create копіює вміст у blobs — оригінал більше не потрібен
        except OSError:
            pass
        return RedirectResponse("/models?ok=gguf", 303)
    return RedirectResponse("/models?err=gguf", 303)


@router.post("/models/import-gguf-raw")
async def models_import_gguf_raw(req: Request, filename: str = Form(""), name: str = Form(""),
                                 system: str = Form(""), template: str = Form(""),
                                 path: str = Form("")):
    """Створити модель з .gguf у DATA/gguf (filename) або з будь-якого кореня
    Сховища (path) — Ollama копіює ваги у власне сховище, файл лишається на місці."""
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    safe_name = re.sub(r"[^\w.-]", "_", name.strip())[:40]
    if path.strip():
        if not safe_name:
            audit("gguf_import_fail", f"storage reject: {path[:80]} / {name[:40]}")
            return RedirectResponse("/models?err=gguf_name", 303)
        src = Path(path.strip()).expanduser()
        in_roots = any(src == r or r in src.parents for r in SC.root_paths())
        if not in_roots or not src.is_file() or src.suffix.lower() != ".gguf":
            audit("gguf_import_fail", f"storage: немає файлу {path[:100]}")
            return RedirectResponse("/models?err=gguf_path", 303)
    else:
        if not safe_name or not GGUF_FILE_RE.match(filename):
            audit("gguf_import_fail", f"raw reject: {filename[:80]} / {name[:40]}")
            return RedirectResponse("/models?err=gguf_name", 303)
        src = GGUF_DIR / filename
        if not src.is_file():
            audit("gguf_import_fail", f"raw: немає файлу {filename}")
            return RedirectResponse("/models?err=gguf_file", 303)
    if _gguf_ollama_create(src, safe_name, system, template):
        audit("gguf_import", f"{safe_name} з {src.name} ({fmt_size(src.stat().st_size)})")
        return RedirectResponse("/models?ok=gguf", 303)
    return RedirectResponse("/models?err=gguf", 303)


@router.post("/models/delete-gguf")
async def models_delete_gguf(req: Request, filename: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not GGUF_FILE_RE.match(filename):
        audit("gguf_delete_reject", filename[:80])
        return RedirectResponse("/models", 303)
    try:
        (GGUF_DIR / filename).unlink()
        audit("gguf_delete", filename)
    except OSError:
        pass
    return RedirectResponse("/models", 303)


# ---------- детальна сторінка моделі ----------
def _kv(label, value):
    return f"<div class='kv'><span>{label}</span><span>{value}</span></div>"


def _pre_block(title, text, limit=3000):
    if not text:
        return ""
    text = str(text).strip()
    if len(text) > limit:
        text = text[:limit] + _i18n.tr("models.pre_truncated").format(n=len(text))
    return f"<h2>{title}</h2><div class='card'><pre>{e(text)}</pre></div>"


def _model_exists(name):
    tags = ollama_api("/api/tags") or {}
    return any(m.get("name") == name for m in tags.get("models", []))


def _detail_body(name, note=""):
    show = ollama_api("/api/show", "POST", {"model": name}, timeout=30) or {}
    ps = ollama_api("/api/ps") or {}
    tags = ollama_api("/api/tags") or {}
    entry = next((m for m in tags.get("models", []) if m.get("name") == name), None)

    size = (entry or {}).get("size", 0)
    modified = "—"
    if entry and entry.get("modified_at"):
        modified = str(entry["modified_at"]).replace("T", " ")[:19]

    loaded_row = _kv(_i18n.tr("models.kv_state"),
                     f"<span class='badge'>{e(_i18n.tr('models.badge_not_loaded'))}</span>")
    for m in ps.get("models", []):
        if m.get("name") == name:
            s = m.get("size") or 0
            vram = m.get("size_vram") or 0
            pct = round(vram / s * 100) if s else 0
            loaded_row = _kv(_i18n.tr("models.kv_state"),
                             f"<span class='badge ok'>{e(_i18n.tr('models.badge_loaded'))}</span>"
                             f" · {pct}% GPU · {fmt_size(vram)}")

    def act(act_, lbl, cls, tip):
        return (f"<form class='inline' method='post' action='/models/{act_}'>"
                f"<input type='hidden' name='name' value='{e(name)}'>"
                f"<button class='{cls}' data-tip='{tip}'>{lbl}</button></form>")

    buttons = (act("load", e(_i18n.tr("models.btn_load")), "gray", e(_i18n.tr("models.tip_load")))
               + " " + act("unload", e(_i18n.tr("models.btn_unload")), "gray", e(_i18n.tr("models.tip_unload")))
               + " " + act("delete", e(_i18n.tr("ui.delete")), "danger", e(_i18n.tr("models.tip_delete"))))

    det = show.get("details") or {}
    fam = e(det.get("family", "—"))
    if show.get("families"):
        fam += f" <span class='mut'>({e(', '.join(show['families']))})</span>"
    overview = "<div class='card'>" + "".join([
        _kv(_i18n.tr("models.kv_name"), f"<b>{e(name)}</b>"),
        _kv(_i18n.tr("models.th_size"), fmt_size(size) if size else "—"),
        _kv(_i18n.tr("models.kv_modified"), modified),
        _kv(_i18n.tr("models.kv_family"), fam),
        _kv(_i18n.tr("models.kv_params"), e(det.get("parameter_size", "—"))),
        _kv(_i18n.tr("models.kv_quant"), e(det.get("quantization_level", "—"))),
        loaded_row,
    ]) + f"<br>{buttons}</div>"

    test_form = f"""
<h2>{e(_i18n.tr('models.h2_test'))}</h2>
<div class='card'>
<form method='post' action='/models/detail/test'>
<input type='hidden' name='name' value='{e(name)}'>
<textarea name='prompt' rows='4' placeholder='{e(_i18n.tr('models.ph_test_prompt'))}'></textarea>
<br><br><button>{e(_i18n.tr('models.btn_test'))}</button>
<span class='mut' style='margin-left:12px'>{e(_i18n.tr('models.test_stream_hint'))}</span>
</form></div>"""

    top = f"<div class='top-note'>{note}</div>" if note else ""
    return (head(_i18n.tr("models.detail_title").format(name=e(name)),
                 _i18n.tr("models.detail_sub"))
            + top + overview
            + _pre_block("License", show.get("license"), 2000)
            + _pre_block("System", show.get("system"), 3000)
            + _pre_block("Template", show.get("template"), 4000)
            + _pre_block("Parameters", show.get("parameters"), 2000)
            + _pre_block("Families", ", ".join(show.get("families") or []) or "", 500)
            + _pre_block("Modelfile", show.get("modelfile"), 6000)
            + test_form
            + f"<p><a href='/models'>{e(_i18n.tr('models.link_back_models'))}</a></p>")


@router.get("/models/detail", response_class=HTMLResponse)
def models_detail(req: Request, name: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not MODEL_NAME_RE.match(name) or not _model_exists(name):
        return RedirectResponse("/models", 303)
    return page(_i18n.tr("models.detail_title").format(name=e(name)),
                _detail_body(name), active="/models")


@router.post("/models/detail/test")
def models_detail_test(req: Request, name: str = Form(""), prompt: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    prompt = prompt.strip()[:8000]
    if not MODEL_NAME_RE.match(name) or not prompt:
        return RedirectResponse("/models", 303)
    res = ollama_api("/api/generate", "POST",
                     {"model": name, "prompt": prompt, "stream": False}, timeout=300) or {}
    if res.get("error"):
        note = _i18n.tr("models.test_note_err").format(err=e(res["error"]))
    elif "response" not in res:
        note = _i18n.tr("models.test_note_noresp")
    else:
        dur = res.get("eval_duration") or 0
        cnt = res.get("eval_count") or 0
        tps = f"{cnt / (dur / 1e9):.1f}" if dur and cnt else "—"
        extra = (_i18n.tr("models.test_tokens").format(cnt=cnt, secs=f"{dur / 1e9:.2f}")
                 if dur and cnt else "")
        note = (_i18n.tr("models.test_note_for").format(name=e(name))
                + f"<pre>{e(res.get('response', ''))}</pre>"
                + f"<span class='mut'>tok/s: <b>{tps}</b>{extra}</span>")
    audit("model_test", name)
    return page(_i18n.tr("models.detail_title").format(name=e(name)),
                _detail_body(name, note), active="/models")
