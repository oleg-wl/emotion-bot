# Развёртывание на VDS (Linux + systemd)

Проверено на Ubuntu/Debian. Путь проекта — `/opt/emotion-bot`, сервис работает
от системного пользователя `emotionbot`.

## 1. Доступ к репозиторию на VDS

Создайте SSH-ключ для пользователя `emotionbot` и добавьте его в GitHub
(**Settings → SSH and GPG keys → New SSH key**), либо в настройках репозитория
**Settings → Deploy keys** для доступа только к этому репозиторию:

```bash
sudo useradd -r -s /usr/sbin/nologin -m emotionbot || true
sudo -u emotionbot ssh-keygen -t ed25519 -C "emotionbot@vds" -N "" -f /home/emotionbot/.ssh/id_ed25519
sudo -u emotionbot cat /home/emotionbot/.ssh/id_ed25519.pub
sudo -u emotionbot ssh-keyscan -t ed25519 github.com >> /home/emotionbot/.ssh/known_hosts
```

## 2. Установка зависимостей и клонирование

```bash
sudo apt update
sudo apt install -y git python3-venv python3-pip

sudo mkdir -p /opt/emotion-bot
sudo chown -R emotionbot:emotionbot /opt/emotion-bot

sudo -u emotionbot git clone git@github.com:oleg-wl/emotion-bot.git /opt/emotion-bot
cd /opt/emotion-bot
sudo -u emotionbot python3 -m venv .venv
sudo -u emotionbot .venv/bin/pip install -r requirements.txt
```

## 3. Конфигурация

```bash
cd /opt/emotion-bot
sudo -u emotionbot cp .env.example .env
sudo -u emotionbot nano .env
```

Заполните `TELEGRAM_BOT_TOKEN` и, при необходимости, `TIMEZONE`.

## 4. Установка systemd-сервиса

```bash
sudo cp /opt/emotion-bot/emotion-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now emotion-bot
```

## 5. Проверка и управление

```bash
sudo systemctl status emotion-bot
sudo journalctl -u emotion-bot -f      # логи в реальном времени
sudo systemctl restart emotion-bot     # перезапуск
sudo systemctl stop emotion-bot        # остановка
```

## Обновление

```bash
cd /opt/emotion-bot
sudo -u emotionbot git pull
sudo -u emotionbot .venv/bin/pip install -r requirements.txt
sudo systemctl restart emotion-bot
```

## Примечания

- База `emotions.db` создаётся в каталоге `/opt/emotion-bot` (`WorkingDirectory`).
- Пользователь `emotionbot` должен быть владельцем каталога проекта (задаётся
  на шаге 2).
- Файл `.env` не хранится в Git — токен остаётся только на сервере.
- Если используете другого пользователя, поменяйте `User=`/`Group=` в
  `emotion-bot.service`.

## HTTP API (HTTPS, self-signed)

- Выпустите сертификат: `./gen_cert.sh <IP_сервера>` (создаст `certs/cert.pem` и `certs/key.pem`).
- Права на ключ: `sudo chown emotionbot:emotionbot certs/key.pem certs/cert.pem && chmod 600 certs/key.pem`.
- В `.env` укажите: `API_PORT=8443`, `API_CERT=certs/cert.pem`, `API_KEY=certs/key.pem`,
  `API_PUBLIC_URL=https://<IP_сервера>:8443`.
- Откройте порт: `sudo ufw allow 8443` (или `sudo firewall-cmd --add-port=8443/tcp --permanent`).
- Проверка: `curl -k https://<IP_сервера>:8443/health`.
