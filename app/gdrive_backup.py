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

_dirty_workspaces: set[int] = set()
_last_daily_date = ""


def mark_dirty(workspace_id: int | None = None):
    if workspace_id is not None:
        _dirty_workspaces.add(workspace_id)


def _get_drive_service(workspace_id: int):
    conn = get_conn()
    row = conn.execute(
        "SELECT title, host_refresh_token, gdrive_folder_id FROM workspaces WHERE id = ?",
        (workspace_id,),
    ).fetchone()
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
            "name": f"{row['title'] or '우리의 결혼 준비 가계부'}_백업",
            "mimeType": "application/vnd.google-apps.folder",
        }
        folder = service.files().create(body=meta, fields="id").execute()
        folder_id = folder["id"]
        conn = get_conn()
        conn.execute("UPDATE workspaces SET gdrive_folder_id = ? WHERE id = ?", (folder_id, workspace_id))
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


def run_backup_sync(workspace_id: int, daily_snapshot: bool = False):
    service, folder_id = _get_drive_service(workspace_id)
    if not service:
        return False

    # 1. SQLite 안전한 온라인 스냅샷 생성
    snap_path = f"/tmp/wedding_budget_snapshot_{workspace_id}.db"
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

    xlsx_bytes = generate_budget_excel(workspace_id)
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
    conn.execute("UPDATE workspaces SET last_backup_at = ? WHERE id = ?", (utc_now(), workspace_id))
    conn.commit()
    conn.close()
    return True


async def backup_scheduler_loop():
    global _last_daily_date
    while True:
        await asyncio.sleep(300)  # 5분 주기 체크
        now = datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        is_daily = (now.hour == 4 and _last_daily_date != today_str)

        target_ids = set(_dirty_workspaces)
        if is_daily:
            conn = get_conn()
            rows = conn.execute("SELECT id FROM workspaces WHERE host_refresh_token != ''").fetchall()
            conn.close()
            target_ids.update(r["id"] for r in rows)

        for ws_id in list(target_ids):
            try:
                ok = await asyncio.to_thread(run_backup_sync, ws_id, is_daily)
                if ok:
                    _dirty_workspaces.discard(ws_id)
            except Exception as e:
                print(f"[Backup Error ws={ws_id}] {e}")

        if is_daily:
            _last_daily_date = today_str