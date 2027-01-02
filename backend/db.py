"""Database persistence and token authentication for CodeForge AI.

Supports:
- PostgreSQL automatically when `DATABASE_URL` is set (persistent across cloud redeploys).
- SQLite (`codeforge.db`) automatically for local development when `DATABASE_URL` is unset.
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

DB_PATH = Path(os.getenv("CODEFORGE_DB_PATH", "codeforge.db"))


def _database_url() -> str:
    url = os.getenv("DATABASE_URL", "").strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]
    return url


def _using_postgres() -> bool:
    return _database_url().startswith("postgresql://")


def _q(sql: str) -> str:
    """Adapt `?` placeholders to `%s` when running against PostgreSQL."""
    return sql.replace("?", "%s") if _using_postgres() else sql


@contextmanager
def get_conn() -> Iterator[Any]:
    """Open a PostgreSQL or SQLite connection and commit/close safely."""
    if _using_postgres():
        import psycopg
        from psycopg.rows import dict_row

        conn = psycopg.connect(_database_url(), row_factory=dict_row)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db() -> None:
    """Create users, sessions, and projects tables if they do not exist."""
    id_col = "SERIAL PRIMARY KEY" if _using_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    statements = [
        f"""
        CREATE TABLE IF NOT EXISTS users (
            id {id_col},
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS projects (
            thread_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            requirement TEXT NOT NULL,
            status TEXT NOT NULL,
            plan_json TEXT,
            solution_code TEXT,
            test_code TEXT,
            tests_passed INTEGER,
            test_output TEXT,
            iterations INTEGER DEFAULT 0,
            readme_md TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """,
    ]
    with get_conn() as conn:
        for stmt in statements:
            conn.execute(stmt)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _hash_password(password: str, salt: Optional[str] = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    salt_hex = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt_hex),
        120_000,
    ).hex()
    return f"{salt_hex}${digest}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, _ = stored_hash.split("$", 1)
    except ValueError:
        return False
    candidate = _hash_password(password, salt=salt_hex)
    return hmac.compare_digest(candidate, stored_hash)


# ---------------------------------------------------------------------------
# User & Session Helpers
# ---------------------------------------------------------------------------

def create_user(username: str, password: str) -> dict[str, Any]:
    """Register a new user and return an active session token."""
    clean_user = username.strip()
    if len(clean_user) < 3:
        raise ValueError("Username must be at least 3 characters.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    pw_hash = _hash_password(password)
    now = _now_iso()

    with get_conn() as conn:
        try:
            if _using_postgres():
                row = conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (%s, %s, %s) RETURNING id",
                    (clean_user, pw_hash, now),
                ).fetchone()
                user_id = row["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
                    (clean_user, pw_hash, now),
                )
                user_id = cur.lastrowid
        except Exception as exc:
            if "unique" in str(exc).lower() or isinstance(exc, sqlite3.IntegrityError):
                raise ValueError("Username is already taken.") from exc
            raise

        token = secrets.token_urlsafe(32)
        conn.execute(
            _q("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)"),
            (token, user_id, now),
        )

    return {"user_id": user_id, "username": clean_user, "token": token}


def authenticate_user(username: str, password: str) -> Optional[dict[str, Any]]:
    """Verify credentials and issue a new session token, or return None."""
    clean_user = username.strip()
    with get_conn() as conn:
        row = conn.execute(
            _q("SELECT id, username, password_hash FROM users WHERE username = ?"),
            (clean_user,),
        ).fetchone()
        if not row or not _verify_password(password, row["password_hash"]):
            return None

        token = secrets.token_urlsafe(32)
        conn.execute(
            _q("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)"),
            (token, row["id"], _now_iso()),
        )
        return {"user_id": row["id"], "username": row["username"], "token": token}


def get_user_by_token(token: str) -> Optional[dict[str, Any]]:
    """Resolve a Bearer token to `{id, username}` or None."""
    with get_conn() as conn:
        row = conn.execute(
            _q(
                """
                SELECT users.id AS id, users.username AS username
                FROM sessions
                JOIN users ON users.id = sessions.user_id
                WHERE sessions.token = ?
                """
            ),
            (token,),
        ).fetchone()
        return {"id": row["id"], "username": row["username"]} if row else None


def delete_session(token: str) -> None:
    with get_conn() as conn:
        conn.execute(_q("DELETE FROM sessions WHERE token = ?"), (token,))


# ---------------------------------------------------------------------------
# Project Persistence Helpers
# ---------------------------------------------------------------------------

def save_project(
    thread_id: str,
    user_id: int,
    requirement: str,
    status: str,
    plan: Optional[Any] = None,
    solution_code: Optional[str] = None,
    test_code: Optional[str] = None,
    tests_passed: Optional[bool] = None,
    test_output: Optional[str] = None,
    iterations: int = 0,
    readme_md: Optional[str] = None,
) -> None:
    """Insert or update a CodeForge project."""
    now = _now_iso()
    plan_json = None
    if plan is not None:
        plan_dict = plan.model_dump() if hasattr(plan, "model_dump") else plan
        plan_json = json.dumps(plan_dict)

    passed_int = None if tests_passed is None else (1 if tests_passed else 0)

    with get_conn() as conn:
        existing = conn.execute(
            _q("SELECT thread_id FROM projects WHERE thread_id = ?"),
            (thread_id,),
        ).fetchone()

        if existing:
            conn.execute(
                _q(
                    """
                    UPDATE projects
                    SET status = ?, plan_json = COALESCE(?, plan_json),
                        solution_code = COALESCE(?, solution_code),
                        test_code = COALESCE(?, test_code),
                        tests_passed = COALESCE(?, tests_passed),
                        test_output = COALESCE(?, test_output),
                        iterations = ?,
                        readme_md = COALESCE(?, readme_md),
                        updated_at = ?
                    WHERE thread_id = ? AND user_id = ?
                    """
                ),
                (
                    status,
                    plan_json,
                    solution_code,
                    test_code,
                    passed_int,
                    test_output,
                    iterations,
                    readme_md,
                    now,
                    thread_id,
                    user_id,
                ),
            )
        else:
            conn.execute(
                _q(
                    """
                    INSERT INTO projects (
                        thread_id, user_id, requirement, status, plan_json,
                        solution_code, test_code, tests_passed, test_output,
                        iterations, readme_md, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """
                ),
                (
                    thread_id,
                    user_id,
                    requirement,
                    status,
                    plan_json,
                    solution_code,
                    test_code,
                    passed_int,
                    test_output,
                    iterations,
                    readme_md,
                    now,
                    now,
                ),
            )


def _row_to_project(row: Any) -> dict[str, Any]:
    return {
        "thread_id": row["thread_id"],
        "requirement": row["requirement"],
        "status": row["status"],
        "plan": json.loads(row["plan_json"]) if row["plan_json"] else None,
        "solution_code": row["solution_code"],
        "test_code": row["test_code"],
        "tests_passed": None if row["tests_passed"] is None else bool(row["tests_passed"]),
        "test_output": row["test_output"],
        "iterations": row["iterations"] or 0,
        "readme_md": row["readme_md"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_projects(user_id: int) -> list[dict[str, Any]]:
    """Return all saved projects for a user, newest first."""
    with get_conn() as conn:
        rows = conn.execute(
            _q("SELECT * FROM projects WHERE user_id = ? ORDER BY updated_at DESC"),
            (user_id,),
        ).fetchall()
        return [_row_to_project(r) for r in rows]


def get_project(thread_id: str, user_id: int) -> Optional[dict[str, Any]]:
    """Fetch a single project owned by `user_id`."""
    with get_conn() as conn:
        row = conn.execute(
            _q("SELECT * FROM projects WHERE thread_id = ? AND user_id = ?"),
            (thread_id, user_id),
        ).fetchone()
        return _row_to_project(row) if row else None


def delete_project(thread_id: str, user_id: int) -> bool:
    """Delete a project owned by `user_id`. Returns True if a row was deleted."""
    with get_conn() as conn:
        cur = conn.execute(
            _q("DELETE FROM projects WHERE thread_id = ? AND user_id = ?"),
            (thread_id, user_id),
        )
        return cur.rowcount > 0
