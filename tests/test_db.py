"""Unit tests for SQLite persistence and PBKDF2 token authentication."""

from pathlib import Path
from backend import db


def test_user_auth_and_session_lifecycle(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_auth.db")
    db.init_db()

    user = db.create_user("alice", "password123")
    assert user["username"] == "alice"
    assert db.get_user_by_token(user["token"])["username"] == "alice"

    assert db.authenticate_user("alice", "wrongpass") is None
    logged_in = db.authenticate_user("alice", "password123")
    assert logged_in is not None

    db.delete_session(logged_in["token"])
    assert db.get_user_by_token(logged_in["token"]) is None


def test_project_crud(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test_proj.db")
    db.init_db()
    user = db.create_user("bob", "secret123")

    db.save_project(
        thread_id="thread-1",
        user_id=user["user_id"],
        requirement="Build an LRU cache",
        status="completed",
        plan={"summary": "LRU", "function_signatures": ["class LRUCache"], "edge_cases": [], "dependencies": []},
        solution_code="class LRUCache:\n    pass\n",
        test_code="def test_ok():\n    assert True\n",
        tests_passed=True,
        test_output="1 passed",
        iterations=1,
        readme_md="# LRU Cache",
    )

    items = db.list_projects(user["user_id"])
    assert len(items) == 1
    assert items[0]["tests_passed"] is True
    assert items[0]["iterations"] == 1

    fetched = db.get_project("thread-1", user["user_id"])
    assert fetched is not None
    assert fetched["plan"]["summary"] == "LRU"

    assert db.delete_project("thread-1", user["user_id"]) is True
    assert db.list_projects(user["user_id"]) == []
