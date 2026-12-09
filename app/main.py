import asyncio
import json
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Response, UploadFile, File, BackgroundTasks, Body
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .database import init_db, get_conn, seed_default_items, utc_now, get_vapid_keys, generate_invite_code
from .auth import router as auth_router, get_current_user, get_current_session_user
from .gdrive_backup import backup_scheduler_loop, mark_dirty, run_backup_sync
from .excel_service import generate_budget_excel, import_budget_excel


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(backup_scheduler_loop())
    yield
    task.cancel()


app = FastAPI(title="우리의 결혼 준비 가계부", lifespan=lifespan)
app.include_router(auth_router)


class InviteRequest(BaseModel):
    email: str
    role: str  # 'groom' or 'bride'


class WorkspaceCreate(BaseModel):
    title: str = "우리의 결혼 준비 가계부"
    wedding_date: str = "2027-05-15"
    target_budget: int = 0
    role: str = "groom"


class WorkspaceJoin(BaseModel):
    invite_code: str
    role: str = "bride"


class WorkspaceUpdate(BaseModel):
    title: str


class SettingsUpdate(BaseModel):
    wedding_date: str
    groom_label: str
    bride_label: str
    target_budget: int


class CategoryCreate(BaseModel):
    name: str


class CategoryReorder(BaseModel):
    category_ids: list[int]


class ItemUpdate(BaseModel):
    schedule: str | None = None
    name: str | None = None
    vendor: str | None = None
    budget: int | None = None
    deposit: int | None = None
    interim: int | None = None
    balance: int | None = None
    groom_amount: int | None = None
    bride_amount: int | None = None
    joint_amount: int | None = None
    paid_amount: int | None = None
    payment_method: str | None = None
    status: str | None = None
    memo: str | None = None
    client_updated_at: str  # 낙관적 잠금 충돌 판정용


class CommentCreate(BaseModel):
    content: str


class PushKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscribeRequest(BaseModel):
    endpoint: str
    keys: PushKeys


class PushUnsubscribeRequest(BaseModel):
    endpoint: str


class NotificationReadRequest(BaseModel):
    last_read_log_id: int | None = None


FIELD_LABELS = {
    "category_id": "구분",
    "schedule": "스케줄",
    "name": "항목",
    "vendor": "업체",
    "budget": "예산(예상)",
    "expected_budget": "예산(예상)",
    "deposit": "예약금",
    "interim": "중도금",
    "interim_payment": "중도금",
    "middle_payment": "중도금",
    "balance": "최종잔금",
    "final_payment": "최종잔금",
    "groom_amount": "신랑",
    "bride_amount": "신부",
    "joint_amount": "공동",
    "shared_amount": "공동",
    "paid_amount": "실제 쓴금액",
    "actual_spent": "실제 쓴금액",
    "payment_method": "결제수단",
    "status": "진행상황",
    "memo": "자세히(메모)",
    "sort_order": "정렬순서",
    "updated_by": "수정자",
    "updated_at": "수정일시",
}

AMOUNT_FIELDS = {
    "budget", "deposit", "interim", "balance",
    "groom_amount", "bride_amount", "joint_amount", "paid_amount",
}


def format_field_value(field: str, val) -> str:
    if field in AMOUNT_FIELDS:
        try:
            return f"{int(val or 0):,}원"
        except (TypeError, ValueError):
            return str(val or 0)
    return str(val) if val not in (None, "") else "없음"


def send_push_to_others(workspace_id: int, sender_email: str, title: str, body: str, url: str = "/"):
    try:
        from pywebpush import webpush, WebPushException
    except ImportError:
        return

    conn = get_conn()
    subs = conn.execute(
        "SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE workspace_id = ? AND user_email != ?",
        (workspace_id, sender_email),
    ).fetchall()
    conn.close()
    if not subs:
        return

    _, priv_key = get_vapid_keys()
    claims_sub = os.getenv("VAPID_CLAIMS_SUB", "mailto:admin@wedding-budget.local")
    payload = json.dumps({"title": title, "body": body, "url": url}, ensure_ascii=False)
    expired_endpoints = []

    for sub in subs:
        try:
            webpush(
                subscription_info={
                    "endpoint": sub["endpoint"],
                    "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
                },
                data=payload,
                vapid_private_key=priv_key,
                vapid_claims={"sub": claims_sub},
            )
        except WebPushException as ex:
            if ex.response is not None and ex.response.status_code in (404, 410):
                expired_endpoints.append(sub["endpoint"])
        except Exception:
            pass

    if expired_endpoints:
        conn = get_conn()
        conn.executemany(
            "DELETE FROM push_subscriptions WHERE endpoint = ?",
            [(ep,) for ep in expired_endpoints],
        )
        conn.commit()
        conn.close()


def log_activity(cur, user: dict, action: str, target_type: str, target_id: int | None, item_name: str, summary: str):
    cur.execute(
        """
        INSERT INTO activity_logs (workspace_id, actor_role, actor_name, action_type, target_type, target_id, item_name, summary, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (user["workspace_id"], user["role"], user.get("name") or user["email"], action, target_type, target_id, item_name, summary, utc_now()),
    )


@app.post("/api/workspaces")
def create_workspace(req: WorkspaceCreate, user: dict = Depends(get_current_session_user)):
    if req.role not in ("groom", "bride"):
        raise HTTPException(status_code=400, detail="역할은 groom 또는 bride여야 합니다.")

    conn = get_conn()
    cur = conn.cursor()
    now = utc_now()
    invite_code = generate_invite_code()
    while cur.execute("SELECT 1 FROM workspaces WHERE invite_code = ?", (invite_code,)).fetchone():
        invite_code = generate_invite_code()

    cur.execute(
        """
        INSERT INTO workspaces (title, wedding_date, target_budget, invite_code, owner_email, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            req.title.strip() or "우리의 결혼 준비 가계부",
            req.wedding_date or "2027-05-15",
            req.target_budget or 0,
            invite_code,
            user["email"],
            now,
        ),
    )
    ws_id = cur.lastrowid
    cur.execute(
        """
        INSERT INTO workspace_members (workspace_id, user_email, role, is_host, joined_at)
        VALUES (?, ?, ?, 1, ?)
        """,
        (ws_id, user["email"], req.role, now),
    )
    cur.execute("UPDATE users SET workspace_id = ? WHERE email = ?", (ws_id, user["email"]))
    seed_default_items(cur, ws_id)
    conn.commit()
    conn.close()
    return {"ok": True, "workspace_id": ws_id, "invite_code": invite_code}


@app.post("/api/workspaces/join")
def join_workspace(req: WorkspaceJoin, user: dict = Depends(get_current_session_user)):
    if req.role not in ("groom", "bride"):
        raise HTTPException(status_code=400, detail="역할은 groom 또는 bride여야 합니다.")
    code = req.invite_code.strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="초대 코드를 입력하세요.")

    conn = get_conn()
    cur = conn.cursor()
    ws = cur.execute("SELECT id FROM workspaces WHERE invite_code = ?", (code,)).fetchone()
    if not ws:
        conn.close()
        raise HTTPException(status_code=404, detail="유효하지 않은 초대 코드입니다.")

    ws_id = ws["id"]
    now = utc_now()
    cur.execute(
        """
        INSERT INTO workspace_members (workspace_id, user_email, role, is_host, joined_at)
        VALUES (?, ?, ?, 0, ?)
        ON CONFLICT(workspace_id, user_email) DO UPDATE SET role = excluded.role
        """,
        (ws_id, user["email"], req.role, now),
    )
    cur.execute("UPDATE users SET workspace_id = ? WHERE email = ?", (ws_id, user["email"]))
    conn.commit()
    conn.close()
    return {"ok": True, "workspace_id": ws_id}


@app.get("/api/bootstrap")
def get_bootstrap(user: dict = Depends(get_current_session_user)):
    if not user["workspace_id"]:
        return {"needs_onboarding": True, "me": user}

    ws_id = user["workspace_id"]
    conn = get_conn()
    ws_row = conn.execute("SELECT * FROM workspaces WHERE id = ?", (ws_id,)).fetchone()
    if not ws_row:
        conn.close()
        return {"needs_onboarding": True, "me": {**user, "workspace_id": None}}

    settings = dict(ws_row)
    settings["has_drive_backup"] = bool(settings.pop("host_refresh_token", ""))

    members = [
        dict(r)
        for r in conn.execute(
            """
            SELECT u.email, wm.role, wm.is_host, u.name, u.picture, wm.last_seen_at
            FROM workspace_members wm
            JOIN users u ON wm.user_email = u.email
            WHERE wm.workspace_id = ?
            ORDER BY wm.is_host DESC, wm.id ASC
            """,
            (ws_id,),
        ).fetchall()
    ]
    categories = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM categories WHERE workspace_id = ? ORDER BY sort_order, id",
            (ws_id,),
        ).fetchall()
    ]
    items = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM budget_items WHERE workspace_id = ? ORDER BY sort_order, id",
            (ws_id,),
        ).fetchall()
    ]

    # 댓글 개수 집계
    comment_counts = dict(
        conn.execute(
            "SELECT item_id, COUNT(*) FROM item_comments WHERE workspace_id = ? GROUP BY item_id",
            (ws_id,),
        ).fetchall()
    )

    # 상대방이 수정/댓글 단 미확인 항목 판정 (빨간 점 표시용)
    my_last_seen = user["last_seen_at"]
    last_read_log_id = user.get("last_read_log_id") or 0
    unread_logs = conn.execute(
        """
        SELECT * FROM activity_logs
        WHERE workspace_id = ? AND actor_role != ? AND id > ?
        ORDER BY id DESC LIMIT 50
        """,
        (ws_id, user["role"], last_read_log_id),
    ).fetchall()
    unread_notif_count = conn.execute(
        """
        SELECT COUNT(*) FROM activity_logs
        WHERE workspace_id = ? AND actor_role != ? AND id > ?
        """,
        (ws_id, user["role"], last_read_log_id),
    ).fetchone()[0]
    unread_item_ids = {r["target_id"] for r in unread_logs if r["target_type"] == "ITEM" and r["target_id"]}
    unread_comment_item_ids = {
        r["item_id"]
        for r in conn.execute(
            "SELECT DISTINCT item_id FROM item_comments WHERE workspace_id = ? AND actor_role != ? AND created_at > ?",
            (ws_id, user["role"], my_last_seen),
        ).fetchall()
    }
    unread_chat_count = conn.execute(
        "SELECT COUNT(*) FROM chat_messages WHERE workspace_id = ? AND actor_role != ? AND created_at > ?",
        (ws_id, user["role"], my_last_seen),
    ).fetchone()[0]
    latest_chat_at = conn.execute(
        "SELECT COALESCE(MAX(created_at), '') FROM chat_messages WHERE workspace_id = ? AND actor_role != ?",
        (ws_id, user["role"]),
    ).fetchone()[0]

    for it in items:
        it["total_amount"] = it["deposit"] + it["interim"] + it["balance"]
        it["remaining_amount"] = it["total_amount"] - it["paid_amount"]
        it["comment_count"] = comment_counts.get(it["id"], 0)
        it["has_unread_comment"] = it["id"] in unread_comment_item_ids
        it["has_unread"] = (it["id"] in unread_item_ids) or it["has_unread_comment"]

    recent_logs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM activity_logs WHERE workspace_id = ? ORDER BY id DESC LIMIT 40",
            (ws_id,),
        ).fetchall()
    ]
    latest_log_id = conn.execute(
        "SELECT COALESCE(MAX(id), 0) FROM activity_logs WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    latest_chat_id = conn.execute(
        "SELECT COALESCE(MAX(id), 0) FROM chat_messages WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    latest_item_ts = conn.execute(
        "SELECT COALESCE(MAX(updated_at), '') FROM budget_items WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    conn.close()

    return {
        "needs_onboarding": False,
        "me": user,
        "settings": settings,
        "members": members,
        "categories": categories,
        "items": items,
        "unread_count": unread_notif_count,
        "unread_notif_count": unread_notif_count,
        "latest_log_id": latest_log_id,
        "unread_chat_count": unread_chat_count,
        "latest_chat_at": latest_chat_at,
        "recent_logs": recent_logs,
        "sync_state": {
            "latest_log_id": latest_log_id,
            "latest_chat_id": latest_chat_id,
            "latest_item_ts": latest_item_ts,
        },
    }


@app.get("/api/sync-state")
def get_sync_state(user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    latest_log_id = conn.execute(
        "SELECT COALESCE(MAX(id), 0) FROM activity_logs WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    latest_chat_id = conn.execute(
        "SELECT COALESCE(MAX(id), 0) FROM chat_messages WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    latest_item_ts = conn.execute(
        "SELECT COALESCE(MAX(updated_at), '') FROM budget_items WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    conn.close()
    return {
        "latest_log_id": latest_log_id,
        "latest_chat_id": latest_chat_id,
        "latest_item_ts": latest_item_ts,
    }


@app.post("/api/notifications/read")
def mark_notifications_read(
    req: NotificationReadRequest = Body(default_factory=NotificationReadRequest),
    user: dict = Depends(get_current_user),
):
    ws_id = user["workspace_id"]
    conn = get_conn()
    target_id = req.last_read_log_id
    if target_id is None:
        target_id = conn.execute(
            "SELECT COALESCE(MAX(id), 0) FROM activity_logs WHERE workspace_id = ?", (ws_id,)
        ).fetchone()[0]
    conn.execute(
        """
        UPDATE workspace_members
        SET last_read_log_id = MAX(COALESCE(last_read_log_id, 0), ?),
            last_seen_at = ?
        WHERE workspace_id = ? AND user_email = ?
        """,
        (target_id, utc_now(), ws_id, user["email"]),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "last_read_log_id": target_id}


@app.post("/api/notifications/read-all")
def mark_all_read(user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    max_log_id = conn.execute(
        "SELECT COALESCE(MAX(id), 0) FROM activity_logs WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    conn.execute(
        """
        UPDATE workspace_members
        SET last_seen_at = ?, last_read_log_id = MAX(COALESCE(last_read_log_id, 0), ?)
        WHERE workspace_id = ? AND user_email = ?
        """,
        (utc_now(), max_log_id, ws_id, user["email"]),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.post("/api/members/invite")
def invite_member(req: InviteRequest, user: dict = Depends(get_current_user)):
    if not user["is_host"]:
        raise HTTPException(status_code=403, detail="호스트만 멤버를 초대할 수 있습니다.")
    email = req.email.strip().lower()
    if req.role not in ("groom", "bride"):
        raise HTTPException(status_code=400, detail="역할은 groom 또는 bride여야 합니다.")

    ws_id = user["workspace_id"]
    now = utc_now()
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO users (email, workspace_id, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(email) DO UPDATE SET workspace_id = COALESCE(users.workspace_id, excluded.workspace_id)
        """,
        (email, ws_id, now),
    )
    conn.execute(
        """
        INSERT INTO workspace_members (workspace_id, user_email, role, is_host, joined_at)
        VALUES (?, ?, ?, 0, ?)
        ON CONFLICT(workspace_id, user_email) DO UPDATE SET role = excluded.role
        """,
        (ws_id, email, req.role, now),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.delete("/api/workspaces/members/{member_email}")
def remove_workspace_member(member_email: str, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    target_email = member_email.strip().lower()

    conn = get_conn()
    cur = conn.cursor()
    ws = cur.execute("SELECT owner_email FROM workspaces WHERE id = ?", (ws_id,)).fetchone()
    if not user["is_host"] and (not ws or ws["owner_email"] != user["email"]):
        conn.close()
        raise HTTPException(status_code=403, detail="호스트만 멤버를 내보낼 수 있습니다.")

    if target_email == user["email"]:
        conn.close()
        raise HTTPException(status_code=400, detail="호스트 본인은 내보낼 수 없습니다.")

    member = cur.execute(
        "SELECT 1 FROM workspace_members WHERE workspace_id = ? AND user_email = ?",
        (ws_id, target_email),
    ).fetchone()
    if not member:
        conn.close()
        raise HTTPException(status_code=404, detail="해당 멤버를 찾을 수 없습니다.")

    cur.execute("DELETE FROM workspace_members WHERE workspace_id = ? AND user_email = ?", (ws_id, target_email))
    cur.execute("DELETE FROM push_subscriptions WHERE workspace_id = ? AND user_email = ?", (ws_id, target_email))
    cur.execute("UPDATE users SET workspace_id = NULL WHERE email = ? AND workspace_id = ?", (target_email, ws_id))
    log_activity(cur, user, "DELETE", "MEMBER", None, target_email, f"멤버 [{target_email}] 내보내기")
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True}


@app.patch("/api/workspace")
def update_workspace_title(req: WorkspaceUpdate, user: dict = Depends(get_current_user)):
    new_title = req.title.strip()
    if not new_title:
        raise HTTPException(status_code=400, detail="가계부 제목을 입력하세요.")
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("UPDATE workspaces SET title = ? WHERE id = ?", (new_title, ws_id))
    log_activity(cur, user, "UPDATE", "SETTINGS", ws_id, "가계부 제목", f"가계부 제목을 '{new_title}'(으)로 변경했습니다.")
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True, "title": new_title}


@app.put("/api/settings")
def update_settings(req: SettingsUpdate, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        UPDATE workspaces
        SET wedding_date = ?, groom_label = ?, bride_label = ?, target_budget = ?
        WHERE id = ?
        """,
        (req.wedding_date, req.groom_label, req.bride_label, req.target_budget, ws_id),
    )
    log_activity(cur, user, "UPDATE", "SETTINGS", ws_id, "기본 설정", "예식일/목표예산 설정을 변경했습니다.")
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True}


@app.post("/api/categories")
def create_category(req: CategoryCreate, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    max_order = cur.execute(
        "SELECT COALESCE(MAX(sort_order), -1) FROM categories WHERE workspace_id = ?", (ws_id,)
    ).fetchone()[0]
    cur.execute(
        "INSERT INTO categories (workspace_id, name, sort_order) VALUES (?, ?, ?)",
        (ws_id, req.name.strip(), max_order + 1),
    )
    cat_id = cur.lastrowid
    log_activity(cur, user, "CREATE", "CATEGORY", cat_id, req.name, f"카테고리 [{req.name}] 추가")
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"id": cat_id}


@app.patch("/api/categories/{category_id}")
def update_category(category_id: int, req: CategoryCreate, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    new_name = req.name.strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="카테고리 이름을 입력하세요.")
    conn = get_conn()
    cur = conn.cursor()
    row = cur.execute(
        "SELECT name FROM categories WHERE id = ? AND workspace_id = ?",
        (category_id, ws_id),
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="카테고리를 찾을 수 없습니다.")
    old_name = row["name"]
    cur.execute("UPDATE categories SET name = ? WHERE id = ? AND workspace_id = ?", (new_name, category_id, ws_id))
    log_activity(cur, user, "UPDATE", "CATEGORY", category_id, new_name, f"카테고리 이름 변경: [{old_name}] → [{new_name}]")
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True, "name": new_name}


@app.delete("/api/categories/{category_id}")
def delete_category(category_id: int, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    row = cur.execute(
        "SELECT name FROM categories WHERE id = ? AND workspace_id = ?",
        (category_id, ws_id),
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="카테고리를 찾을 수 없습니다.")
    cur.execute("DELETE FROM budget_items WHERE category_id = ? AND workspace_id = ?", (category_id, ws_id))
    cur.execute("DELETE FROM categories WHERE id = ? AND workspace_id = ?", (category_id, ws_id))
    log_activity(cur, user, "DELETE", "CATEGORY", category_id, row["name"], f"카테고리 [{row['name']}] 및 하위 항목 삭제")
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True}


@app.post("/api/categories/reorder")
def reorder_categories(req: CategoryReorder, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    for idx, cat_id in enumerate(req.category_ids):
        cur.execute(
            "UPDATE categories SET sort_order = ? WHERE id = ? AND workspace_id = ?",
            (idx, cat_id, ws_id),
        )
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True}


@app.post("/api/categories/{category_id}/items")
def create_item(category_id: int, req: CategoryCreate, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    cat = cur.execute(
        "SELECT id FROM categories WHERE id = ? AND workspace_id = ?", (category_id, ws_id)
    ).fetchone()
    if not cat:
        conn.close()
        raise HTTPException(status_code=404, detail="카테고리를 찾을 수 없습니다.")
    now = utc_now()
    max_order = cur.execute(
        "SELECT COALESCE(MAX(sort_order), -1) FROM budget_items WHERE category_id = ? AND workspace_id = ?",
        (category_id, ws_id),
    ).fetchone()[0]
    cur.execute(
        """
        INSERT INTO budget_items (workspace_id, category_id, name, sort_order, updated_by, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (ws_id, category_id, req.name.strip() or "새 항목", max_order + 1, user["role"], now),
    )
    item_id = cur.lastrowid
    summary = f"새 항목 [{req.name}] 추가"
    log_activity(cur, user, "CREATE", "ITEM", item_id, req.name, summary)
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    background_tasks.add_task(send_push_to_others, ws_id, user["email"], "우리의 결혼 준비 가계부", summary, f"/?item_id={item_id}")
    return {"id": item_id, "updated_at": now}


@app.patch("/api/items/{item_id}")
def update_item(item_id: int, req: ItemUpdate, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    row = cur.execute(
        "SELECT * FROM budget_items WHERE id = ? AND workspace_id = ?",
        (item_id, ws_id),
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="항목을 찾을 수 없습니다.")

    current = dict(row)
    # 낙관적 잠금: 상대방이 먼저 수정했으면 409 Conflict 반환
    if current["updated_at"] != req.client_updated_at:
        conn.close()
        current["total_amount"] = current["deposit"] + current["interim"] + current["balance"]
        current["remaining_amount"] = current["total_amount"] - current["paid_amount"]
        raise HTTPException(
            status_code=409,
            detail={"message": "상대방이 방금 수정한 항목입니다.", "latest": current},
        )

    updates = req.model_dump(exclude={"client_updated_at"}, exclude_none=True)
    changed_fields = []
    for k, v in updates.items():
        if current.get(k) != v:
            label = FIELD_LABELS.get(k, k)
            old_str = format_field_value(k, current.get(k))
            new_str = format_field_value(k, v)
            changed_fields.append(f"{label}: {old_str} → {new_str}")

    now = utc_now()
    updates["updated_by"] = user["role"]
    updates["updated_at"] = now

    set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
    cur.execute(f"UPDATE budget_items SET {set_clause} WHERE id = ? AND workspace_id = ?", (*updates.values(), item_id, ws_id))

    summary = ""
    if changed_fields:
        summary = f"[{updates.get('name', current['name'])}] " + ", ".join(changed_fields[:3])
        log_activity(
            cur,
            user,
            "UPDATE",
            "ITEM",
            item_id,
            updates.get("name", current["name"]),
            summary,
        )

    conn.commit()
    updated_row = dict(cur.execute("SELECT * FROM budget_items WHERE id = ? AND workspace_id = ?", (item_id, ws_id)).fetchone())
    conn.close()
    mark_dirty(ws_id)
    if summary:
        background_tasks.add_task(send_push_to_others, ws_id, user["email"], "예산 항목 변경", summary, f"/?item_id={item_id}")

    updated_row["total_amount"] = updated_row["deposit"] + updated_row["interim"] + updated_row["balance"]
    updated_row["remaining_amount"] = updated_row["total_amount"] - updated_row["paid_amount"]
    return updated_row


@app.delete("/api/items/{item_id}")
def delete_item(item_id: int, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    conn = get_conn()
    cur = conn.cursor()
    row = cur.execute("SELECT name FROM budget_items WHERE id = ? AND workspace_id = ?", (item_id, ws_id)).fetchone()
    if row:
        cur.execute("DELETE FROM budget_items WHERE id = ? AND workspace_id = ?", (item_id, ws_id))
        summary = f"항목 [{row['name']}] 삭제"
        log_activity(cur, user, "DELETE", "ITEM", item_id, row["name"], summary)
        conn.commit()
        mark_dirty(ws_id)
        background_tasks.add_task(send_push_to_others, ws_id, user["email"], "예산 항목 삭제", summary, "/")
    conn.close()
    return {"ok": True}


@app.get("/api/items/{item_id}/comments")
def list_comments(item_id: int, user: dict = Depends(get_current_user)):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM item_comments WHERE item_id = ? AND workspace_id = ? ORDER BY id ASC",
        (item_id, user["workspace_id"]),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/items/{item_id}/comments")
def add_comment(item_id: int, req: CommentCreate, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="댓글 내용을 입력하세요.")
    conn = get_conn()
    cur = conn.cursor()
    item = cur.execute("SELECT name FROM budget_items WHERE id = ? AND workspace_id = ?", (item_id, ws_id)).fetchone()
    if not item:
        conn.close()
        raise HTTPException(status_code=404, detail="항목이 없습니다.")

    now = utc_now()
    cur.execute(
        """
        INSERT INTO item_comments (workspace_id, item_id, actor_role, actor_name, content, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (ws_id, item_id, user["role"], user.get("name") or user["email"], content, now),
    )
    comment_id = cur.lastrowid
    summary = f"[{item['name']}] 새 댓글: {content[:30]}"
    log_activity(cur, user, "COMMENT", "ITEM", item_id, item["name"], summary)
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    background_tasks.add_task(send_push_to_others, ws_id, user["email"], "새 항목 댓글", summary, f"/?item_id={item_id}&open=comments")
    return {"id": comment_id, "created_at": now}


@app.get("/api/chat")
def list_chat_messages(user: dict = Depends(get_current_user)):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM (SELECT * FROM chat_messages WHERE workspace_id = ? ORDER BY id DESC LIMIT 100) ORDER BY id ASC",
        (user["workspace_id"],),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/chat")
def add_chat_message(req: CommentCreate, background_tasks: BackgroundTasks, user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    content = req.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="메시지 내용을 입력하세요.")
    conn = get_conn()
    cur = conn.cursor()
    now = utc_now()
    cur.execute(
        """
        INSERT INTO chat_messages (workspace_id, actor_email, actor_role, content, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (ws_id, user["email"], user["role"], content, now),
    )
    msg_id = cur.lastrowid
    summary = f"전체 채팅 메시지 등록: {content[:30]}"
    log_activity(cur, user, "CHAT", "CHAT", msg_id, "전체 채팅", summary)
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    sender_name = user.get("name") or user["email"]
    background_tasks.add_task(send_push_to_others, ws_id, user["email"], f"{sender_name}님의 채팅", content[:60], "/?chat=1")
    return {"id": msg_id, "created_at": now}


@app.get("/api/push/vapid-public-key")
def get_vapid_public_key(user: dict = Depends(get_current_user)):
    pub_key, _ = get_vapid_keys()
    return {"publicKey": pub_key}


@app.post("/api/push/subscribe")
def subscribe_push(req: PushSubscribeRequest, user: dict = Depends(get_current_user)):
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO push_subscriptions (workspace_id, user_email, actor_role, endpoint, p256dh, auth, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(endpoint) DO UPDATE SET
            workspace_id = excluded.workspace_id,
            user_email = excluded.user_email,
            actor_role = excluded.actor_role,
            p256dh = excluded.p256dh,
            auth = excluded.auth
        """,
        (user["workspace_id"], user["email"], user["role"], req.endpoint, req.keys.p256dh, req.keys.auth, utc_now()),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.delete("/api/push/subscribe")
def unsubscribe_push(req: PushUnsubscribeRequest, user: dict = Depends(get_current_user)):
    conn = get_conn()
    conn.execute(
        "DELETE FROM push_subscriptions WHERE endpoint = ? AND user_email = ? AND workspace_id = ?",
        (req.endpoint, user["email"], user["workspace_id"]),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.post("/api/backup/now")
async def trigger_backup_now(user: dict = Depends(get_current_user)):
    ok = await asyncio.to_thread(run_backup_sync, user["workspace_id"], False)
    if not ok:
        raise HTTPException(status_code=400, detail="호스트 Google Drive가 아직 연결되지 않았습니다.")
    return {"ok": True}


@app.get("/api/export/excel")
def export_excel(user: dict = Depends(get_current_user)):
    xlsx_bytes = generate_budget_excel(user["workspace_id"])
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''%EA%B2%B0%ED%98%BC%EC%98%88%EC%82%B0%ED%91%9C.xlsx"},
    )


@app.post("/api/import/excel")
async def import_excel(file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    ws_id = user["workspace_id"]
    if not file.filename or not file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail=".xlsx 파일만 업로드할 수 있습니다.")
    file_bytes = await file.read()
    try:
        cat_count, item_count = import_budget_excel(file_bytes, user["role"], ws_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        raise HTTPException(status_code=400, detail="엑셀 파일을 읽는 중 오류가 발생했습니다.")

    conn = get_conn()
    cur = conn.cursor()
    log_activity(
        cur,
        user,
        "IMPORT",
        "EXCEL",
        None,
        file.filename,
        f"엑셀 가져오기 완료 (카테고리 {cat_count}개, 항목 {item_count}개)",
    )
    conn.commit()
    conn.close()
    mark_dirty(ws_id)
    return {"ok": True, "categories": cat_count, "items": item_count}


app.mount("/", StaticFiles(directory="static", html=True), name="static")