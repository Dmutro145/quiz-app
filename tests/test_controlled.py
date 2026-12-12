"""Тести тесту під контролем сервера: по одному питанню, серверний час, журнал подій."""
import time

from tests.test_app import first_lecture_id, raw_db


def login_student(client, login="ctrl-student"):
    created = client.post(
        "/api/teacher/students",
        json={"login": login, "full_name": "Контрольний Студент", "group_name": "КН-21"},
    )
    assert created.status_code == 200
    r = client.post("/api/student/login", json={"login": login, "password": created.json()["password"]})
    assert r.status_code == 200
    return created.json()


def start(client, limit=3):
    r = client.post("/api/tests/start", json={"lecture_id": first_lecture_id(client), "limit": limit})
    assert r.status_code == 200, r.text
    return r.json()


def correct_option(question_id):
    conn = raw_db()
    try:
        return conn.execute("SELECT correct FROM questions WHERE id = ?", (question_id,)).fetchone()["correct"]
    finally:
        conn.close()


def play(client, test, right=True):
    """Відповідає на всі питання по черзі, повертає відповідь останнього кроку."""
    q = test["question"]
    last = None
    while q:
        good = correct_option(q["id"])
        choice = good if right else next(k for k in "ABCD" if k != good)
        last = client.post(f"/api/tests/{test['token']}/answer",
                           json={"question_id": q["id"], "selected_option": choice})
        assert last.status_code == 200, last.text
        q = last.json()["question"]
    return last


def test_start_requires_login(client):
    r = client.post("/api/tests/start", json={"lecture_id": first_lecture_id(client)})
    assert r.status_code == 401


def test_start_gives_one_question_without_correct_answer(client):
    login_student(client)
    test = start(client)
    assert test["total"] == 10 and test["position"] == 0
    assert test["remaining_sec"] > 590
    assert "correct" not in str(test)
    assert len(test["question"]["options"]) == 4


def test_questions_are_served_one_by_one_and_full_flow_scores(client):
    login_student(client)
    test = start(client)
    play(client, test, right=True)
    done = client.post(f"/api/tests/{test['token']}/finish")
    assert done.status_code == 200
    data = done.json()
    assert data["score"] == 10 and data["total"] == 10 and data["passed"] is True
    assert all(len(item["options"]) == 4 for item in data["review"])
    conn = raw_db()
    answers = conn.execute("SELECT * FROM test_answers WHERE token = ? ORDER BY position", (test["token"],)).fetchall()
    assert len(answers) == 10
    assert all(a["answered_ts"] >= a["issued_ts"] for a in answers)
    result = conn.execute("SELECT * FROM results").fetchone()
    assert result["student_id"] is not None and result["duration_sec"] is not None
    assert result["session_token"] == test["token"]
    conn.close()
    teacher_results = client.get("/api/results")
    assert teacher_results.status_code == 200
    assert teacher_results.json()[0]["session_token"] == test["token"]


def test_wrong_answers_and_skipped_questions(client):
    login_student(client)
    test = start(client)
    first = test["question"]
    client.post(f"/api/tests/{test['token']}/answer", json={"question_id": first["id"], "selected_option": None})
    done = client.post(f"/api/tests/{test['token']}/finish").json()
    assert done["score"] == 0
    assert sum(1 for i in done["review"] if i["selected_option"] is None) == 10


def test_cannot_answer_wrong_or_old_question(client):
    login_student(client)
    test = start(client)
    q = test["question"]
    bad = client.post(f"/api/tests/{test['token']}/answer", json={"question_id": q["id"] + 9999, "selected_option": "A"})
    assert bad.status_code == 409
    ok = client.post(f"/api/tests/{test['token']}/answer", json={"question_id": q["id"], "selected_option": "A"})
    assert ok.status_code == 200
    again = client.post(f"/api/tests/{test['token']}/answer", json={"question_id": q["id"], "selected_option": "B"})
    assert again.status_code == 409


def test_start_resumes_unfinished_test_with_same_question_and_order(client):
    login_student(client)
    first = start(client)
    second = start(client)
    assert second["token"] == first["token"]
    assert second["question"] == first["question"]
    play_one = client.post(f"/api/tests/{first['token']}/answer",
                           json={"question_id": first["question"]["id"], "selected_option": "A"}).json()
    resumed = start(client)
    assert resumed["position"] == 1 and resumed["question"] == play_one["question"]


def test_finish_twice_returns_409_and_result_saved_once(client):
    login_student(client)
    test = start(client)
    play(client, test)
    assert client.post(f"/api/tests/{test['token']}/finish").status_code == 200
    assert client.post(f"/api/tests/{test['token']}/finish").status_code == 409
    conn = raw_db()
    assert conn.execute("SELECT COUNT(*) AS n FROM results").fetchone()["n"] == 1
    conn.close()


def test_server_rejects_answers_after_time_limit(client):
    login_student(client)
    test = start(client)
    conn = raw_db()
    conn.execute("UPDATE test_sessions SET started_ts = ? WHERE token = ?", (time.time() - 3600, test["token"]))
    conn.commit()
    conn.close()
    late = client.post(f"/api/tests/{test['token']}/answer",
                       json={"question_id": test["question"]["id"], "selected_option": "A"})
    assert late.status_code == 409
    done = client.post(f"/api/tests/{test['token']}/finish")
    assert done.status_code == 200
    assert done.json()["duration_sec"] == 600  # серверний ліміт, а не вигадане клієнтом число


def test_other_student_cannot_touch_session(client):
    login_student(client, "owner")
    test = start(client)
    client.post("/api/student/logout")
    login_student(client, "intruder")
    q = test["question"]
    assert client.post(f"/api/tests/{test['token']}/answer",
                       json={"question_id": q["id"], "selected_option": "A"}).status_code == 404
    assert client.post(f"/api/tests/{test['token']}/finish").status_code == 404


def test_events_are_logged_with_position(client):
    login_student(client)
    test = start(client)
    assert client.post(f"/api/tests/{test['token']}/events", json={"event_type": "blur"}).status_code == 204
    assert client.post(f"/api/tests/{test['token']}/events", json={"event_type": "nonsense"}).status_code == 422
    conn = raw_db()
    rows = conn.execute("SELECT event_type, position, ts FROM test_events").fetchall()
    conn.close()
    assert len(rows) == 1 and rows[0]["event_type"] == "blur" and rows[0]["position"] == 0


def test_teacher_can_get_risk_report(monkeypatch, client):
    login_student(client)
    test = start(client, limit=1)
    question = test["question"]
    client.post(f"/api/tests/{test['token']}/events", json={"event_type": "copy"})
    answer = client.post(
        f"/api/tests/{test['token']}/answer",
        json={"question_id": question["id"], "selected_option": correct_option(question["id"])},
    )
    assert answer.status_code == 200

    monkeypatch.setenv("TEACHER_PASSWORD", "risk-secret")
    url = f"/api/teacher/risk/{test['token']}"
    assert client.get(url).status_code == 401
    response = client.get(url, auth=("teacher", "risk-secret"))
    assert response.status_code == 200
    report = response.json()
    assert report["token"] == test["token"]
    assert report["metrics"]["questions_answered"] == 1
    assert report["metrics"]["copy_events"] == 1
    assert client.get("/api/teacher/risk/unknown", auth=("teacher", "risk-secret")).status_code == 404