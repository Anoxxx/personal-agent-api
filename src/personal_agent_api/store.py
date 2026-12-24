"""A single SQLite file coordinates the local server, operator and MCP listeners."""

import os
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

TERMINAL = ("failed", "completed", "expired")


class Conflict(Exception):
    pass


def public(job):
    return {
        k: job[k]
        for k in (
            "id",
            "agent",
            "mode",
            "status",
            "session_id",
            "reply",
            "error",
            "created_at",
            "expires_at",
            "upstream_id",
        )
    }


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        if os.name == "posix" and path.stat().st_mode & 0o077:
            raise ValueError("Restrict permissions on the jobs database to the owner (chmod 600).")
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
              id TEXT PRIMARY KEY, agent TEXT NOT NULL, mode TEXT NOT NULL,
              prompt TEXT NOT NULL, session_id TEXT, idem TEXT UNIQUE,
              created_at REAL NOT NULL, expires_at REAL NOT NULL, finished_at REAL,
              status TEXT NOT NULL, reply TEXT, error TEXT, upstream_id TEXT
            );
            CREATE INDEX IF NOT EXISTS inbox ON jobs(agent,mode,status,created_at);
        """)

    def close(self):
        self.db.close()

    def _expire(self):
        now = time.time()
        self.db.execute(
            """
            UPDATE jobs SET status='expired', error='job_expired', finished_at=expires_at
            WHERE finished_at IS NULL AND expires_at<=?
        """,
            (now,),
        )

    def maintain(self, retention: int, *, startup=False):
        with self.db:
            self._expire()
            if startup:
                # We cannot know if the upstream acted before an interrupted dispatch.
                # Webhook receivers can still call the MCP listener after a restart.
                self.db.execute(
                    "UPDATE jobs SET status='waiting' WHERE status='running' AND mode='push'"
                )
                self.db.execute(
                    """
                    UPDATE jobs SET status='failed', error='delivery_unknown', finished_at=?
                    WHERE status='running'
                """,
                    (time.time(),),
                )
            self.db.execute("DELETE FROM jobs WHERE finished_at<=?", (time.time() - retention,))

    def get(self, job_id):
        with self.db:
            row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row and row["finished_at"] is None and row["expires_at"] <= time.time():
                self._expire()
                row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def submit(self, agent, mode, prompt, session_id, idem, lifetime):
        with self.db:
            now = time.time()
            job_id = "job_" + uuid4().hex
            status = "queued" if mode in ("manual", "pull") else "running"
            inserted = self.db.execute(
                """
                INSERT INTO jobs(id,agent,mode,prompt,session_id,idem,created_at,expires_at,status)
                VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(idem) DO NOTHING
            """,
                (job_id, agent, mode, prompt, session_id, idem, now, now + lifetime, status),
            )
            if inserted.rowcount:
                return self.get(job_id), True
            row = self.db.execute("SELECT * FROM jobs WHERE idem=?", (idem,)).fetchone()
            if (row["agent"], row["mode"], row["prompt"], row["session_id"]) != (
                agent,
                mode,
                prompt,
                session_id,
            ):
                raise Conflict("This Idempotency-Key already belongs to a different request.")
            return self.get(row["id"]), False

    def claim(self, agent, mode):
        if mode not in ("manual", "pull"):
            raise ValueError("This agent does not have an inbox.")
        with self.db:
            self._expire()
            item = self.db.execute(
                """
                SELECT id, prompt, expires_at FROM jobs
                WHERE agent=? AND mode=? AND status='queued' ORDER BY created_at LIMIT 1
            """,
                (agent, mode),
            ).fetchone()
            if not item:
                return None
            self.db.execute("UPDATE jobs SET status='waiting' WHERE id=?", (item["id"],))
            return {
                "job_id": item["id"],
                "prompt": item["prompt"],
                "expires_at": item["expires_at"],
            }

    def record_upstream(self, job_id, upstream_id):
        with self.db:
            self.db.execute("UPDATE jobs SET upstream_id=? WHERE id=?", (upstream_id, job_id))

    def accepted(self, job_id):
        with self.db:
            self.db.execute(
                """
                UPDATE jobs SET status='waiting' WHERE id=? AND status='running' AND mode='push'
            """,
                (job_id,),
            )

    def fail(self, job_id, code):
        with self.db:
            self._expire()
            self.db.execute(
                """
                UPDATE jobs SET status='failed', finished_at=?, error=?
                WHERE id=? AND status='running'
            """,
                (time.time(), code, job_id),
            )

    def answer(self, job_id, agent, mode, reply):
        if not isinstance(reply, str) or not reply.strip() or len(reply) > 256000:
            raise ValueError("Expected a nonempty text reply up to 256000 characters.")
        with self.db:
            self._expire()
            # A callback may race the HTTP acknowledgement of a push.
            changed = self.db.execute(
                """
                UPDATE jobs SET status='completed', reply=?, finished_at=?
                WHERE id=? AND agent=? AND mode=? AND
                  (status='waiting' OR (status='running' AND mode IN ('direct','demo','push')))
            """,
                (reply, time.time(), job_id, agent, mode),
            )
            if not changed.rowcount:
                same = self.db.execute(
                    """
                    SELECT 1 FROM jobs WHERE id=? AND agent=? AND mode=?
                    AND status='completed' AND reply=?
                """,
                    (job_id, agent, mode, reply),
                ).fetchone()
                if not same:
                    raise Conflict("Job is unavailable or already closed.")
