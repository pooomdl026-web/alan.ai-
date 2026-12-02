import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid

import psycopg
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

SESSION_COOKIE = "alan_session"
SESSION_MAX_AGE = 7 * 24 * 60 * 60
USERNAME_RE = re.compile(r"^[0-9A-Za-z_\u0600-\u06FF\u0660-\u0669]{3,20}$")

_password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


class AuthError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _env(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise AuthError(503, "الخدمة غير مهيأة حالياً؛ حاول لاحقاً.")
    return value


def connect():
    return psycopg.connect(_env("DATABASE_URL"), autocommit=True)


def validate_username(value):
    username = " ".join(str(value or "").split())
    if not USERNAME_RE.fullmatch(username):
        raise AuthError(
            400,
            "اسم المستخدم يجب أن يكون من 3 إلى 20 حرفاً، حروفاً أو أرقاماً أو شرطة سفلية.",
        )
    return username


def validate_password(value):
    password = str(value or "")
    if len(password) < 8 or len(password) > 128:
        raise AuthError(400, "كلمة المرور يجب أن تكون 8 أحرف على الأقل وأقل من 128 حرفاً.")
    return password


def hash_password(password):
    return _password_hasher.hash(password)


def verify_password(stored, password):
    try:
        return _password_hasher.verify(str(stored or ""), str(password or ""))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_recovery_code():
    return secrets.token_urlsafe(18)


def hash_recovery(code):
    return hashlib.sha256(str(code or "").encode("utf-8")).hexdigest()


def _b64encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64decode(text):
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def create_session(user_id):
    payload = {
        "uid": str(user_id),
        "exp": int(time.time()) + SESSION_MAX_AGE,
    }
    body = _b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    )
    signature = _b64encode(
        hmac.new(
            _env("SESSION_SECRET").encode("utf-8"),
            body.encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    return f"{body}.{signature}"


def verify_session(token):
    if not token or not isinstance(token, str) or "." not in token:
        return None
    body, signature = token.split(".", 1)
    expected = _b64encode(
        hmac.new(
            _env("SESSION_SECRET").encode("utf-8"),
            body.encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(_b64decode(body).decode("utf-8"))
        user_id = str(payload.get("uid") or "")
        expires = int(payload.get("exp") or 0)
    except Exception:
        return None
    if not user_id or expires <= int(time.time()):
        return None
    return user_id


def current_user_id(request):
    user_id = verify_session(request.cookies.get(SESSION_COOKIE, ""))
    if not user_id:
        raise AuthError(401, "يرجى تسجيل الدخول للمتابعة.")
    return user_id


def session_response(response, token):
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


def clear_session(response):
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


class RateLimiter:
    def __init__(self, max_attempts=5, lockout_seconds=900):
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds
        self._state = {}
        self._lock = threading.Lock()

    def _keys(self, ip, username=None):
        keys = [("ip", str(ip or "unknown"))]
        if username:
            keys.append(("user", " ".join(str(username).split()).casefold()))
        return keys

    def check(self, ip, username=None):
        now = time.time()
        with self._lock:
            for key, (_, until) in list(self._state.items()):
                if until <= now:
                    self._state.pop(key, None)
            for key in self._keys(ip, username):
                until = self._state.get(key, (0, 0))[1]
                if until > now:
                    raise AuthError(429, "محاولات كثيرة؛ حاول مرة أخرى بعد قليل.")

    def fail(self, ip, username=None):
        now = time.time()
        with self._lock:
            for key in self._keys(ip, username):
                count, until = self._state.get(key, (0, 0))
                if until <= now:
                    count = 0
                count += 1
                self._state[key] = (
                    count,
                    now + self.lockout_seconds if count >= self.max_attempts else 0,
                )

    def success(self, ip, username=None):
        with self._lock:
            for key in self._keys(ip, username):
                self._state.pop(key, None)


rate_limiter = RateLimiter()


def _client_ip(request):
    forwarded = str(request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    return forwarded or str(request.client.host if request.client else "unknown")


def signup(username, password, accept_terms):
    if not accept_terms:
        raise AuthError(400, "يجب الموافقة على الشروط وسياسة الخصوصية.")
    username = validate_username(username)
    password = validate_password(password)
    user_id = str(uuid.uuid4())
    code = new_recovery_code()
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (id, username, password_hash, recovery_hash) "
                "VALUES (%s, %s, %s, %s)",
                (user_id, username, hash_password(password), hash_recovery(code)),
            )
    except psycopg.errors.UniqueViolation:
        raise AuthError(409, "اسم المستخدم مستخدم بالفعل.")
    return user_id, code


def login(username, password, request):
    ip = _client_ip(request)
    rate_limiter.check(ip, username)
    name = " ".join(str(username or "").split()).casefold()
    row = None
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, password_hash FROM users WHERE lower(username) = %s",
            (name,),
        )
        row = cur.fetchone()
    if not row or not verify_password(row[1], password):
        rate_limiter.fail(ip, username)
        raise AuthError(401, "بيانات الدخول غير صحيحة.")
    rate_limiter.success(ip, username)
    return str(row[0])


def recover(username, code, new_password, request):
    ip = _client_ip(request)
    rate_limiter.check(ip, username)
    name = " ".join(str(username or "").split()).casefold()
    password = validate_password(new_password)
    new_code = new_recovery_code()
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, recovery_hash FROM users WHERE lower(username) = %s",
            (name,),
        )
        row = cur.fetchone()
        if not row or not hmac.compare_digest(str(row[1] or ""), hash_recovery(code)):
            rate_limiter.fail(ip, username)
            raise AuthError(400, "بيانات الاسترداد غير صحيحة.")
        cur.execute(
            "UPDATE users SET password_hash = %s, recovery_hash = %s WHERE id = %s",
            (hash_password(password), hash_recovery(new_code), str(row[0])),
        )
    rate_limiter.success(ip, username)
    return new_code


def username_for(user_id):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT username FROM users WHERE id = %s", (str(user_id),))
        row = cur.fetchone()
    return str(row[0]) if row else ""


def delete_account(user_id):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM users WHERE id = %s", (str(user_id),))


def _valid_uuid(value):
    try:
        return str(uuid.UUID(str(value or "")))
    except (ValueError, TypeError, AttributeError):
        raise AuthError(404, "غير موجود.")


def list_conversations(user_id):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id, title, updated_at FROM conversations "
            "WHERE user_id = %s ORDER BY updated_at DESC LIMIT 100",
            (str(user_id),),
        )
        rows = cur.fetchall()
    return [
        {
            "id": str(row[0]),
            "title": str(row[1] or "محادثة جديدة"),
            "updated_at": row[2].isoformat() if row[2] else None,
        }
        for row in rows
    ]


def create_conversation(user_id, title="محادثة جديدة"):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO conversations (user_id, title) VALUES (%s, %s) RETURNING id",
            (str(user_id), str(title)[:120]),
        )
        row = cur.fetchone()
    return str(row[0])


def get_conversation(user_id, conversation_id):
    cid = _valid_uuid(conversation_id)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM conversations WHERE id = %s AND user_id = %s",
            (cid, str(user_id)),
        )
        row = cur.fetchone()
    if not row:
        raise AuthError(404, "غير موجود.")
    return cid


def delete_conversation(user_id, conversation_id):
    cid = _valid_uuid(conversation_id)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM conversations WHERE id = %s AND user_id = %s",
            (cid, str(user_id)),
        )
        if not cur.rowcount:
            raise AuthError(404, "غير موجود.")


def save_message(user_id, conversation_id, role, content):
    cid = _valid_uuid(conversation_id)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO messages (conversation_id, user_id, role, content) "
            "VALUES (%s, %s, %s, %s)",
            (cid, str(user_id), role, str(content)[:16000]),
        )
        cur.execute(
            "UPDATE conversations SET updated_at = now() WHERE id = %s AND user_id = %s",
            (cid, str(user_id)),
        )


def list_messages(user_id, conversation_id):
    cid = _valid_uuid(conversation_id)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT role, content FROM messages "
            "WHERE conversation_id = %s AND user_id = %s ORDER BY created_at, id",
            (cid, str(user_id)),
        )
        rows = cur.fetchall()
    return [{"role": str(row[0]), "content": str(row[1] or "")} for row in rows]
