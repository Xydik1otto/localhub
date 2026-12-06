#!/usr/bin/env python3
"""LocalHub — керування зв'язкою llama.cpp (Qwen4-35B) + Hermes Agent."""
import json, os, re, subprocess, time
from pathlib import Path
import yaml
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import i18n as _i18n
from common import DATA, audit, e, fmt_size, head, page, session_ok, set_ip, tcp_up
from json_store import write_json

router = APIRouter()

_i18n.register("agent", {
    "nav":   {"uk": "Агент (Hermes)", "en": "Agent (Hermes)", "zh": "智能体 (Hermes)",
              "hi": "एजेंट (Hermes)", "es": "Agente (Hermes)", "fr": "Agent (Hermes)",
              "ar": "الوكيل (Hermes)", "pt": "Agente (Hermes)", "de": "Agent (Hermes)",
              "ja": "エージェント (Hermes)"},
    "title": {"uk": "Агент Qwen4 + Hermes", "en": "Qwen4 + Hermes Agent",
              "zh": "Qwen4 + Hermes 智能体", "hi": "Qwen4 + Hermes एजेंट",
              "es": "Agente Qwen4 + Hermes", "fr": "Agent Qwen4 + Hermes",
              "ar": "وكيل Qwen4 + Hermes", "pt": "Agente Qwen4 + Hermes",
              "de": "Qwen4 + Hermes Agent", "ja": "Qwen4 + Hermes エージェント"},
    "sub":   {"uk": "Керування локальним llama-server, вибором GGUF-моделі та налаштуваннями Hermes Agent",
              "en": "Manage local llama-server, GGUF model selection and Hermes Agent settings",
              "zh": "管理本地 llama-server、GGUF 模型选择与 Hermes Agent 设置",
              "hi": "स्थानीय llama-server, GGUF मॉडल चयन और Hermes Agent सेटिंग्स प्रबंधित करें",
              "es": "Gestionar llama-server local, selección de modelo GGUF y ajustes de Hermes Agent",
              "fr": "Gérer llama-server local, la sélection du modèle GGUF et les réglages Hermes Agent",
              "ar": "إدارة llama-server المحلي واختيار نموذج GGUF وإعدادات Hermes Agent",
              "pt": "Gerenciar llama-server local, seleção de modelo GGUF e configurações do Hermes Agent",
              "de": "Lokalen llama-server, GGUF-Modellauswahl und Hermes-Agent-Einstellungen verwalten",
              "ja": "ローカル llama-server、GGUF モデル選択、Hermes Agent 設定を管理"},
    "start_restart": {"uk": "Старт / Рестарт", "en": "Start / Restart", "zh": "启动 / 重启",
                      "hi": "स्टार्ट / रीस्टार्ट", "es": "Inicio / Reinicio",
                      "fr": "Démarrer / Redémarrer", "ar": "تشغيل / إعادة تشغيل",
                      "pt": "Iniciar / Reiniciar", "de": "Start / Neustart", "ja": "開始 / 再起動"},
    "stop": {"uk": "Стоп", "en": "Stop", "zh": "停止", "hi": "स्टॉप", "es": "Parar",
             "fr": "Arrêter", "ar": "إيقاف", "pt": "Parar", "de": "Stopp", "ja": "停止"},
    "gw_restart": {"uk": "Перезапустити Gateway", "en": "Restart Gateway", "zh": "重启 Gateway",
                   "hi": "Gateway रीस्टार्ट करें", "es": "Reiniciar Gateway",
                   "fr": "Redémarrer Gateway", "ar": "إعادة تشغيل Gateway",
                   "pt": "Reiniciar Gateway", "de": "Gateway neu starten", "ja": "Gateway を再起動"},
    "gw_bind": {"uk": "Прив'язати до :8080", "en": "Bind to :8080", "zh": "绑定到 :8080",
                "hi": ":8080 से बाइंड करें", "es": "Vincular a :8080", "fr": "Lier à :8080",
                "ar": "ربط بالمنفذ :8080", "pt": "Vincular a :8080", "de": "An :8080 binden",
                "ja": ":8080 にバインド"},
    "h1_model": {"uk": "1. Модель та інференс (llama.cpp)", "en": "1. Model & inference (llama.cpp)",
                 "zh": "1. 模型与推理 (llama.cpp)", "hi": "1. मॉडल और इन्फ़रेंस (llama.cpp)",
                 "es": "1. Modelo e inferencia (llama.cpp)", "fr": "1. Modèle et inférence (llama.cpp)",
                 "ar": "1. النموذج والاستدلال (llama.cpp)", "pt": "1. Modelo e inferência (llama.cpp)",
                 "de": "1. Modell & Inferenz (llama.cpp)", "ja": "1. モデルと推論 (llama.cpp)"},
    "lbl_model": {"uk": "Активний GGUF-файл (перезапускає llama-server при зміні)",
                  "en": "Active GGUF file (restarts llama-server on change)",
                  "zh": "活动 GGUF 文件（更改时重启 llama-server）",
                  "hi": "सक्रिय GGUF फ़ाइल (बदलने पर llama-server रीस्टार्ट होती है)",
                  "es": "Archivo GGUF activo (reinicia llama-server al cambiar)",
                  "fr": "Fichier GGUF actif (relance llama-server au changement)",
                  "ar": "ملف GGUF النشط (يعيد تشغيل llama-server عند التغيير)",
                  "pt": "Arquivo GGUF ativo (reinicia o llama-server ao mudar)",
                  "de": "Aktive GGUF-Datei (startet llama-server bei Änderung neu)",
                  "ja": "アクティブな GGUF ファイル（変更で llama-server を再起動）"},
    "lbl_ctx": {"uk": "Контекстне вікно (KV q8_0)", "en": "Context window (KV q8_0)",
                "zh": "上下文窗口 (KV q8_0)", "hi": "संदर्भ विंडो (KV q8_0)",
                "es": "Ventana de contexto (KV q8_0)", "fr": "Fenêtre de contexte (KV q8_0)",
                "ar": "نافذة السياق (KV q8_0)", "pt": "Janela de contexto (KV q8_0)",
                "de": "Kontextfenster (KV q8_0)", "ja": "コンテキストウィンドウ (KV q8_0)"},
    "ctx_tokens": {"uk": "{n} токенів", "en": "{n} tokens", "zh": "{n} 个词元", "hi": "{n} टोकन",
                   "es": "{n} tokens", "fr": "{n} jetons", "ar": "{n} رموز", "pt": "{n} tokens",
                   "de": "{n} Tokens", "ja": "{n} トークン"},
    "lbl_ngl": {"uk": "GPU шари (-ngl)", "en": "GPU layers (-ngl)", "zh": "GPU 层 (-ngl)",
                "hi": "GPU लेयर (-ngl)", "es": "Capas GPU (-ngl)", "fr": "Couches GPU (-ngl)",
                "ar": "طبقات GPU (-ngl)", "pt": "Camadas GPU (-ngl)", "de": "GPU-Layer (-ngl)",
                "ja": "GPU レイヤー (-ngl)"},
    "lbl_moe": {"uk": "MoE експерти в RAM (-ot CPU)", "en": "MoE experts in RAM (-ot CPU)",
                "zh": "MoE 专家在 RAM (-ot CPU)", "hi": "MoE एक्सपर्ट RAM में (-ot CPU)",
                "es": "Expertos MoE en RAM (-ot CPU)", "fr": "Experts MoE en RAM (-ot CPU)",
                "ar": "خبراء MoE في RAM (-ot CPU)", "pt": "Peritos MoE na RAM (-ot CPU)",
                "de": "MoE-Experten im RAM (-ot CPU)", "ja": "MoE エキスパートを RAM に (-ot CPU)"},
    "h2_hermes": {"uk": "2. Поведінка та інструменти Hermes Agent",
                  "en": "2. Hermes Agent behaviour & tools", "zh": "2. Hermes Agent 行为与工具",
                  "hi": "2. Hermes Agent व्यवहार और टूल",
                  "es": "2. Comportamiento y herramientas de Hermes Agent",
                  "fr": "2. Comportement et outils de Hermes Agent",
                  "ar": "2. سلوك وأدوات Hermes Agent",
                  "pt": "2. Comportamento e ferramentas do Hermes Agent",
                  "de": "2. Hermes-Agent-Verhalten & Tools", "ja": "2. Hermes Agent の挙動とツール"},
    "lbl_turns": {"uk": "Max tool turns (кроків агента за запит)",
                  "en": "Max tool turns (agent steps per request)",
                  "zh": "最大工具轮数（每次请求的智能体步骤）",
                  "hi": "अधिकतम टूल टर्न (प्रति अनुरोध एजेंट स्टेप)",
                  "es": "Máx. turnos de herramienta (pasos del agente por petición)",
                  "fr": "Tours d'outils max (étapes de l'agent par requête)",
                  "ar": "أقصى عدد لأدوات (خطوات الوكيل لكل طلب)",
                  "pt": "Máx. turnos de ferramenta (passos do agente por pedido)",
                  "de": "Max. Tool-Turns (Agent-Schritte pro Anfrage)",
                  "ja": "最大ツールターン（リクエストごとのエージェントステップ）"},
    "lbl_mem": {"uk": "Довгострокова пам'ять (MEMORY.md)", "en": "Long-term memory (MEMORY.md)",
                "zh": "长期记忆 (MEMORY.md)", "hi": "दीर्घकालिक स्मृति (MEMORY.md)",
                "es": "Memoria a largo plazo (MEMORY.md)", "fr": "Mémoire à long terme (MEMORY.md)",
                "ar": "الذاكرة طويلة الأمد (MEMORY.md)", "pt": "Memória de longo prazo (MEMORY.md)",
                "de": "Langzeitgedächtnis (MEMORY.md)", "ja": "長期メモリ (MEMORY.md)"},
    "lbl_tools": {"uk": "Дозволені набори інструментів (Toolsets)", "en": "Allowed toolsets",
                  "zh": "允许的工具集 (Toolsets)", "hi": "अनुमत टूलसेट",
                  "es": "Conjuntos de herramientas permitidos",
                  "fr": "Ensembles d'outils autorisés",
                  "ar": "مجموعات الأدوات المسموح بها",
                  "pt": "Conjuntos de ferramentas permitidos",
                  "de": "Erlaubte Toolsets", "ja": "許可されたツールセット"},
    "lbl_prompt": {"uk": "Системний промпт агента (agent.system_prompt)",
                   "en": "Agent system prompt (agent.system_prompt)",
                   "zh": "智能体系统提示词 (agent.system_prompt)",
                   "hi": "एजेंट सिस्टम प्रॉम्प्ट (agent.system_prompt)",
                   "es": "Prompt de sistema del agente (agent.system_prompt)",
                   "fr": "Prompt système de l'agent (agent.system_prompt)",
                   "ar": "موجّه النظام للوكيل (agent.system_prompt)",
                   "pt": "Prompt de sistema do agente (agent.system_prompt)",
                   "de": "System-Prompt des Agenten (agent.system_prompt)",
                   "ja": "エージェントのシステムプロンプト (agent.system_prompt)"},
    "ph_prompt": {"uk": "Наприклад: Ти автономний інженер сервера. Відповідай українською; перед зміною системних конфігів перевіряй статус сервісів.",
                  "en": "Example: You are an autonomous server engineer. Answer concisely; check service status before changing system configs.",
                  "zh": "例如：你是自主的服务器工程师。用用户的语言回答；更改系统配置前先检查服务状态。",
                  "hi": "उदाहरण: आप एक स्वायत्त सर्वर इंजीनियर हैं। संक्षेप में उत्तर दें; सिस्टम कॉन्फ़िग बदलने से पहले सेवा स्थिति जांचें।",
                  "es": "Ejemplo: Eres un ingeniero autónomo de servidores. Responde en el idioma del usuario; comprueba el estado de los servicios antes de cambiar configs.",
                  "fr": "Exemple : Vous êtes un ingénieur serveur autonome. Répondez dans la langue de l'utilisateur ; vérifiez l'état des services avant toute modification.",
                  "ar": "مثال: أنت مهندس خوادم مستقل. أجب بلغة المستخدم؛ تحقق من حالة الخدمات قبل تغيير الإعدادات.",
                  "pt": "Exemplo: És um engenheiro autónomo de servidores. Responde no idioma do utilizador; verifica o estado dos serviços antes de mudar configs.",
                  "de": "Beispiel: Du bist ein autonomer Server-Engineer. Antworte in der Sprache des Nutzers; prüfe Service-Status vor Konfigänderungen.",
                  "ja": "例：あなたは自律型サーバーエンジニアです。ユーザーの言語で回答；システム設定変更前にサービス状況を確認する。"},
    "btn_save": {"uk": "Зберегти та застосувати", "en": "Save & apply", "zh": "保存并应用",
                 "hi": "सहेजें और लागू करें", "es": "Guardar y aplicar",
                 "fr": "Enregistrer et appliquer", "ar": "حفظ وتطبيق",
                 "pt": "Guardar e aplicar", "de": "Speichern & anwenden", "ja": "保存して適用"},
    "lbl_restart_now": {"uk": "Перезапустити llama-server і Hermes Gateway",
                        "en": "Restart llama-server and Hermes Gateway",
                        "zh": "重启 llama-server 和 Hermes Gateway",
                        "hi": "llama-server और Hermes Gateway रीस्टार्ट करें",
                        "es": "Reiniciar llama-server y Hermes Gateway",
                        "fr": "Relancer llama-server et Hermes Gateway",
                        "ar": "إعادة تشغيل llama-server و Hermes Gateway",
                        "pt": "Reiniciar llama-server e Hermes Gateway",
                        "de": "llama-server und Hermes Gateway neu starten",
                        "ja": "llama-server と Hermes Gateway を再起動"},
    "h2_logs": {"uk": "Логи процесів", "en": "Process logs", "zh": "进程日志", "hi": "प्रोसेस लॉग",
                "es": "Registros de procesos", "fr": "Journaux des processus",
                "ar": "سجلات العمليات", "pt": "Registos de processos",
                "de": "Prozess-Logs", "ja": "プロセスログ"},
    "no_llama_log": {"uk": "Сервер ще не запускався", "en": "Server has not run yet",
                     "zh": "服务器尚未运行", "hi": "सर्वर अभी नहीं चला",
                     "es": "El servidor aún no se ha ejecutado",
                     "fr": "Le serveur n'a pas encore tourné",
                     "ar": "الخادم لم يعمل بعد", "pt": "O servidor ainda não correu",
                     "de": "Server lief noch nicht", "ja": "サーバーはまだ起動していない"},
    "empty_log": {"uk": "Лог порожній", "en": "Log is empty", "zh": "日志为空", "hi": "लॉग खाली है",
                  "es": "El registro está vacío", "fr": "Le journal est vide",
                  "ar": "السجل فارغ", "pt": "O registo está vazio", "de": "Log ist leer",
                  "ja": "ログは空です"},
    "saved_note": {"uk": "Налаштування збережено та застосовано.",
                   "en": "Settings saved and applied.", "zh": "设置已保存并应用。",
                   "hi": "सेटिंग्स सहेजी और लागू की गईं।", "es": "Ajustes guardados y aplicados.",
                   "fr": "Réglages enregistrés et appliqués.", "ar": "حُفظت الإعدادات وطُبقت.",
                   "pt": "Configurações guardadas e aplicadas.",
                   "de": "Einstellungen gespeichert und angewendet.",
                   "ja": "設定を保存して適用しました。"},
    "act_note": {"uk": "Виконано дію: {act}", "en": "Action performed: {act}",
                 "zh": "已执行操作：{act}", "hi": "क्रिया हुई: {act}", "es": "Acción realizada: {act}",
                 "fr": "Action effectuée : {act}", "ar": "تم التنفيذ: {act}",
                 "pt": "Ação executada: {act}", "de": "Aktion ausgeführt: {act}",
                 "ja": "実行したアクション: {act}"},
})

LLM_CFG_FILE = DATA / "agent_llm.json"
HERMES_DIR = Path.home() / ".hermes"
HERMES_CFG = HERMES_DIR / "config.yaml"
HERMES_ENV = HERMES_DIR / ".env"
HERMES_BIN = Path.home() / ".local" / "bin" / "hermes"
LLAMA_LOG = Path("/tmp/llama_qwen4.log")

LAB_DIR = Path.home() / "qwen4-lab"


def _hub():
    """Медіа-хаб другого диска: /media/<поточний-користувач>/DATA_HUB."""
    return Path("/media") / Path.home().name / "DATA_HUB"


SEARCH_DIRS = [
    LAB_DIR,
    _hub() / "llm-gguf",
    DATA / "gguf",
]

ALL_TOOLSETS = ["terminal", "file", "web", "browser", "skills", "todo", "cronjob", "memory", "vision"]


def _discover_gguf():
    found = []
    for base in SEARCH_DIRS:
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.gguf")):
            if p.name.startswith("mtp-"):
                continue
            found.append((str(p), f"{p.name} ({fmt_size(p.stat().st_size)})"))
    return found


def _default_model():
    return str(_hub() / "llm-gguf" / "Qwen4-35B-A3B-Uncensored-GGUF"
               / "Qwen4-35B-A3B-Uncensored-Q4_K_M.gguf")


def _load_llm_cfg():
    default = {
        "model_path": _default_model(),
        "ctx_size": 32768,
        "ngl": 99,
        "moe_cpu": True,
    }
    if LLM_CFG_FILE.exists():
        try:
            default.update(json.loads(LLM_CFG_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    return default


def _load_hermes_yaml():
    if not HERMES_CFG.exists():
        return {}
    try:
        return yaml.safe_load(HERMES_CFG.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _save_hermes_yaml(data: dict):
    HERMES_CFG.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=False),
        encoding="utf-8",
    )


def _ensure_env_key():
    if not HERMES_ENV.exists():
        return
    txt = HERMES_ENV.read_text(encoding="utf-8", errors="ignore")
    if not re.search(r"^OPENAI_API_KEY=", txt, re.M):
        txt += "\nOPENAI_API_KEY=sk-local-qwen4\n"
        HERMES_ENV.write_text(txt, encoding="utf-8")


def _llama_running():
    return tcp_up(8080, "127.0.0.1")


def _hermes_gw_pid():
    try:
        out = subprocess.check_output(["pgrep", "-f", "hermes_cli.main.*gateway"], text=True).strip()
        return out.splitlines()[0] if out else ""
    except Exception:
        return ""


def _start_llama():
    subprocess.run(["pkill", "-f", "llama-server.*8080"], stderr=subprocess.DEVNULL)
    time.sleep(0.5)
    logf = open(LLAMA_LOG, "ab")
    subprocess.Popen(
        [str(LAB_DIR / "run_qwen4.sh")],
        stdout=logf,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


def _stop_llama():
    subprocess.run(["pkill", "-f", "llama-server.*8080"], stderr=subprocess.DEVNULL)


def _restart_hermes_gw():
    subprocess.run([str(HERMES_BIN), "gateway", "restart"], timeout=20, stderr=subprocess.DEVNULL)


@router.get("/agent", response_class=HTMLResponse)
def agent_page(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)

    tr = _i18n.tr
    llm_cfg = _load_llm_cfg()
    hcfg = _load_hermes_yaml()
    models = _discover_gguf()

    llama_up = _llama_running()
    gw_pid = _hermes_gw_pid()

    m_cfg = hcfg.get("model") or {}
    a_cfg = hcfg.get("agent") or {}
    mem_cfg = hcfg.get("memory") or {}
    pt_cfg = hcfg.get("platform_toolsets") or {}
    active_tools = pt_cfg.get("cli") or ["terminal", "file", "web", "skills", "todo", "memory"]
    if active_tools == ["hermes-cli"]:
        active_tools = ALL_TOOLSETS

    model_opts = ""
    for path, label in models:
        sel = " selected" if path == llm_cfg.get("model_path") else ""
        model_opts += f"<option value='{e(path)}'{sel}>{e(label)}</option>"
    if not model_opts:
        model_opts = f"<option value='{e(llm_cfg['model_path'])}'>{e(llm_cfg['model_path'])}</option>"

    ctx_opts = ""
    for c in (8192, 16384, 32768, 65536):
        sel = " selected" if int(llm_cfg.get("ctx_size", 32768)) == c else ""
        ctx_opts += f"<option value='{c}'{sel}>{e(tr('agent.ctx_tokens').format(n=c))}</option>"

    re_opts = ""
    cur_re = str(a_cfg.get("reasoning_effort", "medium"))
    for val in ("none", "low", "medium", "high"):
        sel = " selected" if cur_re == val else ""
        re_opts += f"<option value='{val}'{sel}>{val}</option>"

    tool_checks = ""
    for t in ALL_TOOLSETS:
        chk = " checked" if t in active_tools else ""
        tool_checks += (
            f"<label style='display:inline-flex;align-items:center;gap:6px;margin:4px 12px 4px 0;cursor:pointer'>"
            f"<input type='checkbox' name='tools' value='{t}'{chk}> <span>{t}</span></label>"
        )

    llama_log_tail = ""
    if LLAMA_LOG.exists():
        llama_log_tail = "\n".join(LLAMA_LOG.read_text(errors="ignore").splitlines()[-18:])

    gw_log = HERMES_DIR / "logs" / "gateway.log"
    if not gw_log.exists():
        gw_log = HERMES_DIR / "gateway-starts.log"
    gw_log_tail = "\n".join(gw_log.read_text(errors="ignore").splitlines()[-15:]) if gw_log.exists() else tr("agent.empty_log")

    notice = ""
    if req.query_params.get("saved"):
        notice = f"<div class='top-note' style='border-color:var(--ok)'>{e(tr('agent.saved_note'))}</div>"
    elif req.query_params.get("act"):
        notice = f"<div class='top-note'>{e(tr('agent.act_note').format(act=req.query_params.get('act')))}</div>"

    status_cards = f"""
    <div class='row' style='margin-bottom:14px'>
      <div class='card stat'>
        <div class='v'><span class='dot {'up' if llama_up else 'down'}'></span>{'Online (:8080)' if llama_up else 'Offline'}</div>
        <div class='l'>llama-server · alias: <b>{e(m_cfg.get('default', 'qwen4-35b'))}</b></div>
        <div style='margin-top:10px;display:flex;gap:8px'>
          <form class='inline' method='post' action='/agent/ctl'><input type='hidden' name='cmd' value='llama_start'><button>{e(tr('agent.start_restart'))}</button></form>
          <form class='inline' method='post' action='/agent/ctl'><input type='hidden' name='cmd' value='llama_stop'><button class='danger'>{e(tr('agent.stop'))}</button></form>
        </div>
      </div>
      <div class='card stat'>
        <div class='v'><span class='dot {'up' if gw_pid else 'down'}'></span>{'Running (PID ' + e(gw_pid) + ')' if gw_pid else 'Stopped'}</div>
        <div class='l'>Hermes Gateway · provider: <b>{e(m_cfg.get('provider', 'auto'))}</b></div>
        <div style='margin-top:10px;display:flex;gap:8px'>
          <form class='inline' method='post' action='/agent/ctl'><input type='hidden' name='cmd' value='hermes_restart'><button>{e(tr('agent.gw_restart'))}</button></form>
          <form class='inline' method='post' action='/agent/ctl'><input type='hidden' name='cmd' value='hermes_bind'><button class='gray'>{e(tr('agent.gw_bind'))}</button></form>
        </div>
      </div>
    </div>
    """

    form_html = f"""
    <form method='post' action='/agent/save' class='card'>
      <h2 style='margin-top:0'>{e(tr('agent.h1_model'))}</h2>
      <div style='margin-bottom:10px'>
        <label class='mut' style='display:block;margin-bottom:4px'>{e(tr('agent.lbl_model'))}</label>
        <select name='model_path' style='width:100%'>{model_opts}</select>
      </div>
      <div class='row' style='margin-bottom:10px'>
        <div style='flex:1'>
          <label class='mut' style='display:block;margin-bottom:4px'>{e(tr('agent.lbl_ctx'))}</label>
          <select name='ctx_size' style='width:100%'>{ctx_opts}</select>
        </div>
        <div style='flex:1'>
          <label class='mut' style='display:block;margin-bottom:4px'>{e(tr('agent.lbl_ngl'))}</label>
          <input type='number' name='ngl' value='{int(llm_cfg.get("ngl", 99))}' min='0' max='99' style='width:100%'>
        </div>
        <div style='flex:1;display:flex;align-items:end;padding-bottom:8px'>
          <label style='cursor:pointer'><input type='checkbox' name='moe_cpu' value='1' {'checked' if llm_cfg.get('moe_cpu', True) else ''}> {e(tr('agent.lbl_moe'))}</label>
        </div>
      </div>

      <h2>{e(tr('agent.h2_hermes'))}</h2>
      <div class='row' style='margin-bottom:10px'>
        <div style='flex:1'>
          <label class='mut' style='display:block;margin-bottom:4px'>{e(tr('agent.lbl_turns'))}</label>
          <input type='number' name='max_turns' value='{int(a_cfg.get("max_turns", 50))}' min='1' max='500' style='width:100%'>
        </div>
        <div style='flex:1'>
          <label class='mut' style='display:block;margin-bottom:4px'>Reasoning effort</label>
          <select name='reasoning_effort' style='width:100%'>{re_opts}</select>
        </div>
        <div style='flex:1;display:flex;align-items:end;padding-bottom:8px'>
          <label style='cursor:pointer'><input type='checkbox' name='memory_enabled' value='1' {'checked' if mem_cfg.get('memory_enabled', True) else ''}> {e(tr('agent.lbl_mem'))}</label>
        </div>
      </div>

      <div style='margin-bottom:10px'>
        <label class='mut' style='display:block;margin-bottom:4px'>{e(tr('agent.lbl_tools'))}</label>
        <div>{tool_checks}</div>
      </div>

      <div style='margin-bottom:12px'>
        <label class='mut' style='display:block;margin-bottom:4px'>{e(tr('agent.lbl_prompt'))}</label>
        <textarea name='system_prompt' rows='4' placeholder='{e(tr("agent.ph_prompt"))}.'>{e(a_cfg.get('system_prompt', ''))}</textarea>
      </div>

      <div style='display:flex;gap:10px;align-items:center'>
        <button type='submit'>{e(tr('agent.btn_save'))}</button>
        <label class='mut' style='cursor:pointer'><input type='checkbox' name='restart_now' value='1' checked> {e(tr('agent.lbl_restart_now'))}</label>
      </div>
    </form>
    """

    logs_html = f"""
    <h2>{e(tr('agent.h2_logs'))}</h2>
    <div class='row'>
      <div class='card' style='flex:1;min-width:300px'>
        <div class='mut' style='margin-bottom:6px'>llama-server (/tmp/llama_qwen4.log)</div>
        <pre style='max-height:240px;font-size:12px'>{e(llama_log_tail or tr('agent.no_llama_log'))}</pre>
      </div>
      <div class='card' style='flex:1;min-width:300px'>
        <div class='mut' style='margin-bottom:6px'>Hermes Gateway</div>
        <pre style='max-height:240px;font-size:12px'>{e(gw_log_tail)}</pre>
      </div>
    </div>
    """

    body = head(tr("agent.title"), tr("agent.sub")) + notice + status_cards + form_html + logs_html
    return page(tr("agent.nav"), body, "/agent")


@router.post("/agent/ctl")
def agent_ctl(req: Request, cmd: str = Form("")):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    if cmd == "llama_start":
        _start_llama()
        audit("agent_llama_start")
    elif cmd == "llama_stop":
        _stop_llama()
        audit("agent_llama_stop")
    elif cmd == "hermes_restart":
        _restart_hermes_gw()
        audit("agent_hermes_restart")
    elif cmd == "hermes_bind":
        hcfg = _load_hermes_yaml()
        llm_cfg = _load_llm_cfg()
        hcfg.setdefault("model", {})
        hcfg["model"]["provider"] = "custom"
        hcfg["model"]["base_url"] = "http://127.0.0.1:8080/v1"
        hcfg["model"]["default"] = "qwen4-35b"
        hcfg["model"]["context_length"] = int(llm_cfg.get("ctx_size", 32768))
        _ensure_env_key()
        _save_hermes_yaml(hcfg)
        _restart_hermes_gw()
        audit("agent_hermes_bind_local")
    return RedirectResponse(f"/agent?act={cmd}", 303)


@router.post("/agent/save")
async def agent_save(req: Request):
    if not session_ok(req):
        return RedirectResponse("/login", 303)
    set_ip(req)
    form = await req.form()

    ctx_size = int(form.get("ctx_size", 32768))
    llm_cfg = {
        "model_path": str(form.get("model_path", "")).strip(),
        "ctx_size": ctx_size,
        "ngl": int(form.get("ngl", 99)),
        "moe_cpu": form.get("moe_cpu") == "1",
    }
    write_json(LLM_CFG_FILE, llm_cfg)

    hcfg = _load_hermes_yaml()
    hcfg.setdefault("model", {})
    hcfg["model"]["provider"] = "custom"
    hcfg["model"]["base_url"] = "http://127.0.0.1:8080/v1"
    hcfg["model"]["default"] = "qwen4-35b"
    hcfg["model"]["context_length"] = ctx_size

    hcfg.setdefault("agent", {})
    hcfg["agent"]["max_turns"] = int(form.get("max_turns", 50))
    hcfg["agent"]["reasoning_effort"] = str(form.get("reasoning_effort", "medium"))
    sp = str(form.get("system_prompt", "")).strip()
    if sp:
        hcfg["agent"]["system_prompt"] = sp
    else:
        hcfg["agent"].pop("system_prompt", None)

    hcfg.setdefault("memory", {})
    hcfg["memory"]["memory_enabled"] = form.get("memory_enabled") == "1"

    tools = form.getlist("tools") or ["terminal", "file", "web", "skills", "todo", "memory"]
    hcfg.setdefault("platform_toolsets", {})
    hcfg["platform_toolsets"]["cli"] = tools
    hcfg["platform_toolsets"]["telegram"] = tools + ["send_message"]

    # Вимикаємо зовнішній OpenRouter для допоміжних задач, щоб усе крутилось локально
    hcfg.setdefault("auxiliary", {})
    for task in ("compression", "title_generation", "session_search"):
        hcfg["auxiliary"][task] = {"provider": "custom", "model": "qwen4-35b"}

    _ensure_env_key()
    _save_hermes_yaml(hcfg)
    audit("agent_cfg_saved", llm_cfg["model_path"])

    if form.get("restart_now") == "1":
        _start_llama()
        _restart_hermes_gw()

    return RedirectResponse("/agent?saved=1", 303)
