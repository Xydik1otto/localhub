#!/usr/bin/env python3
"""LocalHub v2 — каталог моделей Ollama Library: фільтри, пошук, pull з live-прогресом,
серверний пошук по Hugging Face + Ollama Library, перевірка HF-репозиторіїв."""
import json, re, textwrap, time, uuid, urllib.request
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from common import (DATA, HOST_IP, audit, e, fmt_size, head, ollama_api, page, run_cmd,
                    session_ok, set_ip)
from app_models import MODEL_NAME_RE, POLL_JS, _pull_worker, pull_jobs
from app_installer import (INSTALLS_DIR, NAME_RE, _do_deploy, _load_index,
                           validate_compose)

router = APIRouter()
LOGIN = RedirectResponse("/login", 303)
CATALOG_FILE = DATA / "catalog.json"

CAT_LABELS = {"chat": "чат", "coder": "код", "reasoning": "reasoning",
              "embedding": "embedding", "vision": "vision"}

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
            CATALOG_FILE.write_text(json.dumps(CATALOG_SEED, ensure_ascii=False, indent=1))
        except OSError:
            return CATALOG_SEED
    try:
        return json.loads(CATALOG_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return CATALOG_SEED


# ---------- Рекомендовані self-hosted сервіси ----------
SERVICES_CATALOG_FILE = DATA / "services_catalog.json"
SERV_CATS = {"media": "Медіа", "files": "Файли",
             "net": "Мережа і безпека", "dev": "Розробка"}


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
                json.dumps(SERVICES_SEED, ensure_ascii=False, indent=1))
        except OSError:
            return SERVICES_SEED
    try:
        return json.loads(SERVICES_CATALOG_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return SERVICES_SEED


def _svc_details(s, installed_slugs):
    """<details> одного сервісу: summary = назва + категорія; усередині опис, посилання, дія."""
    ins = s.get("slug") in installed_slugs
    cat_lbl = SERV_CATS.get(s.get("category"), s.get("category", ""))
    port = s.get("port")
    body = (f"<p style='margin:8px 0 2px'>{e(s.get('desc', ''))}</p>"
            f"<p style='margin:2px 0'><b>Коли варто:</b> {e(s.get('why', ''))}</p>"
            f"<p style='margin:2px 0'><a href='{e(s.get('site', ''))}' target='_blank' rel='noopener'>Сайт</a>"
            f" · <a href='{e(s.get('github', ''))}' target='_blank' rel='noopener'>GitHub</a>"
            f" · порт <b>{e(str(port)) if port else '—'}</b> на {e(HOST_IP)}</p>"
            f"<details style='margin:6px 0'><summary class='mut' style='cursor:pointer;font-size:12px'>"
            f"docker-compose (готовий)</summary><pre style='margin-top:6px'>{e(s.get('compose_yaml', ''))}</pre></details>")
    if ins:
        act = ("<span class='badge ok' data-tip='Сервіс із таким slug уже є у "
               "DATA/installs/index.json'>встановлено</span>")
    else:
        act = (f"<form class='inline' method='post' action='/catalog/service-install' "
               f"style='margin-top:6px'>"
               f"<input type='hidden' name='slug' value='{e(s.get('slug', ''))}'>"
               f"<button onclick=\"return confirm('Встановити «{e(s.get('name', ''))}»? "
               f"docker compose -p {e(s.get('slug', ''))} up -d (до 300 с).')\">Встановити</button></form>")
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
             f"style='cursor:pointer;padding:5px 12px;margin:0 4px 4px 0'>всі ({counts['all']})</span>")
    for c, lbl in SERV_CATS.items():
        pills += (f"<span class='badge svcpill' data-p='{e(c)}' onclick=\"svcFilter('{e(c)}')\" "
                  f"style='cursor:pointer;padding:5px 12px;margin:0 4px 4px 0'>{e(lbl)} ({counts.get(c, 0)})</span>")
    items = "".join(_svc_details(s, installed_slugs) for s in svcs) or "<p class='mut'>Каталог порожній.</p>"
    return ("<style>.svcpill.on{background:#20304d;color:#fff}</style>"
            "<h2 style='margin-top:16px'>Рекомендовані сервіси</h2>"
            "<div class='card'>"
            "<p class='mut' style='font-size:12px'>Готові мінімальні docker-compose для популярних "
            f"self-hosted сервісів: порти на {e(HOST_IP)}, named volumes, офіційні образи. "
            "Встановлення — docker compose -p &lt;slug&gt; up -d у ~/infra/installs "
            "(керує списком на сторінці «Встановлення»).</p>"
            f"<div id='svcpills'>{pills}</div><div id='svclist'>{items}</div></div>")


def _svc_note(q):
    """top-note з результатом встановлення сервісу з каталогу (?svc=...)."""
    m = re.search(r"(?:^|&)svc=([A-Za-z0-9_.-]{1,40})", q)
    if not m:
        return ""
    st = m.group(1)
    if st == "err":
        return "<div class='top-note'><span class='err'>Невідомий сервіс каталогу.</span></div>"
    if st == "bad":
        return ("<div class='top-note'><span class='err'>Compose відхилено валідацією "
                "(заборонені host-шляхи). Повідомте про це — дані каталогу фіксовані.</span></div>")
    if st == "dup":
        return ("<div class='top-note'><span class='warn'>Цей сервіс уже є у списку "
                "встановлених (/install).</span></div>")
    rec = next((x for x in _load_index() if x.get("name") == st), None)
    name = next((s.get("name") for s in get_services_catalog() if s.get("slug") == st),
                (rec or {}).get("name") or st)
    if rec and rec.get("status") == "deployed":
        return (f"<div class='top-note'><span class='ok'>✅ «{e(name)}» встановлено "
                f"(docker compose -p {e(st)} up -d). Порт — в описі сервісу вище.</span></div>")
    return (f"<div class='top-note'><span class='err'>❌ Помилка встановлення «{e(name)}» "
            f"(статус: {e((rec or {}).get('status') or '?')}). Подробиці — у docker виводі "
            "на сторінці «Встановлення».</span></div>")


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

HF_CDN_NOTE = ("Файловий CDN Hugging Face заблокований на цьому сервері — завантаж "
               "потрібний файл на своєму ПК з hf.co і імпортуй на сторінці "
               "<a href='/models'>Моделі</a> через «Імпорт GGUF».")

OL_HREF_RE = re.compile(r'href="(/(?:library|user)/[A-Za-z0-9._/-]+)"')


def _num(n):
    """1234567 -> '1 234 567' (для лічильників завантажень/вподобань)."""
    try:
        return f"{int(n):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


def _card(m, installed, preset=""):
    """HTML-картка моделі каталогу; preset — рекомендований тег (позначається selected)."""
    installed_badge = "<span class='badge ok'>встановлена</span>" if m["name"] in installed else ""
    unc = ("<span class='badge warn' data-tip='Модель без відмов-цензури'>uncensored</span>"
           if m.get("uncensored") else "")
    catb = f"<span class='badge'>{e(CAT_LABELS.get(m['category'], m['category']))}</span>"
    opts = ""
    for t in m["sizes"]:
        sel = " selected" if t == preset else ""
        opts += f"<option value='{e(t)}'{sel}>{e(t)}</option>"
    if preset and preset not in m["sizes"]:
        opts += f"<option value='{e(preset)}' selected>{e(preset)}</option>"
    pull = (f"<form class='inline' method='post' action='/catalog/pull' "
            f"style='display:flex;gap:6px;align-items:center;margin-top:6px'>"
            f"<input type='hidden' name='name' value='{e(m['name'])}'>"
            f"<select name='tag' data-tip='Тег кванту/розміру' style='padding:5px 8px'>{opts}</select>"
            f"<button data-tip='ollama pull у фоні; прогрес — угорі сторінки'>Завантажити</button></form>")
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
        raise RuntimeError("ollama.com не відповів (curl порожній)")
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
function filterCards(){
  const q = document.getElementById('q').value.toLowerCase().trim();
  document.querySelectorAll('[data-search]').forEach(el => {
    el.style.display = (!q || el.getAttribute('data-search').includes(q)) ? '' : 'none';
  });
}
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

    err_note = "<p class='err'>Некоректне імʼя моделі.</p>" if "err=name" in q else ""
    by_name = {m["name"]: m for m in cat}
    svc_installed = {x.get("name", "") for x in _load_index()}

    all_href = "/catalog" if (show_all or cat_filter) else "/catalog?all=1"
    pills = (f"<a href='{all_href}'><span class='badge "
             f"{'ok' if show_all or cat_filter else ''}' "
             f"style='padding:5px 12px;margin:0 4px 4px 0'>всі ({len(cat)})</span></a>")
    for c, lbl in list(CAT_LABELS.items()) + [("uncensored", "необмежені")]:
        n = len([m for m in cat if m.get("category") == c or (c == "uncensored" and m.get("uncensored"))])
        on = "ok" if cat_filter == c else ""
        pills += f"<a href='/catalog?cat={c}'><span class='badge {on}' style='padding:5px 12px;margin:0 4px 4px 0'>{e(lbl)} ({n})</span></a>"

    if cat_filter:
        items = [m for m in cat
                 if (cat_filter == "uncensored" and m.get("uncensored"))
                 or m.get("category") == cat_filter]
        list_title = f"{e(CAT_LABELS.get(cat_filter, 'необмежені'))} ({len(items)})"
        cards = "".join(_card(m, installed) for m in items)
    elif show_all:
        per = 12
        pages = max(1, (len(cat) + per - 1) // per)
        pg = min(pg, pages)
        items = cat[(pg - 1) * per: pg * per]
        list_title = f"Всі моделі ({len(cat)}) · сторінка {pg} з {pages}"
        nav = ""
        if pg > 1:
            nav += f"<a href='/catalog?all=1&page={pg - 1}'>← Попередня</a> "
        if pg < pages:
            nav += f"<a href='/catalog?all=1&page={pg + 1}'>Наступна →</a>"
        if nav:
            list_title += f" <span class='mut' style='font-size:12px'>{nav}</span>"
        cards = "".join(_card(m, installed) for m in items)
    else:
        rec = [(by_name[n], t) for n, t in RECOMMENDED if n in by_name]
        list_title = f"Рекомендовані для 11GB VRAM ({len(rec)})"
        cards = "".join(_card(m, installed, t) for m, t in rec)
    if not cards:
        cards = "<p class='mut'>Немає моделей у цій категорії.</p>"

    show_all_btn = "" if (show_all or cat_filter) else (
        f" <a href='/catalog?all=1'><span class='badge ok' "
        f"style='padding:4px 12px;font-size:12px'>Показати всі ({len(cat)})</span></a>")

    search_form = ("<div class='card'><form method='get' action='/catalog/search' "
                   "style='display:flex;gap:10px;flex-wrap:wrap'>"
                   "<input name='q' placeholder='Пошук в інтернеті: Hugging Face + Ollama Library…' "
                   "style='flex:1;min-width:240px'>"
                   "<button>Шукати</button></form></div>")

    hf_block = ("<h2>Імпорт з Hugging Face</h2>"
                "<div class='card'><form method='post' action='/catalog/hf-check' "
                "style='display:flex;gap:10px;flex-wrap:wrap'>"
                "<input name='url' placeholder='https://hf.co/owner/repo' style='flex:1;min-width:260px' "
                "data-tip='Посилання на модель або репозиторій hf.co / huggingface.co'>"
                "<button class='gray'>Перевірити</button></form>"
                "<p class='mut' style='font-size:12px'>Перевірка через HF API: назва, завантаження, "
                "GGUF-файли з розмірами. Для ollama-імен користуйтесь пошуком і pull-кнопками.</p></div>")

    body = (head("Каталог моделей", "Ollama Library: оберіть модель і завантажте її на сервер")
            + err_note
            + _svc_note(q)
            + _svc_block(svc_installed)
            + f"<div class='card' id='jobs'></div>"
            + search_form
            + hf_block
            + "<div class='card'><div class='row'>"
              "<input id='q' placeholder='Фільтр списку: назва, опис, параметри…' style='flex:1;min-width:220px'>"
              "</div><br>" + pills + "</div>"
            + f"<h2 style='margin-top:16px'>{list_title}{show_all_btn}</h2>"
            + f"<div class='grid' style='margin-top:12px'>{cards}</div>"
            + f"<script>{POLL_JS}</script><script>{CAT_JS}</script><script>{SERV_JS}</script>")
    return page("Каталог", body, "/catalog")


@router.post("/catalog/service-install")
def catalog_service_install(req: Request, slug: str = Form("")):
    """Встановлення сервісу з «Рекомендованих»: готовий compose → валідація → docker compose up -d."""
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
    pull_jobs[job_id] = {"name": full, "status": "запуск…", "done": 0,
                         "total": 0, "err": "", "t0": time.time()}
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
    top = head("Пошук моделей", f"Серверний пошук «{e(q)}» по Hugging Face і Ollama Library")
    form = ("<div class='card'><form method='get' action='/catalog/search' "
            "style='display:flex;gap:10px;flex-wrap:wrap'>"
            f"<input name='q' value='{e(q)}' placeholder='Пошуковий запит…' style='flex:1;min-width:240px'>"
            "<button>Шукати</button></form></div>")
    if not q:
        body = (top + form + "<div class='card'><p class='mut'>Порожній запит — "
                "введіть назву моделі.</p></div>"
                + "<p><a href='/catalog'>← До каталогу</a></p>")
        return page("Пошук моделей", body, "/catalog")

    hf_html = ""
    try:
        rows = _hf_search(q)
        if not rows:
            hf_html = "<p class='mut'>Нічого не знайдено на Hugging Face.</p>"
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
                        f"<td>{e(it['author'])}</td><td>⬇ {it['dl']}</td>"
                        f"<td>❤ {it['lk']}</td><td>{badges}</td></tr>")
            hf_html = ("<table><tr><th>Модель</th><th>Автор</th><th>Завантаження</th>"
                       "<th>Вподобання</th><th>Тип</th></tr>" + trs + "</table>")
    except Exception as ex:
        hf_html = (f"<p class='err'>Hugging Face API недоступний: {e(str(ex)[:200])}. "
                   "Показано лише результати Ollama.</p>")

    ol_html = ""
    try:
        names = _ollama_search(q)
        if not names:
            ol_html = "<p class='mut'>Нічого не знайдено в Ollama Library.</p>"
        else:
            trs = ""
            for n in names:
                link = f"https://ollama.com/{n}" if "/" in n else f"https://ollama.com/library/{n}"
                pull = (f"<form class='inline' method='post' action='/catalog/pull' "
                        f"style='display:flex;gap:6px;align-items:center'>"
                        f"<input type='hidden' name='name' value='{e(n)}'>"
                        f"<input name='tag' placeholder='тег' style='width:95px;padding:5px 8px' "
                        f"data-tip='Тег кванту/розміру, напр. 7b (порожньо = latest)'>"
                        f"<button>Завантажити</button></form>")
                trs += (f"<tr><td><a href='{e(link)}' target='_blank' rel='noopener'>"
                        f"<b>{e(n)}</b></a></td><td>{pull}</td></tr>")
            ol_html = "<table><tr><th>Модель</th><th>Дії</th></tr>" + trs + "</table>"
    except Exception as ex:
        ol_html = f"<p class='err'>Ollama Library недоступна: {e(str(ex)[:200])}.</p>"

    body = (top + form
            + "<h2 style='margin-top:16px'>Hugging Face</h2><div class='card'>" + hf_html + "</div>"
            + "<h2>Ollama Library</h2><div class='card'>" + ol_html + "</div>"
            + "<p><a href='/catalog'>← До каталогу</a></p>")
    return page("Пошук моделей", body, "/catalog")


@router.post("/catalog/hf-check")
def catalog_hf_check(req: Request, url: str = Form("")):
    """Перевірка HF-репозиторію через API (файловий CDN заблокований — лише метадані)."""
    if not session_ok(req):
        return LOGIN
    set_ip(req)
    u = url.strip()
    audit("catalog_hf_check", u[:200])

    def _err(msg):
        body = (head("Імпорт з Hugging Face", "Перевірка репозиторію перед імпортом")
                + f"<div class='card'><p class='err'>{msg}</p></div>"
                + "<p><a href='/catalog'>← До каталогу</a></p>")
        return page("Імпорт з Hugging Face", body, "/catalog")

    try:
        parsed = urlparse(u)
    except Exception:
        return _err("Некоректний URL.")
    host = (parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host not in ("hf.co", "huggingface.co"):
        return _err("Ця сторінка підтримує лише ollama-імена моделей (пошук і pull у каталозі) "
                    "або посилання на репозиторій Hugging Face (hf.co / huggingface.co).")
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[0] == "models" and len(parts) >= 3:
        parts = parts[1:]
    if len(parts) < 2:
        return _err("Вкажіть повне посилання на репозиторій, напр. "
                    "https://hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF")
    owner, repo = parts[0], parts[1]
    api = f"https://huggingface.co/api/models/{quote(owner)}/{quote(repo)}?blobs=true"
    try:
        with urllib.request.urlopen(api, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as ex:
        return _err(f"Не вдалося отримати дані з HF API: {e(str(ex)[:200])}. "
                    "Перевірте, що репозиторій існує і доступний.")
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
        frows = "<tr><td colspan='2' class='mut'>GGUF-файлів у репозиторії не знайдено.</td></tr>"
    extra = f", показано перші 40" if len(gguf) > 40 else ""
    body = (head("Імпорт з Hugging Face", "Репозиторій знайдено через HF API")
            + f"<div class='top-note'><b>⚠ {HF_CDN_NOTE}</b></div>"
            + "<div class='card'>"
              + f"<div class='kv'><span>Репозиторій</span><span>"
                f"<a href='https://huggingface.co/{e(mid)}' target='_blank' rel='noopener'><b>{e(mid)}</b></a></span></div>"
              + f"<div class='kv'><span>Завантаження / вподобання</span>"
                f"<span>⬇ {downloads} · ❤ {likes}</span></div>"
              + "</div>"
            + f"<h2>GGUF-файли ({len(gguf)}{extra})</h2>"
            + f"<div class='card'><table><tr><th>Файл</th><th>Розмір</th></tr>{frows}</table></div>"
            + "<p><a href='/catalog'>← До каталогу</a></p>")
    return page("Імпорт з Hugging Face", body, "/catalog")
