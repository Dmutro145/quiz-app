"""Автоматичні тести застосунку (pytest). Запуск: pytest"""
import os
import sqlite3
from pathlib import Path

import db
from main import DEFAULT_QUESTIONS


# ----------------------------------------------------------------- допоміжні функції

def raw_db():
    conn = sqlite3.connect(os.environ["QUIZ_DB_PATH"])
    conn.row_factory = sqlite3.Row
    return conn


def first_lecture_id(client):
    discipline = client.get("/api/disciplines").json()[0]
    return client.get(f"/api/disciplines/{discipline['id']}/lectures").json()[0]["id"]


def make_student(client, login="student-1", name="Іван Іванов", group="КН-21"):
    """Створює студента (як викладач) і входить під ним. Повертає дані акаунта."""
    created = client.post(
        "/api/teacher/students", json={"login": login, "full_name": name, "group_name": group}
    )
    assert created.status_code == 200, created.text
    logged = client.post(
        "/api/student/login", json={"login": login, "password": created.json()["password"]}
    )
    assert logged.status_code == 200, logged.text
    return logged.json()


def start_test(client, lecture_id=None, limit=10):
    """Починає тест у поточному акаунті (якщо ще ніхто не увійшов - створює студента)."""
    if not client.get("/api/student/me").json()["authenticated"]:
        make_student(client)
    lecture_id = lecture_id or first_lecture_id(client)
    response = client.post("/api/tests/start", json={"lecture_id": lecture_id})
    assert response.status_code == 200, response.text
    return response.json()


def right_answer(question_id):
    conn = raw_db()
    try:
        return conn.execute("SELECT correct FROM questions WHERE id = ?", (question_id,)).fetchone()["correct"]
    finally:
        conn.close()


def answer_all(client, test, correct=True, count=None):
    """Відповідає на перші count питань (на всі, якщо None). Повертає видані питання."""
    served = []
    question = test["question"]
    while question and (count is None or len(served) < count):
        served.append(question)
        good = right_answer(question["id"])
        choice = good if correct else next(k for k in "ABCD" if k != good)
        response = client.post(
            f"/api/tests/{test['token']}/answer",
            json={"question_id": question["id"], "selected_option": choice},
        )
        assert response.status_code == 200, response.text
        question = response.json()["question"]
    return served


def run_test(client, lecture_id=None, limit=10, correct=True, count=None):
    """Проходить тест повністю й завершує його. Повертає JSON результату."""
    test = start_test(client, lecture_id, limit)
    answer_all(client, test, correct, count)
    done = client.post(f"/api/tests/{test['token']}/finish")
    assert done.status_code == 200, done.text
    return done.json()


# ----------------------------------------------------------------------- сторінки

def test_pages_are_served(client):
    assert client.get("/").status_code == 200
    assert "text/html" in client.get("/").headers["content-type"]
    assert client.get("/test").status_code == 200
    teacher_page = client.get("/teacher")
    assert teacher_page.status_code == 200
    assert "/static/style.css?v=16" in teacher_page.text
    test_page = client.get("/test").text
    assert "/static/test.js?v=6" in test_page
    assert "/static/teacher.js?v=8" in teacher_page.text
    assert "/static/home.css?v=9" in client.get("/").text
    home_page = client.get("/").text
    assert "/static/index.js?v=6" in home_page
    assert "/static/student.js?v=4" in client.get("/student").text
    assert 'href="#registration">Почати тест' not in home_page
    assert 'type="submit" class="btn primary block">Розпочати тест' in home_page
    assert client.get("/health").json() == {"status": "ok"}


# --------------------------------------------------------------- база та довідники

def test_init_db_migrates_legacy_results_table(tmp_path, monkeypatch):
    database = tmp_path / "legacy.db"
    conn = sqlite3.connect(database)
    conn.execute(
        """CREATE TABLE results (
            id INTEGER PRIMARY KEY,
            student_name TEXT NOT NULL,
            group_name TEXT NOT NULL,
            discipline_id INTEGER NOT NULL,
            lecture_id INTEGER NOT NULL,
            score INTEGER NOT NULL,
            total_questions INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )"""
    )
    conn.commit()
    conn.close()
    monkeypatch.setenv("QUIZ_DB_PATH", str(database))

    db.init_db()

    conn = sqlite3.connect(database)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(results)")}
    indexes = {row[1] for row in conn.execute("PRAGMA index_list(results)")}
    conn.close()
    assert "student_id" in columns
    assert "session_token" in columns
    assert "idx_results_student" in indexes


def test_disciplines_and_lectures_are_listed(client):
    disciplines = client.get("/api/disciplines").json()
    assert len(disciplines) >= 2
    lectures = client.get(f"/api/disciplines/{disciplines[0]['id']}/lectures").json()
    assert lectures and all(lec["question_count"] > 0 for lec in lectures)


def test_teacher_can_upload_pdf_and_students_can_open_it(client):
    discipline = client.get("/api/disciplines").json()[0]
    response = client.post(
        "/api/teacher/materials",
        data={"discipline_id": str(discipline["id"]), "title": "Лекція 4"},
        files={"file": ("lecture.pdf", b"%PDF-1.7\nsample lecture", "application/pdf")},
    )
    assert response.status_code == 200
    material = response.json()

    catalog = client.get("/api/catalog").json()
    subject = next(item for item in catalog if item["id"] == discipline["id"])
    assert {"id": material["id"], "title": "Лекція 4", "url": material["url"]} in subject["materials"]
    quizzes = client.get(f"/api/disciplines/{discipline['id']}/lectures").json()
    assert all(lecture["title"] != "Лекція 4" for lecture in quizzes)

    pdf = client.get(material["url"])
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content == b"%PDF-1.7\nsample lecture"
    assert client.get("/api/teacher/materials").json()[0]["title"] == "Лекція 4"
    conn = raw_db()
    stored_filename = conn.execute(
        "SELECT stored_filename FROM uploaded_materials WHERE id = ?", (material["id"],)
    ).fetchone()["stored_filename"]
    conn.close()
    stored_path = Path(os.environ["QUIZ_UPLOAD_DIR"]) / stored_filename
    assert stored_path.is_file()
    assert client.delete(f"/api/teacher/materials/{material['id']}").json() == {
        "deleted": True,
        "id": material["id"],
    }
    assert not stored_path.exists()
    assert client.get("/api/teacher/materials").json() == []
    assert client.get(f"/api/materials/{material['id']}/file").status_code == 404
    assert client.get(f"/api/disciplines/{discipline['id']}/lectures").json() == quizzes
    assert client.delete(f"/api/teacher/materials/{material['id']}").status_code == 404


def test_material_upload_rejects_non_pdf_and_unknown_discipline(client):
    discipline = client.get("/api/disciplines").json()[0]
    payload = {"title": "Не PDF"}
    assert client.post(
        "/api/teacher/materials",
        data={"discipline_id": str(discipline["id"]), **payload},
        files={"file": ("notes.txt", b"not a pdf", "text/plain")},
    ).status_code == 415
    assert client.post(
        "/api/teacher/materials",
        data={"discipline_id": "999999", "title": "Lecture"},
        files={"file": ("lecture.pdf", b"%PDF-1.7\ncontent", "application/pdf")},
    ).status_code == 404
    assert client.post(
        "/api/teacher/materials",
        data={"discipline_id": str(discipline["id"]), "title": "Invalid PDF"},
        files={"file": ("lecture.pdf", b"not a pdf", "application/pdf")},
    ).status_code == 415


def test_each_question_has_valid_correct_answer(client):
    rows = raw_db().execute("SELECT correct FROM questions").fetchall()
    assert len(rows) >= 60
    assert {r["correct"] for r in rows} <= set("ABCD")


# ------------------------------------------------------------------ видача питань

def test_started_test_has_unique_questions_and_no_answers(client):
    test = start_test(client)
    assert "correct" not in str(test)  # ключ відповіді не повинен потрапляти до клієнта
    served = answer_all(client, test)
    ids = [q["id"] for q in served]
    assert 1 <= len(ids) <= 10
    assert len(ids) == len(set(ids))


def test_options_keep_mapping_to_database_text(client):
    test = start_test(client)
    conn = raw_db()
    for question in answer_all(client, test):
        row = conn.execute("SELECT * FROM questions WHERE id = ?", (question["id"],)).fetchone()
        assert sorted(o["key"] for o in question["options"]) == ["A", "B", "C", "D"]
        for option in question["options"]:
            assert option["text"] == row[f"option_{option['key'].lower()}"]
    conn.close()


def test_option_order_is_random(client):
    test = start_test(client)
    first_keys = {q["options"][0]["key"] for q in answer_all(client, test)}
    assert len(first_keys) > 1


def test_server_controls_question_limit(client):
    lecture_id = first_lecture_id(client)
    assert start_test(client, lecture_id)["total"] == DEFAULT_QUESTIONS
    assert client.post("/api/tests/start", json={"lecture_id": lecture_id, "limit": 1}).status_code == 200
    assert client.post("/api/tests/start", json={"lecture_id": 99999}).status_code == 404


# ------------------------------------------------------------------- оцінювання

def test_all_correct_gives_full_score(client):
    data = run_test(client, correct=True)
    assert data["score"] == data["total"] == 10
    assert data["percent"] == 100.0 and data["passed"] is True
    assert all(item["is_correct"] for item in data["review"])


def test_review_includes_question_and_selected_and_correct_answer_keys(client):
    test = start_test(client, limit=1)
    question = test["question"]
    conn = raw_db()
    row = conn.execute("SELECT * FROM questions WHERE id = ?", (question["id"],)).fetchone()
    conn.close()
    wrong = next(k for k in "ABCD" if k != row["correct"])
    client.post(f"/api/tests/{test['token']}/answer", json={"question_id": question["id"], "selected_option": wrong})
    review = client.post(f"/api/tests/{test['token']}/finish").json()["review"][0]

    assert review["question_id"] == question["id"]
    assert review["selected_option"] == wrong
    assert review["correct_option"] == row["correct"]
    assert review["selected_text"] == row[f"option_{wrong.lower()}"]
    assert review["correct_text"] == row[f"option_{row['correct'].lower()}"]


def test_all_wrong_gives_zero(client):
    data = run_test(client, correct=False)
    assert data["score"] == 0 and data["passed"] is False


def test_unanswered_questions_count_in_total(client):
    data = run_test(client, correct=True, count=1)
    assert data["score"] == 1
    assert data["total"] == 10  # не 1/1


def test_unknown_token_is_rejected(client):
    make_student(client)
    assert client.post("/api/tests/" + "0" * 32 + "/finish").status_code == 404


def test_invalid_option_is_rejected(client):
    test = start_test(client)
    bad = client.post(
        f"/api/tests/{test['token']}/answer",
        json={"question_id": test["question"]["id"], "selected_option": "Z"},
    )
    assert bad.status_code == 422


# ---------------------------------------------------------- результати й аналітика

def test_names_and_groups_are_normalized(client):
    make_student(client, "norm", name="  петренко   олена ", group=" кн-21 ")
    run_test(client)
    row = client.get("/api/results").json()[0]
    assert row["student_name"] == "Петренко Олена" and row["group_name"] == "КН-21"


def test_logged_in_student_sees_submitted_test_in_cabinet(client):
    account = make_student(client, "student-test", name="Тестовий Студент", group="TEST")
    run_test(client)

    results = client.get("/api/student/results")
    assert results.status_code == 200
    assert len(results.json()) == 1
    assert results.json()[0]["lecture_title"]

    conn = raw_db()
    result = conn.execute("SELECT student_id, student_name, group_name FROM results").fetchone()
    conn.close()
    assert result["student_id"] == account["id"]
    assert result["student_name"] == "Тестовий Студент"
    assert result["group_name"] == "TEST"


def test_questions_in_database_are_unique(client):
    rows = raw_db().execute("SELECT lecture_id, text FROM questions").fetchall()
    assert len(rows) == len({(r["lecture_id"], r["text"]) for r in rows})


def test_results_and_analytics(client):
    lecture_id = first_lecture_id(client)
    make_student(client, "good", name="Петренко Олена", group="КН-21")
    run_test(client, lecture_id, correct=True)
    make_student(client, "bad", name="Мельник Іван", group="КН-22")
    run_test(client, lecture_id, correct=False)

    results = client.get("/api/results").json()
    assert len(results) == 2
    assert {r["student_name"] for r in results} == {"Петренко Олена", "Мельник Іван"}

    stats = client.get("/api/analytics").json()
    assert stats["total_tests"] == 2
    assert stats["unique_students"] == 2
    assert stats["average_score_percent"] == 50.0
    assert stats["pass_rate_percent"] == 50.0
    assert {g["grp"] for g in stats["by_group"]} == {"КН-21", "КН-22"}
    assert len(stats["by_lecture"]) == 1

    filtered = client.get("/api/analytics", params={"group": "кн-21"}).json()
    assert filtered["total_tests"] == 1 and filtered["average_score_percent"] == 100.0
    assert client.get("/api/groups").json() == ["КН-21", "КН-22"]


def test_analytics_on_empty_database(client):
    stats = client.get("/api/analytics").json()
    assert stats["total_tests"] == 0 and stats["average_score_percent"] == 0.0


def test_csv_export_neutralizes_formulas(client):
    make_student(client, "formula", name="=HYPERLINK(1)")
    run_test(client)
    response = client.get("/api/export.csv")
    assert response.status_code == 200
    assert "'=Hyperlink(1)" in response.text  # ім'я нормалізоване, формула знешкоджена
    assert response.text.startswith("﻿")


# ------------------------------------------------------------------ безпека кабінету

def test_teacher_area_requires_password_when_configured(client, monkeypatch):
    monkeypatch.setenv("TEACHER_PASSWORD", "secret")
    for url in ("/teacher", "/api/results", "/api/analytics", "/api/groups", "/api/export.csv",
                "/api/teacher/materials"):
        assert client.get(url).status_code == 401, url
        assert client.get(url, auth=("teacher", "wrong")).status_code == 401, url
        assert client.get(url, auth=("teacher", "secret")).status_code == 200, url
    discipline = client.get("/api/disciplines").json()[0]
    upload = {
        "data": {"discipline_id": str(discipline["id"]), "title": "Protected PDF"},
        "files": {"file": ("lecture.pdf", b"%PDF-1.7\ncontent", "application/pdf")},
    }
    assert client.post("/api/teacher/materials", **upload).status_code == 401
    created = client.post("/api/teacher/materials", auth=("teacher", "secret"), **upload)
    assert created.status_code == 200
    material_id = created.json()["id"]
    assert client.delete(f"/api/teacher/materials/{material_id}").status_code == 401
    assert client.delete(
        f"/api/teacher/materials/{material_id}", auth=("teacher", "wrong")
    ).status_code == 401
    assert client.delete(
        f"/api/teacher/materials/{material_id}", auth=("teacher", "secret")
    ).status_code == 200
    # студентські сторінки лишаються відкритими
    assert client.get("/").status_code == 200
    assert client.get("/api/disciplines").status_code == 200


# --------------------------------------------------------------------- імпорт CSV

def test_csv_import_skips_bad_rows_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("QUIZ_DB_PATH", str(tmp_path / "import.db"))
    csv_path = tmp_path / "q.csv"
    csv_path.write_text(
        "discipline,lecture,question,a,b,c,d,correct\n"
        "Фізика,Лекція 1,Питання 1?,1,2,3,4,b\n"
        "Фізика,Лекція 1,Питання 2?,1,2,3,4,E\n"       # невірна літера
        "Фізика,Лекція 1,Питання 3?,1,2,,4,a\n",         # порожній варіант
        encoding="utf-8",
    )
    db.init_db()
    assert db.load_csv(csv_path) == 1
    assert db.load_csv(csv_path) == 1  # повторний імпорт не створює дублікатів
    conn = sqlite3.connect(tmp_path / "import.db")
    assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 1
    assert conn.execute("SELECT correct FROM questions").fetchone()[0] == "B"


def test_csv_import_updates_changed_answer(tmp_path, monkeypatch):
    monkeypatch.setenv("QUIZ_DB_PATH", str(tmp_path / "upd.db"))
    path = tmp_path / "q.csv"
    header = "discipline,lecture,question,a,b,c,d,correct\n"
    path.write_text(header + "Фізика,Лекція 1,Питання?,1,2,3,4,a\n", encoding="utf-8")
    db.init_db()
    db.load_csv(path)
    path.write_text(header + "Фізика,Лекція 1,Питання?,1,2,3,4,c\n", encoding="utf-8")
    db.load_csv(path)
    conn = sqlite3.connect(tmp_path / "upd.db")
    assert conn.execute("SELECT COUNT(*), MAX(correct) FROM questions").fetchone() == (1, "C")
