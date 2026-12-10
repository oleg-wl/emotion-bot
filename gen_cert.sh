#!/usr/bin/env bash
# Выпуск self-signed сертификата для API.
# Использование: ./gen_cert.sh <IP_или_хост> [дней]
set -euo pipefail

HOST="${1:?Укажите IP или хост: ./gen_cert.sh 1.2.3.4}"
DAYS="${2:-825}"
DIR="certs"

mkdir -p "$DIR"

# SAN: если передали IP — IP:..., иначе DNS:...
if [[ "$HOST" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  SAN="IP:${HOST}"
else
  SAN="DNS:${HOST}"
fi

openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$DIR/key.pem" -out "$DIR/cert.pem" -days "$DAYS" \
  -subj "/CN=${HOST}" -addext "subjectAltName=${SAN}"

chmod 600 "$DIR/key.pem"
echo "Готово: $DIR/cert.pem и $DIR/key.pem (SAN=${SAN}, срок ${DAYS} дней)"
