# LocalHub

Легка self-hosted панель керування домашнім сервером (FastAPI, один процес, без зовнішніх залежностей крім requirements.txt).

Можливості:
- дашборд сервісів, моніторинг, статистика, диски
- керування моделями Ollama: завантаження, swap, бенчмарки
- датасети: імпорт/огляд/конвертація у навчальні моделі
- Docker-керування, встановлення сервісів з файлу/URL/GitHub
- веб-консоль, SSH-ключі, безпека (fail2ban, порти), аудит
- сповіщення: ntfy / Telegram / Gotify / SMTP, хуки подій
- резервні копії (локально та оффсайт), оновлення панелі з GitHub Releases
- PWA для телефону, API-шлюз з ключами та квотами, база знань (RAG)

Встановлення:
```bash
git clone https://github.com/Xydik1otto/localhub.git
cd localhub
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
./start.sh
```

Конфігурація: `~/.config/localhub.cfg` (не входить у репозиторій):
```ini
[server]
host_ip = 192.168.1.10
ssh_port = 22
label = home server
home = /home/user
docker_whitelist = stack-1, stack-2
```

Демо-дані не потрібні; панель слухає `0.0.0.0:8090`.
