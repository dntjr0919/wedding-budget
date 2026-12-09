import base64
import json
import os
import sqlite3
from datetime import datetime, timezone

DB_PATH = os.getenv("DB_PATH", "./data/wedding_budget.db")

DEFAULT_TEMPLATE = [
    ("인사", ["상견례", "첫인사"]),
    ("스튜디오", ["촬영", "야간씬", "헤어변형", "촬영 소품", "플라워", "원본 파일", "당일 혜택", "드레스 추가금", "웨딩 액자", "헬퍼비"]),
    ("드레스", ["피팅비", "웨딩슈즈", "추가금", "2부 드레스"]),
    ("메이크업", ["본식 메이크업", "얼리/레이트 스타트"]),
    ("본식 스냅 & DVD", ["본식스냅", "DVD", "아이폰스냅"]),
    ("결혼준비", ["청첩장", "모바일 청첩장", "답례품", "청첩장 모임"]),
    ("결혼식(예식장)", ["대관료", "식대(신랑)", "식대(신부)", "당일 혜택", "헬퍼비", "부케", "부토니아", "축가", "가방순이", "식전영상", "전문사회자"]),
    ("예복", ["신랑 예복"]),
    ("예물", ["웨딩밴드"]),
    ("가족", ["상견례 선물", "혼주 양복", "혼주 한복", "부모님 장신구", "혼주 메이크업", "가족 메이크업"]),
    ("신혼여행", []),
    ("신혼집", []),
    ("혼수", []),
    ("기타", []),
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            wedding_date TEXT DEFAULT '2027-05-15',
            groom_label TEXT DEFAULT '신랑',
            bride_label TEXT DEFAULT '신부',
            target_budget INTEGER DEFAULT 0,
            host_email TEXT DEFAULT '',
            host_refresh_token TEXT DEFAULT '',
            gdrive_folder_id TEXT DEFAULT '',
            last_backup_at TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS members (
            email TEXT PRIMARY KEY,
            role TEXT NOT NULL CHECK (role IN ('groom', 'bride')),
            is_host INTEGER NOT NULL DEFAULT 0,
            name TEXT DEFAULT '',
            picture TEXT DEFAULT '',
            last_seen_at TEXT DEFAULT '1970-01-01T00:00:00+00:00',
            invited_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            is_collapsed INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS budget_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            schedule TEXT DEFAULT '',
            name TEXT NOT NULL,
            vendor TEXT DEFAULT '',
            budget INTEGER DEFAULT 0,
            deposit INTEGER DEFAULT 0,
            interim INTEGER DEFAULT 0,
            balance INTEGER DEFAULT 0,
            groom_amount INTEGER DEFAULT 0,
            bride_amount INTEGER DEFAULT 0,
            joint_amount INTEGER DEFAULT 0,
            paid_amount INTEGER DEFAULT 0,
            payment_method TEXT DEFAULT '미정',
            status TEXT DEFAULT '미정',
            memo TEXT DEFAULT '',
            sort_order INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT DEFAULT 'system',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS activity_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_role TEXT NOT NULL,
            actor_name TEXT DEFAULT '',
            action_type TEXT NOT NULL,
            target_type TEXT NOT NULL,
            target_id INTEGER,
            item_name TEXT DEFAULT '',
            summary TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS item_comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL REFERENCES budget_items(id) ON DELETE CASCADE,
            actor_role TEXT NOT NULL,
            actor_name TEXT DEFAULT '',
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_email TEXT DEFAULT '',
            actor_role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email TEXT NOT NULL,
            actor_role TEXT NOT NULL,
            endpoint TEXT UNIQUE NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )

    host_email = os.getenv("HOST_EMAIL", "").strip().lower()
    host_role = os.getenv("HOST_DEFAULT_ROLE", "groom").strip()
    cur.execute(
        "INSERT OR IGNORE INTO settings (id, host_email) VALUES (1, ?)",
        (host_email,),
    )
    if host_email:
        cur.execute(
            """
            INSERT OR IGNORE INTO members (email, role, is_host, invited_at)
            VALUES (?, ?, 1, ?)
            """,
            (host_email, host_role, utc_now()),
        )

    cat_count = cur.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
    if cat_count == 0:
        seed_default_items(cur)

    conn.commit()
    conn.close()
    get_vapid_keys()


def get_vapid_keys() -> tuple[str, str]:
    pub = os.getenv("VAPID_PUBLIC_KEY", "").strip()
    priv = os.getenv("VAPID_PRIVATE_KEY", "").strip()
    if pub and priv:
        return pub, priv

    data_dir = os.path.dirname(DB_PATH) or "./data"
    os.makedirs(data_dir, exist_ok=True)
    keys_path = os.path.join(data_dir, "vapid_keys.json")
    if os.path.exists(keys_path):
        with open(keys_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if data.get("public_key") and data.get("private_key"):
                return data["public_key"], data["private_key"]

    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    private_key = ec.generate_private_key(ec.SECP256R1())
    priv_bytes = private_key.private_numbers().private_value.to_bytes(32, "big")
    pub_bytes = private_key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    pub = base64.urlsafe_b64encode(pub_bytes).rstrip(b"=").decode("ascii")
    priv = base64.urlsafe_b64encode(priv_bytes).rstrip(b"=").decode("ascii")

    with open(keys_path, "w", encoding="utf-8") as f:
        json.dump({"public_key": pub, "private_key": priv}, f, indent=2)

    return pub, priv


def seed_default_items(cur: sqlite3.Cursor):
    now = utc_now()
    for c_idx, (cat_name, items) in enumerate(DEFAULT_TEMPLATE):
        cur.execute(
            "INSERT INTO categories (name, sort_order) VALUES (?, ?)",
            (cat_name, c_idx),
        )
        cat_id = cur.lastrowid
        for i_idx, item_name in enumerate(items):
            cur.execute(
                """
                INSERT INTO budget_items (category_id, name, sort_order, updated_by, updated_at)
                VALUES (?, ?, ?, 'system', ?)
                """,
                (cat_id, item_name, i_idx, now),
            )