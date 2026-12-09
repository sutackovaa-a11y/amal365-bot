import sqlite3
from datetime import datetime, timedelta

DB_NAME = "namaz_bot.db"


def get_connection():
    """Создаёт и возвращает подключение к локальной базе данных SQLite3."""
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Создаёт все необходимые таблицы при первом запуске бота."""
    conn = get_connection()
    cur = conn.cursor()

    # Таблица пользователей и их настроек
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            city TEXT DEFAULT 'Якутск',
            lat REAL DEFAULT 62.0355,
            lon REAL DEFAULT 129.6755,
            timezone TEXT DEFAULT 'Asia/Yakutsk',
            notifications_enabled INTEGER DEFAULT 1,
            delicate_pause INTEGER DEFAULT 0,
            pause_started_at TEXT,
            streak_days INTEGER DEFAULT 0,
            best_streak INTEGER DEFAULT 0,
            last_streak_date TEXT,
            created_at TEXT
        )
    """)

    # Таблица выполненных намазов по дням (для календаря и статистики)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS prayer_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            prayer_date TEXT NOT NULL,
            prayer_key TEXT NOT NULL,
            completed_at TEXT NOT NULL,
            UNIQUE(user_id, prayer_date, prayer_key)
        )
    """)

    # Журнал отправленных уведомлений (защита от повторной отправки и спама после перезапуска)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS notification_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            notif_date TEXT NOT NULL,
            prayer_key TEXT NOT NULL,
            notif_stage TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            UNIQUE(user_id, notif_date, prayer_key, notif_stage)
        )
    """)

    conn.commit()
    conn.close()


def ensure_user(user_id: int, username: str = "", full_name: str = ""):
    """Регистрирует нового пользователя или обновляет его имя."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    if not row:
        now_str = datetime.utcnow().isoformat()
        cur.execute("""
            INSERT INTO users (user_id, username, full_name, created_at)
            VALUES (?, ?, ?, ?)
        """, (user_id, username or "", full_name or "", now_str))
    else:
        cur.execute("""
            UPDATE users SET username = ?, full_name = ? WHERE user_id = ?
        """, (username or "", full_name or "", user_id))
    conn.commit()
    conn.close()


def get_user(user_id: int):
    """Возвращает профиль пользователя в виде словаря."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None


def get_all_active_users():
    """Возвращает список всех пользователей с включёнными уведомлениями."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE notifications_enabled = 1")
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_user_city(user_id: int, city: str, lat: float, lon: float, timezone: str):
    """Сохраняет выбранный город, координаты и часовой пояс пользователя."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        UPDATE users
        SET city = ?, lat = ?, lon = ?, timezone = ?
        WHERE user_id = ?
    """, (city, lat, lon, timezone, user_id))
    conn.commit()
    conn.close()


def toggle_notifications(user_id: int) -> int:
    """Переключает состояние уведомлений (1 — включены, 0 — выключены)."""
    user = get_user(user_id)
    new_val = 0 if (user and user["notifications_enabled"] == 1) else 1
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("UPDATE users SET notifications_enabled = ? WHERE user_id = ?", (new_val, user_id))
    conn.commit()
    conn.close()
    return new_val


def set_delicate_pause(user_id: int, active: bool, now_iso: str = None):
    """Включает или выключает режим «Деликатная пауза»."""
    conn = get_connection()
    cur = conn.cursor()
    if active:
        cur.execute("""
            UPDATE users
            SET delicate_pause = 1, pause_started_at = ?
            WHERE user_id = ?
        """, (now_iso or datetime.utcnow().isoformat(), user_id))
    else:
        cur.execute("""
            UPDATE users
            SET delicate_pause = 0, pause_started_at = NULL
            WHERE user_id = ?
        """, (user_id,))
    conn.commit()
    conn.close()


def mark_prayer_completed(user_id: int, prayer_date: str, prayer_key: str) -> bool:
    """Отмечает намаз выполненным. Возвращает True, если отметка сделана впервые за этот день."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO prayer_logs (user_id, prayer_date, prayer_key, completed_at)
            VALUES (?, ?, ?, ?)
        """, (user_id, prayer_date, prayer_key, datetime.utcnow().isoformat()))
        conn.commit()
        inserted = True
    except sqlite3.IntegrityError:
        inserted = False
    conn.close()

    if inserted:
        recalculate_streak(user_id, prayer_date)
    return inserted


def is_prayer_completed(user_id: int, prayer_date: str, prayer_key: str) -> bool:
    """Проверяет, отмечен ли конкретный намаз за выбранную дату."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT 1 FROM prayer_logs
        WHERE user_id = ? AND prayer_date = ? AND prayer_key = ?
    """, (user_id, prayer_date, prayer_key))
    exists = cur.fetchone() is not None
    conn.close()
    return exists


def get_completed_prayers_for_date(user_id: int, prayer_date: str) -> list:
    """Возвращает список ключей выполненных намазов за конкретную дату."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT prayer_key FROM prayer_logs
        WHERE user_id = ? AND prayer_date = ?
    """, (user_id, prayer_date))
    rows = cur.fetchall()
    conn.close()
    return [r["prayer_key"] for r in rows]


def get_monthly_stats(user_id: int, year_month: str) -> dict:
    """Возвращает статистику выполненных намазов по дням за месяц (формат YYYY-MM)."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT prayer_date, COUNT(*) as cnt
        FROM prayer_logs
        WHERE user_id = ? AND prayer_date LIKE ?
        GROUP BY prayer_date
    """, (user_id, f"{year_month}-%"))
    rows = cur.fetchall()
    conn.close()
    return {r["prayer_date"]: r["cnt"] for r in rows}


def recalculate_streak(user_id: int, today_str: str):
    """Пересчитывает серию дней подряд, когда выполнены все 5 обязательных намазов."""
    obligatory = {"fajr", "dhuhr", "asr", "maghrib", "isha"}
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT prayer_date, prayer_key FROM prayer_logs
        WHERE user_id = ?
        ORDER BY prayer_date DESC
    """, (user_id,))
    rows = cur.fetchall()

    by_date = {}
    for r in rows:
        by_date.setdefault(r["prayer_date"], set()).add(r["prayer_key"])

    today_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
    streak = 0
    check_dt = today_dt

    # Если сегодня ещё не все 5 выполнены, проверяем серию начиная со вчерашнего дня
    if not obligatory.issubset(by_date.get(today_str, set())):
        check_dt = today_dt - timedelta(days=1)

    while obligatory.issubset(by_date.get(check_dt.strftime("%Y-%m-%d"), set())):
        streak += 1
        check_dt -= timedelta(days=1)

    cur.execute("SELECT best_streak FROM users WHERE user_id = ?", (user_id,))
    u = cur.fetchone()
    best = max(streak, u["best_streak"] if u else 0)

    cur.execute("""
        UPDATE users
        SET streak_days = ?, best_streak = ?, last_streak_date = ?
        WHERE user_id = ?
    """, (streak, best, today_str, user_id))
    conn.commit()
    conn.close()


def was_notification_sent(user_id: int, notif_date: str, prayer_key: str, notif_stage: str) -> bool:
    """Проверяет в БД, отправлялось ли уже это уведомление сегодня."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT 1 FROM notification_log
        WHERE user_id = ? AND notif_date = ? AND prayer_key = ? AND notif_stage = ?
    """, (user_id, notif_date, prayer_key, notif_stage))
    exists = cur.fetchone() is not None
    conn.close()
    return exists


def log_notification_sent(user_id: int, notif_date: str, prayer_key: str, notif_stage: str):
    """Записывает факт отправки уведомления в БД."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute("""
            INSERT INTO notification_log (user_id, notif_date, prayer_key, notif_stage, sent_at)
            VALUES (?, ?, ?, ?, ?)
        """, (user_id, notif_date, prayer_key, notif_stage, datetime.utcnow().isoformat()))
        conn.commit()
    except sqlite3.IntegrityError:
        pass
    conn.close()