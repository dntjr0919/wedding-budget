import os
from urllib.parse import urlencode
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from itsdangerous import URLSafeTimedSerializer, BadSignature

from .database import get_conn, utc_now

router = APIRouter(prefix="/auth", tags=["auth"])

CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "")
SECRET_KEY = os.getenv("SESSION_SECRET_KEY", "dev-secret-key")
serializer = URLSafeTimedSerializer(SECRET_KEY)

COOKIE_NAME = "wb_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 90  # 90일 유지
ALLOWED_HOSTS = {
    "wedding-budget.kro.kr",
    "wedding-budget-yws.vercel.app",
    "localhost:8000",
    "127.0.0.1:8000",
}


def resolve_redirect_uri(request: Request) -> str:
    raw_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip().lower()
    host_no_port = raw_host.split(":")[0]
    if raw_host in ALLOWED_HOSTS or host_no_port in ALLOWED_HOSTS:
        is_local = host_no_port in ("localhost", "127.0.0.1")
        scheme = "http" if is_local else "https"
        return f"{scheme}://{raw_host}/auth/callback"
    return REDIRECT_URI


@router.get("/login")
def google_login(request: Request):
    """
    기본 프로필/이메일 스코프(openid email profile)만 요청해 경고 없이 로그인
    """
    scopes = ["openid", "email", "profile"]
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": resolve_redirect_uri(request),
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": "login",
    }
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}")


@router.get("/connect-drive")
def connect_drive(request: Request):
    """
    호스트 전용 Google Drive 백업 권한(drive.file) 및 offline refresh_token 추가 승인
    """
    user = get_current_user(request)
    if not user["is_host"]:
        raise HTTPException(status_code=403, detail="호스트만 Google Drive 백업을 연결할 수 있습니다.")

    scopes = ["openid", "email", "profile", "https://www.googleapis.com/auth/drive.file"]
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": resolve_redirect_uri(request),
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": "connect-drive",
        "access_type": "offline",
        "prompt": "consent",
        "login_hint": user["email"],
    }
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}")


@router.get("/callback")
async def google_callback(request: Request, code: str, state: str = "member"):
    redirect_uri = resolve_redirect_uri(request)
    async with httpx.AsyncClient() as client:
        token_res = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": CLIENT_ID,
                "client_secret": CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if token_res.status_code != 200:
            raise HTTPException(status_code=400, detail="Google 토큰 교환 실패")
        tokens = token_res.json()

        userinfo_res = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        profile = userinfo_res.json()

    email = profile.get("email", "").strip().lower()
    name = profile.get("name", email.split("@")[0])
    picture = profile.get("picture", "")

    conn = get_conn()
    cur = conn.cursor()
    now = utc_now()

    cur.execute(
        """
        INSERT INTO users (email, name, picture, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(email) DO UPDATE SET
            name = excluded.name,
            picture = excluded.picture
        """,
        (email, name, picture, now),
    )

    # 호스트가 Drive 권한 포함해 로그인한 경우 해당 소유 워크스페이스에 refresh_token 저장
    if tokens.get("refresh_token"):
        cur.execute(
            "UPDATE workspaces SET host_refresh_token = ? WHERE owner_email = ?",
            (tokens["refresh_token"], email),
        )

    conn.commit()
    conn.close()

    session_token = serializer.dumps({"email": email})
    resp = RedirectResponse("/")
    resp.set_cookie(
        key=COOKIE_NAME,
        value=session_token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=redirect_uri.startswith("https://"),
        samesite="lax",
    )
    return resp


@router.api_route("/logout", methods=["GET", "POST"])
def logout():
    resp = RedirectResponse(url="/", status_code=302)
    resp.delete_cookie(COOKIE_NAME)
    return resp


def get_current_session_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")
    try:
        data = serializer.loads(token, max_age=SESSION_MAX_AGE)
    except BadSignature:
        raise HTTPException(status_code=401, detail="세션이 만료되었습니다.")

    email = data.get("email", "").strip().lower()
    if not email:
        raise HTTPException(status_code=401, detail="세션이 유효하지 않습니다.")

    conn = get_conn()
    user_row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if not user_row:
        conn.close()
        raise HTTPException(status_code=401, detail="사용자 정보를 찾을 수 없습니다.")

    member_row = None
    if user_row["workspace_id"]:
        member_row = conn.execute(
            "SELECT * FROM workspace_members WHERE workspace_id = ? AND user_email = ?",
            (user_row["workspace_id"], email),
        ).fetchone()
    if not member_row:
        member_row = conn.execute(
            "SELECT * FROM workspace_members WHERE user_email = ? ORDER BY id ASC LIMIT 1",
            (email,),
        ).fetchone()
        if member_row:
            conn.execute(
                "UPDATE users SET workspace_id = ? WHERE email = ?",
                (member_row["workspace_id"], email),
            )
            conn.commit()
    conn.close()

    return {
        "email": user_row["email"],
        "name": user_row["name"] or email.split("@")[0],
        "picture": user_row["picture"] or "",
        "workspace_id": member_row["workspace_id"] if member_row else None,
        "role": member_row["role"] if member_row else None,
        "is_host": bool(member_row["is_host"]) if member_row else False,
        "last_seen_at": member_row["last_seen_at"] if member_row else "1970-01-01T00:00:00+00:00",
        "last_read_log_id": (member_row["last_read_log_id"] or 0) if member_row else 0,
    }


def get_current_user(request: Request) -> dict:
    user = get_current_session_user(request)
    if not user["workspace_id"]:
        raise HTTPException(status_code=403, detail="워크스페이스 설정이 필요합니다.")
    return user