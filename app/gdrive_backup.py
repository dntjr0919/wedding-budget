import asyncio
import io
import os
import sqlite3
from datetime import datetime
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseUpload, MediaFileUpload

from .database import DB_PATH, get_conn, utc_now
from .excel_service import generate_budget_excel

CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")

_dirty_flag = False
_last_daily_date = ""


def mark_dirty():
    global _dirty_flag
    _dirty_flag = True


def _get_drive_service():
    conn = get_conn()
    row = conn.execute("SELECT host_refresh_token, gdrive_folder_id FROM settings WHERE id = 1").fetchone()
    conn.close()
    if not row or not row["host_refresh_token"]:
        return None, None

    creds = Credentials(
        token=None,
        refresh_token=row["host_refresh_token"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
    )
    service = build("drive", "v3", credentials=creds, cache_discovery=False)

    folder_id = row["gdrive_folder_id"]
    if not folder_id:
        meta = {
            "name": "우리의 결혼 준비 가계부_백업",
            "mimeType": "application/vnd.google-apps.folder",
        }
        folder = service.files().create(body=meta, fields="id").execute()
        folder_id = folder["id"]
        conn = get_conn()
        conn.execute("UPDATE settings SET gdrive_folder_id = ? WHERE id = 1", (folder_id,))
        conn.commit()
        conn.close()

    return service, folder_id


def _upsert_file(service, folder_id: str, filename: str, media, mime_type: str):
    q = f"name = '{filename}' and '{folder_id}' in parents and trashed = false"
    res = service.files().list(q=q, fields="files(id)").execute()
    files = res.get("files", [])
    if files:
        service.files().update(fileId=files[0]["id"], media_body=media).execute()
    else:
        meta = {"name": filename, "parents": [folder_id]}
        service.files().create(body=meta, media_body=media, fields="id").execute()


def run_backup_sync(daily_snapshot: bool = False):
    service, folder_id = _get_drive_service()
    if not service:
        return False

    # 1. SQLite 안전한 온라인 스냅샷 생성
    snap_path = "/tmp/wedding_budget_snapshot.db"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(snap_path)
    src.backup(dst)
    dst.close()
    src.close()

    # 최신 덮어쓰기 DB & 엑셀 업로드
    _upsert_file(
        service,
        folder_id,
        "wedding_budget_latest.db",
        MediaFileUpload(snap_path, mimetype="application/x-sqlite3"),
        "application/x-sqlite3",
    )

    xlsx_bytes = generate_budget_excel()
    _upsert_file(
        service,
        folder_id,
        "결혼예산표_최신백업.xlsx",
        MediaIoBaseUpload(io.BytesIO(xlsx_bytes), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    # 일일 스냅샷(새벽 4시)은 날짜별 보관
    if daily_snapshot:
        today_str = datetime.now().strftime("%Y%m%d")
        _upsert_file(
            service,
            folder_id,
            f"wedding_budget_{today_str}.db",
            MediaFileUpload(snap_path, mimetype="application/x-sqlite3"),
            "application/x-sqlite3",
        )

    conn = get_conn()
    conn.execute("UPDATE settings SET last_backup_at = ? WHERE id = 1", (utc_now(),))
    conn.commit()
    conn.close()
    return True


async def backup_scheduler_loop():
    global _dirty_flag, _last_daily_date
    while True:
        await asyncio.sleep(300)  # 5분 주기 체크
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        is_daily = (now.hour == 4 and _last_daily_date != today_str)

        if _dirty_flag or is_daily:
            try:
                ok = await asyncio.to_thread(run_backup_sync, is_daily)
                if ok:
                    _dirty_flag = False
                    if is_daily:
                        _last_daily_date = today_str
            except Exception as e:
                print(f"[Backup Error] {e}")