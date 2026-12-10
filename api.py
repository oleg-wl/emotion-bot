"""Минимальный read-only HTTP API для доступа модели к ответам.

Работает в отдельном потоке внутри процесса бота, использует только стандартную
библиотеку. Каждый API-токен привязан к chat_id и даёт доступ только к записям
владельца токена. Токен выдаётся командой /api в боте.
"""

import json
import ssl
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


API_INFO = {
    "service": "emotion-bot read-only API",
    "version": "1.0",
    "description": "Доступ к ответам об эмоциях. Токен привязан к chat_id и отдаёт только записи владельца.",
    "how_to_get_token": "Отправьте боту команду /api в Telegram.",
    "auth": {
        "header": "Authorization: Bearer <API_TOKEN>",
        "query_param_alternative": "?token=<API_TOKEN>",
    },
    "endpoints": [
        {"method": "GET", "path": "/", "auth": False,
         "description": "Самоописание API и структура данных."},
        {"method": "GET", "path": "/health", "auth": False,
         "description": "Проверка доступности."},
        {"method": "GET", "path": "/responses", "auth": True,
         "description": "Записи владельца токена, сортировка по created_at по убыванию.",
         "query_params": {
             "limit": "int, 1..1000, по умолчанию 100",
             "since": "ISO 8601, вернуть created_at >= since",
         }},
    ],
    "data_structure": {
        "top_level": {
            "count": "int — число записей в ответе",
            "responses": "array — список объектов ответа",
        },
        "response_item": {
            "id": "int — идентификатор записи",
            "emotion": "string — эмоция",
            "reason": "string|null — причина; null, если не указана",
            "created_at": "string — дата/время, ISO 8601 UTC",
        },
    },
    "example_request": "curl -H 'Authorization: Bearer <API_TOKEN>' http://<host>:8080/responses?limit=50",
}


class _Handler(BaseHTTPRequestHandler):
    db = None

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _token_from_request(self):
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[len("Bearer "):]
        return parse_qs(urlparse(self.path).query).get("token", [None])[0]

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._json(API_INFO)
            return
        if path == "/health":
            self._json({"status": "ok"})
            return

        token = self._token_from_request()
        chat_id = self.db.get_chat_id_by_token(token) if token else None
        if not chat_id:
            self._json({"error": "unauthorized"}, 401)
            return

        if path == "/responses":
            qs = parse_qs(urlparse(self.path).query)

            try:
                limit = int(qs.get("limit", ["100"])[0])
            except (TypeError, ValueError):
                self._json({"error": "bad limit"}, 400)
                return
            limit = max(1, min(limit, 1000))

            since = None
            since_raw = qs.get("since", [None])[0]
            if since_raw:
                try:
                    since = datetime.fromisoformat(since_raw.replace("Z", "+00:00"))
                except ValueError:
                    self._json({"error": "bad since"}, 400)
                    return
                if since.tzinfo is None:
                    since = since.replace(tzinfo=timezone.utc)
                since = since.astimezone(timezone.utc).isoformat()

            rows = self.db.get_responses(limit=limit, since=since, chat_id=chat_id)
            self._json({"count": len(rows), "responses": rows})
            return

        self._json({"error": "not found"}, 404)

    def log_message(self, *args):
        pass


def start_api(db, host, port, certfile=None, keyfile=None):
    """Запускает HTTP(S)-сервер в фоновом потоке. Возвращает объект сервера.

    Если заданы certfile и keyfile, сервер оборачивается в TLS (HTTPS).
    """
    handler = type("ApiHandler", (_Handler,), {"db": db})
    server = ThreadingHTTPServer((host, port), handler)
    if certfile and keyfile:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certfile, keyfile)
        server.socket = context.wrap_socket(
            server.socket, server_side=True, do_handshake_on_connect=False
        )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
