"""Account-owned transcripts stored alongside saved trips."""

from datetime import datetime, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from .accounts import AccountError
from ..services.poi_payload import mobile_plan, mobile_poi

LIMIT = 10
PENDING = ("queued", "running")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _load_job(payload):
    job = dict(payload)
    job.pop("preferences_considered", None)
    job.pop("suggested_preference", None)
    for task in job.get("tasks") or ():
        for field in ("places", "choices"):
            if field in task:
                task[field] = [mobile_poi(p) for p in task[field]]
        if task.get("plan"):
            task["plan"] = mobile_plan(task["plan"])
    return job


class ConversationStore:
    def __init__(self, accounts):
        self.accounts = accounts

    @staticmethod
    def _lock_owner(db, owner):
        # Serialize changes to the same user's chat limit and current turn.
        db.exec_driver_sql("SELECT id FROM account_users WHERE id=%s FOR UPDATE", (owner,))

    @staticmethod
    def _row(db, owner, conversation_id):
        row = db.exec_driver_sql("""SELECT id, title, created_at, updated_at FROM chat_conversations
                            WHERE owner=%s AND id=%s""", (owner, conversation_id)).fetchone()
        if row is None:
            raise AccountError(404, "Không tìm thấy cuộc chat đã lưu.")
        return dict(row._mapping)

    @staticmethod
    def _turns(db, conversation_id, recent=None):
        if recent is None:
            rows = db.exec_driver_sql("SELECT payload FROM chat_turns WHERE conversation_id=%s ORDER BY sequence",
                              (conversation_id,)).fetchall()
        else:
            rows = db.exec_driver_sql("""SELECT payload FROM chat_turns WHERE conversation_id=%s
                                 ORDER BY sequence DESC LIMIT %s""", (conversation_id, recent)).fetchall()[::-1]
        return [_load_job(row[0]) for row in rows]

    @staticmethod
    def _insert(db, conversation_id, job):
        payload = Jsonb({**job, "conversation_id": conversation_id})
        db.exec_driver_sql("INSERT INTO chat_turns(job_id, conversation_id, status, payload) VALUES (%s,%s,%s,%s)",
                   (job["id"], conversation_id, job["status"], payload))

    def list(self, owner):
        with self.accounts.connection() as db:
            rows = db.exec_driver_sql("""SELECT id, title, created_at, updated_at FROM chat_conversations
                                 WHERE owner=%s ORDER BY updated_at DESC, id""", (owner,))
            return [dict(row) for row in rows.mappings()]

    def read(self, owner, conversation_id, recent=None):
        with self.accounts.connection() as db:
            db.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            row = self._row(db, owner, conversation_id)
            return {**row, "turns": self._turns(db, conversation_id, recent)}

    def context_turns(self, owner, conversation_id):
        """Avoid transferring every old map, answer and itinerary on each new request."""
        with self.accounts.connection() as db:
            self._row(db, owner, conversation_id)
            rows = db.exec_driver_sql("""
                SELECT CASE WHEN payload->'_memory'->'records' IS NOT NULL
                                 AND status NOT IN ('queued', 'running')
                                 AND sequence < (SELECT max(sequence) FROM chat_turns
                                     WHERE conversation_id=%s AND status!='failed')
                            THEN jsonb_build_object('id',job_id,'query',payload->'query',
                                     'status',status,'_memory',payload->'_memory')
                            ELSE payload END
                FROM chat_turns WHERE conversation_id=%s ORDER BY sequence
                """, (conversation_id, conversation_id))
            return [_load_job(row[0]) for row in rows]

    def find_turn(self, owner, job_id):
        with self.accounts.connection() as db:
            row = db.exec_driver_sql("""SELECT t.payload FROM chat_turns t JOIN chat_conversations c ON c.id=t.conversation_id
                                WHERE c.owner=%s AND t.job_id=%s""", (owner, job_id)).fetchone()
            return _load_job(row[0]) if row else None

    def save(self, owner, turns):
        with self.accounts.connection() as db:
            self._lock_owner(db, owner)
            existing = None
            for index in range(len(turns) - 1, -1, -1):
                existing = db.exec_driver_sql("""SELECT c.id FROM chat_turns t JOIN chat_conversations c ON c.id=t.conversation_id
                                         WHERE c.owner=%s AND t.job_id=%s""", (owner, turns[index]["id"])).fetchone()
                if existing:
                    break
            if existing:
                conversation_id = existing[0]
                if index < len(turns) - 1:
                    if self._turns(db, conversation_id, 1)[0]["id"] != turns[index]["id"]:
                        raise AccountError(409, "Cuộc chat đã có lượt mới. Hãy mở lại từ Lịch sử chat.")
                    for job in turns[index + 1:]:
                        self._insert(db, conversation_id, job)
                    db.exec_driver_sql("UPDATE chat_conversations SET updated_at=%s WHERE id=%s", (_now(), conversation_id))
            else:
                count = db.exec_driver_sql("SELECT count(*) FROM chat_conversations WHERE owner=%s", (owner,)).fetchone()[0]
                if count >= LIMIT:
                    raise AccountError(409, f"Bạn đã lưu {LIMIT} cuộc chat. Hãy xóa một cuộc trong Lịch sử chat để lưu thêm.")
                conversation_id = uuid4().hex
                title = " ".join(turns[0]["query"].split())
                if len(title) > 72:
                    title = title[:71].rstrip() + "…"
                now = _now()
                db.exec_driver_sql("INSERT INTO chat_conversations VALUES (%s,%s,%s,%s,%s)", (conversation_id, owner, title, now, now))
                for job in turns:
                    self._insert(db, conversation_id, job)
            return {**self._row(db, owner, conversation_id), "turns": self._turns(db, conversation_id)}

    def start_turn(self, owner, conversation_id, parent_id, job):
        with self.accounts.connection() as db:
            self._lock_owner(db, owner)
            self._row(db, owner, conversation_id)
            previous = db.exec_driver_sql("""SELECT job_id, status FROM chat_turns WHERE conversation_id=%s
                                     ORDER BY sequence DESC LIMIT 1""", (conversation_id,)).fetchone()
            if previous is None or previous[0] != parent_id or previous[1] in PENDING:
                raise AccountError(409, "Cuộc chat đã có lượt mới. Hãy mở lại từ Lịch sử chat để hỏi tiếp.")
            self._insert(db, conversation_id, job)
            db.exec_driver_sql("UPDATE chat_conversations SET updated_at=%s WHERE id=%s", (_now(), conversation_id))

    def finish_turn(self, job):
        with self.accounts.connection() as db:
            changed = db.exec_driver_sql("""UPDATE chat_turns SET status=%s, payload=%s
                                     WHERE conversation_id=%s AND job_id=%s AND status IN ('queued', 'running')""",
                                 (job["status"], Jsonb(job), job["conversation_id"], job["id"]))
            if changed.rowcount:
                db.exec_driver_sql("UPDATE chat_conversations SET updated_at=%s WHERE id=%s", (_now(), job["conversation_id"]))

    def interrupt_pending(self):
        # The travel API runs one worker process. After a restart, queued work no longer exists.
        with self.accounts.connection() as db:
            rows = db.exec_driver_sql("SELECT job_id, payload FROM chat_turns WHERE status IN ('queued', 'running')").fetchall()
            for job_id, payload in rows:
                job = _load_job(payload)
                job.update(status="failed", stage="Bị gián đoạn",
                           error="Lượt trả lời bị gián đoạn. Bạn có thể gửi lại câu hỏi.")
                db.exec_driver_sql("UPDATE chat_turns SET status='failed', payload=%s WHERE job_id=%s",
                           (Jsonb(job), job_id))

    def delete(self, owner, conversation_id):
        with self.accounts.connection() as db:
            self._lock_owner(db, owner)
            self._row(db, owner, conversation_id)
            db.exec_driver_sql("DELETE FROM chat_conversations WHERE id=%s AND owner=%s", (conversation_id, owner))
