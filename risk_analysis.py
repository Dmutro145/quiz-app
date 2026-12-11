import sqlite3
from typing import Dict, Any

# Порогові значення (згідно з рекомендаціями до курсової)
MIN_SEC_PER_QUESTION = 3.0      # Якщо швидше 3 сек/питання — високий ризик
MAX_BLUR_EVENTS = 3             # Якщо студент відволікався більше 3 разів — підозріло
MAX_COPY_EVENTS = 1             # Будь-яке копіювання під час тесту — привід для перевірки

def calculate_risk(conn: sqlite3.Connection, token: str) -> Dict[str, Any]:
    """Аналізує часові характеристики та події для конкретної сесії."""
    
    # 1. Отримуємо часові інтервали відповідей
    answers = conn.execute(
        """SELECT issued_ts, answered_ts FROM test_answers
           WHERE token = ? AND answered_ts IS NOT NULL 
           ORDER BY id""", (token,)
    ).fetchall()

    if not answers:
        return {"risk_level": "Unknown", "score": 0, "reasons": ["Немає даних для аналізу"]}

    intervals = [a["answered_ts"] - a["issued_ts"] for a in answers]
    total_time = sum(intervals)
    avg_time = total_time / len(intervals)
    min_time = min(intervals)
    
    # 2. Отримуємо підозрілі події
    events = conn.execute(
        "SELECT event_type, COUNT(*) as count FROM test_events WHERE token = ? GROUP BY event_type", 
        (token,)
    ).fetchall()
    event_counts = {e["event_type"]: e["count"] for e in events}
    
    blur_count = event_counts.get("blur", 0) + event_counts.get("hidden", 0)
    copy_count = event_counts.get("copy", 0) + event_counts.get("paste", 0)

    # 3. Формуємо звіт
    reasons = []
    score = 0  # 0 - все добре, 100 - максимальна підозра

    # Аналіз швидкості
    if avg_time < MIN_SEC_PER_QUESTION:
        reasons.append(f"Аномально висока швидкість: {avg_time:.1f} сек/питання (поріг < {MIN_SEC_PER_QUESTION})")
        score += 60
    elif min_time < 1.0 and len(intervals) > 3:
        reasons.append(f"Занадто швидка відповідь на деякі питання: {min_time:.1f} сек.")
        score += 20

    # Аналіз подій (фокус, копіювання)
    if blur_count > MAX_BLUR_EVENTS:
        reasons.append(f"Часті втрати фокусу вікна: {blur_count} разів")
        score += 30
    elif blur_count > 0:
        reasons.append(f"Втрата фокусу вікна: {blur_count} разів")
        score += 10

    if copy_count >= MAX_COPY_EVENTS:
        reasons.append(f"Зафіксовано спроби копіювання/вставки: {copy_count} разів")
        score += 40

    # Визначаємо рівень ризику
    if score >= 60:
        risk_level = "High"
    elif score >= 30:
        risk_level = "Medium"
    else:
        risk_level = "Low"

    return {
        "token": token,
        "risk_level": risk_level,
        "score": min(score, 100),
        "metrics": {
            "questions_answered": len(intervals),
            "total_time_sec": round(total_time, 1),
            "avg_time_per_question_sec": round(avg_time, 1),
            "blur_events": blur_count,
            "copy_events": copy_count
        },
        "reasons": reasons
    }