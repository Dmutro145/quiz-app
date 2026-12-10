"""Кросплатформний вебзастосунок для інтерактивного тестування студентів.

Налаштування через змінні середовища (див. README.md):
    TEACHER_PASSWORD  - пароль до кабінету викладача (якщо не задано, кабінет відкритий)
    APPS_SCRIPT_URL   - адреса Google Apps Script для запису результатів у Google Sheets
    QUIZ_DB_PATH      - шлях до файлу SQLite (за замовчуванням quiz.db поруч із кодом)
"""
import csv
import io
import json
import os
import random
import secrets
import sqlite3
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import hashlib
import hmac
import time
from fastapi import Cookie

import requests
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, Field

import db

BASE_DIR = Path(__file__).parent
DEFAULT_QUESTIONS = 10   # скільки питань у тесті
MAX_QUESTIONS = 30
PASS_PERCENT = 60        # поріг «склав» для аналітики
SESSION_TTL_HOURS = 24   # скільки живе незавершений тест
MAX_PDF_SIZE = 20 * 1024 * 1024
STUDENT_SESSION_DAYS = 7
LOGIN_MAX_ATTEMPTS = 5
LOGIN_LOCK_MINUTES = 5

# Захист від перебору паролів (in-memory)
_login_attempts: dict[str, list[float]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Таблиці створюються, а питання з data/*.csv докидаються при кожному старті.
    # Тому на Render не потрібно зберігати quiz.db у Git.
    db.init_db()
    db.load_all()
    yield


app = FastAPI(title="Quiz App", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")
security = HTTPBasic(auto_error=False)


# ---------------------------------------------------------------- допоміжне

def get_conn():
    conn = db.connect()
    try:
        yield conn
    finally:
        conn.close()


def require_teacher(credentials: Optional[HTTPBasicCredentials] = Depends(security)):
    """Захист кабінету викладача паролем (HTTP Basic). Ім'я користувача ігнорується."""
    password = os.environ.get("TEACHER_PASSWORD")
    if not password:
        return  # пароль не задано: зручно для локальної розробки
    given = credentials.password.encode() if credentials else b""
    if not secrets.compare_digest(given, password.encode()):
        raise HTTPException(
            status_code=401,
            detail="Потрібен пароль викладача",
            headers={"WWW-Authenticate": 'Basic realm="teacher"'},  # заголовок лише ASCII
        )

def hash_password(password: str) -> str:
    """scrypt. Формат: salt_hex$hash_hex"""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32
    )
    return f"{salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, hash_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        dk = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32
        )
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_student_session(conn: sqlite3.Connection, student_id: int) -> str:
    token = secrets.token_urlsafe(32)
    expires = utc_iso(datetime.now(timezone.utc) + timedelta(days=STUDENT_SESSION_DAYS))
    conn.execute(
        "INSERT INTO student_sessions (token_hash, student_id, expires_at) VALUES (?, ?, ?)",
        (hash_token(token), student_id, expires),
    )
    conn.commit()
    return token


def get_current_student(
    conn: sqlite3.Connection = Depends(get_conn),
    student_session: Optional[str] = Cookie(default=None),
):
    """Повертає dict студента або None."""
    if not student_session:
        return None
    now = utc_iso(datetime.now(timezone.utc))
    row = conn.execute(
        """SELECT s.id, s.login, s.full_name, s.group_name
           FROM student_sessions ss
           JOIN students s ON s.id = ss.student_id
           WHERE ss.token_hash = ? AND ss.expires_at > ?""",
        (hash_token(student_session), now),
    ).fetchone()
    return dict(row) if row else None


def require_student(student=Depends(get_current_student)):
    if not student:
        raise HTTPException(status_code=401, detail="Потрібен вхід студента")
    return student


def check_login_rate(login: str) -> None:
    now = time.time()
    attempts = [t for t in _login_attempts.get(login, []) if now - t < LOGIN_LOCK_MINUTES * 60]
    _login_attempts[login] = attempts
    if len(attempts) >= LOGIN_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=429,
            detail=f"Забагато спроб. Спробуйте через {LOGIN_LOCK_MINUTES} хв.",
        )


def record_failed_login(login: str) -> None:
    _login_attempts.setdefault(login, []).append(time.time())

def now_local() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Kyiv"))
    except ZoneInfoNotFoundError:  # на Windows без пакета tzdata
        return datetime.now(timezone.utc)


def utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_local_text(created_at: str) -> str:
    """'2026-11-04T19:22:51Z' або '2026-11-04 19:22:51' (UTC) -> київський час."""
    try:
        raw = created_at.replace("T", " ").rstrip("Z")[:19]
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        try:
            dt = dt.astimezone(ZoneInfo("Europe/Kyiv"))
        except ZoneInfoNotFoundError:
            pass
        return dt.strftime("%d.%m.%Y %H:%M")
    except (ValueError, AttributeError):
        return created_at


# ------------------------------------------------------- Google Sheets

def send_to_google_sheets(row: list) -> None:
    url = os.environ.get("APPS_SCRIPT_URL")
    if not url:
        return
    try:
        response = requests.post(url, json=row, timeout=10)
        if response.status_code == 200:
            print("✅ Дані відправлено в Google Sheets")
        else:
            print(f"❌ Google Sheets: статус {response.status_code}")
    except requests.RequestException as error:
        print(f"❌ Google Sheets недоступний: {error}")


def send_in_background(row: list) -> None:
    """Не змушуємо студента чекати на Google: відправляємо у фоновому потоці."""
    if os.environ.get("APPS_SCRIPT_URL"):
        threading.Thread(target=send_to_google_sheets, args=(row,), daemon=True).start()


# ---------------------------------------------------------------- сторінки

@app.get("/", response_class=HTMLResponse)
def index_page(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/test", response_class=HTMLResponse)
def test_page(request: Request):
    return templates.TemplateResponse(request=request, name="test.html")


@app.get("/teacher", response_class=HTMLResponse, dependencies=[Depends(require_teacher)])
def teacher_page(request: Request):
    return templates.TemplateResponse(request=request, name="teacher.html")

@app.get("/student", response_class=HTMLResponse)
def student_page(request: Request):
    return templates.TemplateResponse(request=request, name="student.html")

@app.get("/health")
def health():
    return {"status": "ok"}


def materials_dir() -> Path:
    return Path(os.environ.get("QUIZ_UPLOAD_DIR", str(BASE_DIR / "uploads" / "lectures")))


# --------------------------------------------------------- довідники (публічні)

@app.get("/api/disciplines")
def get_disciplines(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(
        """SELECT d.id, d.name FROM disciplines d
           WHERE EXISTS (SELECT 1 FROM lectures l JOIN questions q ON q.lecture_id = l.id
                         WHERE l.discipline_id = d.id)
           ORDER BY d.name"""
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/disciplines/{discipline_id}/lectures")
def get_lectures(discipline_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(
        """SELECT l.id, l.title, COUNT(q.id) AS question_count
           FROM lectures l LEFT JOIN questions q ON q.lecture_id = l.id
           WHERE l.discipline_id = ?
           GROUP BY l.id HAVING COUNT(q.id) > 0
           ORDER BY l.id""",
        (discipline_id,),
    ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/teacher/materials", dependencies=[Depends(require_teacher)])
async def upload_material(
    discipline_id: int = Form(...),
    title: str = Form(..., min_length=1, max_length=120),
    file: UploadFile = File(...),
    conn: sqlite3.Connection = Depends(get_conn),
):
    title = title.strip()
    if not title:
        raise HTTPException(status_code=422, detail="Вкажіть назву лекції")
    discipline = conn.execute(
        "SELECT id FROM disciplines WHERE id = ?", (discipline_id,)
    ).fetchone()
    if not discipline:
        raise HTTPException(status_code=404, detail="Дисципліну не знайдено")
    if not file.filename or Path(file.filename).suffix.lower() != ".pdf":
        raise HTTPException(status_code=415, detail="Завантажте файл у форматі PDF")

    content = await file.read(MAX_PDF_SIZE + 1)
    if len(content) > MAX_PDF_SIZE:
        raise HTTPException(status_code=413, detail="Розмір PDF не має перевищувати 20 МБ")
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Файл не є коректним PDF-документом")

    directory = materials_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stored_filename = f"{uuid.uuid4().hex}.pdf"
    destination = directory / stored_filename
    destination.write_bytes(content)
    try:
        cursor = conn.execute(
            """INSERT INTO uploaded_materials (discipline_id, title, stored_filename)
               VALUES (?, ?, ?)""",
            (discipline_id, title, stored_filename),
        )
        conn.commit()
    except sqlite3.Error:
        destination.unlink(missing_ok=True)
        raise

    return {
        "id": cursor.lastrowid,
        "discipline_id": discipline_id,
        "title": title,
        "url": f"/api/materials/{cursor.lastrowid}/file",
    }


@app.get("/api/teacher/materials", dependencies=[Depends(require_teacher)])
def get_uploaded_materials(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(
        """SELECT m.id, m.discipline_id, d.name AS discipline_name, m.title, m.uploaded_at
           FROM uploaded_materials m
           JOIN disciplines d ON d.id = m.discipline_id
           ORDER BY d.name, m.uploaded_at DESC, m.id DESC"""
    ).fetchall()
    return [
        {
            "id": row["id"],
            "discipline_id": row["discipline_id"],
            "discipline_name": row["discipline_name"],
            "title": row["title"],
            "uploaded_at": row["uploaded_at"],
            "url": f"/api/materials/{row['id']}/file",
        }
        for row in rows
    ]


@app.delete("/api/teacher/materials/{material_id}", dependencies=[Depends(require_teacher)])
def delete_uploaded_material(material_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    material = conn.execute(
        "SELECT stored_filename FROM uploaded_materials WHERE id = ?", (material_id,)
    ).fetchone()
    if not material:
        raise HTTPException(status_code=404, detail="Завантажену лекцію не знайдено")

    conn.execute("DELETE FROM uploaded_materials WHERE id = ?", (material_id,))
    conn.commit()
    (materials_dir() / material["stored_filename"]).unlink(missing_ok=True)
    return {"deleted": True, "id": material_id}


@app.get("/api/materials/{material_id}/file")
def get_material_file(material_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute(
        "SELECT title, stored_filename FROM uploaded_materials WHERE id = ?",
        (material_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Лекцію не знайдено")
    path = materials_dir() / row["stored_filename"]
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Файл лекції недоступний")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=path.name,
        content_disposition_type="inline",
        headers={"X-Content-Type-Options": "nosniff"},
    )

# --------------------------------------------------------- студенти

class StudentCreate(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    group_name: str = Field(..., min_length=1, max_length=40)
    login: str = Field(..., min_length=3, max_length=40)


class StudentLogin(BaseModel):
    login: str
    password: str


@app.post("/api/student/login")
def student_login(
    body: StudentLogin,
    response: Response,
    conn: sqlite3.Connection = Depends(get_conn),
):
    login = body.login.strip().lower()
    check_login_rate(login)

    row = conn.execute(
        "SELECT id, password_hash, full_name, group_name FROM students WHERE login = ?",
        (login,),
    ).fetchone()

    if not row or not verify_password(body.password, row["password_hash"]):
        record_failed_login(login)
        raise HTTPException(status_code=401, detail="Невірний логін або пароль")

    _login_attempts.pop(login, None)
    token = create_student_session(conn, row["id"])

    response.set_cookie(
        key="student_session",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=STUDENT_SESSION_DAYS * 24 * 3600,
        secure=bool(os.environ.get("RENDER")),
    )
    return {
        "id": row["id"],
        "full_name": row["full_name"],
        "group_name": row["group_name"],
        "login": login,
    }


@app.post("/api/student/logout")
def student_logout(
    response: Response,
    conn: sqlite3.Connection = Depends(get_conn),
    student_session: Optional[str] = Cookie(default=None),
):
    if student_session:
        conn.execute(
            "DELETE FROM student_sessions WHERE token_hash = ?",
            (hash_token(student_session),),
        )
        conn.commit()
    response.delete_cookie("student_session")
    return {"ok": True}


@app.get("/api/student/me")
def student_me(student=Depends(get_current_student)):
    if not student:
        return {"authenticated": False}
    return {"authenticated": True, **student}


@app.get("/api/student/results")
def student_results(
    student=Depends(require_student),
    conn: sqlite3.Connection = Depends(get_conn),
):
    rows = conn.execute(
        """SELECT r.id, r.score, r.total_questions, r.duration_sec, r.created_at,
                  d.name AS discipline_name, l.title AS lecture_title
           FROM results r
           JOIN disciplines d ON d.id = r.discipline_id
           JOIN lectures l ON l.id = r.lecture_id
           WHERE r.student_id = ?
           ORDER BY r.created_at DESC""",
        (student["id"],),
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/student/stats")
def student_stats(
    student=Depends(require_student),
    conn: sqlite3.Connection = Depends(get_conn),
):
    row = conn.execute(
        """SELECT COUNT(*) AS tests,
                  AVG(score * 100.0 / total_questions) AS avg_pct
           FROM results
           WHERE student_id = ? AND total_questions > 0""",
        (student["id"],),
    ).fetchone()
    return {
        "tests": row["tests"] or 0,
        "average_percent": round(row["avg_pct"] or 0, 1),
    }


@app.get("/api/teacher/students", dependencies=[Depends(require_teacher)])
def list_students(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(
        """SELECT id, login, full_name, group_name, created_at
           FROM students ORDER BY group_name, full_name"""
    ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/teacher/students", dependencies=[Depends(require_teacher)])
def create_student(body: StudentCreate, conn: sqlite3.Connection = Depends(get_conn)):
    login = body.login.strip().lower()
    full_name = normalize_name(body.full_name)
    group_name = normalize_group(body.group_name)

    password = secrets.token_urlsafe(8)
    try:
        cursor = conn.execute(
            """INSERT INTO students (login, password_hash, full_name, group_name)
               VALUES (?, ?, ?, ?)""",
            (login, hash_password(password), full_name, group_name),
        )
        student_id = cursor.lastrowid
        conn.commit()
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Такий логін уже існує")

    # підтягуємо старі результати за ПІБ + групою
    conn.execute(
        """UPDATE results SET student_id = ?
           WHERE student_id IS NULL
             AND lower(student_name) = lower(?)
             AND upper(replace(group_name, ' ', '')) = upper(replace(?, ' ', ''))""",
        (student_id, full_name, group_name),
    )
    conn.commit()

    return {
        "id": student_id,
        "login": login,
        "full_name": full_name,
        "group_name": group_name,
        "password": password,
    }


@app.post("/api/teacher/students/{student_id}/reset-password", dependencies=[Depends(require_teacher)])
def reset_student_password(student_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    if not conn.execute("SELECT id FROM students WHERE id = ?", (student_id,)).fetchone():
        raise HTTPException(status_code=404, detail="Студента не знайдено")
    password = secrets.token_urlsafe(8)
    conn.execute(
        "UPDATE students SET password_hash = ? WHERE id = ?",
        (hash_password(password), student_id),
    )
    conn.execute("DELETE FROM student_sessions WHERE student_id = ?", (student_id,))
    conn.commit()
    return {"password": password}


@app.delete("/api/teacher/students/{student_id}", dependencies=[Depends(require_teacher)])
def delete_student(student_id: int, conn: sqlite3.Connection = Depends(get_conn)):
    conn.execute("DELETE FROM student_sessions WHERE student_id = ?", (student_id,))
    conn.execute("DELETE FROM students WHERE id = ?", (student_id,))
    conn.commit()
    return {"deleted": True}


# ------------------------------------------------------------ проходження тесту

@app.get("/api/lectures/{lecture_id}/test")
def generate_test(
    lecture_id: int,
    limit: int = Query(DEFAULT_QUESTIONS, ge=1, le=MAX_QUESTIONS),
    conn: sqlite3.Connection = Depends(get_conn),
):
    """Випадкові питання лекції + випадковий порядок варіантів. Правильних відповідей не віддаємо."""
    lecture = conn.execute("SELECT id, title FROM lectures WHERE id = ?", (lecture_id,)).fetchone()
    rows = conn.execute(
        "SELECT id, text, option_a, option_b, option_c, option_d FROM questions WHERE lecture_id = ?",
        (lecture_id,),
    ).fetchall()
    if not lecture or not rows:
        raise HTTPException(status_code=404, detail="Питання для цієї лекції не знайдені")

    questions = []
    for row in random.sample(rows, min(limit, len(rows))):
        # key - початкова літера варіанта в БД; саме її клієнт повертає при відповіді.
        options = [{"key": k, "text": row[f"option_{k.lower()}"]} for k in "ABCD"]
        random.shuffle(options)
        questions.append({"id": row["id"], "text": row["text"], "options": options})

    token = uuid.uuid4().hex
    cutoff = utc_iso(datetime.now(timezone.utc) - timedelta(hours=SESSION_TTL_HOURS))
    conn.execute("DELETE FROM test_sessions WHERE created_at < ?", (cutoff,))
    conn.execute(
        "INSERT INTO test_sessions (token, lecture_id, question_ids) VALUES (?, ?, ?)",
        (token, lecture_id, json.dumps([q["id"] for q in questions])),
    )
    conn.commit()
    return {
        "token": token,
        "lecture_id": lecture_id,
        "lecture_title": lecture["title"],
        "questions": questions,
    }


def normalize_group(value: str) -> str:
    """КН-21, кн-21 і ' кн-21 ' - це одна група. SQLite не вміє міняти регістр кирилиці, тож робимо це тут."""
    return " ".join(value.split()).upper()


def normalize_name(value: str) -> str:
    return " ".join(value.split()).title()


class AnswerItem(BaseModel):
    question_id: int
    selected_option: Literal["A", "B", "C", "D"]


class TestSubmission(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    token: str = Field(min_length=8, max_length=64)
    full_name: str = Field(min_length=2, max_length=100)
    group_name: str = Field(min_length=1, max_length=30)
    answers: list[AnswerItem] = Field(max_length=100)
    duration_sec: Optional[int] = Field(default=None, ge=0, le=86400)


@app.post("/api/submit_test")
def submit_test(
    submission: TestSubmission,
    conn: sqlite3.Connection = Depends(get_conn),
    student=Depends(get_current_student),
):
    session = conn.execute(
        "SELECT lecture_id, question_ids FROM test_sessions WHERE token = ?", (submission.token,)
    ).fetchone()
    if not session:
        raise HTTPException(status_code=404, detail="Тест не знайдено або він застарів. Почніть заново.")

    # Атомарно «спалюємо» токен: повторно надіслати результат не вийде.
        # Токен «спалюємо» в тій самій транзакції, що й запис результату.
    # Поки немає commit(), зміна не збережена: якщо нижче щось впаде,
    # з'єднання закриється без commit і SQLite відкотить усе, включно з used = 1.
    claimed = conn.execute(
        "UPDATE test_sessions SET used = 1 WHERE token = ? AND used = 0", (submission.token,)
    )
    if claimed.rowcount == 0:
        raise HTTPException(status_code=409, detail="Цей тест уже завершено")

    question_ids = json.loads(session["question_ids"])
    placeholders = ",".join("?" * len(question_ids))
    rows = {
        r["id"]: r
        for r in conn.execute(
            f"SELECT * FROM questions WHERE id IN ({placeholders})", question_ids
        ).fetchall()
    }

    # Враховуємо лише питання з цього тесту, по одній відповіді на питання.
    chosen = {a.question_id: a.selected_option for a in submission.answers if a.question_id in rows}

    score = 0
    review = []
    for qid in question_ids:
        row = rows[qid]
        selected = chosen.get(qid)
        correct = row["correct"]
        is_correct = selected == correct
        score += is_correct
        review.append({
            "question_id": qid,
            "text": row["text"],
            "selected_text": row[f"option_{selected.lower()}"] if selected else None,
            "selected_option": selected,
            "correct_option": correct,
            "correct_text": row[f"option_{correct.lower()}"],
            "is_correct": is_correct,
        })

    total = len(question_ids)  # питання без відповіді теж рахуються в total
    student_id = student["id"] if student else None
    full_name = normalize_name(student["full_name"] if student else submission.full_name)
    group_name = normalize_group(student["group_name"] if student else submission.group_name)
    lecture = conn.execute(
        """SELECT l.title AS lecture, l.discipline_id, d.name AS discipline
           FROM lectures l JOIN disciplines d ON d.id = l.discipline_id WHERE l.id = ?""",
        (session["lecture_id"],),
    ).fetchone()

    conn.execute(
        """INSERT INTO results
           (student_id, student_name, group_name, discipline_id, lecture_id, score,
            total_questions, duration_sec, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (student_id, full_name, group_name, lecture["discipline_id"], session["lecture_id"],
         score, total, submission.duration_sec, utc_iso(datetime.now(timezone.utc))),
    )
    conn.commit()

    send_in_background([
        now_local().strftime("%Y-%m-%d %H:%M:%S"),
        full_name,
        group_name,
        lecture["discipline"],
        lecture["lecture"],
        f"{score}/{total}",
    ])

    percent = round(score * 100 / total, 1) if total else 0.0
    return {
        "score": score,
        "total": total,
        "percent": percent,
        "passed": percent >= PASS_PERCENT,
        "review": review,
        "message": "Результат збережено!",
    }


# ------------------------------------------------------------- кабінет викладача

def _where(discipline_id: Optional[int], lecture_id: Optional[int], group: Optional[str]):
    clauses, params = ["r.total_questions > 0"], []
    if discipline_id:
        clauses.append("r.discipline_id = ?")
        params.append(discipline_id)
    if lecture_id:
        clauses.append("r.lecture_id = ?")
        params.append(lecture_id)
    if group:
        clauses.append("r.group_name = ?")
        params.append(normalize_group(group))
    return "WHERE " + " AND ".join(clauses), params


_FROM = """FROM results r
           JOIN disciplines d ON d.id = r.discipline_id
           JOIN lectures l ON l.id = r.lecture_id"""
_PCT = "(r.score * 100.0 / r.total_questions)"


@app.get("/api/groups", dependencies=[Depends(require_teacher)])
def get_groups(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute(
        "SELECT MIN(group_name) AS name FROM results GROUP BY lower(group_name) ORDER BY name"
    ).fetchall()
    return [r["name"] for r in rows]


@app.get("/api/results", dependencies=[Depends(require_teacher)])
def get_results(
    discipline_id: Optional[int] = None,
    lecture_id: Optional[int] = None,
    group: Optional[str] = None,
    conn: sqlite3.Connection = Depends(get_conn),
):
    where, params = _where(discipline_id, lecture_id, group)
    rows = conn.execute(
        f"""SELECT r.id, r.student_name, r.group_name, d.name AS discipline_name,
                   l.title AS lecture_title, r.score, r.total_questions,
                   ROUND({_PCT}, 1) AS percent, r.duration_sec, r.created_at
            {_FROM} {where}
            ORDER BY r.created_at DESC, r.id DESC""",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/analytics", dependencies=[Depends(require_teacher)])
def get_analytics(
    discipline_id: Optional[int] = None,
    lecture_id: Optional[int] = None,
    group: Optional[str] = None,
    conn: sqlite3.Connection = Depends(get_conn),
):
    where, params = _where(discipline_id, lecture_id, group)

    summary = conn.execute(
        f"""SELECT COUNT(*) AS tests,
                   COUNT(DISTINCT lower(r.student_name) || '|' || lower(r.group_name)) AS students,
                   AVG({_PCT}) AS avg_pct,
                   AVG(CASE WHEN {_PCT} >= {PASS_PERCENT} THEN 100.0 ELSE 0 END) AS pass_pct
            {_FROM} {where}""",
        params,
    ).fetchone()

    by_lecture = conn.execute(
        f"""SELECT d.name AS discipline, l.title AS lecture, COUNT(*) AS tests,
                   ROUND(AVG({_PCT}), 1) AS avg_percent
            {_FROM} {where} GROUP BY l.id ORDER BY d.name, l.id""",
        params,
    ).fetchall()

    by_group = conn.execute(
        f"""SELECT MIN(r.group_name) AS grp, COUNT(*) AS tests,
                   COUNT(DISTINCT lower(r.student_name)) AS students,
                   ROUND(AVG({_PCT}), 1) AS avg_percent
            {_FROM} {where} GROUP BY lower(r.group_name) ORDER BY avg_percent DESC""",
        params,
    ).fetchall()

    timeline = conn.execute(
        f"""SELECT substr(r.created_at, 1, 10) AS day, COUNT(*) AS tests,
                   ROUND(AVG({_PCT}), 1) AS avg_percent
            {_FROM} {where} GROUP BY day ORDER BY day DESC LIMIT 30""",
        params,
    ).fetchall()

    return {
        "total_tests": summary["tests"],
        "unique_students": summary["students"],
        "average_score_percent": round(summary["avg_pct"], 1) if summary["avg_pct"] is not None else 0.0,
        "pass_rate_percent": round(summary["pass_pct"], 1) if summary["pass_pct"] is not None else 0.0,
        "pass_threshold": PASS_PERCENT,
        "by_lecture": [dict(r) for r in by_lecture],
        "by_group": [dict(r) for r in by_group],
        "timeline": [dict(r) for r in reversed(timeline)],
    }


def _safe_cell(value):
    """Захист від CSV-ін'єкції: Excel виконує комірки, що починаються з = + - @."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


@app.get("/api/export.csv", dependencies=[Depends(require_teacher)])
def export_csv(
    discipline_id: Optional[int] = None,
    lecture_id: Optional[int] = None,
    group: Optional[str] = None,
    conn: sqlite3.Connection = Depends(get_conn),
):
    rows = get_results(discipline_id, lecture_id, group, conn)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Дата (Київ)", "Студент", "Група", "Дисципліна", "Лекція", "Бал", "З", "Відсоток", "Час, с"])
    for r in rows:
        writer.writerow([
            to_local_text(r["created_at"]), _safe_cell(r["student_name"]), _safe_cell(r["group_name"]),
            r["discipline_name"], r["lecture_title"], r["score"], r["total_questions"],
            r["percent"], r["duration_sec"] if r["duration_sec"] is not None else "",
        ])
    # BOM, щоб Excel правильно відкрив українські літери
    return Response(
        content="﻿" + buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="results.csv"'},
    )

@app.get("/api/catalog")
def get_catalog(conn: sqlite3.Connection = Depends(get_conn)):
    """Дисципліни з тестами та завантаженими матеріалами для карток на головній."""
    rows = conn.execute(
        """SELECT d.id AS d_id, d.name AS d_name, l.id AS l_id, l.title AS l_title,
                  COUNT(q.id) AS question_count
           FROM disciplines d
           JOIN lectures l ON l.discipline_id = d.id
           JOIN questions q ON q.lecture_id = l.id
           GROUP BY l.id
           ORDER BY d.name, l.id"""
    ).fetchall()
    catalog: dict = {}
    for r in rows:
        item = catalog.setdefault(
            r["d_id"],
            {"id": r["d_id"], "name": r["d_name"], "lectures": [], "materials": []},
        )
        item["lectures"].append(
            {"id": r["l_id"], "title": r["l_title"], "question_count": r["question_count"]}
        )

    materials = conn.execute(
        """SELECT d.id AS d_id, d.name AS d_name, m.id AS m_id, m.title AS m_title
           FROM uploaded_materials m
           JOIN disciplines d ON d.id = m.discipline_id
           ORDER BY d.name, m.uploaded_at DESC, m.id DESC"""
    ).fetchall()
    for row in materials:
        item = catalog.setdefault(
            row["d_id"],
            {"id": row["d_id"], "name": row["d_name"], "lectures": [], "materials": []},
        )
        item["materials"].append(
            {
                "id": row["m_id"],
                "title": row["m_title"],
                "url": f"/api/materials/{row['m_id']}/file",
            }
        )
    return list(catalog.values())