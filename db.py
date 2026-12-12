"""База даних SQLite: схема, міграції та імпорт питань із CSV.

Запуск:
    python db.py
"""
import csv
import os
import sqlite3
from contextlib import closing
from pathlib import Path

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"


def db_path() -> str:
    return os.environ.get("QUIZ_DB_PATH", str(BASE_DIR / "quiz.db"))


SCHEMA = """
CREATE TABLE IF NOT EXISTS disciplines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS lectures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    discipline_id INTEGER NOT NULL REFERENCES disciplines(id),
    title TEXT NOT NULL,
    UNIQUE (discipline_id, title)
);

CREATE TABLE IF NOT EXISTS uploaded_materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    discipline_id INTEGER NOT NULL REFERENCES disciplines(id),
    title TEXT NOT NULL,
    stored_filename TEXT NOT NULL UNIQUE,
    uploaded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lecture_id INTEGER NOT NULL REFERENCES lectures(id),
    text TEXT NOT NULL,
    option_a TEXT NOT NULL,
    option_b TEXT NOT NULL,
    option_c TEXT NOT NULL,
    option_d TEXT NOT NULL,
    difficulty INTEGER DEFAULT 1,
    correct TEXT NOT NULL CHECK (correct IN ('A','B','C','D'))
);

CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    full_name TEXT NOT NULL,
    group_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_name TEXT NOT NULL,
    group_name TEXT NOT NULL,
    discipline_id INTEGER NOT NULL REFERENCES disciplines(id),
    lecture_id INTEGER NOT NULL REFERENCES lectures(id),
    score INTEGER NOT NULL,
    total_questions INTEGER NOT NULL,
    duration_sec INTEGER,
    student_id INTEGER REFERENCES students(id),
    session_token TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS test_sessions (
    token TEXT PRIMARY KEY,
    lecture_id INTEGER NOT NULL REFERENCES lectures(id),
    question_ids TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS student_sessions (
    token_hash TEXT PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

-- Журнал проходження тесту: кожне питання видається окремо, час фіксує сервер.
-- Час зберігаємо як Unix-секунди (REAL) - так легко рахувати інтервали.
CREATE TABLE IF NOT EXISTS test_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL REFERENCES test_sessions(token) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    question_id INTEGER NOT NULL REFERENCES questions(id),
    options_order TEXT NOT NULL,
    issued_ts REAL NOT NULL,
    answered_ts REAL,
    selected_option TEXT CHECK (selected_option IN ('A','B','C','D')),
    UNIQUE (token, position)
);

-- Події браузера: втрата фокусу, перехід на іншу вкладку, копіювання тощо.
CREATE TABLE IF NOT EXISTS test_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL REFERENCES test_sessions(token) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    position INTEGER,
    ts REAL NOT NULL
);

-- Черга синхронізації з Google Sheets (шаблон Transactional Outbox):
-- запис потрапляє сюди в тій самій транзакції, що й результат, тож не губиться.
CREATE TABLE IF NOT EXISTS sync_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    result_id INTEGER NOT NULL UNIQUE REFERENCES results(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    sync_status TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('pending', 'synced')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    next_retry_at REAL NOT NULL,
    synced_at REAL,
    error_message TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_queue_due ON sync_queue(sync_status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_test_answers_token ON test_answers(token);

CREATE INDEX IF NOT EXISTS idx_test_events_token ON test_events(token);
CREATE INDEX IF NOT EXISTS idx_questions_lecture ON questions(lecture_id);
CREATE INDEX IF NOT EXISTS idx_results_lecture ON results(lecture_id);
CREATE INDEX IF NOT EXISTS idx_student_sessions_student ON student_sessions(student_id);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Підтримка старих баз."""
    question_columns = {row["name"] for row in conn.execute("PRAGMA table_info(questions)")}
    if "difficulty" not in question_columns:
        conn.execute("ALTER TABLE questions ADD COLUMN difficulty INTEGER DEFAULT 1")

    columns = {row["name"] for row in conn.execute("PRAGMA table_info(results)")}
    if "duration_sec" not in columns:
        conn.execute("ALTER TABLE results ADD COLUMN duration_sec INTEGER")
    if "student_id" not in columns:
        conn.execute(
            "ALTER TABLE results ADD COLUMN student_id INTEGER REFERENCES students(id)"
        )
    if "session_token" not in columns:
        conn.execute("ALTER TABLE results ADD COLUMN session_token TEXT")


def _migrate_test_sessions(conn: sqlite3.Connection) -> None:
    """Нові поля сесії тесту: власник, серверний час старту, ліміт часу, час завершення."""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(test_sessions)")}
    if "student_id" not in columns:
        conn.execute("ALTER TABLE test_sessions ADD COLUMN student_id INTEGER REFERENCES students(id)")
    if "started_ts" not in columns:
        conn.execute("ALTER TABLE test_sessions ADD COLUMN started_ts REAL")
    if "time_limit_sec" not in columns:
        conn.execute("ALTER TABLE test_sessions ADD COLUMN time_limit_sec INTEGER")
    if "finished_ts" not in columns:
        conn.execute("ALTER TABLE test_sessions ADD COLUMN finished_ts REAL")
        
def init_db() -> None:
    with closing(connect()) as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        _migrate_test_sessions(conn)      # <-- новий рядок
        conn.execute("CREATE INDEX IF NOT EXISTS idx_results_student ON results(student_id)")
        conn.commit()
        conn.execute("CREATE INDEX IF NOT EXISTS idx_results_student ON results(student_id)")
        conn.commit()


def _clean(row: dict, key: str) -> str:
    return (row.get(key) or "").strip()


def _import_row(conn: sqlite3.Connection, row: dict) -> None:
    discipline = _clean(row, "discipline")
    lecture = _clean(row, "lecture")
    text = _clean(row, "question")
    options = [_clean(row, key) for key in "abcd"]
    correct = _clean(row, "correct").upper()
    try:
        difficulty = int(row.get("difficulty", 1))
    except (TypeError, ValueError):
        difficulty = 1

    if not (discipline and lecture and text):
        raise ValueError("порожня дисципліна, лекція або текст питання")
    if not all(options):
        raise ValueError("заповнено не всі 4 варіанти відповіді")
    if correct not in ("A", "B", "C", "D"):
        raise ValueError(f"поле correct = '{correct}', очікується A, B, C або D")

    conn.execute("INSERT OR IGNORE INTO disciplines(name) VALUES (?)", (discipline,))
    discipline_id = conn.execute(
        "SELECT id FROM disciplines WHERE name = ?", (discipline,)
    ).fetchone()["id"]

    conn.execute(
        "INSERT OR IGNORE INTO lectures(discipline_id, title) VALUES (?, ?)",
        (discipline_id, lecture),
    )
    lecture_id = conn.execute(
        "SELECT id FROM lectures WHERE discipline_id = ? AND title = ?",
        (discipline_id, lecture),
    ).fetchone()["id"]

    existing = conn.execute(
        "SELECT id FROM questions WHERE lecture_id = ? AND text = ?",
        (lecture_id, text),
    ).fetchone()
    if existing:
        conn.execute(
            """UPDATE questions
               SET option_a=?, option_b=?, option_c=?, option_d=?, correct=?, difficulty=?
               WHERE id=?""",
            (*options, correct, difficulty, existing["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO questions
               (lecture_id, text, option_a, option_b, option_c, option_d, correct, difficulty)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (lecture_id, text, *options, correct, difficulty),
        )

def load_csv(path) -> int:
    count = 0
    with closing(connect()) as conn:
        with open(path, encoding="utf-8-sig", newline="") as f:
            for line_no, row in enumerate(csv.DictReader(f), start=2):
                try:
                    _import_row(conn, row)
                except ValueError as error:
                    print(f"⚠️  {Path(path).name}, рядок {line_no}: {error}")
                    continue
                count += 1
        conn.commit()
    return count


def load_all() -> int:
    total = 0
    for csv_file in sorted(DATA_DIR.glob("*.csv")):
        loaded = load_csv(csv_file)
        print(f"{csv_file.name}: оброблено {loaded} питань")
        total += loaded
    return total


if __name__ == "__main__":
    init_db()
    print(f"Усього оброблено питань: {load_all()}")