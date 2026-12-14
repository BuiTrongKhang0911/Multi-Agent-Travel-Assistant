"""Private account data for the mobile API. Bearer and recovery tokens are opaque."""

from __future__ import annotations

from datetime import datetime, timezone
from email.message import EmailMessage
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import ssl
import time
from uuid import uuid4

from psycopg.types.json import Jsonb
from sqlalchemy.exc import IntegrityError

from ..services.poi_payload import mobile_plan


class AccountError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


def _new_id():
    return str(uuid4())


def _digest(token):
    return hashlib.sha256(token.encode("utf-8")).digest()


def _password_hash(password, salt):
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2
    )


def _password(value, *, new=False):
    minimum = 8 if new else 1
    if not isinstance(value, str) or not minimum <= len(value) <= 256:
        raise AccountError(400, "Mật khẩu cần từ 8 đến 256 ký tự." if new else "Vui lòng nhập mật khẩu.")
    return value


def _email(value):
    if not isinstance(value, str):
        raise AccountError(400, "Email chưa hợp lệ.")
    value = value.strip().lower()
    if len(value) > 254 or not re.fullmatch(r"[^\s@<>\x00-\x1f]+@[^\s@<>\x00-\x1f]+\.[^\s@<>\x00-\x1f]+", value):
        raise AccountError(400, "Email chưa hợp lệ.")
    return value


def _text(value, limit, message):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= limit:
        raise AccountError(400, message)
    return value.strip()


def _trip_payload(plan):
    if not isinstance(plan, dict) or not plan:
        raise AccountError(400, "Lịch cần có nội dung.")
    payload = json.dumps(plan, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(payload.encode("utf-8")) > 1024 * 1024:
        raise AccountError(413, "Lịch quá lớn.")
    return Jsonb(plan)


def _user(row):
    return {"id": row["id"], "email": row["email"]}


def _configured_mailer():
    host = os.environ.get("TRAVEL_SMTP_HOST")
    sender = os.environ.get("TRAVEL_SMTP_FROM")
    outbox = os.environ.get("TRAVEL_RESET_OUTBOX")
    if host and sender:
        def send(email, token):
            message = EmailMessage()
            message["From"] = sender
            message["To"] = email
            message["Subject"] = "Mã đặt lại mật khẩu Travel Assistant"
            message.set_content(f"Mã đặt lại mật khẩu của bạn có hiệu lực trong 15 phút.\n\n{token}\n")
            context = ssl.create_default_context()
            mode = os.environ.get("TRAVEL_SMTP_MODE", "starttls").lower()
            if mode not in {"ssl", "starttls"}:
                raise ValueError("TRAVEL_SMTP_MODE must be ssl or starttls")
            port = int(os.environ.get("TRAVEL_SMTP_PORT", "465" if mode == "ssl" else "587"))
            client = (smtplib.SMTP_SSL(host, port, timeout=8, context=context)
                      if mode == "ssl" else smtplib.SMTP(host, port, timeout=8))
            with client:
                if mode == "starttls":
                    client.starttls(context=context)
                if username := os.environ.get("TRAVEL_SMTP_USER"):
                    client.login(username, os.environ["TRAVEL_SMTP_PASSWORD"])
                client.send_message(message)
        return send
    if outbox:
        def deliver_to_dev_outbox(email, token):
            path = Path(outbox).expanduser()
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            filename = path / f"{_new_id()}.txt"
            fd = os.open(filename, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(f"To: {email}\nMã đặt lại mật khẩu (15 phút)\n{token}\n")
        return deliver_to_dev_outbox
    return None


class AccountStore:
    def __init__(self, engine, reset_mailer=None):
        self.engine = engine
        self.reset_mailer = reset_mailer if reset_mailer is not None else _configured_mailer()

    def connection(self):
        return self.engine.begin()

    def limit_attempts(self, kind, email, limit, seconds):
        now = int(time.time())
        subject = _digest(email)
        with self.connection() as db:
            db.exec_driver_sql("DELETE FROM account_attempts WHERE until <= %s", (now,))
            attempt = db.exec_driver_sql("""INSERT INTO account_attempts VALUES (%s, %s, 1, %s)
                ON CONFLICT(kind, subject) DO UPDATE SET attempts=account_attempts.attempts+1
                WHERE account_attempts.attempts < %s RETURNING attempts""",
                (kind, subject, now + seconds, limit)).first()
            if not attempt:
                raise AccountError(429, "Có quá nhiều lượt thử. Vui lòng thử lại sau.")

    @staticmethod
    def _new_session(db, owner):
        now = int(time.time())
        token = secrets.token_urlsafe(32)
        db.exec_driver_sql("DELETE FROM account_sessions WHERE expires <= %s", (now,))
        db.exec_driver_sql("INSERT INTO account_sessions VALUES (%s,%s,%s)", (_digest(token), owner, now + 30 * 86400))
        return token

    def register(self, body):
        email = _email(body.get("email"))
        password = _password(body.get("password"), new=True)
        salt = secrets.token_bytes(16)
        digest = _password_hash(password, salt)
        identity = _new_id()
        with self.connection() as db:
            try:
                db.exec_driver_sql("INSERT INTO account_users (id,email,salt,password_hash) VALUES (%s,%s,%s,%s)",
                           (identity, email, salt, digest))
            except IntegrityError:
                raise AccountError(409, "Địa chỉ email này đã có tài khoản.") from None
            return {"token": self._new_session(db, identity),
                    "user": {"id": identity, "email": email}}

    def login(self, body):
        email = _email(body.get("email"))
        password = _password(body.get("password"))
        self.limit_attempts("login", email, limit=10, seconds=300)
        with self.connection() as db:
            row = db.exec_driver_sql("SELECT * FROM account_users WHERE email=%s", (email,)).mappings().first()
        digest = _password_hash(password, row["salt"] if row else b"missing-account!")
        if row is None or not hmac.compare_digest(digest, row["password_hash"]):
            raise AccountError(401, "Email hoặc mật khẩu chưa đúng.")
        with self.connection() as db:
            # A concurrent reset must invalidate this attempt, including after the slow hash.
            fresh = db.exec_driver_sql("SELECT * FROM account_users WHERE id=%s AND password_hash=%s FOR UPDATE", (row["id"], digest)).mappings().first()
            if not fresh:
                raise AccountError(401, "Vui lòng đăng nhập lại.")
            db.exec_driver_sql("DELETE FROM account_attempts WHERE kind='login' AND subject=%s", (_digest(email),))
            return {"token": self._new_session(db, row["id"]), "user": _user(fresh)}

    def _authenticated(self, db, token):
        if not isinstance(token, str) or not 1 <= len(token) <= 256:
            raise AccountError(401, "Vui lòng đăng nhập.")
        row = db.exec_driver_sql("""SELECT u.id,u.email FROM account_users u JOIN account_sessions s ON s.owner=u.id
                            WHERE s.digest=%s AND s.expires>%s""", (_digest(token), int(time.time()))).mappings().first()
        if not row:
            raise AccountError(401, "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.")
        return row

    def user_for_token(self, token):
        with self.connection() as db:
            return _user(self._authenticated(db, token))

    def forgot(self, body):
        email = _email(body.get("email"))
        if self.reset_mailer is None:
            raise AccountError(503, "Máy chủ chưa cấu hình gửi mã đặt lại mật khẩu.")
        self.limit_attempts("reset", email, limit=3, seconds=600)
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connection() as db:
            db.exec_driver_sql("DELETE FROM account_resets WHERE expires <= %s", (now,))
            row = db.exec_driver_sql("SELECT id FROM account_users WHERE email=%s", (email,)).mappings().first()
            if row:
                db.exec_driver_sql("INSERT INTO account_resets VALUES (%s,%s,%s)", (_digest(token), row["id"], now + 900))
        if row:
            try:
                self.reset_mailer(email, token)
            except Exception:
                with self.connection() as db:
                    db.exec_driver_sql("DELETE FROM account_resets WHERE digest=%s", (_digest(token),))
                raise AccountError(503, "Máy chủ chưa gửi được email. Vui lòng thử lại sau.") from None
        return {"message": "Nếu email có tài khoản, bạn sẽ nhận được mã có hiệu lực trong 15 phút."}

    def reset(self, body):
        token = _text(body.get("token"), 256, "Vui lòng nhập mã đặt lại mật khẩu.")
        password = _password(body.get("password"), new=True)
        old = _digest(token)
        invalid = "Mã đặt lại mật khẩu đã hết hạn hoặc chưa đúng."
        with self.connection() as db:
            exists = db.exec_driver_sql("SELECT 1 FROM account_resets WHERE digest=%s AND expires>%s",
                                (old, int(time.time()))).mappings().first()
        if not exists:
            raise AccountError(400, invalid)
        salt = secrets.token_bytes(16)
        digest = _password_hash(password, salt)
        with self.connection() as db:
            row = db.exec_driver_sql("SELECT u.id AS owner FROM account_users u JOIN account_resets r ON r.owner=u.id WHERE r.digest=%s AND r.expires>%s FOR UPDATE OF u",
                             (old, int(time.time()))).mappings().first()
            if not row:
                raise AccountError(400, invalid)
            owner = row["owner"]
            if not db.exec_driver_sql("DELETE FROM account_resets WHERE digest=%s AND expires>%s", (old, int(time.time()))).rowcount:
                raise AccountError(400, invalid)
            db.exec_driver_sql("UPDATE account_users SET salt=%s,password_hash=%s WHERE id=%s", (salt, digest, owner))
            db.exec_driver_sql("DELETE FROM account_sessions WHERE owner=%s", (owner,))
            db.exec_driver_sql("DELETE FROM account_resets WHERE owner=%s", (owner,))
            email = db.exec_driver_sql("SELECT email FROM account_users WHERE id=%s", (owner,)).scalar_one()
            db.exec_driver_sql("DELETE FROM account_attempts WHERE kind='login' AND subject=%s", (_digest(email),))
        return {"message": "Đã đổi mật khẩu. Bạn có thể đăng nhập lại."}

    def private_request(self, method, path, body, token):
        with self.connection() as db:
            user = self._authenticated(db, token)
            owner = user["id"]
            if method != "GET":
                db.exec_driver_sql("SELECT id FROM account_users WHERE id=%s FOR UPDATE", (owner,))
                self._authenticated(db, token)
            if method == "POST" and path == "/auth/logout":
                db.exec_driver_sql("DELETE FROM account_sessions WHERE digest=%s", (_digest(token),))
                return 200, {"message": "Đã đăng xuất."}
            if method == "GET" and path == "/me":
                return 200, {"user": _user(user)}
            if path == "/trips" and method == "GET":
                rows = db.exec_driver_sql("""SELECT id,title,created_at,source_key FROM account_trips WHERE owner=%s
                                     ORDER BY created_at DESC,id""", (owner,)).mappings()
                return 200, {"trips": [dict(row) for row in rows]}
            if path == "/trips" and method == "POST":
                title = _text(body.get("title"), 180, "Tên lịch cần từ 1 đến 180 ký tự.")
                plan = mobile_plan(body.get("plan"))
                payload = _trip_payload(plan)
                source_key = body.get("source_key")
                if source_key is not None:
                    if not isinstance(source_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", source_key):
                        raise AccountError(400, "Mã nguồn của lịch chưa hợp lệ.")
                    existing = db.exec_driver_sql("""SELECT id,title,plan,created_at,source_key FROM account_trips
                                              WHERE owner=%s AND source_key=%s""", (owner, source_key)).mappings().first()
                    if existing:
                        return 200, {"trip": {**dict(existing), "plan": mobile_plan(existing["plan"])}}
                trip_id = _new_id()
                created = datetime.now(timezone.utc).isoformat()
                db.exec_driver_sql("INSERT INTO account_trips(id,owner,title,plan,created_at,source_key) VALUES (%s,%s,%s,%s,%s,%s)",
                           (trip_id, owner, title, payload, created, source_key))
                return 201, {"trip": {"id": trip_id, "title": title, "plan": plan, "created_at": created,
                                       "source_key": source_key}}
            if path.startswith("/trips/") and method in {"GET", "DELETE", "PATCH"}:
                trip_id = path[len("/trips/"):]
                row = db.exec_driver_sql("SELECT id,title,plan,created_at,source_key FROM account_trips WHERE owner=%s AND id=%s",
                                 (owner, trip_id)).mappings().first()
                if not row:
                    raise AccountError(404, "Chưa tìm thấy lịch này.")
                if method == "DELETE":
                    db.exec_driver_sql("DELETE FROM account_trips WHERE owner=%s AND id=%s", (owner,trip_id))
                    return 200, {"message": "Đã xóa lịch."}
                if method == "PATCH":
                    plan = mobile_plan(body.get("plan"))
                    payload = _trip_payload(plan)
                    db.exec_driver_sql("UPDATE account_trips SET plan=%s WHERE owner=%s AND id=%s", (payload, owner, trip_id))
                    return 200, {"trip": {**dict(row), "plan": plan}}
                return 200, {"trip": {**dict(row), "plan": mobile_plan(row["plan"])}}
            raise AccountError(405, "Thao tác chưa được hỗ trợ.")
