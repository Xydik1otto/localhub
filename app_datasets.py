#!/usr/bin/env python3
"""LocalHub v2 — хаб датасетів: завантаження за посиланням (HuggingFace,
GitHub, прямий файл), зразки через datasets-server, нотатки й теги,
сортування та фільтри, автоматичний пошук нових датасетів."""
import base64, hmac, ipaddress, json, re, shutil, socket, tarfile, tempfile, threading, time
import urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request as _Req, urlopen as _urlopen

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from common import (DATA, DATASETS_DIR, audit, e, head, load_auth, page,
                    read_json_compat, session_ok, set_ip, sign)
from app_models import dataset_examples

import i18n as _i18n

# ---------- i18n: ключі модуля datasets (реєстрація на рівні імпорту) ----------
# повідомлення фонових завдань — потрапляють у JSON-стан jobs (msg/label),
# тому uk-значення мають збігатися з очікуваннями тестів дослівно
_i18n.register("datasets", {
    "cancelled_user":      {"uk": "скасовано користувачем", "en": "cancelled by user",
                            "zh": "已被用户取消", "hi": "उपयोगकर्ता द्वारा रद्द किया गया",
                            "es": "cancelado por el usuario", "fr": "annulé par l'utilisateur",
                            "ar": "أُلغيت بواسطة المستخدم", "pt": "cancelado pelo utilizador",
                            "de": "vom Benutzer abgebrochen", "ja": "ユーザーによってキャンセルされました"},
    "cap_exceeded":        {"uk": "ліміт {gb} ГБ перевищено", "en": "limit of {gb} GB exceeded",
                            "zh": "超出 {gb} GB 限制", "hi": "{gb} GB की सीमा पार हो गई",
                            "es": "se superó el límite de {gb} GB", "fr": "limite de {gb} Go dépassée",
                            "ar": "تم تجاوز حد {gb} ج.ب", "pt": "limite de {gb} GB excedido",
                            "de": "Limit von {gb} GB überschritten", "ja": "{gb} GB の上限を超えました"},
    "msg_rows_saved":      {"uk": "{n} рядків -> {file}", "en": "{n} rows -> {file}",
                            "zh": "{n} 行 -> {file}", "hi": "{n} पंक्तियाँ -> {file}",
                            "es": "{n} filas -> {file}", "fr": "{n} lignes -> {file}",
                            "ar": "{n} صفوف -> {file}", "pt": "{n} linhas -> {file}",
                            "de": "{n} Zeilen -> {file}", "ja": "{n} 行 -> {file}"},
    "msg_cap_selected":    {"uk": "вибрані файли займають {have}, ліміт {cap}",
                            "en": "selected files take {have}, limit {cap}",
                            "zh": "所选文件占用 {have}，上限 {cap}",
                            "hi": "चयनित फ़ाइलें {have} लेती हैं, सीमा {cap}",
                            "es": "los archivos seleccionados ocupan {have}, límite {cap}",
                            "fr": "les fichiers sélectionnés occupent {have}, limite {cap}",
                            "ar": "الملفات المحددة تشغل {have}، الحد {cap}",
                            "pt": "os ficheiros selecionados ocupam {have}, limite {cap}",
                            "de": "die ausgewählten Dateien belegen {have}, Limit {cap}",
                            "ja": "選択したファイルは {have}、上限は {cap}"},
    "msg_files_done":      {"uk": "{n} файл(ів) -> {dir}/", "en": "{n} file(s) -> {dir}/",
                            "zh": "{n} 个文件 -> {dir}/", "hi": "{n} फ़ाइल(ें) -> {dir}/",
                            "es": "{n} archivo(s) -> {dir}/", "fr": "{n} fichier(s) -> {dir}/",
                            "ar": "{n} ملف(ات) -> {dir}/", "pt": "{n} ficheiro(s) -> {dir}/",
                            "de": "{n} Datei(en) -> {dir}/", "ja": "{n} ファイル -> {dir}/"},
    "msg_files_cancelled": {"uk": "{err} (часткові файли у {dir}/)",
                            "en": "{err} (partial files in {dir}/)",
                            "zh": "{err}（{dir}/ 中有部分文件）",
                            "hi": "{err} ({dir}/ में आंशिक फ़ाइलें)",
                            "es": "{err} (archivos parciales en {dir}/)",
                            "fr": "{err} (fichiers partiels dans {dir}/)",
                            "ar": "{err} (ملفات جزئية في {dir}/)",
                            "pt": "{err} (ficheiros parciais em {dir}/)",
                            "de": "{err} (Teildateien in {dir}/)",
                            "ja": "{err}（{dir}/ に部分的なファイルがあります）"},
    "msg_files_error":     {"uk": "{err} (часткові файли у {dir}/)",
                            "en": "{err} (partial files in {dir}/)",
                            "zh": "{err}（{dir}/ 中有部分文件）",
                            "hi": "{err} ({dir}/ में आंशिक फ़ाइलें)",
                            "es": "{err} (archivos parciales en {dir}/)",
                            "fr": "{err} (fichiers partiels dans {dir}/)",
                            "ar": "{err} (ملفات جزئية في {dir}/)",
                            "pt": "{err} (ficheiros parciais em {dir}/)",
                            "de": "{err} (Teildateien in {dir}/)",
                            "ja": "{err}（{dir}/ に部分的なファイルがあります）"},
    "err_tree_unexpected": {"uk": "неочікувана відповідь дерева HF",
                            "en": "unexpected HF tree response",
                            "zh": "意外的 HF 目录树响应", "hi": "अनपेक्षित HF ट्री प्रतिक्रिया",
                            "es": "respuesta inesperada del árbol de HF",
                            "fr": "réponse d'arbre HF inattendue",
                            "ar": "استجابة شجرة HF غير متوقعة",
                            "pt": "resposta inesperada da árvore HF",
                            "de": "unerwartete HF-Baumantwort",
                            "ja": "予期しない HF ツリーの応答"},
    "err_not_github":      {"uk": "посилання не схоже на репозиторій GitHub",
                            "en": "the link doesn't look like a GitHub repository",
                            "zh": "链接不像 GitHub 仓库",
                            "hi": "लिंक GitHub रिपॉज़िटरी जैसा नहीं लगता",
                            "es": "el enlace no parece un repositorio de GitHub",
                            "fr": "le lien ne ressemble pas à un dépôt GitHub",
                            "ar": "الرابط لا يشبه مستودع GitHub",
                            "pt": "a ligação não parece um repositório GitHub",
                            "de": "der Link sieht nicht wie ein GitHub-Repository aus",
                            "ja": "リンクが GitHub リポジトリのようではありません"},
    "err_dir_exists":      {"uk": "каталог {name} вже існує — спершу видаліть його",
                            "en": "directory {name} already exists — delete it first",
                            "zh": "目录 {name} 已存在 — 请先删除",
                            "hi": "निर्देशिका {name} पहले से मौजूद है — पहले उसे हटाएँ",
                            "es": "el directorio {name} ya existe — bórralo primero",
                            "fr": "le répertoire {name} existe déjà — supprime-le d'abord",
                            "ar": "الدليل {name} موجود مسبقًا — احذفه أولاً",
                            "pt": "o diretório {name} já existe — elimina-o primeiro",
                            "de": "das Verzeichnis {name} existiert bereits — bitte zuerst löschen",
                            "ja": "ディレクトリ {name} は既に存在します — 先に削除してください"},
    "msg_gh_done":         {"uk": "{repo}@{branch} -> {dir}/ (файлів-даних: {n})",
                            "en": "{repo}@{branch} -> {dir}/ (data files: {n})",
                            "zh": "{repo}@{branch} -> {dir}/（数据文件: {n}）",
                            "hi": "{repo}@{branch} -> {dir}/ (डेटा फ़ाइलें: {n})",
                            "es": "{repo}@{branch} -> {dir}/ (archivos de datos: {n})",
                            "fr": "{repo}@{branch} -> {dir}/ (fichiers de données : {n})",
                            "ar": "{repo}@{branch} -> {dir}/ (ملفات البيانات: {n})",
                            "pt": "{repo}@{branch} -> {dir}/ (ficheiros de dados: {n})",
                            "de": "{repo}@{branch} -> {dir}/ (Datendateien: {n})",
                            "ja": "{repo}@{branch} -> {dir}/（データファイル: {n}）"},
    "msg_url_done":        {"uk": "{file} ({size})", "en": "{file} ({size})",
                            "zh": "{file}（{size}）", "hi": "{file} ({size})",
                            "es": "{file} ({size})", "fr": "{file} ({size})",
                            "ar": "{file} ({size})", "pt": "{file} ({size})",
                            "de": "{file} ({size})", "ja": "{file}（{size}）"},
    # значення полів JSON у метаданих датасетів (читаються тестами дослівно)
    "tag_sample":          {"uk": "зразок", "en": "sample", "zh": "样本", "hi": "नमूना",
                            "es": "muestra", "fr": "échantillon", "ar": "عينة", "pt": "amostra",
                            "de": "Muster", "ja": "サンプル"},
    "comment_sample":      {"uk": "зразок {what} з {repo}", "en": "sample {what} from {repo}",
                            "zh": "来自 {repo} 的样本 {what}", "hi": "{repo} से नमूना {what}",
                            "es": "muestra {what} de {repo}", "fr": "échantillon {what} de {repo}",
                            "ar": "عينة {what} من {repo}", "pt": "amostra {what} de {repo}",
                            "de": "Muster {what} von {repo}", "ja": "{repo} からのサンプル {what}"},
    "comment_data_files":  {"uk": "файлів-даних усередині: {n}", "en": "data files inside: {n}",
                            "zh": "内部数据文件数: {n}", "hi": "अंदर डेटा फ़ाइलें: {n}",
                            "es": "archivos de datos dentro: {n}",
                            "fr": "fichiers de données à l'intérieur : {n}",
                            "ar": "ملفات البيانات بالداخل: {n}",
                            "pt": "ficheiros de dados dentro: {n}",
                            "de": "Datendateien innen: {n}", "ja": "内部のデータファイル: {n}"},
    "comment_extracted":   {"uk": "витягнуто з {path}", "en": "extracted from {path}",
                            "zh": "从 {path} 提取", "hi": "{path} से निकाला गया",
                            "es": "extraído de {path}", "fr": "extrait de {path}",
                            "ar": "مُستخرج من {path}", "pt": "extraído de {path}",
                            "de": "extrahiert aus {path}", "ja": "{path} から抽出"},
    # мітки фонових завдань
    "job_sample":          {"uk": "Зразок {repo} ({what})", "en": "Sample {repo} ({what})",
                            "zh": "样本 {repo}（{what}）", "hi": "नमूना {repo} ({what})",
                            "es": "Muestra {repo} ({what})", "fr": "Échantillon {repo} ({what})",
                            "ar": "عينة {repo} ({what})", "pt": "Amostra {repo} ({what})",
                            "de": "Muster {repo} ({what})", "ja": "サンプル {repo}（{what}）"},
    "job_full":            {"uk": "Повне завантаження {repo}", "en": "Full download of {repo}",
                            "zh": "完整下载 {repo}", "hi": "{repo} का पूर्ण डाउनलोड",
                            "es": "Descarga completa de {repo}",
                            "fr": "Téléchargement complet de {repo}",
                            "ar": "تنزيل كامل لـ {repo}", "pt": "Download completo de {repo}",
                            "de": "Vollständiger Download von {repo}",
                            "ja": "{repo} の完全ダウンロード"},
    "job_files":           {"uk": "Файли {repo}", "en": "Files of {repo}",
                            "zh": "{repo} 的文件", "hi": "{repo} की फ़ाइलें",
                            "es": "Archivos de {repo}", "fr": "Fichiers de {repo}",
                            "ar": "ملفات {repo}", "pt": "Ficheiros de {repo}",
                            "de": "Dateien von {repo}", "ja": "{repo} のファイル"},
    "job_url":             {"uk": "Файл {url}", "en": "File {url}", "zh": "文件 {url}",
                            "hi": "फ़ाइल {url}", "es": "Archivo {url}", "fr": "Fichier {url}",
                            "ar": "ملف {url}", "pt": "Ficheiro {url}", "de": "Datei {url}",
                            "ja": "ファイル {url}"},
    # найпопулярніші завдання ШІ на HuggingFace (task_categories)
    "task_text_generation":            {"uk": "Генерація тексту", "en": "Text generation", "zh": "文本生成", "hi": "पाठ निर्माण", "es": "Generación de texto", "fr": "Génération de texte", "ar": "توليد النص", "pt": "Geração de texto", "de": "Textgenerierung", "ja": "テキスト生成"},
    "task_text2text_generation":       {"uk": "Текст-Текст", "en": "Text-to-text", "zh": "文本到文本", "hi": "पाठ-से-पाठ", "es": "Texto-texto", "fr": "Texte-texte", "ar": "نص-إلى-نص", "pt": "Texto-texto", "de": "Text-zu-Text", "ja": "テキスト-テキスト"},
    "task_question_answering":         {"uk": "Питання-Відповіді", "en": "Question answering", "zh": "问答", "hi": "प्रश्न उत्तर", "es": "Preguntas y respuestas", "fr": "Questions-réponses", "ar": "سؤال وجواب", "pt": "Perguntas e respostas", "de": "Frage-Antwort", "ja": "質問応答"},
    "task_summarization":              {"uk": "Сумаризація", "en": "Summarization", "zh": "摘要", "hi": "सारांश", "es": "Resumen", "fr": "Résumé", "ar": "تلخيص", "pt": "Resumo", "de": "Zusammenfassung", "ja": "要約"},
    "task_translation":                {"uk": "Переклад", "en": "Translation", "zh": "翻译", "hi": "अनुवाद", "es": "Traducción", "fr": "Traduction", "ar": "ترجمة", "pt": "Tradução", "de": "Übersetzung", "ja": "翻訳"},
    "task_fill_mask":                  {"uk": "Fill-Mask", "en": "Fill-Mask", "zh": "Fill-Mask", "hi": "Fill-Mask", "es": "Fill-Mask", "fr": "Fill-Mask", "ar": "Fill-Mask", "pt": "Fill-Mask", "de": "Fill-Mask", "ja": "Fill-Mask"},
    "task_text_classification":        {"uk": "Класифікація тексту", "en": "Text classification", "zh": "文本分类", "hi": "पाठ वर्गीकरण", "es": "Clasificación de texto", "fr": "Classification de texte", "ar": "تصنيف النص", "pt": "Classificação de texto", "de": "Textklassifikation", "ja": "テキスト分類"},
    "task_token_classification":       {"uk": "NER", "en": "NER", "zh": "NER", "hi": "NER", "es": "NER", "fr": "NER", "ar": "NER", "pt": "NER", "de": "NER", "ja": "NER"},
    "task_code_generation":            {"uk": "Генерація коду", "en": "Code generation", "zh": "代码生成", "hi": "कोड निर्माण", "es": "Generación de código", "fr": "Génération de code", "ar": "توليد الكود", "pt": "Geração de código", "de": "Codegenerierung", "ja": "コード生成"},
    "task_text_to_sql":                {"uk": "Text-to-SQL", "en": "Text-to-SQL", "zh": "Text-to-SQL", "hi": "Text-to-SQL", "es": "Text-to-SQL", "fr": "Text-to-SQL", "ar": "Text-to-SQL", "pt": "Text-to-SQL", "de": "Text-to-SQL", "ja": "Text-to-SQL"},
    "task_conversational":             {"uk": "Діалоги", "en": "Dialogs", "zh": "对话", "hi": "संवाद", "es": "Diálogos", "fr": "Dialogues", "ar": "حوارات", "pt": "Diálogos", "de": "Dialoge", "ja": "対話"},
    "task_instruction_tuning":         {"uk": "Instruction-tuning", "en": "Instruction-tuning", "zh": "Instruction-tuning", "hi": "Instruction-tuning", "es": "Instruction-tuning", "fr": "Instruction-tuning", "ar": "Instruction-tuning", "pt": "Instruction-tuning", "de": "Instruction-tuning", "ja": "Instruction-tuning"},
    "task_image_classification":       {"uk": "Класифікація зображень", "en": "Image classification", "zh": "图像分类", "hi": "छवि वर्गीकरण", "es": "Clasificación de imágenes", "fr": "Classification d'images", "ar": "تصنيف الصور", "pt": "Classificação de imagens", "de": "Bildklassifikation", "ja": "画像分類"},
    "task_object_detection":           {"uk": "Детекція обʼєктів", "en": "Object detection", "zh": "目标检测", "hi": "ऑब्जेक्ट डिटेक्शन", "es": "Detección de objetos", "fr": "Détection d'objets", "ar": "كشف الكائنات", "pt": "Deteção de objetos", "de": "Objekterkennung", "ja": "物体検出"},
    "task_image_to_text":              {"uk": "Зображення-Текст", "en": "Image-to-text", "zh": "图像到文本", "hi": "छवि-से-पाठ", "es": "Imagen-texto", "fr": "Image-texte", "ar": "صورة-إلى-نص", "pt": "Imagem-texto", "de": "Bild-zu-Text", "ja": "画像-テキスト"},
    "task_text_to_image":              {"uk": "Текст-Зображення", "en": "Text-to-image", "zh": "文本到图像", "hi": "पाठ-से-छवि", "es": "Texto-imagen", "fr": "Texte-image", "ar": "نص-إلى-صورة", "pt": "Texto-imagem", "de": "Text-zu-Bild", "ja": "テキスト-画像"},
    "task_visual_question_answering":  {"uk": "VQA", "en": "VQA", "zh": "VQA", "hi": "VQA", "es": "VQA", "fr": "VQA", "ar": "VQA", "pt": "VQA", "de": "VQA", "ja": "VQA"},
    "task_automatic_speech_recognition": {"uk": "Розпізнавання мови", "en": "Speech recognition", "zh": "语音识别", "hi": "भाषण पहचान", "es": "Reconocimiento de voz", "fr": "Reconnaissance vocale", "ar": "التعرف على الكلام", "pt": "Reconhecimento de fala", "de": "Spracherkennung", "ja": "音声認識"},
    "task_text_to_speech":             {"uk": "Синтез мови", "en": "Speech synthesis", "zh": "语音合成", "hi": "भाषण संश्लेषण", "es": "Síntesis de voz", "fr": "Synthèse vocale", "ar": "تركيب الكلام", "pt": "Síntese de fala", "de": "Sprachsynthese", "ja": "音声合成"},
    "task_audio_classification":       {"uk": "Класифікація аудіо", "en": "Audio classification", "zh": "音频分类", "hi": "ऑडियो वर्गीकरण", "es": "Clasificación de audio", "fr": "Classification audio", "ar": "تصنيف الصوت", "pt": "Classificação de áudio", "de": "Audioklassifikation", "ja": "音声分類"},
    "task_text_to_3d":                 {"uk": "Текст-3D", "en": "Text-to-3D", "zh": "文本到 3D", "hi": "पाठ-से-3D", "es": "Texto-3D", "fr": "Texte-3D", "ar": "نص-إلى-3D", "pt": "Texto-3D", "de": "Text-zu-3D", "ja": "テキスト-3D"},
    "task_image_to_3d":                {"uk": "Зображення-3D", "en": "Image-to-3D", "zh": "图像到 3D", "hi": "छवि-से-3D", "es": "Imagen-3D", "fr": "Image-3D", "ar": "صورة-إلى-3D", "pt": "Imagem-3D", "de": "Bild-zu-3D", "ja": "画像-3D"},
    "task_tabular_classification":     {"uk": "Табличні дані", "en": "Tabular data", "zh": "表格数据", "hi": "सारणी डेटा", "es": "Datos tabulares", "fr": "Données tabulaires", "ar": "بيانات جدولية", "pt": "Dados tabulares", "de": "Tabellarische Daten", "ja": "表形式データ"},
    "task_time_series_forecasting":    {"uk": "Часові ряди", "en": "Time series", "zh": "时间序列", "hi": "समय श्रृंखला", "es": "Series temporales", "fr": "Séries temporelles", "ar": "سلاسل زمنية", "pt": "Séries temporais", "de": "Zeitreihen", "ja": "時系列"},
    "task_reinforcement_learning":     {"uk": "Підкріплення", "en": "Reinforcement learning", "zh": "强化学习", "hi": "सुदृढ़ीकरण सीखना", "es": "Aprendizaje por refuerzo", "fr": "Apprentissage par renforcement", "ar": "التعلم المعزز", "pt": "Aprendizagem por reforço", "de": "Bestärkungslernen", "ja": "強化学習"},
    "task_robotics":                   {"uk": "Робототехніка", "en": "Robotics", "zh": "机器人技术", "hi": "रोबोटिक्स", "es": "Robótica", "fr": "Robotique", "ar": "الروبوتات", "pt": "Robótica", "de": "Robotik", "ja": "ロボティクス"},
    "task_feature_extraction":         {"uk": "Ембедингі", "en": "Embeddings", "zh": "嵌入", "hi": "एम्बेडिंग", "es": "Embeddings", "fr": "Embeddings", "ar": "التضمينات", "pt": "Incorporações", "de": "Embeddings", "ja": "埋め込み"},
    "task_sentence_similarity":        {"uk": "Семант. подібність", "en": "Sentence similarity", "zh": "句子相似度", "hi": "वाक्य समानता", "es": "Similitud de oraciones", "fr": "Similarité de phrases", "ar": "تشابه الجُمل", "pt": "Semelhança de frases", "de": "Satzähnlichkeit", "ja": "文類似度"},
})

# частина 2: рядки сторінок (заголовки, кнопки, підказки, порожні стани, помилки форм)
_i18n.register("datasets", {
    "title":        {"uk": "Датасети", "en": "Datasets", "zh": "数据集", "hi": "डेटासेट",
                     "es": "Datasets", "fr": "Datasets", "ar": "مجموعات البيانات",
                     "pt": "Datasets", "de": "Datasets", "ja": "データセット"},
    "subtitle":     {"uk": "Навчальні дані: завантаження за посиланням, теги, нотатки, сортування",
                     "en": "Training data: download by link, tags, notes, sorting",
                     "zh": "训练数据：按链接下载、标签、备注、排序",
                     "hi": "प्रशिक्षण डेटा: लिंक से डाउनलोड, टैग, नोट्स, क्रमबद्धता",
                     "es": "Datos de entrenamiento: descarga por enlace, etiquetas, notas, ordenación",
                     "fr": "Données d'entraînement : téléchargement par lien, tags, notes, tri",
                     "ar": "بيانات التدريب: تنزيل عبر الرابط، الوسوم، الملاحظات، الترتيب",
                     "pt": "Dados de treino: download por ligação, tags, notas, ordenação",
                     "de": "Trainingsdaten: Download per Link, Tags, Notizen, Sortierung",
                     "ja": "学習データ：リンクでダウンロード、タグ、メモ、並べ替え"},
    "top_note":     {"uk": "Для тренування моделей Ollama підходять пласкі .jsonl (ShareGPT / instruction-output). Каталоги — завантажені репозиторії; потрібний .jsonl можна витягнути кнопкою у перегляді.",
                     "en": "Flat .jsonl files (ShareGPT / instruction-output) suit training Ollama models. Folders are downloaded repositories; the .jsonl you need can be extracted with a button in the viewer.",
                     "zh": "训练 Ollama 模型适合用扁平 .jsonl（ShareGPT / instruction-output）。目录是已下载的仓库；可在查看页用按钮提取所需的 .jsonl。",
                     "hi": "Ollama मॉडल के प्रशिक्षण के लिए फ्लैट .jsonl (ShareGPT / instruction-output) उपयुक्त हैं। निर्देशिकाएँ डाउनलोड किए गए रिपॉज़िटरी हैं; आवश्यक .jsonl व्यूअर में बटन से निकाला जा सकता है।",
                     "es": "Para entrenar modelos Ollama sirven los .jsonl planos (ShareGPT / instruction-output). Los directorios son repositorios descargados; el .jsonl necesario se puede extraer con un botón en la vista.",
                     "fr": "Pour entraîner des modèles Ollama, les .jsonl plats conviennent (ShareGPT / instruction-output). Les répertoires sont des dépôts téléchargés ; le .jsonl voulu peut être extrait via un bouton dans la vue.",
                     "ar": "تناسب تدريب نماذج Ollama ملفات .jsonl المسطحة (ShareGPT / instruction-output). المجلدات مستودعات تم تنزيلها؛ ويمكن استخراج ملف .jsonl المطلوب بزر في العرض.",
                     "pt": "Para treinar modelos Ollama servem ficheiros .jsonl planos (ShareGPT / instruction-output). Os diretórios são repositórios descarregados; o .jsonl necessário pode ser extraído com um botão na vista.",
                     "de": "Für das Training von Ollama-Modellen eignen sich flache .jsonl-Dateien (ShareGPT / instruction-output). Verzeichnisse sind heruntergeladene Repositories; die benötigte .jsonl lässt sich über eine Schaltfläche in der Ansicht extrahieren.",
                     "ja": "Ollama モデルの学習にはフラットな .jsonl（ShareGPT / instruction-output）が適します。ディレクトリはダウンロード済みリポジトリで、必要な .jsonl は表示ページのボタンで取り出せます。"},
    "disk_free":    {"uk": "Вільно на диску: <b>{size}</b>", "en": "Free on disk: <b>{size}</b>",
                     "zh": "磁盘可用: <b>{size}</b>", "hi": "डिस्क पर खाली: <b>{size}</b>",
                     "es": "Libre en disco: <b>{size}</b>", "fr": "Libre sur le disque : <b>{size}</b>",
                     "ar": "متاح على القرص: <b>{size}</b>", "pt": "Livre no disco: <b>{size}</b>",
                     "de": "Frei auf dem Datenträger: <b>{size}</b>", "ja": "ディスク空き: <b>{size}</b>"},
    "tip_source":   {"uk": "Джерело завантаження", "en": "Download source", "zh": "下载来源",
                     "hi": "डाउनलोड स्रोत", "es": "Fuente de descarga",
                     "fr": "Source du téléchargement", "ar": "مصدر التنزيل",
                     "pt": "Origem do download", "de": "Download-Quelle", "ja": "ダウンロード元"},
    "source_link":  {"uk": "Джерело", "en": "Source", "zh": "来源", "hi": "स्रोत",
                     "es": "Fuente", "fr": "Source", "ar": "المصدر", "pt": "Origem",
                     "de": "Quelle", "ja": "ソース"},
    "notes_tags":   {"uk": "Нотатки/теги", "en": "Notes/tags", "zh": "备注/标签",
                     "hi": "नोट्स/टैग", "es": "Notas/etiquetas", "fr": "Notes/tags",
                     "ar": "ملاحظات/وسوم", "pt": "Notas/tags", "de": "Notizen/Tags",
                     "ja": "メモ/タグ"},
    "ph_tags":      {"uk": "теги через кому", "en": "tags, comma-separated", "zh": "标签，逗号分隔",
                     "hi": "टैग, अल्पविराम से", "es": "etiquetas separadas por comas",
                     "fr": "tags séparés par des virgules", "ar": "وسوم مفصولة بفواصل",
                     "pt": "tags separados por vírgulas", "de": "Tags, durch Kommas getrennt",
                     "ja": "タグ（カンマ区切り）"},
    "ph_comment":   {"uk": "твій коментар до датасету", "en": "your comment about the dataset",
                     "zh": "你对该数据集的备注", "hi": "डेटासेट पर आपकी टिप्पणी",
                     "es": "tu comentario sobre el dataset",
                     "fr": "ton commentaire sur le dataset",
                     "ar": "تعليقك على مجموعة البيانات", "pt": "o teu comentário ao dataset",
                     "de": "dein Kommentar zum Dataset", "ja": "データセットへのコメント"},
    "confirm_delete": {"uk": "Видалити {name}?", "en": "Delete {name}?", "zh": "删除 {name}？",
                       "hi": "{name} हटाएँ?", "es": "¿Eliminar {name}?", "fr": "Supprimer {name} ?",
                       "ar": "حذف {name}؟", "pt": "Eliminar {name}?", "de": "{name} löschen?",
                       "ja": "{name} を削除しますか？"},
    "tip_delete_hard": {"uk": "Безповоротно видалити", "en": "Delete irreversibly",
                        "zh": "不可逆地删除", "hi": "अपरिवर्तनीय रूप से हटाएँ",
                        "es": "Eliminar de forma irreversible",
                        "fr": "Supprimer de façon irréversible", "ar": "حذف نهائي",
                        "pt": "Eliminar de forma irreversível", "de": "Endgültig löschen",
                        "ja": "元に戻せない削除"},
    "empty":         {"uk": "Нічого не знайдено.", "en": "Nothing found.", "zh": "未找到任何内容。",
                      "hi": "कुछ नहीं मिला।", "es": "No se encontró nada.", "fr": "Rien trouvé.",
                      "ar": "لم يُعثر على شيء.", "pt": "Nada encontrado.", "de": "Nichts gefunden.",
                      "ja": "何も見つかりません。"},
    "empty_filtered": {"uk": " Спробуй інший фільтр.", "en": " Try another filter.",
                       "zh": "试试其他筛选条件。", "hi": " दूसरा फ़िल्टर आज़माएँ।",
                       "es": " Prueba otro filtro.", "fr": " Essayez un autre filtre.",
                       "ar": " جرّب مرشحًا آخر.", "pt": " Experimenta outro filtro.",
                       "de": " Versuche einen anderen Filter.",
                       "ja": "別のフィルターを試してください。"},
    "empty_first":   {"uk": " Завантаж перший датасет за посиланням нижче.",
                      "en": " Download your first dataset via the link below.",
                      "zh": "通过下方链接下载第一个数据集。",
                      "hi": " नीचे लिंक से पहला डेटासेट डाउनलोड करें।",
                      "es": " Descarga el primer dataset mediante el enlace de abajo.",
                      "fr": " Télécharge le premier dataset via le lien ci-dessous.",
                      "ar": " نزّل أول مجموعة بيانات عبر الرابط أدناه.",
                      "pt": " Descarrega o primeiro dataset através da ligação abaixo.",
                      "de": " Lade das erste Dataset über den Link unten herunter.",
                      "ja": "下のリンクから最初のデータセットをダウンロードしてください。"},
    "sort_asc":      {"uk": " (за зростанням)", "en": " (ascending)", "zh": "（升序）",
                      "hi": " (आरोही)", "es": " (ascendente)", "fr": " (croissant)",
                      "ar": " (تصاعدي)", "pt": " (crescente)", "de": " (aufsteigend)",
                      "ja": "（昇順）"},
    "sort_desc":     {"uk": " (за спаданням)", "en": " (descending)", "zh": "（降序）",
                      "hi": " (अवरोही)", "es": " (descendente)", "fr": " (décroissant)",
                      "ar": " (تنازلي)", "pt": " (decrescente)", "de": " (absteigend)",
                      "ja": "（降順）"},
    "err_size":      {"uk": "Файл більший за 50 МБ.", "en": "File is larger than 50 MB.",
                      "zh": "文件超过 50 MB。", "hi": "फ़ाइल 50 MB से बड़ी है।",
                      "es": "El archivo supera los 50 MB.", "fr": "Le fichier dépasse 50 Mo.",
                      "ar": "الملف أكبر من 50 م.ب.", "pt": "O ficheiro excede 50 MB.",
                      "de": "Die Datei ist größer als 50 MB.",
                      "ja": "ファイルが 50 MB を超えています。"},
    "err_empty":     {"uk": "Порожнє імʼя або вміст.", "en": "Empty name or content.",
                      "zh": "名称或内容为空。", "hi": "खाली नाम या सामग्री।",
                      "es": "Nombre o contenido vacío.", "fr": "Nom ou contenu vide.",
                      "ar": "الاسم أو المحتوى فارغ.", "pt": "Nome ou conteúdo vazio.",
                      "de": "Leerer Name oder leerer Inhalt.", "ja": "名前または内容が空です。"},
    "err_name":      {"uk": "Некоректне імʼя.", "en": "Invalid name.", "zh": "名称无效。",
                      "hi": "अमान्य नाम।", "es": "Nombre no válido.", "fr": "Nom invalide.",
                      "ar": "اسم غير صالح.", "pt": "Nome inválido.", "de": "Ungültiger Name.",
                      "ja": "名前が不正です。"},
    "err_net":       {"uk": "Мережа/HF недоступні — спробуй пізніше.",
                      "en": "Network/HF unavailable — try later.",
                      "zh": "网络/HF 不可用 — 稍后再试。",
                      "hi": "नेटवर्क/HF उपलब्ध नहीं — बाद में कोशिश करें।",
                      "es": "Red/HF no disponible — inténtalo más tarde.",
                      "fr": "Réseau/HF indisponible — réessaie plus tard.",
                      "ar": "الشبكة/HF غير متاحة — حاول لاحقًا.",
                      "pt": "Rede/HF indisponível — tenta mais tarde.",
                      "de": "Netzwerk/HF nicht erreichbar — versuch es später.",
                      "ja": "ネットワーク/HF に接続できません — 後でもう一度。"},
    "err_ssrf":      {"uk": "Цю адресу завантажувати не можна: приватна мережа або службова ціль.",
                      "en": "Downloading this address is not allowed: private network or internal target.",
                      "zh": "不允许下载此地址：私有网络或内部目标。",
                      "hi": "इस पते को डाउनलोड करने की अनुमति नहीं है: निजी नेटवर्क या आंतरिक लक्ष्य।",
                      "es": "No se permite descargar esta dirección: red privada o destino interno.",
                      "fr": "Le téléchargement de cette adresse est interdit : réseau privé ou cible interne.",
                      "ar": "تنزيل هذا العنوان غير مسموح به: شبكة خاصة أو هدف داخلي.",
                      "pt": "Não é permitido descarregar este endereço: rede privada ou destino interno.",
                      "de": "Das Herunterladen dieser Adresse ist nicht erlaubt: privates Netzwerk oder interne Zieladresse.",
                      "ja": "このアドレスのダウンロードは許可されていません：プライベートネットワークまたは内部ターゲットです。"},
    "err_space":     {"uk": "Недостатньо вільного місця на диску для вибраних файлів.",
                      "en": "Not enough free disk space for the selected files.",
                      "zh": "磁盘剩余空间不足以存放所选文件。",
                      "hi": "चयनित फ़ाइलों के लिए डिस्क पर पर्याप्त खाली जगह नहीं है।",
                      "es": "No hay suficiente espacio libre en disco para los archivos seleccionados.",
                      "fr": "Espace disque libre insuffisant pour les fichiers sélectionnés.",
                      "ar": "لا توجد مساحة فارغة كافية على القرص للملفات المحددة.",
                      "pt": "Não há espaço livre suficiente no disco para os ficheiros selecionados.",
                      "de": "Nicht genug freier Festplattenspeicher für die ausgewählten Dateien.",
                      "ja": "選択したファイル用のディスクの空き容量が足りません。"},
    "h2_found":      {"uk": "Знайдені датасети", "en": "Found datasets", "zh": "找到的数据集",
                      "hi": "मिले हुए डेटासेट", "es": "Datasets encontrados",
                      "fr": "Datasets trouvés", "ar": "مجموعات البيانات الموجودة",
                      "pt": "Datasets encontrados", "de": "Gefundene Datasets",
                      "ja": "見つかったデータセット"},
    "ph_search":     {"uk": "пошук: назва, тег, нотатка", "en": "search: name, tag, note",
                      "zh": "搜索：名称、标签、备注", "hi": "खोज: नाम, टैग, नोट",
                      "es": "buscar: nombre, etiqueta, nota",
                      "fr": "recherche : nom, tag, note",
                      "ar": "بحث: الاسم، الوسم، الملاحظة",
                      "pt": "pesquisa: nome, tag, nota",
                      "de": "Suche: Name, Tag, Notiz", "ja": "検索: 名前、タグ、メモ"},
    "filter_btn":    {"uk": "Фільтрувати", "en": "Filter", "zh": "筛选", "hi": "फ़िल्टर करें",
                      "es": "Filtrar", "fr": "Filtrer", "ar": "تصفية", "pt": "Filtrar",
                      "de": "Filtern", "ja": "絞り込む"},
    "no_tags":       {"uk": "Тегів ще немає — додай їх у «Нотатки/теги».",
                      "en": "No tags yet — add them in «Notes/tags».",
                      "zh": "还没有标签 — 请在「备注/标签」中添加。",
                      "hi": "अभी कोई टैग नहीं — उन्हें «नोट्स/टैग» में जोड़ें।",
                      "es": "Aún no hay etiquetas — añádelas en «Notas/etiquetas».",
                      "fr": "Pas encore de tags — ajoute-les dans « Notes/tags ».",
                      "ar": "لا توجد وسوم بعد — أضفها في «ملاحظات/وسوم».",
                      "pt": "Ainda não há tags — adiciona-as em «Notas/tags».",
                      "de": "Noch keine Tags — füge sie in „Notizen/Tags“ hinzu.",
                      "ja": "まだタグがありません — 「メモ/タグ」で追加してください。"},
    "th_examples":   {"uk": "Прикладів", "en": "Examples", "zh": "示例数", "hi": "उदाहरण",
                      "es": "Ejemplos", "fr": "Exemples", "ar": "أمثلة", "pt": "Exemplos",
                      "de": "Beispiele", "ja": "例数"},
    "th_size":       {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                      "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                      "de": "Größe", "ja": "サイズ"},
    "th_changed":    {"uk": "Змінено", "en": "Modified", "zh": "修改于", "hi": "संशोधित",
                      "es": "Modificado", "fr": "Modifié", "ar": "مُعدَّل", "pt": "Modificado",
                      "de": "Geändert", "ja": "更新日時"},
    "th_tags":       {"uk": "Теги", "en": "Tags", "zh": "标签", "hi": "टैग",
                      "es": "Etiquetas", "fr": "Tags", "ar": "الوسوم", "pt": "Tags",
                      "de": "Tags", "ja": "タグ"},
    "h2_url":        {"uk": "Завантажити за посиланням", "en": "Download by link",
                      "zh": "按链接下载", "hi": "लिंक से डाउनलोड",
                      "es": "Descargar por enlace", "fr": "Télécharger par lien",
                      "ar": "تنزيل عبر الرابط", "pt": "Descarregar por ligação",
                      "de": "Per Link herunterladen", "ja": "リンクでダウンロード"},
    "ph_url":        {"uk": "https://… (.jsonl, .tar.gz, будь-який файл)",
                      "en": "https://… (.jsonl, .tar.gz, any file)",
                      "zh": "https://…（.jsonl、.tar.gz、任意文件）",
                      "hi": "https://… (.jsonl, .tar.gz, कोई भी फ़ाइल)",
                      "es": "https://… (.jsonl, .tar.gz, cualquier archivo)",
                      "fr": "https://… (.jsonl, .tar.gz, tout fichier)",
                      "ar": "https://… (.jsonl, .tar.gz, أي ملف)",
                      "pt": "https://… (.jsonl, .tar.gz, qualquer ficheiro)",
                      "de": "https://… (.jsonl, .tar.gz, beliebige Datei)",
                      "ja": "https://… (.jsonl, .tar.gz, 任意のファイル)"},
    "ph_name_optional": {"uk": "імʼя (необовʼязково)", "en": "name (optional)",
                         "zh": "名称（可选）", "hi": "नाम (वैकल्पिक)",
                         "es": "nombre (opcional)", "fr": "nom (facultatif)",
                         "ar": "الاسم (اختياري)", "pt": "nome (opcional)",
                         "de": "Name (optional)", "ja": "名前（任意）"},
    "tip_cap":       {"uk": "Ліміт розміру завантаження, ГБ", "en": "Download size limit, GB",
                      "zh": "下载大小上限（GB）", "hi": "डाउनलोड आकार सीमा, GB",
                      "es": "Límite de tamaño de descarga, GB",
                      "fr": "Limite de taille de téléchargement, Go",
                      "ar": "حد حجم التنزيل، ج.ب", "pt": "Limite de tamanho de download, GB",
                      "de": "Download-Größenlimit, GB", "ja": "ダウンロードサイズ上限（GB）"},
    "start_btn":     {"uk": "Старт", "en": "Start", "zh": "开始", "hi": "शुरू",
                      "es": "Iniciar", "fr": "Démarrer", "ar": "ابدأ", "pt": "Iniciar",
                      "de": "Start", "ja": "スタート"},
    "url_hint":      {"uk": "HuggingFace-репозиторії краще завантажувати через «Огляд репо» після пошуку — там можна вибрати окремі файли або зразок рядків без повного скачування.",
                      "en": "HuggingFace repositories are best downloaded via «Repo review» after a search — there you can pick individual files or a row sample without a full download.",
                      "zh": "HuggingFace 仓库最好在搜索后通过「仓库浏览」下载 — 可在那里选择单个文件或行样本，无需完整下载。",
                      "hi": "HuggingFace रिपॉज़िटरी खोज के बाद «रिपो रिव्यू» से डाउनलोड करना बेहतर है — वहाँ अलग-अलग फ़ाइलें या पंक्ति नमूना चुना जा सकता है, पूर्ण डाउनलोड के बिना।",
                      "es": "Los repositorios de HuggingFace se descargan mejor mediante «Revisión del repo» tras la búsqueda — allí se pueden elegir archivos individuales o una muestra de filas sin descarga completa.",
                      "fr": "Les dépôts HuggingFace se téléchargent mieux via « Aperçu du dépôt » après une recherche — on peut y choisir des fichiers individuels ou un échantillon de lignes sans tout télécharger.",
                      "ar": "تُنزَّل مستودعات HuggingFace بشكل أفضل عبر «استعراض المستودع» بعد البحث — هناك يمكن اختيار ملفات فردية أو عينة صفوف دون تنزيل كامل.",
                      "pt": "Os repositórios HuggingFace descarregam-se melhor via «Revisão do repo» após a pesquisa — aí se podem escolher ficheiros individuais ou uma amostra de linhas sem descarregar tudo.",
                      "de": "HuggingFace-Repositories lädt man am besten über die „Repo-Ansicht“ nach der Suche herunter — dort lassen sich einzelne Dateien oder ein Zeilenmuster ohne vollständigen Download wählen.",
                      "ja": "HuggingFace リポジトリは検索後に「リポジトリ概観」からダウンロードするのが最適です。そこではファイル単位や行サンプルを選べ、完全なダウンロードは不要です。"},
    "h2_autosearch": {"uk": "Автопошук нових датасетів", "en": "Auto-search for new datasets",
                      "zh": "自动搜索新数据集", "hi": "नए डेटासेट की स्वतः खोज",
                      "es": "Búsqueda automática de nuevos datasets",
                      "fr": "Recherche automatique de nouveaux jeux de données",
                      "ar": "بحث تلقائي عن مجموعات بيانات جديدة",
                      "pt": "Pesquisa automática de novos datasets",
                      "de": "Automatische Suche nach neuen Datensätzen",
                      "ja": "新しいデータセットの自動検索"},
    "ph_search2":    {"uk": "напр. blender python, ukrainian tts, cadquery",
                      "en": "e.g. blender python, ukrainian tts, cadquery",
                      "zh": "例如 blender python、ukrainian tts、cadquery",
                      "hi": "जैसे blender python, ukrainian tts, cadquery",
                      "es": "p. ej. blender python, ukrainian tts, cadquery",
                      "fr": "p. ex. blender python, ukrainian tts, cadquery",
                      "ar": "مثال: blender python، ukrainian tts، cadquery",
                      "pt": "ex.: blender python, ukrainian tts, cadquery",
                      "de": "z. B. blender python, ukrainian tts, cadquery",
                      "ja": "例: blender python、ukrainian tts、cadquery"},
    "search_btn":    {"uk": "Шукати", "en": "Search", "zh": "搜索", "hi": "खोजें",
                      "es": "Buscar", "fr": "Chercher", "ar": "ابحث", "pt": "Procurar",
                      "de": "Suchen", "ja": "検索"},
    "preset_new":    {"uk": "Що нового", "en": "What's new", "zh": "最新内容", "hi": "नया क्या है",
                      "es": "Novedades", "fr": "Nouveautés", "ar": "الجديد", "pt": "Novidades",
                      "de": "Neuigkeiten", "ja": "新着"},
    "preset_trend":  {"uk": "Тренди", "en": "Trending", "zh": "趋势", "hi": "ट्रेंड",
                      "es": "Tendencias", "fr": "Tendances", "ar": "الرائج",
                      "pt": "Tendências", "de": "Trends", "ja": "トレンド"},
    "preset_top":    {"uk": "Найпопулярніші", "en": "Most popular", "zh": "最热门",
                      "hi": "सबसे लोकप्रिय", "es": "Más populares",
                      "fr": "Les plus populaires", "ar": "الأكثر شيوعًا",
                      "pt": "Mais populares", "de": "Beliebteste", "ja": "人気"},
    "autosearch_hint": {"uk": "Шукає одночасно на HuggingFace (датасети) та GitHub (репозиторії). {note}",
                        "en": "Searches HuggingFace (datasets) and GitHub (repositories) at once. {note}",
                        "zh": "同时在 HuggingFace（数据集）和 GitHub（仓库）搜索。{note}",
                        "hi": "एक साथ HuggingFace (डेटासेट) और GitHub (रिपॉज़िटरी) पर खोजता है। {note}",
                        "es": "Busca a la vez en HuggingFace (datasets) y GitHub (repositorios). {note}",
                        "fr": "Cherche à la fois sur HuggingFace (datasets) et GitHub (dépôts). {note}",
                        "ar": "يبحث في HuggingFace (مجموعات البيانات) و GitHub (المستودعات) في آن واحد. {note}",
                        "pt": "Procura em simultâneo no HuggingFace (datasets) e no GitHub (repositórios). {note}",
                        "de": "Durchsucht gleichzeitig HuggingFace (Datasets) und GitHub (Repositories). {note}",
                        "ja": "HuggingFace（データセット）と GitHub（リポジトリ）を同時に検索します。{note}"},
    "h2_upload":     {"uk": "Ручне завантаження", "en": "Manual upload", "zh": "手动上传",
                      "hi": "मैन्युअल अपलोड", "es": "Subida manual",
                      "fr": "Téléversement manuel", "ar": "رفع يدوي",
                      "pt": "Upload manual", "de": "Manuelles Hochladen", "ja": "手動アップロード"},
    "ph_file_name":  {"uk": "імʼя файлу, напр. faq-ua", "en": "file name, e.g. faq-ua",
                      "zh": "文件名，例如 faq-ua", "hi": "फ़ाइल नाम, जैसे faq-ua",
                      "es": "nombre de archivo, p. ej. faq-ua",
                      "fr": "nom de fichier, p. ex. faq-ua",
                      "ar": "اسم الملف، مثل faq-ua", "pt": "nome do ficheiro, ex.: faq-ua",
                      "de": "Dateiname, z. B. faq-ua", "ja": "ファイル名（例: faq-ua）"},
    "ph_paste":      {"uk": "…або встав вміст JSONL сюди (альтернатива файлу)",
                      "en": "…or paste JSONL content here (alternative to a file)",
                      "zh": "…或将 JSONL 内容粘贴到此处（文件的替代）",
                      "hi": "…या JSONL सामग्री यहाँ पेस्ट करें (फ़ाइल का विकल्प)",
                      "es": "…o pega aquí el contenido JSONL (alternativa al archivo)",
                      "fr": "…ou colle ici le contenu JSONL (alternative au fichier)",
                      "ar": "…أو الصق محتوى JSONL هنا (بديل عن الملف)",
                      "pt": "…ou cola aqui o conteúdo JSONL (alternativa ao ficheiro)",
                      "de": "…oder JSONL-Inhalt hier einfügen (Alternative zur Datei)",
                      "ja": "…または JSONL の内容をここに貼り付け（ファイルの代わり）"},
    "ph_tags_opt":   {"uk": "теги через кому (необовʼязково)",
                      "en": "tags, comma-separated (optional)",
                      "zh": "标签，逗号分隔（可选）",
                      "hi": "टैग, अल्पविराम से (वैकल्पिक)",
                      "es": "etiquetas separadas por comas (opcional)",
                      "fr": "tags séparés par des virgules (facultatif)",
                      "ar": "وسوم مفصولة بفواصل (اختياري)",
                      "pt": "tags separados por vírgulas (opcional)",
                      "de": "Tags, durch Kommas getrennt (optional)",
                      "ja": "タグ（カンマ区切り、任意）"},
    "upload_btn":    {"uk": "Завантажити", "en": "Upload", "zh": "上传", "hi": "अपलोड करें",
                      "es": "Subir", "fr": "Téléverser", "ar": "ارفع", "pt": "Carregar",
                      "de": "Hochladen", "ja": "アップロード"},
    "upload_format": {"uk": "Формат JSONL — один JSON-обʼєкт на рядок: {a} або ShareGPT {b}.",
                      "en": "JSONL format — one JSON object per line: {a} or ShareGPT {b}.",
                      "zh": "JSONL 格式 — 每行一个 JSON 对象：{a} 或 ShareGPT {b}。",
                      "hi": "JSONL प्रारूप — प्रति पंक्ति एक JSON ऑब्जेक्ट: {a} या ShareGPT {b}।",
                      "es": "Formato JSONL — un objeto JSON por línea: {a} o ShareGPT {b}.",
                      "fr": "Format JSONL — un objet JSON par ligne : {a} ou ShareGPT {b}.",
                      "ar": "صيغة JSONL — كائن JSON واحد في كل سطر: {a} أو ShareGPT {b}.",
                      "pt": "Formato JSONL — um objeto JSON por linha: {a} ou ShareGPT {b}.",
                      "de": "JSONL-Format — ein JSON-Objekt pro Zeile: {a} oder ShareGPT {b}.",
                      "ja": "JSONL 形式 — 1 行に 1 つの JSON オブジェクト: {a} または ShareGPT {b}。"},
    "title_new":     {"uk": "Що нового на HuggingFace", "en": "What's new on HuggingFace",
                      "zh": "HuggingFace 上的最新内容", "hi": "HuggingFace पर नया क्या है",
                      "es": "Novedades en HuggingFace", "fr": "Nouveautés sur HuggingFace",
                      "ar": "الجديد على HuggingFace", "pt": "Novidades no HuggingFace",
                      "de": "Neuigkeiten auf HuggingFace", "ja": "HuggingFace の新着"},
    "title_trend":   {"uk": "Тренди HuggingFace", "en": "HuggingFace trends",
                      "zh": "HuggingFace 趋势", "hi": "HuggingFace ट्रेंड",
                      "es": "Tendencias de HuggingFace", "fr": "Tendances HuggingFace",
                      "ar": "الرائج على HuggingFace", "pt": "Tendências do HuggingFace",
                      "de": "HuggingFace-Trends", "ja": "HuggingFace のトレンド"},
    "title_top":     {"uk": "Найпопулярніші датасети", "en": "Most popular datasets",
                      "zh": "最热门数据集", "hi": "सबसे लोकप्रिय डेटासेट",
                      "es": "Los datasets más populares",
                      "fr": "Les datasets les plus populaires",
                      "ar": "أكثر مجموعات البيانات شيوعًا",
                      "pt": "Os datasets mais populares", "de": "Beliebteste Datasets",
                      "ja": "最人気のデータセット"},
    "title_results": {"uk": "Результати: {q}", "en": "Results: {q}", "zh": "结果：{q}",
                      "hi": "परिणाम: {q}", "es": "Resultados: {q}", "fr": "Résultats : {q}",
                      "ar": "النتائج: {q}", "pt": "Resultados: {q}", "de": "Ergebnisse: {q}",
                      "ja": "結果: {q}"},
    "bar_format":    {"uk": "Формат: ", "en": "Format: ", "zh": "格式：", "hi": "प्रारूप: ",
                      "es": "Formato: ", "fr": "Format : ", "ar": "التنسيق: ",
                      "pt": "Formato: ", "de": "Format: ", "ja": "形式："},
    "bar_type":      {"uk": "Тип: ", "en": "Type: ", "zh": "类型：", "hi": "प्रकार: ",
                      "es": "Tipo: ", "fr": "Type : ", "ar": "النوع: ", "pt": "Tipo: ",
                      "de": "Typ: ", "ja": "種類："},
    "bar_tasks":     {"uk": "Завдання: ", "en": "Tasks: ", "zh": "任务：", "hi": "कार्य: ",
                      "es": "Tareas: ", "fr": "Tâches : ", "ar": "المهام: ", "pt": "Tarefas: ",
                      "de": "Aufgaben: ", "ja": "タスク："},
    "card_hf_meta":  {"uk": "Завантаження: {dl} · Лайки: {likes} · {date}",
                      "en": "Downloads: {dl} · Likes: {likes} · {date}",
                      "zh": "下载: {dl} · 点赞: {likes} · {date}",
                      "hi": "डाउनलोड: {dl} · लाइक: {likes} · {date}",
                      "es": "Descargas: {dl} · Me gusta: {likes} · {date}",
                      "fr": "Téléchargements : {dl} · J'aime : {likes} · {date}",
                      "ar": "التنزيلات: {dl} · الإعجابات: {likes} · {date}",
                      "pt": "Downloads: {dl} · Gostos: {likes} · {date}",
                      "de": "Downloads: {dl} · Likes: {likes} · {date}",
                      "ja": "ダウンロード: {dl} · いいね: {likes} · {date}"},
    "card_trend":    {"uk": " · тренд {n}", "en": " · trend {n}", "zh": " · 趋势 {n}",
                      "hi": " · ट्रेंड {n}", "es": " · tendencia {n}",
                      "fr": " · tendance {n}", "ar": " · ترند {n}",
                      "pt": " · tendência {n}", "de": " · Trend {n}",
                      "ja": " · トレンド {n}"},
    "review_download": {"uk": "Огляд і завантаження", "en": "Review and download",
                        "zh": "浏览并下载", "hi": "समीक्षा और डाउनलोड",
                        "es": "Revisar y descargar", "fr": "Aperçu et téléchargement",
                        "ar": "استعراض وتنزيل", "pt": "Rever e descarregar",
                        "de": "Ansehen und herunterladen", "ja": "概観してダウンロード"},
    "card_gh_meta":  {"uk": "Зірок: {stars} · {lang} · push {date}",
                      "en": "Stars: {stars} · {lang} · push {date}",
                      "zh": "星标: {stars} · {lang} · push {date}",
                      "hi": "स्टार: {stars} · {lang} · push {date}",
                      "es": "Estrellas: {stars} · {lang} · push {date}",
                      "fr": "Étoiles : {stars} · {lang} · push {date}",
                      "ar": "النجوم: {stars} · {lang} · push {date}",
                      "pt": "Estrelas: {stars} · {lang} · push {date}",
                      "de": "Sterne: {stars} · {lang} · push {date}",
                      "ja": "スター: {stars} · {lang} · push {date}"},
    "clone_btn":     {"uk": "Клонувати як датасет", "en": "Clone as dataset",
                      "zh": "克隆为数据集", "hi": "डेटासेट के रूप में क्लोन करें",
                      "es": "Clonar como dataset", "fr": "Cloner comme dataset",
                      "ar": "استنساخ كمجموعة بيانات", "pt": "Clonar como dataset",
                      "de": "Als Dataset klonen", "ja": "データセットとしてクローン"},
    "search_empty":  {"uk": "Нічого не знайдено. {note}", "en": "Nothing found. {note}",
                      "zh": "未找到任何内容。{note}", "hi": "कुछ नहीं मिला। {note}",
                      "es": "No se encontró nada. {note}", "fr": "Rien trouvé. {note}",
                      "ar": "لم يُعثر على شيء. {note}", "pt": "Nada encontrado. {note}",
                      "de": "Nichts gefunden. {note}", "ja": "何も見つかりません。{note}"},
    "search_sub":    {"uk": "HuggingFace датасети + GitHub репозиторії — безкоштовні публічні API",
                      "en": "HuggingFace datasets + GitHub repositories — free public APIs",
                      "zh": "HuggingFace 数据集 + GitHub 仓库 — 免费公开 API",
                      "hi": "HuggingFace डेटासेट + GitHub रिपॉज़िटरी — मुफ़्त सार्वजनिक API",
                      "es": "Datasets de HuggingFace + repositorios de GitHub — API públicas gratuitas",
                      "fr": "Datasets HuggingFace + dépôts GitHub — API publiques gratuites",
                      "ar": "مجموعات بيانات HuggingFace + مستودعات GitHub — واجهات برمجة عامة مجانية",
                      "pt": "Datasets HuggingFace + repositórios GitHub — APIs públicas gratuitas",
                      "de": "HuggingFace-Datasets + GitHub-Repositories — kostenlose öffentliche APIs",
                      "ja": "HuggingFace データセット + GitHub リポジトリ — 無料の公開 API"},
    "ph_query":      {"uk": "запит", "en": "query", "zh": "查询", "hi": "क्वेरी",
                      "es": "consulta", "fr": "requête", "ar": "استعلام", "pt": "consulta",
                      "de": "Abfrage", "ja": "クエリ"},
    "preset_new_short": {"uk": "Нові", "en": "New", "zh": "最新", "hi": "नए", "es": "Nuevos",
                         "fr": "Nouveaux", "ar": "جديدة", "pt": "Novos", "de": "Neue",
                         "ja": "新着"},
    "preset_top_short": {"uk": "Топ", "en": "Top", "zh": "热门", "hi": "टॉप", "es": "Top",
                         "fr": "Top", "ar": "الأفضل", "pt": "Top", "de": "Top", "ja": "トップ"},
    "back_list_all": {"uk": "До списку датасетів", "en": "Back to the dataset list",
                      "zh": "返回数据集列表", "hi": "डेटासेट सूची पर वापस",
                      "es": "Volver a la lista de datasets",
                      "fr": "Retour à la liste des datasets",
                      "ar": "العودة إلى قائمة مجموعات البيانات",
                      "pt": "Voltar à lista de datasets", "de": "Zurück zur Dataset-Liste",
                      "ja": "データセット一覧へ"},
    "page_search":   {"uk": "Пошук датасетів", "en": "Dataset search", "zh": "数据集搜索",
                      "hi": "डेटासेट खोज", "es": "Búsqueda de datasets",
                      "fr": "Recherche de datasets",
                      "ar": "البحث عن مجموعات البيانات", "pt": "Pesquisa de datasets",
                      "de": "Dataset-Suche", "ja": "データセット検索"},
    "err_repo_unavail": {"uk": "Репозиторій недоступний: {ex}", "en": "Repository unavailable: {ex}",
                         "zh": "仓库不可用：{ex}", "hi": "रिपॉज़िटरी उपलब्ध नहीं: {ex}",
                         "es": "Repositorio no disponible: {ex}",
                         "fr": "Dépôt indisponible : {ex}", "ar": "المستودع غير متاح: {ex}",
                         "pt": "Repositório indisponível: {ex}",
                         "de": "Repository nicht erreichbar: {ex}",
                         "ja": "リポジトリを利用できません: {ex}"},
    "err_tree_unavail": {"uk": "Дерево файлів недоступне: {ex}", "en": "File tree unavailable: {ex}",
                         "zh": "文件树不可用：{ex}", "hi": "फ़ाइल ट्री उपलब्ध नहीं: {ex}",
                         "es": "Árbol de archivos no disponible: {ex}",
                         "fr": "Arborescence indisponible : {ex}",
                         "ar": "شجرة الملفات غير متاحة: {ex}",
                         "pt": "Árvore de ficheiros indisponível: {ex}",
                         "de": "Dateibaum nicht erreichbar: {ex}",
                         "ja": "ファイルツリーを利用できません: {ex}"},
    "card_likes":    {"uk": "Лайки: {n}", "en": "Likes: {n}", "zh": "点赞: {n}",
                      "hi": "लाइक: {n}", "es": "Me gusta: {n}", "fr": "J'aime : {n}",
                      "ar": "الإعجابات: {n}", "pt": "Gostos: {n}", "de": "Likes: {n}",
                      "ja": "いいね: {n}"},
    "card_downloads": {"uk": "Завантаження: {dl}", "en": "Downloads: {dl}",
                       "zh": "下载: {dl}", "hi": "डाउनलोड: {dl}", "es": "Descargas: {dl}",
                       "fr": "Téléchargements : {dl}", "ar": "التنزيلات: {dl}",
                       "pt": "Downloads: {dl}", "de": "Downloads: {dl}",
                       "ja": "ダウンロード: {dl}"},
    "card_license":  {"uk": "Ліцензія: {lic}", "en": "License: {lic}", "zh": "许可证: {lic}",
                      "hi": "लाइसेंस: {lic}", "es": "Licencia: {lic}", "fr": "Licence : {lic}",
                      "ar": "الترخيص: {lic}", "pt": "Licença: {lic}", "de": "Lizenz: {lic}",
                      "ja": "ライセンス: {lic}"},
    "more_files":    {"uk": "… і ще {n} файлів (уточни підпапкою)",
                      "en": "… and {n} more files (narrow down with a subfolder)",
                      "zh": "…还有 {n} 个文件（可用子文件夹缩小范围）",
                      "hi": "…और {n} फ़ाइलें (सबफ़ोल्डर से संकीर्ण करें)",
                      "es": "… y {n} archivos más (acota con una subcarpeta)",
                      "fr": "… et {n} fichiers de plus (précise avec un sous-dossier)",
                      "ar": "…و {n} ملفات إضافية (حدّد بمجلد فرعي)",
                      "pt": "… e mais {n} ficheiros (afina com uma subpasta)",
                      "de": "… und {n} weitere Dateien (mit Unterordner eingrenzen)",
                      "ja": "…他 {n} ファイル（サブフォルダで絞り込み）"},
    "tip_limit":     {"uk": "Скільки рядків витягнути у .jsonl",
                      "en": "How many rows to extract into .jsonl",
                      "zh": "提取到 .jsonl 的行数",
                      "hi": ".jsonl में कितनी पंक्तियाँ निकालनी हैं",
                      "es": "Cuántas filas extraer al .jsonl",
                      "fr": "Nombre de lignes à extraire en .jsonl",
                      "ar": "كم عدد الصفوف لاستخراجها إلى .jsonl",
                      "pt": "Quantas linhas extrair para .jsonl",
                      "de": "Wie viele Zeilen in .jsonl extrahieren",
                      "ja": ".jsonl に抽出する行数"},
    "extract_sample": {"uk": "Витягнути зразок", "en": "Extract sample", "zh": "提取样本",
                       "hi": "नमूना निकालें", "es": "Extraer muestra",
                       "fr": "Extraire un échantillon", "ar": "استخراج عينة",
                       "pt": "Extrair amostra", "de": "Muster extrahieren",
                       "ja": "サンプルを抽出"},
    "sample_hint":   {"uk": "Пише рядки як JSONL у список датасетів — готово для тренування. Для дуже великих датасетів viewer може бути недоступний — тоді качай файли.",
                      "en": "Writes rows as JSONL into the dataset list — ready for training. For very large datasets the viewer may be unavailable — download files instead.",
                      "zh": "将行写为 JSONL 存入数据集列表 — 即可用于训练。非常大的数据集查看器可能不可用 — 那就下载文件。",
                      "hi": "पंक्तियों को JSONL के रूप में डेटासेट सूची में लिखता है — प्रशिक्षण के लिए तैयार। बहुत बड़े डेटासेट के लिए व्यूअर अनुपलब्ध हो सकता है — तब फ़ाइलें डाउनलोड करें।",
                      "es": "Escribe las filas como JSONL en la lista de datasets — listo para entrenar. En datasets muy grandes el visor puede no estar disponible — descarga los archivos entonces.",
                      "fr": "Écrit les lignes en JSONL dans la liste des datasets — prêt pour l'entraînement. Pour les très grands datasets, le viewer peut être indisponible — télécharge alors les fichiers.",
                      "ar": "يكتب الصفوف بصيغة JSONL في قائمة مجموعات البيانات — جاهز للتدريب. مع المجموعات الكبيرة جدًا قد لا يكون العارض متاحًا — نزّل الملفات حينها.",
                      "pt": "Escreve as linhas como JSONL na lista de datasets — pronto para treinar. Em datasets muito grandes o viewer pode estar indisponível — nesse caso descarrega os ficheiros.",
                      "de": "Schreibt Zeilen als JSONL in die Dataset-Liste — bereit fürs Training. Bei sehr großen Datasets ist der Viewer evtl. nicht verfügbar — dann Dateien herunterladen.",
                      "ja": "行を JSONL としてデータセット一覧に書き込みます — 学習にそのまま使えます。非常に大きなデータセットではビューアが使えない場合があります — その場合はファイルをダウンロードしてください。"},
    "no_viewer":     {"uk": "Переглядач рядків (datasets-server) для цього репо недоступний — використовуй завантаження файлів.",
                      "en": "The row viewer (datasets-server) is unavailable for this repo — use file download.",
                      "zh": "此仓库的行查看器（datasets-server）不可用 — 请使用文件下载。",
                      "hi": "इस रिपो के लिए पंक्ति व्यूअर (datasets-server) अनुपलब्ध है — फ़ाइल डाउनलोड का उपयोग करें।",
                      "es": "El visor de filas (datasets-server) no está disponible para este repo — usa la descarga de archivos.",
                      "fr": "Le visualiseur de lignes (datasets-server) est indisponible pour ce dépôt — utilise le téléchargement de fichiers.",
                      "ar": "عارض الصفوف (datasets-server) غير متاح لهذا المستودع — استخدم تنزيل الملفات.",
                      "pt": "O visualizador de linhas (datasets-server) está indisponível para este repo — usa o download de ficheiros.",
                      "de": "Der Zeilen-Viewer (datasets-server) ist für dieses Repo nicht verfügbar — nutze den Datei-Download.",
                      "ja": "このリポジトリの行ビューア（datasets-server）は利用できません — ファイルのダウンロードを使用してください。"},
    "ph_mask":       {"uk": "маска, напр. *_llamafactory_text/*",
                      "en": "mask, e.g. *_llamafactory_text/*",
                      "zh": "掩码，例如 *_llamafactory_text/*",
                      "hi": "मास्क, जैसे *_llamafactory_text/*",
                      "es": "máscara, p. ej. *_llamafactory_text/*",
                      "fr": "masque, p. ex. *_llamafactory_text/*",
                      "ar": "قناع، مثل *_llamafactory_text/*",
                      "pt": "máscara, ex.: *_llamafactory_text/*",
                      "de": "Maske, z. B. *_llamafactory_text/*",
                      "ja": "マスク（例: *_llamafactory_text/*）"},
    "tip_cap_short": {"uk": "Ліміт, ГБ", "en": "Limit, GB", "zh": "上限（GB）", "hi": "सीमा, GB",
                      "es": "Límite, GB", "fr": "Limite, Go", "ar": "الحد، ج.ب",
                      "pt": "Limite, GB", "de": "Limit, GB", "ja": "上限（GB）"},
    "dl_mask":       {"uk": "Завантажити за маскою", "en": "Download by mask",
                      "zh": "按掩码下载", "hi": "मास्क से डाउनलोड करें",
                      "es": "Descargar por máscara", "fr": "Télécharger par masque",
                      "ar": "تنزيل حسب القناع", "pt": "Descarregar por máscara",
                      "de": "Nach Maske herunterladen", "ja": "マスクでダウンロード"},
    "mask_hint":     {"uk": "…або познач галочки і натисни «Завантажити вибране».",
                      "en": "…or tick the checkboxes and press «Download selected».",
                      "zh": "…或勾选复选框并点击「下载所选」。",
                      "hi": "…या चेकबॉक्स पर निशान लगाएँ और «चयनित डाउनलोड करें» दबाएँ।",
                      "es": "…o marca las casillas y pulsa «Descargar seleccionados».",
                      "fr": "…ou coche les cases et appuie sur « Télécharger la sélection ».",
                      "ar": "…أو ضع علامات في مربعات الاختيار واضغط «تنزيل المحدد».",
                      "pt": "…ou marca as caixas e prime «Descarregar selecionados».",
                      "de": "…oder setze Häkchen und klicke auf „Auswahl herunterladen“.",
                      "ja": "…またはチェックを入れて「選択をダウンロード」を押してください。"},
    "th_file":       {"uk": "Файл", "en": "File", "zh": "文件", "hi": "फ़ाइल",
                      "es": "Archivo", "fr": "Fichier", "ar": "الملف", "pt": "Ficheiro",
                      "de": "Datei", "ja": "ファイル"},
    "dl_selected":   {"uk": "Завантажити вибране", "en": "Download selected",
                      "zh": "下载所选", "hi": "चयनित डाउनलोड करें",
                      "es": "Descargar seleccionados", "fr": "Télécharger la sélection",
                      "ar": "تنزيل المحدد", "pt": "Descarregar selecionados",
                      "de": "Auswahl herunterladen", "ja": "選択をダウンロード"},
    "overview_prefix": {"uk": "Огляд: {repo}", "en": "Review: {repo}", "zh": "浏览：{repo}",
                        "hi": "समीक्षा: {repo}", "es": "Revisión: {repo}",
                        "fr": "Aperçu : {repo}", "ar": "استعراض: {repo}", "pt": "Rever: {repo}",
                        "de": "Ansicht: {repo}", "ja": "概観: {repo}"},
    "choose_method": {"uk": "Вибери спосіб завантаження", "en": "Choose a download method",
                      "zh": "选择下载方式", "hi": "डाउनलोड का तरीका चुनें",
                      "es": "Elige el método de descarga",
                      "fr": "Choisis la méthode de téléchargement",
                      "ar": "اختر طريقة التنزيل", "pt": "Escolhe o método de download",
                      "de": "Download-Methode wählen", "ja": "ダウンロード方法を選択"},
    "h2_sample":     {"uk": "Зразок рядків у .jsonl", "en": "Row sample into .jsonl",
                      "zh": "行样本存为 .jsonl", "hi": ".jsonl में पंक्ति नमूना",
                      "es": "Muestra de filas en .jsonl",
                      "fr": "Échantillon de lignes en .jsonl",
                      "ar": "عينة صفوف إلى .jsonl", "pt": "Amostra de linhas em .jsonl",
                      "de": "Zeilenmuster in .jsonl", "ja": "行サンプルを .jsonl に"},
    "h2_files":      {"uk": "Файли репозиторію", "en": "Repository files", "zh": "仓库文件",
                      "hi": "रिपॉज़िटरी फ़ाइलें", "es": "Archivos del repositorio",
                      "fr": "Fichiers du dépôt", "ar": "ملفات المستودع",
                      "pt": "Ficheiros do repositório", "de": "Repository-Dateien",
                      "ja": "リポジトリのファイル"},
    "total_size_note": {"uk": "Повний обсяг файлів: <b>{size}</b> (без каталогів-піддиректорій поза деревом)",
                        "en": "Total file size: <b>{size}</b> (excluding subdirectories outside the tree)",
                        "zh": "文件总大小: <b>{size}</b>（不含树外的子目录）",
                        "hi": "कुल फ़ाइल आकार: <b>{size}</b> (ट्री के बाहर की सबडायरेक्टरियों को छोड़कर)",
                        "es": "Tamaño total de archivos: <b>{size}</b> (sin subdirectorios fuera del árbol)",
                        "fr": "Taille totale des fichiers : <b>{size}</b> (hors sous-répertoires hors de l'arborescence)",
                        "ar": "الحجم الإجمالي للملفات: <b>{size}</b> (دون المجلدات الفرعية خارج الشجرة)",
                        "pt": "Tamanho total dos ficheiros: <b>{size}</b> (sem subdiretórios fora da árvore)",
                        "de": "Gesamtgröße der Dateien: <b>{size}</b> (ohne Unterordner außerhalb des Baums)",
                        "ja": "ファイル合計サイズ: <b>{size}</b>（ツリー外のサブディレクトリは除く）"},
    "dl_all":        {"uk": "Завантажити ВЕСЬ репозиторій (з урахуванням ліміту)",
                      "en": "Download the ENTIRE repository (respecting the limit)",
                      "zh": "下载整个仓库（遵守上限）",
                      "hi": "पूरा रिपॉज़िटरी डाउनलोड करें (सीमा के अनुसार)",
                      "es": "Descargar TODO el repositorio (respetando el límite)",
                      "fr": "Télécharger TOUT le dépôt (en respectant la limite)",
                      "ar": "تنزيل المستودع بأكمله (مع مراعاة الحد)",
                      "pt": "Descarregar TODO o repositório (respeitando o limite)",
                      "de": "Das GESAMTE Repository herunterladen (unter Beachtung des Limits)",
                      "ja": "リポジトリ全体をダウンロード（上限を考慮）"},
    "back_search":   {"uk": "До пошуку", "en": "Back to search", "zh": "返回搜索",
                      "hi": "खोज पर वापस", "es": "Volver a la búsqueda",
                      "fr": "Retour à la recherche", "ar": "العودة إلى البحث",
                      "pt": "Voltar à pesquisa", "de": "Zurück zur Suche", "ja": "検索へ戻る"},
    "back_list":     {"uk": "До списку", "en": "Back to the list", "zh": "返回列表",
                      "hi": "सूची पर वापस", "es": "Volver a la lista",
                      "fr": "Retour à la liste", "ar": "العودة إلى القائمة",
                      "pt": "Voltar à lista", "de": "Zurück zur Liste", "ja": "一覧へ戻る"},
    "page_overview": {"uk": "Огляд датасету", "en": "Dataset review", "zh": "数据集浏览",
                      "hi": "डेटासेट समीक्षा", "es": "Revisión del dataset",
                      "fr": "Aperçu du dataset", "ar": "استعراض مجموعة البيانات",
                      "pt": "Rever dataset", "de": "Dataset-Ansicht", "ja": "データセット概観"},
    "save_tags":     {"uk": "Зберегти теги", "en": "Save tags", "zh": "保存标签",
                      "hi": "टैग सहेजें", "es": "Guardar etiquetas",
                      "fr": "Enregistrer les tags", "ar": "حفظ الوسوم", "pt": "Guardar tags",
                      "de": "Tags speichern", "ja": "タグを保存"},
    "ph_comment_short": {"uk": "твій коментар", "en": "your comment", "zh": "你的备注",
                         "hi": "आपकी टिप्पणी", "es": "tu comentario", "fr": "ton commentaire",
                         "ar": "تعليقك", "pt": "o teu comentário", "de": "dein Kommentar",
                         "ja": "あなたのコメント"},
    "save_note":     {"uk": "Зберегти нотатку", "en": "Save note", "zh": "保存备注",
                      "hi": "नोट सहेजें", "es": "Guardar nota", "fr": "Enregistrer la note",
                      "ar": "حفظ الملاحظة", "pt": "Guardar nota", "de": "Notiz speichern",
                      "ja": "メモを保存"},
    "h2_files_n":    {"uk": "Файли ({n})", "en": "Files ({n})", "zh": "文件（{n}）",
                      "hi": "फ़ाइलें ({n})", "es": "Archivos ({n})", "fr": "Fichiers ({n})",
                      "ar": "الملفات ({n})", "pt": "Ficheiros ({n})", "de": "Dateien ({n})",
                      "ja": "ファイル（{n}）"},
    "h2_flatten":    {"uk": "Витягнути .jsonl у загальний список",
                      "en": "Extract .jsonl into the common list",
                      "zh": "将 .jsonl 提取到总列表",
                      "hi": ".jsonl को सामान्य सूची में निकालें",
                      "es": "Extraer .jsonl a la lista común",
                      "fr": "Extraire le .jsonl vers la liste commune",
                      "ar": "استخراج .jsonl إلى القائمة المشتركة",
                      "pt": "Extrair .jsonl para a lista comum",
                      "de": ".jsonl in die gemeinsame Liste extrahieren",
                      "ja": ".jsonl を共通リストへ抽出"},
    "flatten_btn":   {"uk": "Витягнути як плаский .jsonl", "en": "Extract as flat .jsonl",
                      "zh": "提取为扁平 .jsonl", "hi": "फ्लैट .jsonl के रूप में निकालें",
                      "es": "Extraer como .jsonl plano", "fr": "Extraire en .jsonl plat",
                      "ar": "استخراج كـ .jsonl مسطح", "pt": "Extrair como .jsonl plano",
                      "de": "Als flaches .jsonl extrahieren", "ja": "フラットな .jsonl として抽出"},
    "flatten_hint":  {"uk": "Копіює файл під імʼям «{folder}__<файл>.jsonl» — зʼявиться у виборі датасетів для створення моделі.",
                      "en": "Copies the file under the name «{folder}__<file>.jsonl» — it will appear in the dataset picker for model creation.",
                      "zh": "以「{folder}__<file>.jsonl」之名复制文件 — 会出现在创建模型时的数据集选择中。",
                      "hi": "फ़ाइल को «{folder}__<file>.jsonl» नाम से कॉपी करता है — मॉडल निर्माण हेतु डेटासेट चयन में दिखेगा।",
                      "es": "Copia el archivo con el nombre «{folder}__<archivo>.jsonl» — aparecerá en la selección de datasets para crear el modelo.",
                      "fr": "Copie le fichier sous le nom « {folder}__<fichier>.jsonl » — il apparaîtra dans le choix des datasets pour créer un modèle.",
                      "ar": "ينسخ الملف باسم «{folder}__<ملف>.jsonl» — سيظهر في اختيار مجموعات البيانات لإنشاء النموذج.",
                      "pt": "Copia o ficheiro com o nome «{folder}__<ficheiro>.jsonl» — aparecerá na escolha de datasets para criar o modelo.",
                      "de": "Kopiert die Datei unter dem Namen „{folder}__<Datei>.jsonl“ — erscheint in der Dataset-Auswahl zur Modellerstellung.",
                      "ja": "ファイルを「{folder}__<ファイル>.jsonl」という名前でコピーします — モデル作成時のデータセット選択に表示されます。"},
    "no_examples":   {"uk": "Не розпізнано прикладів — перевірте формат JSONL.",
                      "en": "No examples recognized — check the JSONL format.",
                      "zh": "未识别出示例 — 请检查 JSONL 格式。",
                      "hi": "कोई उदाहरण नहीं पहचाना गया — JSONL प्रारूप जाँचें।",
                      "es": "No se reconocieron ejemplos — comprueba el formato JSONL.",
                      "fr": "Aucun exemple reconnu — vérifie le format JSONL.",
                      "ar": "لم يتم التعرف على أمثلة — تحقق من صيغة JSONL.",
                      "pt": "Nenhum exemplo reconhecido — verifica o formato JSONL.",
                      "de": "Keine Beispiele erkannt — JSONL-Format prüfen.",
                      "ja": "例を認識できませんでした — JSONL 形式を確認してください。"},
    "h2_examples":   {"uk": "Приклади ({n})", "en": "Examples ({n})", "zh": "示例（{n}）",
                      "hi": "उदाहरण ({n})", "es": "Ejemplos ({n})", "fr": "Exemples ({n})",
                      "ar": "الأمثلة ({n})", "pt": "Exemplos ({n})", "de": "Beispiele ({n})",
                      "ja": "例（{n}）"},
    "view_title":    {"uk": "Датасет: {name}", "en": "Dataset: {name}", "zh": "数据集：{name}",
                      "hi": "डेटासेट: {name}", "es": "Dataset: {name}",
                      "fr": "Dataset : {name}", "ar": "مجموعة البيانات: {name}",
                      "pt": "Dataset: {name}", "de": "Dataset: {name}",
                      "ja": "データセット: {name}"},
    "source_local":  {"uk": "локальний", "en": "local", "zh": "本地", "hi": "स्थानीय",
                      "es": "local", "fr": "local", "ar": "محلي", "pt": "local",
                      "de": "lokal", "ja": "ローカル"},
    "view_sub":      {"uk": "{source} · додано {date}", "en": "{source} · added {date}",
                      "zh": "{source} · 添加于 {date}", "hi": "{source} · जोड़ा गया {date}",
                      "es": "{source} · añadido {date}", "fr": "{source} · ajouté le {date}",
                      "ar": "{source} · أُضيف {date}", "pt": "{source} · adicionado {date}",
                      "de": "{source} · hinzugefügt {date}", "ja": "{source} · 追加日 {date}"},
    "source_link_small": {"uk": "джерело", "en": "source", "zh": "来源", "hi": "स्रोत",
                          "es": "fuente", "fr": "source", "ar": "المصدر", "pt": "origem",
                          "de": "Quelle", "ja": "ソース"},
    "h2_tags_notes": {"uk": "Теги і нотатки", "en": "Tags and notes", "zh": "标签与备注",
                      "hi": "टैग और नोट्स", "es": "Etiquetas y notas", "fr": "Tags et notes",
                      "ar": "الوسوم والملاحظات", "pt": "Tags e notas",
                      "de": "Tags und Notizen", "ja": "タグとメモ"},
    "page_view":     {"uk": "Перегляд датасету", "en": "Dataset view", "zh": "数据集查看",
                      "hi": "डेटासेट देखें", "es": "Vista del dataset",
                      "fr": "Vue du dataset", "ar": "عرض مجموعة البيانات",
                      "pt": "Vista do dataset", "de": "Dataset-Ansicht",
                      "ja": "データセット表示"},
})

router = APIRouter()

META_FILE = DATA / "datasets_meta.json"
HF = "https://huggingface.co"
DS_SERVER = "https://datasets-server.huggingface.co"
REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
FLAT_RE = re.compile(r"^[\w-]+\.jsonl$")
MAX_UPLOAD = 50 * 2**20          # ручне завантаження — 50 МБ
DEFAULT_CAP = 20 * 2**30         # типовий ліміт завантаження за посиланням
MAX_CAP = 200 * 2**30
CHUNK = 256 * 1024
UA = {"User-Agent": "LocalHub/2 (homelab panel)"}

# {job_id: {"kind","label","status","done","total","file","msg","t0","cancel"}}
ds_jobs = {}
_jobs_lock = threading.Lock()
_meta_lock = threading.Lock()


# ---------- ---------- ----------
def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _http_json(url, timeout=20):
    req = _Req(url, headers=UA)
    with _urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _fmt_gb(n):
    n = float(n)
    for ukey in ("unit.b", "unit.kb", "unit.mb", "unit.gb", "unit.tb"):
        unit = _i18n.tr(ukey)
        if n < 1024 or ukey == "unit.tb":
            return f"{n:.1f} {unit}" if ukey not in ("unit.b", "unit.kb") else f"{int(n)} {unit}"
        n /= 1024


def _dir_size(path):
    total = 0
    for root, _dirs, files in _safe_walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
            except OSError:
                pass
    return total


def _safe_walk(path):
    """Обхід каталогу без урахування недоступних підкаталогів."""
    try:
        for root, dirs, files in __import__("os").walk(path):
            yield root, dirs, files
    except OSError:
        return


def _safe_rel(rel):
    """Шлях усередині датасет-каталогу без виходу за його межі."""
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p not in ("", ".", "..")]
    if not parts or re.fullmatch(r"[A-Za-z]:", parts[0]):
        return None
    return Path(*parts)


def _safe_stem(name, limit=60):
    return re.sub(r"[^\w-]", "_", (name or "").strip())[:limit].strip("_") or "dataset"


def load_meta():
    try:
        return json.loads(read_json_compat(META_FILE))
    except Exception:
        return {}


def save_meta(m):
    tmp = META_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(META_FILE)


def meta_for(name):
    return load_meta().get(name, {})


def _entries():
    """Список датасетів: пласкі .jsonl + каталоги (завантажені репо)."""
    out = []
    for p in sorted(DATASETS_DIR.iterdir()):
        if p.name.startswith("."):
            continue
        if p.is_file() and p.suffix in (".jsonl", ".json", ".csv", ".txt", ".parquet"):
            out.append({"name": p.name, "kind": "file", "path": p})
        elif p.is_dir():
            out.append({"name": p.name, "kind": "folder", "path": p})
    return out


def _entry_examples(entry):
    m = meta_for(entry["name"])
    if "examples" in m and m["kind"] == entry["kind"]:
        return int(m["examples"])
    if entry["kind"] == "file":
        try:
            with entry["path"].open("r", encoding="utf-8", errors="replace") as fh:
                n = len(dataset_examples(fh.read(4 * 2**20)))
        except Exception:
            n = 0
    else:
        n = 0
        for f in list(entry["path"].rglob("*.jsonl"))[:50]:
            try:
                with f.open("r", encoding="utf-8", errors="replace") as fh:
                    n += len(dataset_examples(fh.read(2 * 2**20)))
            except Exception:
                pass
    _meta_update(entry["name"], {"examples": n, "kind": entry["kind"]})
    return n


def _meta_update(name, patch):
    with _meta_lock:
        m = load_meta()
        row = m.setdefault(name, {})
        row.update(patch)
        save_meta(m)


# ---------- фонові завдання ----------
def _job_new(kind, label, total=0):
    jid = uuid_hex()
    with _jobs_lock:
        ds_jobs[jid] = {"kind": kind, "label": label, "status": "running",
                        "done": 0, "total": total, "file": "", "msg": "",
                        "t0": time.time(), "cancel": False}
    return jid


def uuid_hex():
    import uuid
    return uuid.uuid4().hex[:12]


def _job_finish(jid, status="done", msg=""):
    with _jobs_lock:
        j = ds_jobs.get(jid)
        if j:
            j["status"], j["msg"] = status, msg


def _cancelled(jid):
    with _jobs_lock:
        return bool(ds_jobs.get(jid, {}).get("cancel"))


def _job_progress(jid, done, total=None, file=""):
    with _jobs_lock:
        j = ds_jobs.get(jid)
        if not j:
            return
        j["done"] = done
        if total is not None:
            j["total"] = total
        if file:
            j["file"] = file


def _download_to(url, dest, jid, cap, known_total=None, base=0, total_known=None,
                 priv_ok=None):
    """Потокове завантаження з урахуванням ліміту і скасування. Повертає байтів.

    priv_ok=False (гостьові завантаження) — кожен хоп редиректу проходить
    SSRF-перевірку через guarded-opener; None/True — поведінка як раніше
    (адмін або внутрішні завантаження HF/GitHub з фіксованими хостами).
    """
    req = _Req(url, headers=UA)
    got = 0
    opener = _build_guarded_opener(False) if priv_ok is False else None
    ctx = (opener.open(req, timeout=90) if opener is not None
           else _urlopen(req, timeout=90))
    with ctx as r, dest.open("wb") as f:
        cdisp = r.headers.get("Content-Length")
        total = int(cdisp) if cdisp and cdisp.isdigit() else (known_total or 0)
        while True:
            if _cancelled(jid):
                raise InterruptedError(_i18n.tr("datasets.cancelled_user"))
            chunk = r.read(CHUNK)
            if not chunk:
                break
            got += len(chunk)
            if cap and got > cap:
                raise ValueError(_i18n.tr("datasets.cap_exceeded").format(gb=cap // 2**30))
            f.write(chunk)
            _job_progress(jid, base + got,
                          total_known if total_known is not None else total, dest.name)
    return got


# --- HF: зразок рядків через datasets-server ---
def _rows_sample_worker(jid, repo, cfg, split, limit, dest):
    try:
        offset, saved = 0, 0
        page_len = 100
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("w", encoding="utf-8") as f:
            while saved < limit:
                if _cancelled(jid):
                    raise InterruptedError(_i18n.tr("datasets.cancelled_user"))
                url = (f"{DS_SERVER}/rows?dataset={urllib.parse.quote(repo)}"
                       f"&config={urllib.parse.quote(cfg)}&split={urllib.parse.quote(split)}"
                       f"&offset={offset}&length={page_len}")
                d = _http_json(url, timeout=60)
                if "error" in d:
                    raise ValueError(str(d["error"])[:300])
                rows = d.get("rows") or []
                if not rows:
                    break
                for r in rows:
                    f.write(json.dumps(r.get("row", {}), ensure_ascii=False) + "\n")
                    saved += 1
                    if saved >= limit:
                        break
                offset += len(rows)
                _job_progress(jid, saved, limit, dest.name)
        _meta_update(dest.name, {"source": f"{HF}/datasets/{repo}",
                                 "tags": ["hf", _i18n.tr("datasets.tag_sample")],
                                 "added": _now(), "examples": saved, "kind": "file",
                                 "comment": _i18n.tr("datasets.comment_sample").format(
                                     what=f"{cfg}/{split}", repo=repo)})
        audit("dataset_sample_ok", f"{repo} {cfg}/{split} -> {dest.name} ({saved})")
        _job_finish(jid, "done",
            _i18n.tr("datasets.msg_rows_saved").format(n=saved, file=dest.name))
    except InterruptedError as ex:
        dest.unlink(missing_ok=True)
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        dest.unlink(missing_ok=True)
        audit("dataset_sample_err", f"{repo}: {str(ex)[:200]}")
        _job_finish(jid, "error", str(ex)[:300])


# --- HF: завантаження файлів (вибраних або всіх) ---
def _hf_known_sizes(repo, rels, jid=None):
    """Розміри вибраних файлів з API HF (0 — невідомо); [(шлях, розмір), ...].

    Спільна логіка для воркера (прогрес/ліміт) і хендлера старту (перевірка
    вільного місця під СУМУ вибору до запуску джоба).
    """
    sizes = []
    for rel in rels:
        sizes.append((rel, _hf_size(repo, rel)))
        if jid and _cancelled(jid):
            raise InterruptedError(_i18n.tr("datasets.cancelled_user"))
    return sizes


def _hf_files_worker(jid, repo, rels, cap, base_dir):
    try:
        sizes = _hf_known_sizes(repo, rels, jid=jid)
        total_known = sum(s for _r, s in sizes if s)
        if cap and total_known > cap:
            raise ValueError(_i18n.tr("datasets.msg_cap_selected").format(
                have=_fmt_gb(total_known), cap=_fmt_gb(cap)))
        done = 0
        for rel, size in sizes:
            dest = base_dir / _safe_rel(rel)
            if dest is None:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            url = f"{HF}/datasets/{repo}/resolve/main/{urllib.parse.quote(rel)}"
            got = _download_to(url, dest, jid, cap, known_total=size,
                               base=done, total_known=total_known)
            done += got
            _job_progress(jid, done, total_known, rel)
        _meta_update(base_dir.name, {"source": f"{HF}/datasets/{repo}",
                                     "tags": ["hf"], "added": _now(),
                                     "kind": "folder", "comment": ""})
        audit("dataset_files_ok", f"{repo}: {len(rels)} файлів")
        _job_finish(jid, "done",
                    _i18n.tr("datasets.msg_files_done").format(n=len(rels), dir=base_dir.name))
    except InterruptedError as ex:
        _job_finish(jid, "cancelled", _i18n.tr("datasets.msg_files_cancelled").format(
            err=str(ex), dir=base_dir.name))
    except Exception as ex:
        audit("dataset_files_err", f"{repo}: {str(ex)[:200]}")
        _job_finish(jid, "error", _i18n.tr("datasets.msg_files_error").format(
            err=str(ex)[:280], dir=base_dir.name))


def _hf_size(repo, rel):
    try:
        info = _http_json(f"{HF}/api/datasets/{repo}/tree/main/{urllib.parse.quote(rel)}", 15)
        if isinstance(info, dict):
            return int(info.get("size") or 0)
    except Exception:
        pass
    return 0


def _hf_all_rels(repo, cap):
    """Рекурсивний обхід дерева репо з пагінацією (Link-заголовок); [(шлях, розмір), ...]."""
    rels = []
    cursor = ""
    while True:
        url = (f"{HF}/api/datasets/{repo}/tree/main?recursive=true&expand=false&limit=1000"
               + (f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""))
        req = _Req(url, headers=UA)
        with _urlopen(req, timeout=60) as r:
            items = json.loads(r.read().decode("utf-8", "replace"))
            link = r.headers.get("Link") or ""
        if not isinstance(items, list):
            raise ValueError(_i18n.tr("datasets.err_tree_unexpected"))
        for it in items:
            if it.get("type") != "file":
                continue
            rel = it.get("path", "")
            size = int(it.get("size") or 0)
            if cap and size > cap:
                continue
            if _safe_rel(rel) is None:
                continue
            rels.append((rel, size))
        m = re.search(r"[?&]cursor=([^&>]+)", link)
        if not m or len(rels) > 20000:
            break
        cursor = urllib.parse.unquote(m.group(1))
    return rels


# --- GitHub: tarball репо ---
def _gh_worker(jid, url, cap):
    try:
        m = re.match(r"https?://github\.com/([\w.-]+)/([\w.-]+)(?:/tree/([\w./-]+))?", url)
        if not m:
            raise ValueError(_i18n.tr("datasets.err_not_github"))
        owner, repo, branch = m.group(1), m.group(2), m.group(3) or ""
        # гілку дізнаємось з API, якщо не вказано в URL
        if not branch:
            api = _http_json(f"https://api.github.com/repos/{owner}/{repo}", 20)
            branch = api.get("default_branch") or "main"
        base = DATASETS_DIR / _safe_stem(f"{owner}__{repo}-{branch}", 80)
        if base.exists():
            raise ValueError(_i18n.tr("datasets.err_dir_exists").format(name=base.name))
        tmp = Path(tempfile.mkdtemp(prefix="lh_gh_"))
        try:
            tarball = tmp / "repo.tar.gz"
            gh_url = f"https://codeload.github.com/{owner}/{repo}/tar.gz/refs/heads/{urllib.parse.quote(branch)}"
            _download_to(gh_url, tarball, jid, cap)
            with tarfile.open(tarball, "r:gz") as tf:
                tf.extractall(tmp / "x", filter="data")
            src_root = tmp / "x"
            inner = list(src_root.iterdir())
            root = inner[0] if len(inner) == 1 else src_root
            shutil.move(str(root), str(base))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        found = [str(p.relative_to(base)) for p in base.rglob("*")
                 if p.is_file() and p.suffix in (".jsonl", ".json", ".csv", ".parquet", ".txt")][:200]
        _meta_update(base.name, {"source": url, "tags": ["github"], "added": _now(),
                                 "kind": "folder",
                                 "comment": _i18n.tr("datasets.comment_data_files").format(
                                     n=len(found))})
        audit("dataset_gh_ok", f"{owner}/{repo}@{branch} -> {base.name}")
        _job_finish(jid, "done", _i18n.tr("datasets.msg_gh_done").format(
            repo=f"{owner}/{repo}", branch=branch, dir=base.name, n=len(found)))
    except InterruptedError as ex:
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        audit("dataset_gh_err", str(ex)[:200])
        _job_finish(jid, "error", str(ex)[:300])


# --- прямий файл ---
def _url_worker(jid, url, fname, cap, priv_ok=True):
    try:
        if not priv_ok and _ssrf_check_url(url, False):
            raise ValueError(_i18n.tr("datasets.err_ssrf"))
        dest = DATASETS_DIR / fname
        got = _download_to(url, dest, jid, cap, priv_ok=priv_ok)
        n = 0
        if dest.suffix == ".jsonl":
            try:
                with dest.open("r", encoding="utf-8", errors="replace") as fh:
                    n = len(dataset_examples(fh.read(4 * 2**20)))
            except Exception:
                pass
        _meta_update(fname, {"source": url, "tags": [], "added": _now(),
                             "examples": n, "kind": "file", "comment": ""})
        audit("dataset_url_ok", f"{url} -> {fname} ({got // 1024} КБ)")
        _job_finish(jid, "done",
                    _i18n.tr("datasets.msg_url_done").format(file=fname, size=_fmt_gb(got)))
    except InterruptedError as ex:
        (DATASETS_DIR / fname).unlink(missing_ok=True)
        _job_finish(jid, "cancelled", str(ex))
    except Exception as ex:
        (DATASETS_DIR / fname).unlink(missing_ok=True)
        audit("dataset_url_err", f"{url}: {str(ex)[:200]}")
        _job_finish(jid, "error", str(ex)[:300])


# ---------- SSRF-захист прямого завантаження ----------
# Модель доступу: url-start закритий session_ok, яка пропускає і повну сесію
# (lh_session), і гостя (lh_guest), якщо адмін видав йому розділ /datasets.
# Тому для гостьових сесій адреса перевіряється: схема лише http/https,
# а приватні/службові цілі (RFC1918, loopback, link-local incl. 169.254.169.254,
# ULA fc00::/7, IPv4-mapped IPv6) заборонені, включно з усіма хопами редиректів.
# Адмінська сесія (lh_session) імпортує з власного LAN — це легітимний сценарій,
# перевірка адрес до неї не застосовується. Відсутність куки тут недосяжна у
# проді (session_ok вимагає підписаний токен), фолбек "admin" — сумісність
# з тестами, де session_ok патчиться без кук.
def _session_role(req):
    """'guest' для гостьової куки lh_guest, 'admin' для повної сесії lh_session.

    Пріоритет кук той самий, що у session_ok (спочатку lh_session): якщо
    session_ok пропустила запит, вибрана нею вже верифікована, тому тут
    підпис перевіряється ще раз власними ногами, без довіри до стану вище.
    """
    for cname in ("lh_session", "lh_guest"):
        tok = req.cookies.get(cname, "")
        if not tok or "." not in tok:
            continue
        payload, sig = tok.rsplit(".", 1)
        try:
            a = load_auth()
            if not hmac.compare_digest(sign(payload, a["secret"]), sig):
                continue
            d = json.loads(base64.urlsafe_b64decode(payload))
        except Exception:
            continue
        if cname == "lh_guest" or d.get("role") == "guest":
            return "guest"
        return "admin"
    return "admin"


def _ssrf_check_url(url, priv_ok):
    """None — URL дозволено; 'name' — некоректна схема; 'ssrf' — приватна ціль."""
    try:
        p = urllib.parse.urlparse(url)
        host = p.hostname  # .hostname/.port кидають ValueError на кривих IPv6
    except ValueError:
        return "name"
    if p.scheme not in ("http", "https") or not host:
        return "name"
    if priv_ok:
        return None
    addrs = []
    try:
        ipaddress.ip_address(host)
        addrs.append(host)  # літеральна IP-адреса — DNS не потрібен
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError:
            return "ssrf"  # не резолвиться — не пускаємо (fail-closed)
        addrs.extend(sa[0] for _f, _t, _pr, _cn, sa in infos)
    for a in addrs:
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            return "ssrf"
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not (ip.is_global and not ip.is_private and not ip.is_loopback
                and not ip.is_link_local and not ip.is_unspecified
                and not ip.is_multicast and not ip.is_reserved):
            return "ssrf"
    return None


class _SSRFRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Редиректи гостьових завантажень: КОЖЕН новий URL проходить перевірку знову."""

    def __init__(self, priv_ok=False):
        self.priv_ok = bool(priv_ok)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _ssrf_check_url(newurl, self.priv_ok):
            raise ValueError(_i18n.tr("datasets.err_ssrf"))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _build_guarded_opener(priv_ok=False):
    """Opener, у якому HTTPRedirectHandler замінений на перевіряючий підклас."""
    return urllib.request.build_opener(_SSRFRedirectHandler(priv_ok))


# ---------- пошук ----------
# формати та типи датасетів у термінах HuggingFace Hub (як у фільтрах на сайті)
DS_FORMATS = ["json", "csv", "parquet", "optimized-parquet", "imagefolder",
              "soundfolder", "webdataset", "text", "arrow"]
DS_TYPES = [("Benchmark", "benchmark"), ("Traces", "traces"),
            ("RL Environment", "rl-env")]
_ds_type_labels = {v: lbl for lbl, v in DS_TYPES}
# найпопулярніші завдання ШІ на HuggingFace (task_categories) — для навчання
# різних видів моделей: текст, код, мультимодальність, аудіо, 3D, агенти
DS_TASKS = [
    ("text-generation", "datasets.task_text_generation"),
    ("text2text-generation", "datasets.task_text2text_generation"),
    ("question-answering", "datasets.task_question_answering"),
    ("summarization", "datasets.task_summarization"),
    ("translation", "datasets.task_translation"),
    ("fill-mask", "datasets.task_fill_mask"),
    ("text-classification", "datasets.task_text_classification"),
    ("token-classification", "datasets.task_token_classification"),
    ("code-generation", "datasets.task_code_generation"),
    ("text-to-sql", "datasets.task_text_to_sql"),
    ("conversational", "datasets.task_conversational"),
    ("instruction-tuning", "datasets.task_instruction_tuning"),
    ("image-classification", "datasets.task_image_classification"),
    ("object-detection", "datasets.task_object_detection"),
    ("image-to-text", "datasets.task_image_to_text"),
    ("text-to-image", "datasets.task_text_to_image"),
    ("visual-question-answering", "datasets.task_visual_question_answering"),
    ("automatic-speech-recognition", "datasets.task_automatic_speech_recognition"),
    ("text-to-speech", "datasets.task_text_to_speech"),
    ("audio-classification", "datasets.task_audio_classification"),
    ("text-to-3d", "datasets.task_text_to_3d"),
    ("image-to-3d", "datasets.task_image_to_3d"),
    ("tabular-classification", "datasets.task_tabular_classification"),
    ("time-series-forecasting", "datasets.task_time_series_forecasting"),
    ("reinforcement-learning", "datasets.task_reinforcement_learning"),
    ("robotics", "datasets.task_robotics"),
    ("feature-extraction", "datasets.task_feature_extraction"),
    ("sentence-similarity", "datasets.task_sentence_similarity"),
]


def _hf_search(q, sort="downloads", limit=20, fmt=None, dtype=None):
    """Пошук датасетів HF. fmt — фільтр формату (див. DS_FORMATS),
    dtype — тип (benchmark / traces / rl-env) або task-категорія."""
    url = (f"{HF}/api/datasets?search={urllib.parse.quote(q)}&limit={limit}"
           f"&sort={urllib.parse.quote(sort)}&direction=-1&full=false")
    if fmt in DS_FORMATS:
        url += f"&format={urllib.parse.quote(fmt)}"
    if dtype:
        if dtype in _ds_type_labels:
            url += f"&type={dtype}"
        else:
            url += f"&filter=task_categories:{urllib.parse.quote(dtype)}"
    items = _http_json(url, timeout=25)
    out = []
    for it in items if isinstance(items, list) else []:
        raw_tags = it.get("tags") or []
        out.append({"id": it.get("id", ""), "likes": it.get("likes", 0),
                    "downloads": it.get("downloads", 0),
                    "trend": it.get("trendingScore", 0),
                    "modified": (it.get("lastModified") or "")[:10],
                    "tags": [t for t in raw_tags if ":" not in t][:6],
                    "fmt": next((t.split(":", 1)[1] for t in raw_tags
                                 if t.startswith("format:")), ""),
                    "tasks": [t.split(":", 1)[1] for t in raw_tags
                              if t.startswith("task_categories:")][:3],
                    "gated": bool(it.get("gated")) or bool(it.get("private")),
                    "desc": re.sub(r"\s+", " ", (it.get("description") or "")).strip()[:220]})
    return out


def _gh_search(q, limit=10):
    url = (f"https://api.github.com/search/repositories?q={urllib.parse.quote(q)}"
           f"&per_page={limit}&sort=stars")
    req = _Req(url, headers={**UA, "Accept": "application/vnd.github+json"})
    with _urlopen(req, timeout=25) as r:
        d = json.loads(r.read().decode("utf-8", "replace"))
    out = []
    for it in d.get("items", []):
        out.append({"full": it.get("full_name", ""), "stars": it.get("stargazers_count", 0),
                    "desc": re.sub(r"\s+", " ", it.get("description") or "")[:200],
                    "lang": it.get("language") or "", "pushed": (it.get("pushed_at") or "")[:10]})
    return out


# ---------- сторінки ----------
def _jobs_area_js():
    cancel_lbl = _i18n.tr("ui.cancel")
    mb_lbl = _i18n.tr("unit.mb")
    return """
<script>
async function pollDs(){
  try{
    const r = await fetch('/datasets/jobs');
    if(!r.ok) return;
    const d = await r.json();
    const box = document.getElementById('dsjobs');
    const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    let html = '';
    for(const [id, j] of Object.entries(d.jobs||{})){
      const pct = j.total ? Math.min(100, Math.round(j.done/j.total*100)) : 0;
      const cls = j.status==='done'?'ok':(j.status==='error'?'bad':(j.status==='cancelled'?'warn':''));
      html += `<div class='card' style='padding:8px 12px;margin-bottom:8px'>
        <b>${esc(j.label)}</b> <span class='badge ${cls}'>${j.status}</span>
        ${j.file?`<span class='mut'>${esc(j.file)}</span>`:''}
        <div class='bar'><i style='width:${pct}%'></i></div>
        <span class='mut' style='font-size:12px'>${esc(j.msg||'')} ${j.total?`${(j.done/2**20).toFixed(1)} / ${(j.total/2**20).toFixed(1)} """ + mb_lbl + """`:`${(j.done/2**20).toFixed(1)} """ + mb_lbl + """`}</span>
        ${j.status==='running'?`<form class='inline' method='post' action='/datasets/job-cancel'><input type='hidden' name='id' value='${id}'><button class='gray' style='padding:3px 10px;font-size:12px'>""" + cancel_lbl + """</button></form>`:''}
      </div>`;
    }
    box.innerHTML = html;
    const active = Object.values(d.jobs||{}).some(j=>j.status==='running');
    if(active) setTimeout(pollDs, 1500); else if(box.dataset.had==='1') setTimeout(()=>location.reload(), 1200);
    box.dataset.had = active ? '1' : box.dataset.had;
  }catch(e){}
}
pollDs();
</script>"""


@router.get("/datasets/jobs")
def datasets_jobs(req: Request):
    if not session_ok(req):
        return JSONResponse({"jobs": {}}, status_code=401)
    set_ip(req)
    cutoff = time.time() - 1800
    cutoff_run = time.time() - 7200
    with _jobs_lock:
        stale = [k for k, j in ds_jobs.items()
                 if (j["status"] in ("done", "error", "cancelled") and j["t0"] < cutoff)
                 or (j["status"] == "running" and j["t0"] < cutoff_run)]
        for k in stale:
            ds_jobs.pop(k, None)
        jobs = {k: {kk: vv for kk, vv in j.items() if kk != "cancel"}
                for k, j in ds_jobs.items()}
    return JSONResponse({"jobs": jobs})


@router.post("/datasets/job-cancel")
async def datasets_job_cancel(req: Request, id: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    with _jobs_lock:
        j = ds_jobs.get(id)
        if j and j["status"] == "running":
            j["cancel"] = True
    audit("dataset_job_cancel", id)
    return RedirectResponse("/datasets", 303)


def _disk_note():
    try:
        free = shutil.disk_usage(DATASETS_DIR).free
        return _i18n.tr("datasets.disk_free").format(size=_fmt_gb(free))
    except Exception:
        return ""


@router.get("/datasets", response_class=HTMLResponse)
def datasets_page(req: Request, q: str = "", tag: str = "",
                  sort: str = "name", d: str = "asc", err: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    entries = _entries()
    meta = load_meta()
    tag_set = [t.strip().lower() for t in tag.split(",") if t.strip()]
    ql = q.strip().lower()
    view = []
    for en in entries:
        m = meta.get(en["name"], {})
        tags = [t.lower() for t in m.get("tags", [])]
        if ql and ql not in en["name"].lower() and ql not in " ".join(tags) \
                and ql not in (m.get("comment", "") or "").lower():
            continue
        if tag_set and not all(t in tags for t in tag_set):
            continue
        try:
            mtime = en["path"].stat().st_mtime
            size = en["path"].stat().st_size if en["kind"] == "file" else _dir_size(en["path"])
        except OSError:
            continue
        view.append({"en": en, "meta": m, "size": size,
                     "mtime": mtime,
                     "examples": m.get("examples") if m.get("kind") == en["kind"] else None})
    rev = d == "desc"
    key = {"size": lambda x: x["size"], "date": lambda x: x["mtime"]}.get(sort)
    if key:
        view.sort(key=key, reverse=rev)
    elif sort == "examples":
        view.sort(key=lambda x: (x["examples"] or 0), reverse=rev)
    else:
        view.sort(key=lambda x: x["en"]["name"].lower(), reverse=rev)

    rows = ""
    for v in view:
        en, m = v["en"], v["meta"]
        tags_html = " ".join(f"<span class='badge ok'>{e(t)}</span>" for t in m.get("tags", []))
        ex = v["examples"]
        ex_txt = f"{ex}" if ex is not None else "<span class='mut'>—</span>"
        src = m.get("source", "")
        src_link = (f" <a href='{e(src)}' data-tip='{e(tr('datasets.tip_source'))}'>"
                    f"{e(tr('datasets.source_link'))}</a>" if src else "")
        cfr = e(tr("datasets.confirm_delete").format(name=en["name"]))
        edit = (f"<details><summary class='mut' style='cursor:pointer;font-size:12.5px'>{e(tr('datasets.notes_tags'))}</summary>"
                f"<form method='post' action='/datasets/meta' style='margin-top:6px'>"
                f"<input type='hidden' name='name' value='{e(en['name'])}'>"
                f"<input name='tags' value='{e(', '.join(m.get('tags', [])))}' placeholder='{e(tr('datasets.ph_tags'))}' style='width:100%'>"
                f"<textarea name='comment' rows='2' placeholder='{e(tr('datasets.ph_comment'))}' style='width:100%;margin-top:5px'>{e(m.get('comment', ''))}</textarea>"
                f"<br><button style='margin-top:5px;padding:5px 14px;font-size:12.5px'>{e(tr('ui.save'))}</button></form></details>")
        open_link = (f"/datasets/view?f={e(en['name'])}")
        rows += (f"<tr><td><b><a href='{open_link}'>{e(en['name'])}</a></b>{src_link}"
                 f"<br><span class='mut' style='font-size:12px'>{e((m.get('comment') or '')[:110])}</span></td>"
                 f"<td>{ex_txt}</td><td>{_fmt_gb(v['size'])}</td>"
                 f"<td style='white-space:nowrap'>{datetime.fromtimestamp(v['mtime']).strftime('%d.%m %H:%M')}</td>"
                 f"<td>{tags_html}</td><td>{edit} "
                 f"<form class='inline' method='post' action='/datasets/delete' "
                 f"onsubmit=\"return confirm('{cfr}')\">"
                 f"<input type='hidden' name='name' value='{e(en['name'])}'>"
                 f"<button class='danger' data-tip='{e(tr('datasets.tip_delete_hard'))}'>{e(tr('ui.delete'))}</button></form></td></tr>")
    if not rows:
        rows = (f"<tr><td colspan='6'>{e(tr('datasets.empty'))}"
                f"{e(tr('datasets.empty_filtered') if (q or tag) else tr('datasets.empty_first'))}</td></tr>")

    def th(label, s_key):
        nd = "asc" if (sort == s_key and d == "asc") else ("desc" if sort == s_key else "asc")
        params = urllib.parse.urlencode({**{"q": q, "tag": tag}, "sort": s_key, "d": nd})
        arrow = (tr("datasets.sort_asc") if d == "asc"
                 else tr("datasets.sort_desc")) if sort == s_key else ""
        return f"<th><a href='/datasets?{params}'>{e(label)} {arrow}</a></th>"

    all_tags = {}
    for m in meta.values():
        for t in m.get("tags", []):
            all_tags[t] = all_tags.get(t, 0) + 1
    tag_chips = " ".join(
        f"<a class='badge {'ok' if t in tag_set else ''}' href='/datasets?tag={e(t if t in tag_set else (tag + ',' + t) if tag else t)}&q={e(q)}'>{e(t)} ×{n}</a>"
        for t, n in sorted(all_tags.items()))

    err_note = {"size": f"<span class='err'>{e(tr('datasets.err_size'))}</span>",
                "empty": f"<span class='err'>{e(tr('datasets.err_empty'))}</span>",
                "name": f"<span class='err'>{e(tr('datasets.err_name'))}</span>",
                "net": f"<span class='err'>{e(tr('datasets.err_net'))}</span>",
                "ssrf": f"<span class='err'>{e(tr('datasets.err_ssrf'))}</span>",
                "space": f"<span class='err'>{e(tr('datasets.err_space'))}</span>"}.get(err, "")
    reset_badge = f"<a class=badge href=\"/datasets\">{e(tr('ui.reset'))}</a>" if (q or tag) else ""
    tags_empty = ("<span class='mut' style='font-size:12px'>"
                  + e(tr("datasets.no_tags")) + "</span>")
    fmt_jsonl = e('{\"instruction\": …, \"output\": …}')
    fmt_sharegpt = e('{\"messages\": [...]}')

    body = f"""
{head(e(tr('datasets.title')), e(tr('datasets.subtitle')))}
{err_note}
<div class='top-note'>{e(tr('datasets.top_note'))}</div>
<div id='dsjobs' data-had='1' style='margin-top:10px'></div>

<h2>{e(tr('datasets.h2_found'))} <span class='mut' style='font-size:12px'>({len(view)})</span></h2>
<div class='card' style='margin-bottom:8px'>
<form method='get' action='/datasets' class='inline' style='display:flex;gap:8px;flex-wrap:wrap;align-items:center'>
<input name='q' value='{e(q)}' placeholder='{e(tr('datasets.ph_search'))}' style='min-width:220px'>
<input type='hidden' name='tag' value='{e(tag)}'><input type='hidden' name='sort' value='{e(sort)}'><input type='hidden' name='d' value='{e(d)}'>
<button class='gray'>{e(tr('datasets.filter_btn'))}</button>
{reset_badge}
</form>
<div style='margin-top:8px'>{tag_chips or tags_empty}</div>
</div>
<div class='card'><table><tr>{th(tr('ui.name'),'name')}{th(tr('datasets.th_examples'),'examples')}{th(tr('datasets.th_size'),'size')}{th(tr('datasets.th_changed'),'date')}<th>{e(tr('datasets.th_tags'))}</th><th>{e(tr('ui.actions'))}</th></tr>{rows}</table></div>

<h2>{e(tr('datasets.h2_url'))}</h2>
<div class='card'>
<form method='post' action='/datasets/url-start'>
<div class='row'>
<input name='url' placeholder='{e(tr('datasets.ph_url'))}' style='flex:1;min-width:260px'>
<input name='name' placeholder="{e(tr('datasets.ph_name_optional'))}" style='width:180px'>
<input name='cap_gb' type='number' value='20' min='1' max='200' style='width:90px' data-tip='{e(tr('datasets.tip_cap'))}'>
<button>{e(tr('datasets.start_btn'))}</button>
</div>
<p class='mut' style='font-size:12px;margin:8px 0 0'>{e(tr('datasets.url_hint'))}</p>
</form>
</div>

<h2>{e(tr('datasets.h2_autosearch'))}</h2>
<div class='card'>
<form method='get' action='/datasets/search' style='display:flex;gap:8px;flex-wrap:wrap'>
<input name='q' placeholder='{e(tr('datasets.ph_search2'))}' style='flex:1;min-width:220px'>
<button>{e(tr('datasets.search_btn'))}</button>
<a class='badge' href='/datasets/search?preset=new'>{e(tr('datasets.preset_new'))}</a>
<a class='badge' href='/datasets/search?preset=trend'>{e(tr('datasets.preset_trend'))}</a>
<a class='badge' href='/datasets/search?preset=top'>{e(tr('datasets.preset_top'))}</a>
</form>
<p class='mut' style='font-size:12px;margin:8px 0 0'>{tr('datasets.autosearch_hint').format(note=_disk_note())}</p>
</div>

<h2>{e(tr('datasets.h2_upload'))}</h2>
<div class='card'>
<form method='post' action='/datasets/upload' enctype='multipart/form-data'>
<div class='row'>
<input name='name' placeholder="{e(tr('datasets.ph_file_name'))}">
<input type='file' name='file' accept='.jsonl,.txt'>
</div>
<br><textarea name='text' rows='4' placeholder='{e(tr('datasets.ph_paste'))}'></textarea>
<br><input name='tags' placeholder='{e(tr('datasets.ph_tags_opt'))}' style='margin-top:6px'>
<br><br><button>{e(tr('datasets.upload_btn'))}</button>
</form>
<p class='mut' style='font-size:12px'>{tr('datasets.upload_format').format(a=fmt_jsonl, b=fmt_sharegpt)}</p>
</div>
{_jobs_area_js()}"""
    return page(tr("datasets.title"), body, active="/datasets")


@router.post("/datasets/meta")
async def datasets_meta(req: Request, name: str = Form(""), tags: str = Form(""),
                        comment: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not name or "/" in name or ".." in name:
        return RedirectResponse("/datasets?err=name", 303)
    tag_list = [t.strip()[:24] for t in re.split(r"[,;]+", tags) if t.strip()][:12]
    _meta_update(name, {"tags": tag_list,
                        "comment": comment.strip()[:2000],
                        "edited": _now()})
    audit("dataset_meta", f"{name}: tags={len(tag_list)}")
    return RedirectResponse("/datasets", 303)


# інлайн-CSS карток пошуку: на вузьких екранах картка має стискатися до ширини
# рядка, а довгі ідентифікатори (org/name) — переноситися, не роздуваючи сторінку
_DS_CARD_CSS = """
<style>
.dscard{min-width:0;max-width:100%;overflow-wrap:anywhere}
@media(min-width:481px){.dscard{min-width:min(340px,100%)}}
</style>"""


@router.get("/datasets/search", response_class=HTMLResponse)
def datasets_search(req: Request, q: str = "", preset: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if preset == "new":
        q, sort = "", "lastModified"
    elif preset == "trend":
        q, sort = "", "trendingScore"
    elif preset == "top":
        q, sort = "", "downloads"
    else:
        sort = "downloads"
    fmt = req.query_params.get("fmt", "")
    dtype = req.query_params.get("type", "")
    hf, gh, note = [], [], ""
    try:
        hf = _hf_search(q or "dataset", sort=sort, fmt=fmt, dtype=dtype)
    except Exception as ex:
        note = f"HF: {str(ex)[:120]}; "
    try:
        gh = _gh_search(f"{q} dataset" if q else "dataset") if q else []
    except Exception as ex:
        note += f"GitHub: {str(ex)[:120]}"
    titles = {"new": e(tr("datasets.title_new")), "trend": e(tr("datasets.title_trend")),
              "top": e(tr("datasets.title_top"))}.get(
        preset, tr("datasets.title_results").format(q=e(q)))

    def _keep(k, v):
        """посилання з поточними фільтрами і одним зміненим ключем"""
        prm = urllib.parse.urlencode({**{"q": q, "preset": preset, "fmt": fmt,
                                        "type": dtype}, k: v})
        return f"/datasets/search?{prm}"

    fmt_bar = f"<span class='mut' style='font-size:12px'>{e(tr('datasets.bar_format'))}</span>" + " ".join(
        (f"<a class='badge ok' href='{_keep('fmt', fmt)}'>{f} ×</a>" if f == fmt
         else f"<a class='badge' href='{_keep('fmt', f)}'>{f}</a>") for f in DS_FORMATS)
    type_bar = f"<span class='mut' style='font-size:12px'>{e(tr('datasets.bar_type'))}</span>" + " ".join(
        (f"<a class='badge ok' href='{_keep('type', dtype)}'>{lbl} ×</a>" if dtype == v
         else f"<a class='badge' href='{_keep('type', v)}'>{lbl}</a>") for lbl, v in DS_TYPES)
    task_bar = (f"<span class='mut' style='font-size:12px'>{e(tr('datasets.bar_tasks'))}</span>" + " ".join(
        (f"<a class='badge ok' href='{_keep('type', t)}'>{e(tr(lbl))} ×</a>" if dtype == t
         else f"<a class='badge' href='{_keep('type', t)}'>{e(tr(lbl))}</a>")
        for t, lbl in DS_TASKS))
    cards = ""
    for r in hf:
        dl = f"{r['downloads']:,}".replace(",", " ")
        gate = "<span class='badge warn'>gated</span>" if r.get("gated") else ""
        tasks = " ".join(f"<span class='badge ok'>{e(t)}</span>" for t in r.get("tasks", []))
        cards += (f"<div class='card stat dscard'>"
                  f"<b>{e(r['id'])}</b> {gate}"
                  f"<div class='mut' style='font-size:12px'>{tr('datasets.card_hf_meta').format(dl=dl, likes=r['likes'], date=e(r['modified']))}"
                  + (tr("datasets.card_trend").format(n=r['trend']) if r['trend'] else "")
                  + (f" · {e(r['fmt'])}" if r.get('fmt') else "") + "</div>"
                  f"<p style='font-size:12.5px;margin:6px 0'>{e(r['desc'])}</p>"
                  f"<div>{' '.join(f'<span class=badge>{e(t)}</span>' for t in r['tags'][:4])}"
                  + (" " + tasks if tasks else "") + "</div>"
                  f"<div style='margin-top:8px'><a class='badge ok' href='/datasets/hf?repo={e(r['id'])}'>{e(tr('datasets.review_download'))}</a></div></div>")
    gcards = ""
    for r in gh:
        gcards += (f"<div class='card stat dscard'><b>{e(r['full'])}</b>"
                   f"<div class='mut' style='font-size:12px'>{tr('datasets.card_gh_meta').format(stars=r['stars'], lang=e(r['lang']), date=e(r['pushed']))}</div>"
                   f"<p style='font-size:12.5px;margin:6px 0'>{e(r['desc'])}</p>"
                   f"<form method='post' action='/datasets/gh-start'>"
                   f"<input type='hidden' name='url' value='https://github.com/{e(r['full'])}'>"
                   f"<input type='hidden' name='cap_gb' value='20'>"
                   f"<button style='padding:5px 12px;font-size:12.5px'>{e(tr('datasets.clone_btn'))}</button></form></div>")
    if not cards and not gcards:
        cards = "<p class='err'>" + e(tr("datasets.search_empty").format(note=note)) + "</p>"
    body = f"""
{head(titles, e(tr('datasets.search_sub')))}
{_DS_CARD_CSS}
<div class='card' style='margin-bottom:10px'>
<form method='get' action='/datasets/search' style='display:flex;gap:8px;flex-wrap:wrap'>
<input name='q' value='{e(q)}' placeholder='{e(tr('datasets.ph_query'))}' style='flex:1;min-width:220px'>
<button>{e(tr('datasets.search_btn'))}</button>
<a class='badge' href='/datasets/search?preset=new'>{e(tr('datasets.preset_new_short'))}</a>
<a class='badge' href='/datasets/search?preset=trend'>{e(tr('datasets.preset_trend'))}</a>
<a class='badge' href='/datasets/search?preset=top'>{e(tr('datasets.preset_top_short'))}</a>
</form>
<div style='margin-top:10px'>{fmt_bar}</div>
<div style='margin-top:6px'>{type_bar}</div>
<div style='margin-top:6px'>{task_bar}</div></div>
<h2>HuggingFace</h2><div class='row'>{cards or "<span class='mut'>—</span>"}</div>
<h2>GitHub</h2><div class='row'>{gcards or "<span class='mut'>—</span>"}</div>
<p style='margin-top:14px'><a href='/datasets'>{e(tr('datasets.back_list_all'))}</a></p>"""
    return page(tr("datasets.page_search"), body, active="/datasets")


@router.get("/datasets/hf", response_class=HTMLResponse)
def datasets_hf(req: Request, repo: str = "", path: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    if not REPO_RE.match(repo):
        return RedirectResponse("/datasets", 303)
    info, tree, splits, err, files = None, [], [], "", []
    tree_err = ""
    try:
        info = _http_json(f"{HF}/api/datasets/{repo}", 20)
    except Exception as ex:
        err = tr("datasets.err_repo_unavail").format(ex=str(ex)[:150])
    try:
        turl = f"{HF}/api/datasets/{repo}/tree/main?recursive=true"
        items = _http_json(turl, 60)
        files = [it for it in items if it.get("type") == "file"]
        if path:
            pref = path.rstrip("/") + "/"
            files = [it for it in files if it.get("path", "").startswith(pref)]
        tree = sorted(files, key=lambda x: x.get("path", ""))[:500]
        n_more = len(files) - len(tree)
    except Exception as ex:
        tree_err = tr("datasets.err_tree_unavail").format(ex=str(ex)[:150])
        n_more = 0
    err = "; ".join(x for x in (err, tree_err) if x)
    try:
        sp = _http_json(f"{DS_SERVER}/splits?dataset={urllib.parse.quote(repo)}", 20)
        splits = sp.get("splits") or []
    except Exception:
        splits = []
    total_size = sum(int(it.get("size") or 0) for it in files)
    rows_ok = bool(splits)
    card = ""
    if info:
        lic = (info.get("cardData") or {}).get("license")
        dl = f"{int(info.get('downloads') or 0):,}".replace(",", " ")
        card = (f"<div class='card' style='margin-bottom:10px'><b>{e(info.get('id', repo))}</b> "
                f"<span class='badge'>{tr('datasets.card_likes').format(n=info.get('likes', 0))}</span> "
                f"<span class='badge'>{tr('datasets.card_downloads').format(dl=dl)}</span> "
                f"<span class='badge'>{e((info.get('lastModified') or '')[:10])}</span>"
                + (f"<p class='mut' style='font-size:12.5px;margin:6px 0'>{tr('datasets.card_license').format(lic=e(lic))}</p>" if lic else "")
                + "</div>")
    trs = ""
    for it in tree:
        rel, sz = it.get("path", ""), int(it.get("size") or 0)
        trs += (f"<tr><td style='font-family:monospace;font-size:12px'>{e(rel)}</td>"
                f"<td>{_fmt_gb(sz)}</td>"
                f"<td><input type='checkbox' name='f' value='{e(rel)}'></td></tr>")
    if n_more > 0:
        trs += f"<tr><td colspan='3' class='mut'>{tr('datasets.more_files').format(n=n_more)}</td></tr>"
    split_opts = "".join(f"<option value='{e(s['config'])}|{e(s['split'])}'>"
                         f"{e(s['config'])} / {e(s['split'])}</option>" for s in splits)
    sample_form = (f"""<form method='post' action='/datasets/hf-start'>
<input type='hidden' name='repo' value='{e(repo)}'>
<input type='hidden' name='mode' value='sample'>
<div class='row'><select name='cfg_split'>{split_opts or "<option value='default|train'>default / train</option>"}</select>
<input name='limit' type='number' value='1000' min='10' max='50000' style='width:120px' data-tip='{e(tr('datasets.tip_limit'))}'>
<button>{e(tr('datasets.extract_sample'))}</button></div>
<p class='mut' style='font-size:12px;margin:6px 0 0'>{e(tr('datasets.sample_hint'))}</p></form>"""
                    if rows_ok else
                    f"<p class='mut' style='font-size:12.5px'>{e(tr('datasets.no_viewer'))}</p>")
    files_form = (f"""<form method='post' action='/datasets/hf-start'>
<input type='hidden' name='repo' value='{e(repo)}'>
<input type='hidden' name='mode' value='files'>
<div class='row'><input name='pattern' placeholder='{e(tr('datasets.ph_mask'))}' style='flex:1;min-width:200px'>
<input name='cap_gb' type='number' value='20' min='1' max='200' style='width:90px' data-tip='{e(tr('datasets.tip_cap_short'))}'>
<button class='gray' name='which' value='mask'>{e(tr('datasets.dl_mask'))}</button></div>
<p class='mut' style='font-size:12px;margin:6px 0 0'>{e(tr('datasets.mask_hint'))}</p>
<table><tr><th>{e(tr('datasets.th_file'))}</th><th>{e(tr('datasets.th_size'))}</th><th></th></tr>{trs}</table>
<br><div class='row'><input name='cap_gb2' type='number' value='20' min='1' max='200' style='width:90px'>
<button name='which' value='sel'>{e(tr('datasets.dl_selected'))}</button></div></form>"""
                    if trs else "")
    body = f"""
{head(tr('datasets.overview_prefix').format(repo=e(repo)), e(tr('datasets.choose_method')))}
{card}{'<p class=err>' + e(err) + '</p>' if err else ''}
<div class='row'>
<div class='card stat'><h2 style='margin-top:0'>{e(tr('datasets.h2_sample'))}</h2>{sample_form}</div>
<div class='card stat'><h2 style='margin-top:0'>{e(tr('datasets.h2_files'))}</h2>
<p class='mut' style='font-size:12px'>{tr('datasets.total_size_note').format(size=_fmt_gb(total_size))}</p>
{files_form}</div>
</div>
<form method='post' action='/datasets/hf-start' style='margin-top:10px'>
<input type='hidden' name='repo' value='{e(repo)}'>
<input type='hidden' name='mode' value='all'>
<div class='row'><input name='cap_gb' type='number' value='20' min='1' max='200' style='width:90px'>
<button class='danger'>{e(tr('datasets.dl_all'))}</button></div>
</form>
<p style='margin-top:14px'><a href='/datasets/search?q={e(repo.split("/")[0])}'>{e(tr('datasets.back_search'))}</a> · <a href='/datasets'>{e(tr('datasets.back_list'))}</a></p>"""
    return page(tr("datasets.page_overview"), body, active="/datasets")


def _space_guard(repo, total, cap, free):
    """Перевірка вільного місця під СУМУ вибраних файлів, а не ліміт одного.

    Запас — як для одиночного файлу: одиночна перевірка пропускає розмір до
    cap (free < cap => reject), тому пакету, крім відомої суми, лишається той
    самий запас cap. Сума невідома (0) або диск непрочитаний — не блокуємо
    (стара поведінка), але пишемо warning в audit.
    """
    if total <= 0 or free is None:
        audit("dataset_space_unknown",
              f"{repo}: сума розмірів невідома, перевірку місця пропущено")
        return None
    if free >= total + cap:
        return None
    audit("dataset_start_reject",
          f"{repo}: сума {_fmt_gb(total)} + запас {_fmt_gb(cap)} "
          f"понад вільне {_fmt_gb(free)}")
    return RedirectResponse("/datasets?err=space", 303)


@router.post("/datasets/hf-start")
async def datasets_hf_start(req: Request, repo: str = Form(""), mode: str = Form(""),
                            cfg_split: str = Form("default|train"), limit: int = Form(1000),
                            pattern: str = Form(""), cap_gb: int = Form(20),
                            cap_gb2: int = Form(20), f: list[str] = Form([]),
                            which: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not REPO_RE.match(repo) or mode not in ("sample", "files", "all"):
        return RedirectResponse("/datasets?err=name", 303)
    gb = cap_gb if (mode != "files" or which == "mask") else cap_gb2
    cap = min(max(gb, 1), 200) * 2**30
    safe = _safe_stem(repo.replace("/", "__"), 80)
    free = None
    try:
        free = shutil.disk_usage(DATASETS_DIR).free
    except Exception:
        pass
    if free is not None and free < cap and mode != "sample":
        audit("dataset_start_reject", f"{repo}: мало місця ({_fmt_gb(free)})")
        return RedirectResponse("/datasets?err=size", 303)
    if mode == "sample":
        cfg, _, split = cfg_split.partition("|")
        cfg, split = cfg or "default", split or "train"
        limit = min(max(int(limit), 10), 100000)
        cfg_name = re.sub(r'[^\w-]', '_', cfg)
        split_name = re.sub(r'[^\w-]', '_', split)
        dest = DATASETS_DIR / f"{safe}__{cfg_name}_{split_name}_sample.jsonl"
        jid = _job_new("sample", _i18n.tr("datasets.job_sample").format(
            repo=repo, what=f"{cfg}/{split}"), total=int(limit))
        threading.Thread(target=_rows_sample_worker,
                         args=(jid, repo, cfg, split, int(limit), dest), daemon=True).start()
        audit("dataset_sample_start", f"{repo} {cfg}/{split} limit={limit}")
        return RedirectResponse("/datasets", 303)
    if mode == "all":
        try:
            pairs = _hf_all_rels(repo, cap)
        except Exception as ex:
            audit("dataset_all_err", f"{repo}: {str(ex)[:150]}")
            return RedirectResponse("/datasets?err=net", 303)
        rels = [r for r, _s in pairs]
        # місце перевіряємо під СУМУ вибору, а не під ліміт одного файлу
        reject = _space_guard(repo, sum(s for _r, s in pairs if s), cap, free)
        if reject is not None:
            return reject
        base = DATASETS_DIR / safe
        if base.exists():
            return RedirectResponse("/datasets?err=name", 303)
        jid = _job_new("files", _i18n.tr("datasets.job_full").format(repo=repo), total=0)
        threading.Thread(target=_hf_files_worker,
                         args=(jid, repo, rels, cap, base), daemon=True).start()
        audit("dataset_all_start", f"{repo}: {len(rels)} файлів, cap={cap // 2**30} ГБ")
        return RedirectResponse("/datasets", 303)
    # mode == files: маска або галочки
    total_known = 0
    if pattern.strip():
        pat = re.compile("^" + re.escape(pattern.strip()).replace(r"\*", ".*").replace(r"\?", ".") + "$")
        try:
            pairs = [(r, s) for r, s in _hf_all_rels(repo, None)
                     if pat.match(r) and s <= cap]
        except Exception as ex:
            audit("dataset_files_err", f"{repo}: {str(ex)[:150]}")
            return RedirectResponse("/datasets?err=net", 303)
        rels = [r for r, _s in pairs]
        total_known = sum(s for _r, s in pairs if s)
    else:
        rels = [x for x in f if _safe_rel(x) is not None][:300]
    if not rels:
        return RedirectResponse(f"/datasets/hf?repo={urllib.parse.quote(repo)}", 303)
    if not pattern.strip():
        # галочки: розміри заздалегідь невідомі — та сама логіка, що у воркері
        try:
            total_known = sum(s for _r, s in _hf_known_sizes(repo, rels) if s)
        except Exception:
            total_known = 0
    # місце перевіряємо під СУМУ вибору, а не під ліміт одного файлу
    reject = _space_guard(repo, total_known, cap, free)
    if reject is not None:
        return reject
    base = DATASETS_DIR / safe
    jid = _job_new("files", _i18n.tr("datasets.job_files").format(repo=repo), total=0)
    threading.Thread(target=_hf_files_worker,
                     args=(jid, repo, rels, cap, base), daemon=True).start()
    audit("dataset_files_start", f"{repo}: {len(rels)} файлів")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/gh-start")
async def datasets_gh_start(req: Request, url: str = Form(""), cap_gb: int = Form(20)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    if not url.startswith("https://github.com/"):
        return RedirectResponse("/datasets?err=name", 303)
    jid = _job_new("gh", f"GitHub {url.split('github.com/')[-1]}", total=0)
    threading.Thread(target=_gh_worker, args=(jid, url, min(max(cap_gb, 1), 200) * 2**30),
                     daemon=True).start()
    audit("dataset_gh_start", url[:120])
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/url-start")
async def datasets_url_start(req: Request, url: str = Form(""), name: str = Form(""),
                             cap_gb: int = Form(20)):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    url = url.strip()
    priv_ok = _session_role(req) == "admin"
    problem = _ssrf_check_url(url, priv_ok)
    if problem:
        audit("dataset_url_reject", f"{url[:120]}: {problem}")
        return RedirectResponse(f"/datasets?err={problem}", 303)
    fname = _safe_stem(name or Path(urllib.parse.urlparse(url).path).name or "dataset")[:60]
    if Path(fname).suffix.lower() not in (".jsonl", ".json", ".csv", ".txt", ".parquet",
                                          ".tar", ".gz", ".tgz", ".zip"):
        fname = _safe_stem(Path(fname).stem) + ".jsonl"
    jid = _job_new("url", _i18n.tr("datasets.job_url").format(url=url[:60]), total=0)
    threading.Thread(target=_url_worker,
                     args=(jid, url, fname, min(max(cap_gb, 1), 200) * 2**30, priv_ok),
                     daemon=True).start()
    audit("dataset_url_start", url[:120])
    return RedirectResponse("/datasets", 303)


@router.get("/datasets/view", response_class=HTMLResponse)
def datasets_view(req: Request, f: str = ""):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    lang = _i18n._user_lang()
    tr = lambda k: _i18n.tr(k, lang)  # noqa: E731 — короткий локальний alias
    target = (DATASETS_DIR / f if f and f not in (".", "..")
              and "/" not in f and "\\" not in f and ".." not in f else None)
    if target is None or not target.exists():
        return RedirectResponse("/datasets", 303)
    m = meta_for(f)
    meta_form = (f"<form method='post' action='/datasets/meta'>"
                 f"<input type='hidden' name='name' value='{e(f)}'>"
                 f"<input name='tags' value='{e(', '.join(m.get('tags', [])))}' placeholder='{e(tr('datasets.ph_tags'))}'> "
                 f"<button class='gray' style='padding:5px 12px;font-size:12.5px'>{e(tr('datasets.save_tags'))}</button><br>"
                 f"<textarea name='comment' rows='3' placeholder='{e(tr('datasets.ph_comment_short'))}' style='margin-top:6px'>{e(m.get('comment', ''))}</textarea><br>"
                 f"<button style='margin-top:6px'>{e(tr('datasets.save_note'))}</button></form>")
    src = m.get("source", "")
    inner = ""
    if target.is_dir():
        files = sorted(target.rglob("*"))[:400]
        jsonl_list = []
        for p in files:
            if p.is_file() and p.suffix == ".jsonl":
                jsonl_list.append(p)
        inner = (f"<h2>{tr('datasets.h2_files_n').format(n=len(files))}</h2><div class='card'>"
                 + "<pre style='max-height:340px'>" + e("\n".join(
                     str(p.relative_to(target)) for p in files)) + "</pre></div>")
        if jsonl_list:
            opts = "".join(f"<option value='{e(str(p.relative_to(target)))}'>{e(p.name)}</option>"
                           for p in jsonl_list[:100])
            inner += (f"<h2>{e(tr('datasets.h2_flatten'))}</h2><div class='card'>"
                      f"<form method='post' action='/datasets/flatten'>"
                      f"<input type='hidden' name='folder' value='{e(f)}'>"
                      f"<select name='rel'>{opts}</select> "
                      f"<button>{e(tr('datasets.flatten_btn'))}</button></form>"
                      f"<p class='mut' style='font-size:12px'>{tr('datasets.flatten_hint').format(folder=e(f))}</p></div>")
    elif target.suffix == ".jsonl":
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            text = fh.read(4 * 2**20)
        examples = dataset_examples(text)
        _meta_update(f, {"examples": len(examples), "kind": "file"})
        prev = ""
        for user, assistant in examples[:10]:
            prev += f"<pre><b>USER:</b> {e(user[:600])}\n<b>ASSISTANT:</b> {e(assistant[:600])}</pre>"
        if not prev:
            prev = f"<p class='err'>{e(tr('datasets.no_examples'))}</p>"
        inner = (f"<h2>{tr('datasets.h2_examples').format(n=len(examples))}</h2><div class='card'>{prev}</div>")
    body = f"""
{head(tr('datasets.view_title').format(name=e(f)),
      tr('datasets.view_sub').format(source=e(m.get('source', tr('datasets.source_local'))),
                                     date=e((m.get('added') or '')[:10])))}
<p>{f" <a href='{e(src)}'>{e(tr('datasets.source_link_small'))}</a>" if src else ""} <a href='/datasets'>{e(tr('datasets.back_list'))}</a></p>
<div class='card' style='margin-bottom:10px'><h2 style='margin-top:0'>{e(tr('datasets.h2_tags_notes'))}</h2>{meta_form}</div>
{inner}"""
    return page(tr("datasets.page_view"), body, active="/datasets")


@router.post("/datasets/flatten")
async def datasets_flatten(req: Request, folder: str = Form(""), rel: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    base = (DATASETS_DIR / folder if folder and folder not in (".", "..")
            and "/" not in folder and "\\" not in folder and ".." not in folder else None)
    if base is None or not base.is_dir():
        return RedirectResponse("/datasets", 303)
    rp = _safe_rel(rel)
    src = base / rp if rp else None
    if src is None or not src.is_file() or DATASETS_DIR not in src.resolve().parents:
        audit("dataset_flatten_reject", f"{folder}/{rel}")
        return RedirectResponse(f"/datasets/view?f={urllib.parse.quote(folder)}", 303)
    stem = _safe_stem(Path(rel).stem, 50)
    dest = DATASETS_DIR / f"{_safe_stem(folder, 50)}__{stem}.jsonl"
    shutil.copy2(src, dest)
    n = len(dataset_examples(dest.read_text(errors="replace")))
    _meta_update(dest.name, {"source": meta_for(folder).get("source", ""),
                             "tags": meta_for(folder).get("tags", []),
                             "added": _now(), "examples": n, "kind": "file",
                             "comment": _i18n.tr("datasets.comment_extracted").format(
                                 path=f"{folder}/{rel}")})
    audit("dataset_flatten", f"{folder}/{rel} -> {dest.name} ({n})")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/upload")
async def datasets_upload(req: Request, name: str = Form(""), tags: str = Form(""),
                          file: UploadFile = File(None), text: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    data = b""
    if file is not None and file.filename:
        stem = _safe_stem(Path(file.filename).stem.strip("._"), 40) or "dataset"
        chunks = []
        total = 0
        while chunk := await file.read(2**20):
            total += len(chunk)
            if total > MAX_UPLOAD:
                audit("dataset_upload_reject", f"{file.filename}: >50 МБ")
                return RedirectResponse("/datasets?err=size", 303)
            chunks.append(chunk)
        data = b"".join(chunks)
        if not name.strip():
            name = stem
    if text.strip():
        data = text.strip().encode()
        if len(data) > MAX_UPLOAD:
            audit("dataset_upload_reject", "text >50 МБ")
            return RedirectResponse("/datasets?err=size", 303)
    fname = _safe_stem(name.strip(), 40)
    if not fname or not data:
        audit("dataset_upload_reject", name[:40] or "(порожньо)")
        return RedirectResponse("/datasets?err=empty", 303)
    fname += ".jsonl"
    (DATASETS_DIR / fname).write_bytes(data)
    tag_list = [t.strip()[:24] for t in re.split(r"[,;]+", tags) if t.strip()][:12]
    n = len(dataset_examples(data.decode("utf-8", "replace")))
    _meta_update(fname, {"tags": tag_list, "added": _now(), "examples": n,
                         "kind": "file", "comment": "", "source": ""})
    audit("dataset_upload", f"{fname} ({len(data) // 1024} КБ, {n} прикладів)")
    return RedirectResponse("/datasets", 303)


@router.post("/datasets/delete")
def datasets_delete(req: Request, name: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if not name or name in (".", "..") or "/" in name or "\\" in name or ".." in name:
        audit("dataset_delete_reject", name[:80])
        return RedirectResponse("/datasets", 303)
    path = DATASETS_DIR / name
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        with _meta_lock:
            m = load_meta()
            m.pop(name, None)
            save_meta(m)
        audit("dataset_delete", name)
    except OSError:
        pass
    return RedirectResponse("/datasets", 303)
