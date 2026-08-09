"""Принимает вебхуки заявок, нормализует статусы и сохраняет историю."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


BASE_DIR = Path(__file__).parent
STATUS_MAP = {
    "new": "Новая",
    "in_progress": "В работе",
    "done": "Выполнена",
    "rejected": "Отклонена",
    "Новая": "Новая",
    "В работе": "В работе",
    "Выполнена": "Выполнена",
    "Отклонена": "Отклонена",
}
REQUIRED = {"external_id", "title", "status", "assignee", "updated_at"}


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def init_db(path: Path) -> None:
    with connect(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS requests (
                external_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                assignee TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                external_id TEXT NOT NULL,
                received_at TEXT NOT NULL,
                payload TEXT NOT NULL
            );
        """)


def normalize_event(payload: dict) -> dict[str, str]:
    missing = REQUIRED - payload.keys()
    if missing:
        raise ValueError(f"Нет обязательных полей: {', '.join(sorted(missing))}")
    status = STATUS_MAP.get(str(payload["status"]))
    if not status:
        raise ValueError(f"Неизвестный статус: {payload['status']}")
    event = {key: str(payload[key]).strip() for key in REQUIRED}
    if not all(event.values()):
        raise ValueError("Обязательные поля не могут быть пустыми")
    event["status"] = status
    datetime.fromisoformat(event["updated_at"].replace("Z", "+00:00"))
    return event


def process_event(payload: dict, db_path: Path) -> dict[str, str]:
    event = normalize_event(payload)
    received_at = datetime.now(timezone.utc).isoformat()
    with connect(db_path) as db:
        db.execute(
            """INSERT INTO requests (external_id, title, status, assignee, updated_at)
               VALUES (:external_id, :title, :status, :assignee, :updated_at)
               ON CONFLICT(external_id) DO UPDATE SET
                   title=excluded.title, status=excluded.status,
                   assignee=excluded.assignee, updated_at=excluded.updated_at""",
            event,
        )
        db.execute(
            "INSERT INTO events (external_id, received_at, payload) VALUES (?, ?, ?)",
            (event["external_id"], received_at, json.dumps(payload, ensure_ascii=False)),
        )
    return event


def list_requests(db_path: Path) -> list[dict]:
    with connect(db_path) as db:
        rows = db.execute(
            "SELECT external_id, title, status, assignee, updated_at FROM requests ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


class WebhookHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/webhook/elma":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(size))
            event = process_event(payload, self.server.db_path)
            self.send_json({"ok": True, "request": event}, 202)
        except (ValueError, json.JSONDecodeError) as error:
            self.send_json({"ok": False, "error": str(error)}, 400)

    def do_GET(self) -> None:
        if self.path != "/api/requests":
            self.send_error(404)
            return
        self.send_json({"items": list_requests(self.server.db_path)})

    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        print(f"[bridge] {format % args}")


def demo() -> None:
    events = json.loads((BASE_DIR / "data" / "demo_events.json").read_text(encoding="utf-8"))
    db_path = Path(":memory:")
    connection = sqlite3.connect(db_path)
    connection.executescript("""
        CREATE TABLE requests (external_id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT, updated_at TEXT);
        CREATE TABLE events (id INTEGER PRIMARY KEY, external_id TEXT, received_at TEXT, payload TEXT);
    """)
    # :memory: живёт в одном соединении, поэтому демо обрабатывает события здесь же.
    for payload in events:
        event = normalize_event(payload)
        connection.execute(
            "INSERT OR REPLACE INTO requests VALUES (:external_id, :title, :status, :assignee, :updated_at)", event
        )
    connection.commit()
    rows = connection.execute("SELECT * FROM requests ORDER BY external_id").fetchall()
    print(json.dumps([dict(zip(["external_id", "title", "status", "assignee", "updated_at"], row)) for row in rows], ensure_ascii=False, indent=2))


def run(port: int, db_path: Path) -> None:
    init_db(db_path)
    server = ThreadingHTTPServer(("127.0.0.1", port), WebhookHandler)
    server.db_path = db_path
    print(f"ELMA bridge: http://127.0.0.1:{port} | база: {db_path}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nСервер остановлен.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--db", type=Path, default=BASE_DIR / "requests.db")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    demo() if args.demo else run(args.port, args.db)
