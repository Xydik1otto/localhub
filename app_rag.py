#!/usr/bin/env python3
"""LocalHub v2 — RAG-база знань «Питай свої документи».

Ембединги через локальний Ollama (nomic-embed-text), косинусний пошук
чистим Python, відповіді через /api/generate. Сховище: DATA/rag_store.json.
"""
import json, math, re, threading, time, uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from urllib.parse import quote

import i18n as _i18n
from common import (DATA, audit, e, head, ollama_api, page, read_json_compat,
                    session_ok, set_ip)

# ---------- i18n: ключі модуля rag (реєстрація на рівні імпорту) ----------
# SYS_PROMPT і шаблон запиту до моделі — навмисно НЕ мігрувані (рішення
# власника: системний промпт RAG-агента лишається українським, це не UI).
_i18n.register("rag", {
    "title": {"uk": "Питай свої документи", "en": "Ask your documents",
              "zh": "询问你的文档", "hi": "अपने दस्तावेज़ों से पूछें",
              "es": "Pregunta a tus documentos", "fr": "Interrogez vos documents",
              "ar": "اسأل مستنداتك", "pt": "Pergunte aos seus documentos",
              "de": "Frag deine Dokumente", "ja": "ドキュメントに質問"},
    "sub": {"uk": "RAG-база знань: локальні ембединги Ollama, косинусний пошук по чанках, відповіді локальними моделями",
            "en": "RAG knowledge base: local Ollama embeddings, cosine search over chunks, answers from local models",
            "zh": "RAG 知识库：本地 Ollama 嵌入、按分块的余弦搜索、由本地模型作答",
            "hi": "RAG ज्ञान कोष: लोकल Ollama एम्बेडिंग, चंक्स पर कोसाइन खोज, लोकल मॉडलों से उत्तर",
            "es": "Base de conocimiento RAG: embeddings locales de Ollama, búsqueda coseno por chunks, respuestas con modelos locales",
            "fr": "Base de connaissances RAG : embeddings Ollama locaux, recherche cosinus sur les chunks, réponses par modèles locaux",
            "ar": "قاعدة معرفة RAG: تضمينات Ollama المحلية، بحث جيب التمام عبر المقاطع، إجابات بنماذج محلية",
            "pt": "Base de conhecimento RAG: embeddings locais do Ollama, busca cosseno por chunks, respostas com modelos locais",
            "de": "RAG-Wissensbasis: lokale Ollama-Embeddings, Kosinus-Suche über Chunks, Antworten von lokalen Modellen",
            "ja": "RAGナレッジベース：ローカルOllamaの埋め込み、チャンクのコサイン検索、ローカルモデルによる回答"},
    "sub_answer": {"uk": "Відповідь на запит із бази знань", "en": "Answer to a query from the knowledge base",
                   "zh": "来自知识库的查询回答", "hi": "ज्ञान कोष से क्वेरी का उत्तर",
                   "es": "Respuesta a una consulta de la base de conocimiento", "fr": "Réponse à une requête de la base de connaissances",
                   "ar": "إجابة على استعلام من قاعدة المعرفة", "pt": "Resposta a uma consulta da base de conhecimento",
                   "de": "Antwort auf eine Anfrage aus der Wissensbasis", "ja": "ナレッジベースからの質問への回答"},
    "tab_answer": {"uk": "Відповідь", "en": "Answer", "zh": "回答", "hi": "उत्तर",
                   "es": "Respuesta", "fr": "Réponse", "ar": "الإجابة", "pt": "Resposta",
                   "de": "Antwort", "ja": "回答"},
    "stat_docs": {"uk": "Документів", "en": "Documents", "zh": "文档", "hi": "दस्तावेज़",
                  "es": "Documentos", "fr": "Documents", "ar": "مستندات", "pt": "Documentos",
                  "de": "Dokumente", "ja": "ドキュメント"},
    "chunks": {"uk": "Чанків", "en": "Chunks", "zh": "分块", "hi": "चंक",
               "es": "Chunks", "fr": "Chunks", "ar": "مقاطع", "pt": "Chunks",
               "de": "Chunks", "ja": "チャンク"},
    "stat_size": {"uk": "Розмір сховища (ліміт {mb} МБ)", "en": "Store size (limit {mb} MB)",
                  "zh": "存储大小（上限 {mb} MB）", "hi": "स्टोर आकार (सीमा {mb} MB)",
                  "es": "Tamaño del almacén (límite {mb} MB)", "fr": "Taille du stockage (limite {mb} Mo)",
                  "ar": "حجم المخزن (الحد {mb} م.ب)", "pt": "Tamanho do armazém (limite {mb} MB)",
                  "de": "Speichergröße (Limit {mb} MB)", "ja": "ストアサイズ（上限 {mb} MB）"},
    "stat_embed": {"uk": "nomic-embed-text (ембединги)", "en": "nomic-embed-text (embeddings)",
                   "zh": "nomic-embed-text（嵌入）", "hi": "nomic-embed-text (एम्बेडिंग)",
                   "es": "nomic-embed-text (embeddings)", "fr": "nomic-embed-text (embeddings)",
                   "ar": "nomic-embed-text (تضمينات)", "pt": "nomic-embed-text (embeddings)",
                   "de": "nomic-embed-text (Embeddings)", "ja": "nomic-embed-text（埋め込み）"},
    "badge_yes": {"uk": "є", "en": "yes", "zh": "有", "hi": "है",
                  "es": "sí", "fr": "oui", "ar": "موجود", "pt": "sim",
                  "de": "ja", "ja": "あり"},
    "badge_no": {"uk": "немає", "en": "none", "zh": "无", "hi": "नहीं",
                 "es": "no", "fr": "non", "ar": "غير موجود", "pt": "não",
                 "de": "nein", "ja": "なし"},
    "no_models": {"uk": "Ollama недоступна або моделей немає — запит неможливий.",
                  "en": "Ollama unavailable or no models — asking is impossible.",
                  "zh": "Ollama 不可用或没有模型——无法提问。",
                  "hi": "Ollama अनुपलब्ध या कोई मॉडल नहीं — पूछना असंभव है।",
                  "es": "Ollama no disponible o sin modelos — no se puede preguntar.",
                  "fr": "Ollama indisponible ou aucun modèle — impossible d'interroger.",
                  "ar": "Ollama غير متاح أو لا توجد نماذج — الاستعلام مستحيل.",
                  "pt": "Ollama indisponível ou sem modelos — não é possível perguntar.",
                  "de": "Ollama nicht erreichbar oder keine Modelle — Anfragen nicht möglich.",
                  "ja": "Ollama が利用できないかモデルがありません——質問できません。"},
    "model_hint": {"uk": "модель для відповіді", "en": "model for the answer",
                   "zh": "用于回答的模型", "hi": "उत्तर के लिए मॉडल",
                   "es": "modelo para la respuesta", "fr": "modèle pour la réponse",
                   "ar": "نموذج للإجابة", "pt": "modelo para a resposta",
                   "de": "Modell für die Antwort", "ja": "回答用のモデル"},
    "emb_missing_b": {"uk": "Моделі ембедингів немає.", "en": "No embeddings model.",
                      "zh": "没有嵌入模型。", "hi": "एम्बेडिंग मॉडल नहीं है।",
                      "es": "No hay modelo de embeddings.", "fr": "Pas de modèle d'embeddings.",
                      "ar": "لا يوجد نموذج تضمينات.", "pt": "Não há modelo de embeddings.",
                      "de": "Kein Embedding-Modell.", "ja": "埋め込みモデルがありません。"},
    "note_emb_body": {"uk": "Додавання документів і запити потребують nomic-embed-text. Виконай на сервері:",
                      "en": "Adding documents and queries require nomic-embed-text. Run on the server:",
                      "zh": "添加文档和提问需要 nomic-embed-text。在服务器上执行：",
                      "hi": "दस्तावेज़ जोड़ने और क्वेरी के लिए nomic-embed-text चाहिए। सर्वर पर चलाएँ:",
                      "es": "Añadir documentos y consultar requieren nomic-embed-text. Ejecuta en el servidor:",
                      "fr": "L'ajout de documents et les requêtes exigent nomic-embed-text. Exécutez sur le serveur :",
                      "ar": "إضافة المستندات والاستعلامات تتطلب nomic-embed-text. نفّذ على الخادم:",
                      "pt": "Adicionar documentos e consultar exigem nomic-embed-text. Execute no servidor:",
                      "de": "Das Hinzufügen von Dokumenten und Anfragen erfordert nomic-embed-text. Auf dem Server ausführen:",
                      "ja": "ドキュメントの追加と質問には nomic-embed-text が必要です。サーバーで実行："},
    "f_name": {"uk": "Назва документа", "en": "Document name", "zh": "文档名称", "hi": "दस्तावेज़ का नाम",
               "es": "Nombre del documento", "fr": "Nom du document", "ar": "اسم المستند",
               "pt": "Nome do documento", "de": "Dokumentname", "ja": "ドキュメント名"},
    "ph_name": {"uk": "Напр.: Інструкція сервера", "en": "E.g.: Server manual",
                "zh": "例如：服务器手册", "hi": "जैसे: सर्वर मैनुअल",
                "es": "P. ej.: Manual del servidor", "fr": "P. ex. : Manuel du serveur",
                "ar": "مثال: دليل الخادم", "pt": "Ex.: Manual do servidor",
                "de": "Z. B.: Server-Handbuch", "ja": "例: サーバーマニュアル"},
    "f_text": {"uk": "Текст (абзаци розділяй порожнім рядком)",
               "en": "Text (separate paragraphs with an empty line)",
               "zh": "文本（段落之间用空行分隔）", "hi": "टेक्स्ट (पैराग्राफ़ को खाली लाइन से अलग करें)",
               "es": "Texto (separa los párrafos con una línea vacía)", "fr": "Texte (séparez les paragraphes par une ligne vide)",
               "ar": "نص (افصل الفقرات بسطر فارغ)", "pt": "Texto (separe os parágrafos com uma linha vazia)",
               "de": "Text (Absätze mit einer Leerzeile trennen)", "ja": "テキスト（段落は空行で区切る）"},
    "ph_text": {"uk": "Встав текст документа тут…", "en": "Paste the document text here…",
                "zh": "在此粘贴文档文本…", "hi": "दस्तावेज़ का टेक्स्ट यहाँ पेस्ट करें…",
                "es": "Pega aquí el texto del documento…", "fr": "Collez ici le texte du document…",
                "ar": "الصق نص المستند هنا…", "pt": "Cole aqui o texto do documento…",
                "de": "Dokumenttext hier einfügen…", "ja": "ドキュメントのテキストをここに貼り付け…"},
    "f_file": {"uk": "…або файл", "en": "…or a file", "zh": "…或文件", "hi": "…या फ़ाइल",
               "es": "…o un archivo", "fr": "…ou un fichier", "ar": "…أو ملف",
               "pt": "…ou um arquivo", "de": "…oder eine Datei", "ja": "…またはファイル"},
    "add_note": {"uk": ".txt / .md, до 2 МБ. Чанкінг ~{chunk} символів на абзацних межах, ембединги nomic-embed-text (кожен чанк — до {timeout} с, терпляче).",
                 "en": ".txt / .md, up to 2 MB. Chunking ~{chunk} characters at paragraph boundaries, nomic-embed-text embeddings (each chunk — up to {timeout} s, be patient).",
                 "zh": ".txt / .md，最大 2 MB。按段落边界分块约 {chunk} 字符，nomic-embed-text 嵌入（每个分块最多 {timeout} 秒，请耐心等待）。",
                 "hi": ".txt / .md, 2 MB तक। पैराग्राफ़ सीमाओं पर ~{chunk} अक्षरों का चंकिंग, nomic-embed-text एम्बेडिंग (हर चंक — {timeout} सेकंड तक, धैर्य रखें)।",
                 "es": ".txt / .md, hasta 2 MB. Troceado de ~{chunk} caracteres en límites de párrafo, embeddings nomic-embed-text (cada chunk — hasta {timeout} s, con paciencia).",
                 "fr": ".txt / .md, jusqu'à 2 Mo. Découpage d'environ {chunk} caractères aux frontières de paragraphes, embeddings nomic-embed-text (chaque chunk — jusqu'à {timeout} s, soyez patient).",
                 "ar": ".txt / .md، حتى 2 م.ب. تقطيع إلى مقاطع بحوالي {chunk} حرفًا عند حدود الفقرات، تضمينات nomic-embed-text (كل مقطع — حتى {timeout} ثانية، تحلَّ بالصبر).",
                 "pt": ".txt / .md, até 2 MB. Fatiamento de ~{chunk} caracteres nas fronteiras de parágrafos, embeddings nomic-embed-text (cada chunk — até {timeout} s, com paciência).",
                 "de": ".txt / .md, bis 2 MB. Chunking von ~{chunk} Zeichen an Absatzgrenzen, nomic-embed-text-Embeddings (jeder Chunk — bis zu {timeout} Sek., mit Geduld).",
                 "ja": ".txt / .md、最大2 MB。段落境界で約{chunk}文字にチャンク分割、nomic-embed-text埋め込み（各チャンクは最大{timeout}秒、気長に）。"},
    "add_doc": {"uk": "Додати документ", "en": "Add a document", "zh": "添加文档", "hi": "दस्तावेज़ जोड़ें",
                "es": "Añadir documento", "fr": "Ajouter un document", "ar": "إضافة مستند",
                "pt": "Adicionar documento", "de": "Dokument hinzufügen", "ja": "ドキュメントを追加"},
    "th_added": {"uk": "Додано", "en": "Added", "zh": "添加于", "hi": "जोड़ा गया",
                 "es": "Añadido", "fr": "Ajouté", "ar": "أُضيف", "pt": "Adicionado",
                 "de": "Hinzugefügt", "ja": "追加"},
    "th_size": {"uk": "Розмір", "en": "Size", "zh": "大小", "hi": "आकार",
                "es": "Tamaño", "fr": "Taille", "ar": "الحجم", "pt": "Tamanho",
                "de": "Größe", "ja": "サイズ"},
    "confirm_delete": {"uk": "Видалити документ разом із векторами?",
                       "en": "Delete the document along with its vectors?",
                       "zh": "删除文档及其向量？", "hi": "दस्तावेज़ को वैक्टर सहित हटाएँ?",
                       "es": "¿Eliminar el documento junto con sus vectores?", "fr": "Supprimer le document ainsi que ses vecteurs ?",
                       "ar": "حذف المستند مع متجهاته؟", "pt": "Eliminar o documento junto com os seus vetores?",
                       "de": "Das Dokument samt seiner Vektoren löschen?", "ja": "ドキュメントをベクトルごと削除しますか？"},
    "empty": {"uk": "Документів ще немає — додай перший вище.",
              "en": "No documents yet — add the first one above.",
              "zh": "还没有文档——在上方添加第一个。",
              "hi": "अभी कोई दस्तावेज़ नहीं — ऊपर पहला जोड़ें।",
              "es": "Aún no hay documentos — añade el primero arriba.",
              "fr": "Aucun document pour l'instant — ajoutez le premier ci-dessus.",
              "ar": "لا مستندات بعد — أضف أول واحد بالأعلى.",
              "pt": "Ainda não há documentos — adicione o primeiro acima.",
              "de": "Noch keine Dokumente — füge oben den ersten hinzu.",
              "ja": "ドキュメントはまだありません——上で最初のものを追加してください。"},
    "h2_docs": {"uk": "Документи ({n})", "en": "Documents ({n})", "zh": "文档（{n}）", "hi": "दस्तावेज़ ({n})",
                "es": "Documentos ({n})", "fr": "Documents ({n})", "ar": "المستندات ({n})",
                "pt": "Documentos ({n})", "de": "Dokumente ({n})", "ja": "ドキュメント（{n}）"},
    "ph_ask": {"uk": "Напр.: Який порт у Dockge?", "en": "E.g.: Which port does Dockge use?",
               "zh": "例如：Dockge 用哪个端口？", "hi": "जैसे: Dockge का पोर्ट कौन-सा है?",
               "es": "P. ej.: ¿Qué puerto usa Dockge?", "fr": "P. ex. : Quel port utilise Dockge ?",
               "ar": "مثال: ما منفذ Dockge؟", "pt": "Ex.: Qual a porta do Dockge?",
               "de": "Z. B.: Welchen Port nutzt Dockge?", "ja": "例: Dockgeのポートは？"},
    "ask": {"uk": "Запитати", "en": "Ask", "zh": "提问", "hi": "पूछें",
            "es": "Preguntar", "fr": "Interroger", "ar": "اسأل", "pt": "Perguntar",
            "de": "Fragen", "ja": "質問"},
    "h2_sources": {"uk": "Джерела", "en": "Sources", "zh": "来源", "hi": "स्रोत",
                   "es": "Fuentes", "fr": "Sources", "ar": "المصادر", "pt": "Fontes",
                   "de": "Quellen", "ja": "ソース"},
    "h2_another": {"uk": "Ще один запит", "en": "Another query", "zh": "再问一个", "hi": "एक और क्वेरी",
                   "es": "Otra consulta", "fr": "Une autre requête", "ar": "استعلام آخر",
                   "pt": "Outra consulta", "de": "Noch eine Anfrage", "ja": "もう一度質問"},
    "back_link": {"uk": "До бази знань", "en": "Back to the knowledge base", "zh": "返回知识库",
                  "hi": "ज्ञान कोष पर वापस", "es": "Volver a la base de conocimiento",
                  "fr": "Retour à la base de connaissances", "ar": "العودة إلى قاعدة المعرفة",
                  "pt": "Voltar à base de conhecimento", "de": "Zurück zur Wissensbasis",
                  "ja": "ナレッジベースに戻る"},
    "err_ext": {"uk": "Файл має бути .txt або .md", "en": "The file must be .txt or .md",
                "zh": "文件必须是 .txt 或 .md", "hi": "फ़ाइल .txt या .md होनी चाहिए",
                "es": "El archivo debe ser .txt o .md", "fr": "Le fichier doit être .txt ou .md",
                "ar": "يجب أن يكون الملف .txt أو .md", "pt": "O ficheiro deve ser .txt ou .md",
                "de": "Die Datei muss .txt oder .md sein", "ja": "ファイルは .txt または .md である必要があります"},
    "err_too_big": {"uk": "Файл більший за 2 МБ", "en": "The file is larger than 2 MB",
                    "zh": "文件超过 2 MB", "hi": "फ़ाइल 2 MB से बड़ी है",
                    "es": "El archivo supera los 2 MB", "fr": "Le fichier dépasse 2 Mo",
                    "ar": "الملف أكبر من 2 م.ب", "pt": "O ficheiro excede 2 MB",
                    "de": "Die Datei ist größer als 2 MB", "ja": "ファイルが2 MBを超えています"},
    "err_need_input": {"uk": "Вкажи назву та текст або файл", "en": "Provide a name and text or a file",
                       "zh": "请填写名称及文本或文件", "hi": "नाम और टेक्स्ट या फ़ाइल दें",
                       "es": "Indica un nombre y texto o archivo", "fr": "Indique un nom et un texte ou un fichier",
                       "ar": "حدد الاسم والنص أو ملفًا", "pt": "Indica um nome e texto ou ficheiro",
                       "de": "Name und Text oder Datei angeben", "ja": "名前とテキストまたはファイルを指定してください"},
    "err_empty_chunks": {"uk": "Текст порожній після чанкінгу", "en": "Text is empty after chunking",
                         "zh": "分块后文本为空", "hi": "चंकिंग के बाद टेक्स्ट खाली है",
                         "es": "El texto queda vacío tras el troceado", "fr": "Le texte est vide après le découpage",
                         "ar": "النص فارغ بعد التقطيع", "pt": "O texto fica vazio após o fatiamento",
                         "de": "Text nach dem Chunking leer", "ja": "チャンク分割後のテキストが空です"},
    "err_no_embed": {"uk": "nomic-embed-text не встановлена — спочатку ollama pull nomic-embed-text",
                     "en": "nomic-embed-text is not installed — first run ollama pull nomic-embed-text",
                     "zh": "未安装 nomic-embed-text——请先执行 ollama pull nomic-embed-text",
                     "hi": "nomic-embed-text इंस्टॉल नहीं है — पहले ollama pull nomic-embed-text चलाएँ",
                     "es": "nomic-embed-text no está instalada — primero ollama pull nomic-embed-text",
                     "fr": "nomic-embed-text n'est pas installée — d'abord ollama pull nomic-embed-text",
                     "ar": "nomic-embed-text غير مثبتة — نفّذ أولاً ollama pull nomic-embed-text",
                     "pt": "nomic-embed-text não está instalada — primeiro ollama pull nomic-embed-text",
                     "de": "nomic-embed-text ist nicht installiert — zuerst ollama pull nomic-embed-text ausführen",
                     "ja": "nomic-embed-text が未インストールです——先に ollama pull nomic-embed-text を実行してください"},
    "err_embed_chunk": {"uk": "Ollama не відповіла на чанку {i} з {n} — спробуй ще раз",
                        "en": "Ollama did not respond on chunk {i} of {n} — try again",
                        "zh": "Ollama 在第 {i}/{n} 个分块上没有响应——请重试",
                        "hi": "Ollama ने चंक {i}/{n} पर जवाब नहीं दिया — फिर से कोशिश करें",
                        "es": "Ollama no respondió en el chunk {i} de {n} — inténtalo de nuevo",
                        "fr": "Ollama n'a pas répondu sur le chunk {i} sur {n} — réessaie",
                        "ar": "لم يستجب Ollama عند المقطع {i} من {n} — حاول مرة أخرى",
                        "pt": "O Ollama não respondeu no chunk {i} de {n} — tenta outra vez",
                        "de": "Ollama antwortete bei Chunk {i} von {n} nicht — versuche es erneut",
                        "ja": "Ollama がチャンク {i}/{n} で応答しませんでした——再試行してください"},
    "err_store_full": {"uk": "Сховище перевищило б ліміт {size} — видали старі документи",
                       "en": "The store would exceed the limit of {size} — delete old documents",
                       "zh": "存储将超过 {size} 上限——请删除旧文档",
                       "hi": "स्टोर {size} सीमा पार कर देता — पुराने दस्तावेज़ हटाएँ",
                       "es": "El almacén superaría el límite de {size} — elimina documentos antiguos",
                       "fr": "Le stockage dépasserait la limite de {size} — supprime les vieux documents",
                       "ar": "سيتجاوز المخزن حد {size} — احذف المستندات القديمة",
                       "pt": "O armazém excederia o limite de {size} — elimina documentos antigos",
                       "de": "Der Speicher würde das Limit von {size} überschreiten — alte Dokumente löschen",
                       "ja": "ストアが上限 {size} を超えます——古いドキュメントを削除してください"},
    # множинна сім'я «Додано «{name}»: {n} чанк(и/ів)»: uk one/few/many, ar zero..other, решта one/other
    "added_one":   {"uk": "Додано «{name}»: {n} чанк", "en": "Added «{name}»: {n} chunk",
                    "zh": "已添加「{name}」：{n} 个分块", "hi": "«{name}» जोड़ा गया: {n} चंक",
                    "es": "Añadido «{name}»: {n} chunk", "fr": "«{name}» ajouté : {n} chunk",
                    "ar": "أُضيف «{name}»: {n} مقطع", "pt": "Adicionado «{name}»: {n} chunk",
                    "de": "Hinzugefügt: „{name}“ — {n} Chunk", "ja": "「{name}」を追加しました：{n} チャンク"},
    "added_two":   {"uk": "Додано «{name}»: {n} чанків", "en": "Added «{name}»: {n} chunks",
                    "zh": "已添加「{name}」：{n} 个分块", "hi": "«{name}» जोड़े गए: {n} चंक",
                    "es": "Añadidos «{name}»: {n} chunks", "fr": "«{name}» ajoutés : {n} chunks",
                    "ar": "أُضيف «{name}»: {n} مقطعين", "pt": "Adicionados «{name}»: {n} chunks",
                    "de": "Hinzugefügt: „{name}“ — {n} Chunks", "ja": "「{name}」を追加しました：{n} チャンク"},
    "added_few":   {"uk": "Додано «{name}»: {n} чанки", "en": "Added «{name}»: {n} chunks",
                    "zh": "已添加「{name}」：{n} 个分块", "hi": "«{name}» जोड़े गए: {n} चंक",
                    "es": "Añadidos «{name}»: {n} chunks", "fr": "«{name}» ajoutés : {n} chunks",
                    "ar": "أُضيف «{name}»: {n} مقاطع", "pt": "Adicionados «{name}»: {n} chunks",
                    "de": "Hinzugefügt: „{name}“ — {n} Chunks", "ja": "「{name}」を追加しました：{n} チャンク"},
    "added_many":  {"uk": "Додано «{name}»: {n} чанків", "en": "Added «{name}»: {n} chunks",
                    "zh": "已添加「{name}」：{n} 个分块", "hi": "«{name}» जोड़े गए: {n} चंक",
                    "es": "Añadidos «{name}»: {n} chunks", "fr": "«{name}» ajoutés : {n} chunks",
                    "ar": "أُضيف «{name}»: {n} مقطعًا", "pt": "Adicionados «{name}»: {n} chunks",
                    "de": "Hinzugefügt: „{name}“ — {n} Chunks", "ja": "「{name}」を追加しました：{n} チャンク"},
    "added_other": {"uk": "Додано «{name}»: {n} чанків", "en": "Added «{name}»: {n} chunks",
                    "zh": "已添加「{name}」：{n} 个分块", "hi": "«{name}» जोड़े गए: {n} चंक",
                    "es": "Añadidos «{name}»: {n} chunks", "fr": "«{name}» ajoutés : {n} chunks",
                    "ar": "أُضيف «{name}»: {n} مقطع", "pt": "Adicionados «{name}»: {n} chunks",
                    "de": "Hinzugefügt: „{name}“ — {n} Chunks", "ja": "「{name}」を追加しました：{n} チャンク"},
    "added_zero":  {"uk": "Додано «{name}»: {n} чанків", "en": "Added «{name}»: {n} chunks",
                    "zh": "已添加「{name}」：{n} 个分块", "hi": "«{name}» जोड़े गए: {n} चंक",
                    "es": "Añadidos «{name}»: {n} chunks", "fr": "«{name}» ajoutés : {n} chunks",
                    "ar": "أُضيف «{name}»: {n} مقطع", "pt": "Adicionados «{name}»: {n} chunks",
                    "de": "Hinzugefügt: „{name}“ — {n} Chunks", "ja": "「{name}」を追加しました：{n} チャンク"},
    "err_not_found": {"uk": "Документ не знайдено", "en": "Document not found", "zh": "未找到文档",
                      "hi": "दस्तावेज़ नहीं मिला", "es": "Documento no encontrado", "fr": "Document introuvable",
                      "ar": "المستند غير موجود", "pt": "Documento não encontrado",
                      "de": "Dokument nicht gefunden", "ja": "ドキュメントが見つかりません"},
    "msg_deleted": {"uk": "Видалено «{name}»", "en": "Deleted «{name}»", "zh": "已删除「{name}」",
                    "hi": "«{name}» हटाया गया", "es": "Eliminado «{name}»", "fr": "«{name}» supprimé",
                    "ar": "تم حذف «{name}»", "pt": "Eliminado «{name}»",
                    "de": "Gelöscht: „{name}“", "ja": "「{name}」を削除しました"},
    "err_empty_q": {"uk": "Питання порожнє", "en": "The question is empty", "zh": "问题为空",
                    "hi": "प्रश्न खाली है", "es": "La pregunta está vacía", "fr": "La question est vide",
                    "ar": "السؤال فارغ", "pt": "A pergunta está vazia",
                    "de": "Die Frage ist leer", "ja": "質問が空です"},
    "err_store_empty": {"uk": "Сховище порожнє — спочатку додай документи.",
                        "en": "The store is empty — add documents first.",
                        "zh": "存储为空——请先添加文档。",
                        "hi": "स्टोर खाली है — पहले दस्तावेज़ जोड़ें।",
                        "es": "El almacén está vacío — añade primero documentos.",
                        "fr": "Le stockage est vide — ajoutez d'abord des documents.",
                        "ar": "المخزن فارغ — أضف مستندات أولاً.",
                        "pt": "O armazém está vazio — adicione primeiro documentos.",
                        "de": "Der Speicher ist leer — füge zuerst Dokumente hinzu.",
                        "ja": "ストアが空です——先にドキュメントを追加してください。"},
    "err_embed_q": {"uk": "Ollama не відповіла на запит ембедингу питання.",
                    "en": "Ollama did not respond to the question embedding request.",
                    "zh": "Ollama 未响应问题的嵌入请求。",
                    "hi": "Ollama ने प्रश्न एम्बेडिंग अनुरोध का जवाब नहीं दिया।",
                    "es": "Ollama no respondió a la petición de embedding de la pregunta.",
                    "fr": "Ollama n'a pas répondu à la requête d'embedding de la question.",
                    "ar": "لم يستجب Ollama لطلب تضمين السؤال.",
                    "pt": "O Ollama não respondeu ao pedido de embedding da pergunta.",
                    "de": "Ollama antwortete nicht auf die Embedding-Anfrage der Frage.",
                    "ja": "Ollama が質問の埋め込み要求に応答しませんでした。"},
    "no_hits": {"uk": "Нічого схожого не знайдено в документах.",
                "en": "Nothing similar found in the documents.",
                "zh": "在文档中没有找到相似内容。",
                "hi": "दस्तावेज़ों में कुछ समान नहीं मिला।",
                "es": "No se encontró nada parecido en los documentos.",
                "fr": "Rien de similaire trouvé dans les documents.",
                "ar": "لم يُعثر على شيء مشابه في المستندات.",
                "pt": "Nada de semelhante encontrado nos documentos.",
                "de": "Nichts Ähnliches in den Dokumenten gefunden.",
                "ja": "ドキュメントに類似したものは見つかりませんでした。"},
    "err_model_fail": {"uk": "Модель не відповіла (таймаут або помилка Ollama).",
                       "en": "The model did not respond (timeout or Ollama error).",
                       "zh": "模型没有响应（超时或 Ollama 错误）。",
                       "hi": "मॉडल ने जवाब नहीं दिया (टाइमआउट या Ollama त्रुटि)।",
                       "es": "El modelo no respondió (timeout o error de Ollama).",
                       "fr": "Le modèle n'a pas répondu (timeout ou erreur Ollama).",
                       "ar": "لم يستجب النموذج (انتهاء المهلة أو خطأ Ollama).",
                       "pt": "O modelo não respondeu (timeout ou erro do Ollama).",
                       "de": "Das Modell antwortete nicht (Timeout oder Ollama-Fehler).",
                       "ja": "モデルが応答しませんでした（タイムアウトまたはOllamaエラー）。"},
    "src_chunk": {"uk": "чанк {n} · схожість {s}", "en": "chunk {n} · similarity {s}",
                  "zh": "分块 {n} · 相似度 {s}", "hi": "चंक {n} · समानता {s}",
                  "es": "chunk {n} · similitud {s}", "fr": "chunk {n} · similarité {s}",
                  "ar": "مقطع {n} · تشابه {s}", "pt": "chunk {n} · semelhança {s}",
                  "de": "Chunk {n} · Ähnlichkeit {s}", "ja": "チャンク {n} · 類似度 {s}"},
})

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)

STORE_FILE = DATA / "rag_store.json"
MAX_STORE = 50 * 2**20          # ліміт розміру rag_store.json (~50 МБ)
MAX_UPLOAD = 2 * 2**20          # ліміт файлу, що завантажується (2 МБ)
CHUNK_SIZE = 800                # цільова довжина чанка, символів
OVERLAP = 100                   # перекриття між сусідніми чанками
TOP_K = 5                       # скільки чанків підставляти в контекст
EMBED_MODEL = "nomic-embed-text"
ASK_TIMEOUT = 300
EMBED_TIMEOUT = 30
SYS_PROMPT = ("Відповідай українською, спираючись тільки на наданий контекст; "
              "якщо відповіді немає в контексті — скажи це.")

_lock = threading.Lock()


def _redir(msg="", err=""):
    """Редирект на /rag з URL-закодованим повідомленням/помилкою."""
    if msg:
        return RedirectResponse("/rag?msg=" + quote(msg), 303)
    if err:
        return RedirectResponse("/rag?err=" + quote(err), 303)
    return RedirectResponse("/rag", 303)


# ---------- сховище ----------
def _empty_store():
    return {"docs": [], "vectors": {}, "texts": {}}


def load_store():
    try:
        st = json.loads(read_json_compat(STORE_FILE))
        if not isinstance(st, dict):
            return _empty_store()
    except Exception:
        return _empty_store()
    st.setdefault("docs", [])
    st.setdefault("vectors", {})
    st.setdefault("texts", {})
    return st


def _estimate_size(st):
    """Швидка верхня оцінка розміру JSON (до serialize): числа ≤8 байтів кожне."""
    n_nums = sum(len(v) * len(vec) for vec in st["vectors"].values() for v in vec)
    head = len(json.dumps({"docs": st["docs"], "texts": st["texts"]}, ensure_ascii=False).encode())
    return n_nums * 8 + head + 4096


def save_store(st):
    """Пише сховище; повертає (ok, розмір_байт). Відмова при перевищенні ліміту."""
    est = _estimate_size(st)
    if est > MAX_STORE:
        return False, est
    payload = json.dumps(st, ensure_ascii=False)
    size = len(payload.encode())
    if size > MAX_STORE:
        return False, size
    tmp = STORE_FILE.with_suffix(".tmp")
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(STORE_FILE)
    return True, size


def store_size():
    try:
        return STORE_FILE.stat().st_size
    except OSError:
        return 0


def fmt_mb(b):
    if b >= 2**20:
        return f"{b / 2**20:.1f} {_i18n.tr('unit.mb')}"
    return f"{b / 2**10:.0f} {_i18n.tr('unit.kb')}"


# ---------- чанкінг ----------
def chunk_text(text):
    """Розбивка по ~800 символів на абзацних межах (\\n\\n), перекриття 100 символів."""
    text = (text or "").replace("\r\n", "\n").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    parts = []
    for p in paras:                      # надто довгий абзац — жорстко ріжемо
        while len(p) > CHUNK_SIZE:
            cut = p.rfind(" ", CHUNK_SIZE // 2, CHUNK_SIZE)
            if cut <= 0:
                cut = CHUNK_SIZE
            parts.append(p[:cut])
            p = p[max(cut - OVERLAP, 0):].lstrip()
        if p:
            parts.append(p)
    chunks, cur = [], ""
    for p in parts:
        cand = (cur + "\n\n" + p) if cur else p
        if len(cand) > CHUNK_SIZE and cur:
            chunks.append(cur)
            tail = cur[-OVERLAP:].strip()
            cur = (tail + "\n\n" + p) if tail else p
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return chunks


# ---------- ембединги та пошук ----------
def has_embed_model():
    tags = ollama_api("/api/tags", "GET", None, 5)
    if not tags:
        return False
    for m in tags.get("models", []):
        name = (m.get("name") or "").split(":")[0]
        if name == EMBED_MODEL:
            return True
    return False


def embed(text):
    """Вектор чанка/питання або None при помилці."""
    r = ollama_api("/api/embeddings", "POST",
                   {"model": EMBED_MODEL, "prompt": text}, EMBED_TIMEOUT)
    if not r or not isinstance(r.get("embedding"), list) or not r["embedding"]:
        return None
    return [round(float(x), 4) for x in r["embedding"]]


def _norm2(v):
    return sum(x * x for x in v) or 1e-12


def _cosine(a, b):
    n = min(len(a), len(b))
    if n == 0:
        return 0.0
    dot = sum(a[i] * b[i] for i in range(n))
    return dot / (math.sqrt(_norm2(a)) * math.sqrt(_norm2(b)))


def search(st, qvec, top=TOP_K):
    """Топ-K чанків: (score, doc_id, chunk_idx) — чистий Python, без numpy."""
    names = {d["id"]: d.get("name", "?") for d in st["docs"]}
    hits = []
    for doc_id, vecs in st["vectors"].items():
        for idx, v in enumerate(vecs):
            if not v:
                continue
            hits.append((_cosine(qvec, v), doc_id, idx))
    hits.sort(key=lambda h: h[0], reverse=True)
    out = []
    for score, doc_id, idx in hits[:top]:
        out.append({"score": score, "doc_id": doc_id, "idx": idx,
                    "name": names.get(doc_id, "?"),
                    "text": (st["texts"].get(doc_id) or [""] * (idx + 1))[idx]
                    if idx < len(st["texts"].get(doc_id) or []) else ""})
    return out


# ---------- сторінка ----------
def _msg_html(msg, err):
    out = ""
    if msg:
        out += f"<div class='top-note'>{e(msg)}</div>"
    if err:
        out += f"<div class='top-note'>{e(err)}</div>"
    return out


def _status_row(st):
    n_docs = len(st["docs"])
    n_chunks = sum(d.get("chunks", 0) for d in st["docs"])
    size = fmt_mb(store_size())
    emb_ok = has_embed_model()
    emb_badge = (f"<span class='badge ok'>{e(_i18n.tr('rag.badge_yes'))}</span>" if emb_ok
                 else f"<span class='badge bad'>{e(_i18n.tr('rag.badge_no'))}</span>")
    size_lbl = _i18n.tr("rag.stat_size").format(mb=MAX_STORE // 2**20)
    return (f"<div class='row'>"
            f"<div class='card stat'><div class='v'>{n_docs}</div><div class='l'>{e(_i18n.tr('rag.stat_docs'))}</div></div>"
            f"<div class='card stat'><div class='v'>{n_chunks}</div><div class='l'>{e(_i18n.tr('rag.chunks'))}</div></div>"
            f"<div class='card stat'><div class='v'>{size}</div><div class='l'>{e(size_lbl)}</div></div>"
            f"<div class='card stat'><div class='v' style='font-size:15px;padding-top:5px'>{emb_badge}</div>"
            f"<div class='l'>{e(_i18n.tr('rag.stat_embed'))}</div></div></div>")


def _models_select():
    tags = ollama_api("/api/tags", "GET", None, 5)
    models = [(m.get("name") or "") for m in (tags or {}).get("models", []) if m.get("name")]
    if not models:
        return "", f"<p class='mut'>{e(_i18n.tr('rag.no_models'))}</p>"
    opts = "".join(f"<option value='{e(m)}'>{e(m)}</option>" for m in models)
    return (f"<select name='model' style='min-width:220px'>{opts}</select> "
            f"<span class='mut'>{e(_i18n.tr('rag.model_hint'))}</span>"), ""


@router.get("/rag", response_class=HTMLResponse)
def rag_page(req: Request, msg: str = "", err: str = ""):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    st = load_store()

    note = ""
    if not has_embed_model():
        note = (f"<div class='top-note'><b>{e(_i18n.tr('rag.emb_missing_b'))}</b> "
                f"{e(_i18n.tr('rag.note_emb_body'))}"
                "<pre>ollama pull nomic-embed-text</pre></div>")

    # --- форма додавання ---
    add_note = _i18n.tr("rag.add_note").format(chunk=CHUNK_SIZE, timeout=EMBED_TIMEOUT)
    add_form = f"""
<form method='post' action='/rag/add' enctype='multipart/form-data'>
<div class='kv'><span>{e(_i18n.tr('rag.f_name'))}</span></div>
<input type='text' name='name' placeholder='{e(_i18n.tr('rag.ph_name'))}' style='width:100%;max-width:480px'>
<div class='kv' style='margin-top:10px'><span>{e(_i18n.tr('rag.f_text'))}</span></div>
<textarea name='text' rows='8' placeholder='{e(_i18n.tr('rag.ph_text'))}'></textarea>
<div class='kv' style='margin-top:10px'><span>{e(_i18n.tr('rag.f_file'))}</span></div>
<input type='file' name='file' accept='.txt,.md' style='padding:6px'>
<p class='mut' style='margin:8px 0 10px'>{e(add_note)}</p>
<button>{e(_i18n.tr('rag.add_doc'))}</button>
</form>"""

    # --- список документів ---
    rows = ""
    confirm_txt = e(_i18n.tr("rag.confirm_delete"))
    for d in st["docs"]:
        rows += (f"<tr><td><b>{e(d.get('name', '?'))}</b></td>"
                 f"<td>{d.get('chunks', 0)}</td>"
                 f"<td class='mut'>{e(d.get('added', '—'))}</td>"
                 f"<td>{fmt_mb(d.get('size', 0))}</td>"
                 f"<td><form class='inline' method='post' action='/rag/delete' "
                 f"onsubmit='return confirm(\"{confirm_txt}\")'>"
                 f"<input type='hidden' name='id' value='{e(d.get('id', ''))}'>"
                 f"<button class='danger'>{e(_i18n.tr('ui.delete'))}</button>"
                 f"</form></td></tr>")
    docs_html = (f"<table><tr><th>{e(_i18n.tr('ui.name'))}</th><th>{e(_i18n.tr('rag.chunks'))}</th>"
                 f"<th>{e(_i18n.tr('rag.th_added'))}</th><th>{e(_i18n.tr('rag.th_size'))}</th><th></th></tr>{rows}</table>"
                 if rows else f"<p class='mut'>{e(_i18n.tr('rag.empty'))}</p>")

    # --- форма «Запитати» ---
    sel_html, sel_note = _models_select()
    ask_form = f"""
<form method='post' action='/rag/ask'>
<textarea name='q' rows='3' placeholder='{e(_i18n.tr('rag.ph_ask'))}'></textarea>
<p style='margin:10px 0'>{sel_html}</p>
<button {'disabled' if not sel_html else ''}>{e(_i18n.tr('rag.ask'))}</button>
</form>{sel_note}"""

    h2_docs = _i18n.tr("rag.h2_docs").format(n=len(st["docs"]))
    body = (head(e(_i18n.tr("rag.title")), e(_i18n.tr("rag.sub")))
            + _msg_html(msg, err) + _status_row(st) + note
            + f"<h2>{e(_i18n.tr('rag.add_doc'))}</h2><div class='card'>" + add_form + "</div>"
            + f"<h2>{e(h2_docs)}</h2><div class='card'>{docs_html}</div>"
            + f"<h2>{e(_i18n.tr('rag.ask'))}</h2><div class='card'>" + ask_form + "</div>")
    return page(_i18n.tr("rag.title"), body, "/rag")


# ---------- додавання ----------
@router.post("/rag/add")
async def rag_add(req: Request, name: str = Form(""), text: str = Form(""),
                  file: UploadFile = File(None)):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    st = load_store()

    data = b""
    fname = ""
    if file is not None and file.filename:
        ext = Path(file.filename).suffix.lower()
        if ext not in (".txt", ".md"):
            audit("rag_add_reject", f"{file.filename}: не .txt/.md")
            return _redir(err=_i18n.tr("rag.err_ext"))
        chunks_b = []
        total = 0
        while True:
            part = await file.read(2**20)
            if not part:
                break
            total += len(part)
            if total > MAX_UPLOAD:
                audit("rag_add_reject", f"{file.filename}: >2 МБ")
                return _redir(err=_i18n.tr("rag.err_too_big"))
            chunks_b.append(part)
        data = b"".join(chunks_b)
        fname = Path(file.filename).stem
    if text.strip():
        data = text.strip().encode()
        fname = fname or ""
    if not name.strip() and fname:
        name = fname
    name = name.strip()[:80]
    if not name or not data:
        audit("rag_add_reject", name[:40] or "(порожньо)")
        return _redir(err=_i18n.tr("rag.err_need_input"))

    doc_text = data.decode("utf-8", errors="replace")
    chunks = chunk_text(doc_text)
    if not chunks:
        return _redir(err=_i18n.tr("rag.err_empty_chunks"))
    if not has_embed_model():
        return _redir(err=_i18n.tr("rag.err_no_embed"))

    vecs = []
    for i, ch in enumerate(chunks):
        v = embed(ch)
        if v is None:
            audit("rag_add_fail", f"{name}: ембединг чанка {i + 1}/{len(chunks)} не вдався")
            return _redir(err=_i18n.tr("rag.err_embed_chunk").format(i=i + 1, n=len(chunks)))
        vecs.append(v)

    doc_id = uuid.uuid4().hex[:12]
    with _lock:
        st = load_store()  # перечитати під локом
        st["docs"].append({"id": doc_id, "name": name, "chunks": len(chunks),
                           "added": datetime.now().strftime("%d.%m.%Y %H:%M"),
                           "size": len(data)})
        st["vectors"][doc_id] = vecs
        st["texts"][doc_id] = chunks
        ok, size = save_store(st)
        if not ok:
            st["docs"].pop()
            st["vectors"].pop(doc_id, None)
            st["texts"].pop(doc_id, None)
            audit("rag_add_reject", f"{name}: сховище перевищило б ліміт {fmt_mb(MAX_STORE)}")
            return _redir(err=_i18n.tr("rag.err_store_full").format(size=fmt_mb(MAX_STORE)))
    audit("rag_add", f"{name}: {len(chunks)} чанків, {fmt_mb(len(data))}")
    return _redir(msg=_i18n.plural(len(chunks), "rag.added").format(name=name, n=len(chunks)))


# ---------- видалення ----------
@router.post("/rag/delete")
async def rag_delete(req: Request, id: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    with _lock:
        st = load_store()
        doc = next((d for d in st["docs"] if d.get("id") == id), None)
        if not doc:
            return _redir(err=_i18n.tr("rag.err_not_found"))
        st["docs"] = [d for d in st["docs"] if d.get("id") != id]
        st["vectors"].pop(id, None)
        st["texts"].pop(id, None)
        save_store(st)
    audit("rag_delete", doc.get("name", id))
    return _redir(msg=_i18n.tr("rag.msg_deleted").format(name=doc.get("name", id)))


# ---------- запит ----------
@router.post("/rag/ask", response_class=HTMLResponse)
def rag_ask(req: Request, q: str = Form(""), model: str = Form("")):
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    q = (q or "").strip()
    if not q:
        return _redir(err=_i18n.tr("rag.err_empty_q"))
    audit("rag_ask", f"{q[:120]} | {model[:60]}")

    st = load_store()
    answer_html = ""
    if not any(st["vectors"].values()):
        answer_html = f"<p class='err'>{e(_i18n.tr('rag.err_store_empty'))}</p>"
    elif not has_embed_model():
        answer_html = (f"<div class='top-note'><b>{e(_i18n.tr('rag.emb_missing_b'))}</b>"
                       "<pre>ollama pull nomic-embed-text</pre></div>")
    else:
        qvec = embed(q)
        if qvec is None:
            answer_html = f"<p class='err'>{e(_i18n.tr('rag.err_embed_q'))}</p>"
        else:
            hits = search(st, qvec)
            if not hits or all(h["score"] <= 0 for h in hits):
                answer_html = f"<div class='top-note'>{e(_i18n.tr('rag.no_hits'))}</div>"
            else:
                ctx_parts = []
                for i, h in enumerate(hits, 1):
                    ctx_parts.append(f"[{i}] Документ «{h['name']}», чанк {h['idx'] + 1}:\n{h['text']}")
                context = "\n\n".join(ctx_parts)
                prompt = (f"{SYS_PROMPT}\n\nКонтекст:\n{context}\n\nПитання: {q}\n\nВідповідь:")
                gen = ollama_api("/api/generate", "POST",
                                 {"model": model, "prompt": prompt, "stream": False}, ASK_TIMEOUT)
                if not gen or not gen.get("response"):
                    answer_html = f"<p class='err'>{e(_i18n.tr('rag.err_model_fail'))}</p>"
                else:
                    src_rows = "".join(
                        f"<div class='kv'><span>{e(h['name'])}</span>"
                        f"<span class='mut'>{e(_i18n.tr('rag.src_chunk').format(n=h['idx'] + 1, s='%.3f' % h['score']))}</span></div>"
                        for h in hits)
                    answer_html = (f"<div class='card'><pre style='white-space:pre-wrap'>{e(gen['response'].strip())}</pre></div>"
                                   f"<h2>{e(_i18n.tr('rag.h2_sources'))}</h2><div class='card'>{src_rows}</div>")

    note = "" if has_embed_model() else (
        f"<div class='top-note'><b>{e(_i18n.tr('rag.emb_missing_b'))}</b>"
        "<pre>ollama pull nomic-embed-text</pre></div>")
    sel_html, sel_note = _models_select()
    ask_form = (f"<form method='post' action='/rag/ask'>"
                f"<textarea name='q' rows='3'>{e(q)}</textarea>"
                f"<p style='margin:10px 0'>{sel_html}</p>"
                f"<button>{e(_i18n.tr('rag.ask'))}</button></form>{sel_note}")
    body = (head(e(_i18n.tr("rag.title")), e(_i18n.tr("rag.sub_answer")))
            + answer_html
            + f"<h2>{e(_i18n.tr('rag.h2_another'))}</h2><div class='card'>" + ask_form + "</div>"
            + f"<p style='margin-top:14px'><a href='/rag'>{e(_i18n.tr('rag.back_link'))}</a></p>")
    return page(_i18n.tr("rag.tab_answer"), body, "/rag")
