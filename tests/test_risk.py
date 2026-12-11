import json
import time
from contextlib import closing

import risk_analysis
from tests.test_app import first_lecture_id, raw_db


def create_session(client, conn, token, intervals):
    lecture_id = first_lecture_id(client)
    questions = conn.execute(
        "SELECT id FROM questions WHERE lecture_id = ? ORDER BY id", (lecture_id,)
    ).fetchall()
    question_ids = [questions[i % len(questions)]["id"] for i in range(len(intervals))]
    conn.execute(
        "INSERT INTO test_sessions (token, lecture_id, question_ids) VALUES (?, ?, ?)",
        (token, lecture_id, json.dumps(question_ids)),
    )

    now = time.time()
    for position, (question_id, interval) in enumerate(zip(question_ids, intervals)):
        issued_ts = now + position * 10
        conn.execute(
            """INSERT INTO test_answers
               (token, position, question_id, options_order, issued_ts, answered_ts, selected_option)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (token, position, question_id, json.dumps(list("ABCD")),
             issued_ts, issued_ts + interval, "A"),
        )
    conn.commit()


def test_calculate_risk_high_speed(client):
    """Перевіряє, чи система ловить занадто швидкі відповіді."""
    token = "test_token_fast"
    with closing(raw_db()) as conn:
        create_session(client, conn, token, [1.5] * 5)
        report = risk_analysis.calculate_risk(conn, token)

    assert report["risk_level"] == "High"
    assert report["score"] >= 50
    assert any("швидкість" in reason for reason in report["reasons"])


def test_calculate_risk_with_events(client):
    """Перевіряє реакцію на втрату фокусу та копіювання."""
    token = "test_token_events"
    with closing(raw_db()) as conn:
        create_session(client, conn, token, [10.0])

        now = time.time()
        for _ in range(4):
            conn.execute(
                "INSERT INTO test_events (token, event_type, ts) VALUES (?, 'blur', ?)",
                (token, now),
            )
        for _ in range(2):
            conn.execute(
                "INSERT INTO test_events (token, event_type, ts) VALUES (?, 'copy', ?)",
                (token, now),
            )
        conn.commit()

        report = risk_analysis.calculate_risk(conn, token)

    assert report["risk_level"] == "High"
    assert report["metrics"]["blur_events"] == 4
    assert report["metrics"]["copy_events"] == 2
    assert any("фокусу" in reason for reason in report["reasons"])
