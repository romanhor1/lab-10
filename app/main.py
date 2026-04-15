from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "service_center.db"

app = FastAPI(title="Service Center Web Site", version="1.0")
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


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


@app.on_event("startup")
def on_startup() -> None:
    init_db()


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    connection = get_connection()
    requests_data = connection.execute(
        "SELECT * FROM requests ORDER BY id DESC"
    ).fetchall()
    connection.close()
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "requests": requests_data, "title": "Главная"},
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
        {"request": request, "item": item, "request_id": request_id, "title": "Статус заявки"},
    )
