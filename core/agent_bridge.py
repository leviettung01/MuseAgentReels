import json
import re
import threading
import time
import uuid
from typing import Any

from .config import push_log
from .store import STORE

_SECRET_REDACT_PATTERNS = [
    (re.compile(r"\bskv_muse_mcp_[a-f0-9]{12,}\b", re.I), "[REDACTED_MCP_TOKEN]"),
    (re.compile(r"\b(hatch_sess|hatch_vml|hatch_gw|xs|c_user)\s*=\s*[^;\s\"']{8,}", re.I), r"\1=[REDACTED]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]{20,}", re.I), "Bearer [REDACTED_TOKEN]"),
]


def _redact_secrets(text: str) -> str:
    s = str(text or "")
    for rx, rep in _SECRET_REDACT_PATTERNS:
        s = rx.sub(rep, s)
    return s


class AgentBridge:
    """
    Symmetric, auditable 2-way mailbox between Antigravity ('anti'), Meta Muse AI ('muse'),
    and the User supervisor ('user') backed by SQLite + in-memory Condition long-polling.
    """

    def __init__(self) -> None:
        self._cond = threading.Condition()

    @staticmethod
    def _row_to_dict(r: Any) -> dict[str, Any]:
        d = dict(r)
        try:
            d["data"] = json.loads(d.pop("data_json", "{}") or "{}")
        except Exception:
            d["data"] = {}
        d["time_str"] = time.strftime("%H:%M:%S %d/%m", time.localtime(int(d.get("created_at") or 0)))
        return d

    def send(
        self,
        sender: str,
        recipient: str,
        body: str,
        subject: str = "",
        kind: str = "question",
        reply_to: str = "",
        thread_id: str = "default",
        data: Any = None,
    ) -> dict[str, Any]:
        s = str(sender or "anti").strip().lower()
        r = str(recipient or ("muse" if s == "anti" else "anti")).strip().lower()
        if s not in ("anti", "muse", "user"):
            raise ValueError("sender phải là 'anti', 'muse' hoặc 'user'.")
        if r not in ("anti", "muse", "user", "all"):
            raise ValueError("recipient phải là 'anti', 'muse', 'user' hoặc 'all'.")
        clean_body = _redact_secrets(str(body or "").strip())
        if not clean_body:
            raise ValueError("Nội dung tin nhắn (body) không được để trống.")
        clean_subj = _redact_secrets(str(subject or "").strip())[:160]
        clean_kind = str(kind or ("reply" if reply_to else "question")).strip().lower()
        if clean_kind not in ("question", "reply", "request", "report", "note"):
            clean_kind = "note"
        tid = re.sub(r"[^a-zA-Z0-9_\-]+", "_", str(thread_id or "default")).strip("_")[:60] or "default"
        rto = str(reply_to or "").strip()
        try:
            data_str = _redact_secrets(json.dumps(data if data is not None else {}, ensure_ascii=False))
        except Exception:
            data_str = "{}"

        mid = f"msg_{uuid.uuid4().hex[:10]}"
        now = int(time.time())
        with STORE._lock:
            if rto:
                if tid == "default":
                    prow = STORE._conn.execute("SELECT thread_id FROM agent_bridge_messages WHERE id=?", (rto,)).fetchone()
                    if prow and prow["thread_id"]:
                        tid = str(prow["thread_id"])
                STORE._conn.execute(
                    "UPDATE agent_bridge_messages SET status='replied', updated_at=? WHERE id=?",
                    (now, rto),
                )
            STORE._conn.execute(
                """
                INSERT INTO agent_bridge_messages
                    (id, thread_id, sender, recipient, reply_to, kind, subject, body, data_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, ?)
                """,
                (mid, tid, s, r, rto, clean_kind, clean_subj, clean_body, data_str, now, now),
            )
            STORE._conn.commit()
            row = STORE._conn.execute("SELECT * FROM agent_bridge_messages WHERE id=?", (mid,)).fetchone()

        with self._cond:
            self._cond.notify_all()

        msg = self._row_to_dict(row)
        tag = f"[{s.upper()} → {r.upper()}]"
        push_log(f"Bridge {tag} {clean_subj or clean_body[:90]}", "info", "bridge")
        return msg

    def _fetch_unread(self, recipient: str, thread_id: str = "", limit: int = 20) -> list[dict[str, Any]]:
        rec = str(recipient or "muse").strip().lower()
        clauses = ["status='unread'", "sender!=?", "(recipient=? OR recipient='all')"]
        vals: list[Any] = [rec, rec]
        if thread_id:
            clauses.append("thread_id=?")
            vals.append(thread_id)
        vals.append(max(1, min(100, int(limit or 20))))
        with STORE._lock:
            rows = STORE._conn.execute(
                f"SELECT * FROM agent_bridge_messages WHERE {' AND '.join(clauses)} ORDER BY created_at ASC LIMIT ?",
                vals,
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def _fetch_reply_to(self, parent_id: str) -> dict[str, Any] | None:
        with STORE._lock:
            row = STORE._conn.execute(
                "SELECT * FROM agent_bridge_messages WHERE reply_to=? ORDER BY created_at DESC LIMIT 1",
                (parent_id,),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def poll_inbox(
        self,
        recipient: str,
        wait_seconds: float = 0.0,
        thread_id: str = "",
        limit: int = 20,
        mark_read: bool = False,
    ) -> list[dict[str, Any]]:
        wait_s = max(0.0, min(30.0, float(wait_seconds or 0.0)))
        deadline = time.time() + wait_s
        while True:
            items = self._fetch_unread(recipient, thread_id=thread_id, limit=limit)
            if items or time.time() >= deadline:
                break
            rem = max(0.05, min(2.0, deadline - time.time()))
            with self._cond:
                self._cond.wait(timeout=rem)
        if mark_read and items:
            now = int(time.time())
            with STORE._lock:
                for it in items:
                    STORE._conn.execute("UPDATE agent_bridge_messages SET status='read', updated_at=? WHERE id=? AND status='unread'", (now, it["id"]))
                STORE._conn.commit()
            for it in items:
                it["status"] = "read"
        return items

    def wait_for_reply(self, parent_id: str, wait_seconds: float = 25.0) -> dict[str, Any] | None:
        wait_s = max(0.0, min(30.0, float(wait_seconds or 0.0)))
        deadline = time.time() + wait_s
        while True:
            rep = self._fetch_reply_to(parent_id)
            if rep or time.time() >= deadline:
                return rep
            rem = max(0.05, min(2.0, deadline - time.time()))
            with self._cond:
                self._cond.wait(timeout=rem)

    def get_history(self, thread_id: str = "default", limit: int = 100) -> list[dict[str, Any]]:
        tid = str(thread_id or "").strip()
        lim = max(1, min(500, int(limit or 100)))
        with STORE._lock:
            if tid and tid != "all":
                rows = STORE._conn.execute(
                    "SELECT * FROM (SELECT * FROM agent_bridge_messages WHERE thread_id=? ORDER BY created_at DESC LIMIT ?) ORDER BY created_at ASC",
                    (tid, lim),
                ).fetchall()
            else:
                rows = STORE._conn.execute(
                    "SELECT * FROM (SELECT * FROM agent_bridge_messages ORDER BY created_at DESC LIMIT ?) ORDER BY created_at ASC",
                    (lim,),
                ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def mark_status(self, msg_id: str, status: str) -> dict[str, Any] | None:
        st = str(status or "").strip().lower()
        if st not in ("unread", "read", "replied", "closed"):
            raise ValueError("status phải là unread/read/replied/closed.")
        now = int(time.time())
        with STORE._lock:
            STORE._conn.execute("UPDATE agent_bridge_messages SET status=?, updated_at=? WHERE id=?", (st, now, msg_id))
            STORE._conn.commit()
            row = STORE._conn.execute("SELECT * FROM agent_bridge_messages WHERE id=?", (msg_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def summary(self) -> dict[str, Any]:
        with STORE._lock:
            total = int(STORE._conn.execute("SELECT COUNT(*) AS c FROM agent_bridge_messages").fetchone()["c"])
            u_muse = int(STORE._conn.execute("SELECT COUNT(*) AS c FROM agent_bridge_messages WHERE status='unread' AND sender!='muse' AND recipient IN ('muse','all')").fetchone()["c"])
            u_anti = int(STORE._conn.execute("SELECT COUNT(*) AS c FROM agent_bridge_messages WHERE status='unread' AND sender!='anti' AND recipient IN ('anti','all')").fetchone()["c"])
        return {"total": total, "unread_for_muse": u_muse, "unread_for_anti": u_anti}

    def clear_thread(self, thread_id: str = "default") -> int:
        with STORE._lock:
            if thread_id == "all":
                cur = STORE._conn.execute("DELETE FROM agent_bridge_messages")
            else:
                cur = STORE._conn.execute("DELETE FROM agent_bridge_messages WHERE thread_id=?", (thread_id,))
            STORE._conn.commit()
            return cur.rowcount


AGENT_BRIDGE = AgentBridge()
