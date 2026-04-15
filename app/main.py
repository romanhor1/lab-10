from __future__ import annotations

import asyncio
import sqlite3
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "service_center.db"
REQUEST_TTL_SECONDS = 90
SCHEDULER_INTERVAL_SECONDS = 20

scheduler_state: dict[str, object] = {
    "started_at": None,
    "last_run_at": None,
    "last_deleted": 0,
    "total_deleted": 0,
    "runs": 0,
    "status": "Не запущен",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_dt(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_name TEXT NOT NULL,
            client_phone TEXT NOT NULL,
            device_model TEXT NOT NULL,
            problem_description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Новая',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            review TEXT DEFAULT ''
        )
        """
    )
    connection.commit()
    connection.close()


def cleanup_old_requests() -> int:
    cutoff = (utc_now() - timedelta(seconds=REQUEST_TTL_SECONDS)).strftime("%Y-%m-%d %H:%M:%S")
    connection = get_connection()
    cursor = connection.cursor()
    cursor.execute(
        "SELECT COUNT(*) FROM requests WHERE status = 'Выдана' AND created_at < ?",
        (cutoff,),
    )
    deleted_count = int(cursor.fetchone()[0])
    cursor.execute(
        "DELETE FROM requests WHERE status = 'Выдана' AND created_at < ?",
        (cutoff,),
    )
    connection.commit()
    connection.close()
    return deleted_count


async def scheduler_loop() -> None:
    scheduler_state["status"] = "Работает"
    while True:
        deleted_count = cleanup_old_requests()
        scheduler_state["last_run_at"] = format_dt(utc_now())
        scheduler_state["last_deleted"] = deleted_count
        scheduler_state["total_deleted"] = int(scheduler_state["total_deleted"]) + deleted_count
        scheduler_state["runs"] = int(scheduler_state["runs"]) + 1
        await asyncio.sleep(SCHEDULER_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler_state["started_at"] = format_dt(utc_now())
    scheduler_state["status"] = "Запускается"
    task = asyncio.create_task(scheduler_loop())
    app.state.scheduler_task = task
    try:
        yield
    finally:
        scheduler_state["status"] = "Остановлен"
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Service Center Web Site", version="2.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    connection = get_connection()
    requests_data = connection.execute(
        "SELECT * FROM requests ORDER BY id DESC"
    ).fetchall()
    connection.close()
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "requests": requests_data,
            "title": "Главная",
            "scheduler_state": scheduler_state,
            "ttl_seconds": REQUEST_TTL_SECONDS,
            "interval_seconds": SCHEDULER_INTERVAL_SECONDS,
        },
    )


@app.post("/requests")
def create_request(
    client_name: str = Form(...),
    client_phone: str = Form(...),
    device_model: str = Form(...),
    problem_description: str = Form(...),
):
    connection = get_connection()
    connection.execute(
        """
        INSERT INTO requests (client_name, client_phone, device_model, problem_description)
        VALUES (?, ?, ?, ?)
        """,
        (client_name.strip(), client_phone.strip(), device_model.strip(), problem_description.strip()),
    )
    connection.commit()
    connection.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/requests/test-old")
def create_test_old_request():
    old_dt = (utc_now() - timedelta(seconds=REQUEST_TTL_SECONDS + 30)).strftime("%Y-%m-%d %H:%M:%S")
    connection = get_connection()
    connection.execute(
        """
        INSERT INTO requests (client_name, client_phone, device_model, problem_description, status, created_at, review)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "Тестовый клиент",
            "+7 (900) 000-00-00",
            "Ноутбук для демонстрации",
            "Эта тестовая старая заявка будет автоматически удалена планировщиком.",
            "Выдана",
            old_dt,
            "Тестовая запись для лабораторной работы №10",
        ),
    )
    connection.commit()
    connection.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/requests/cleanup-now")
def run_cleanup_now():
    deleted_count = cleanup_old_requests()
    scheduler_state["last_run_at"] = format_dt(utc_now())
    scheduler_state["last_deleted"] = deleted_count
    scheduler_state["total_deleted"] = int(scheduler_state["total_deleted"]) + deleted_count
    scheduler_state["runs"] = int(scheduler_state["runs"]) + 1
    return RedirectResponse(url="/", status_code=303)


@app.post("/requests/{request_id}/status")
def update_status(
    request_id: int,
    status: str = Form(...),
):
    connection = get_connection()
    connection.execute(
        "UPDATE requests SET status = ? WHERE id = ?",
        (status, request_id),
    )
    connection.commit()
    connection.close()
    return RedirectResponse(url="/", status_code=303)


@app.post("/requests/{request_id}/review")
def add_review(
    request_id: int,
    review: str = Form(...),
):
    connection = get_connection()
    connection.execute(
        "UPDATE requests SET review = ? WHERE id = ?",
        (review.strip(), request_id),
    )
    connection.commit()
    connection.close()
    return RedirectResponse(url=f"/status/{request_id}", status_code=303)


@app.get("/status", response_class=HTMLResponse)
def status_search(request: Request, request_id: Optional[int] = None):
    item = None
    if request_id is not None:
        connection = get_connection()
        item = connection.execute(
            "SELECT * FROM requests WHERE id = ?", (request_id,)
        ).fetchone()
        connection.close()
    return templates.TemplateResponse(
        "status.html",
        {
            "request": request,
            "item": item,
            "request_id": request_id,
            "title": "Статус заявки",
        },
    )


@app.get("/scheduler", response_class=JSONResponse)
def scheduler_info():
    payload = {
        "status": scheduler_state["status"],
        "started_at": scheduler_state["started_at"],
        "last_run_at": scheduler_state["last_run_at"],
        "last_deleted": scheduler_state["last_deleted"],
        "total_deleted": scheduler_state["total_deleted"],
        "runs": scheduler_state["runs"],
        "interval_seconds": SCHEDULER_INTERVAL_SECONDS,
        "ttl_seconds": REQUEST_TTL_SECONDS,
        "rule": "Автоматически удаляются только заявки со статусом 'Выдана', которые старше заданного порога.",
    }
    return JSONResponse(payload)
