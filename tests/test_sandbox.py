"""Unit tests for the AST safety checker, Docker command builder, and pytest sandbox."""

from backend.sandbox import build_docker_command, check_code_safety, run_tests_in_sandbox


def test_safe_code_passes_ast_check():
    code = "from collections import OrderedDict\n\ndef add(a: int, b: int) -> int:\n    return a + b\n"
    assert check_code_safety(code, "solution.py") is None


def test_blocks_dangerous_imports():
    assert "Blocked import" in (check_code_safety("import os\n", "solution.py") or "")
    assert "Blocked import" in (check_code_safety("from subprocess import run\n", "solution.py") or "")
    assert "Blocked import" in (check_code_safety("import socket\n", "solution.py") or "")


def test_blocks_dangerous_builtins():
    assert "Blocked builtin call" in (check_code_safety("eval('1+1')\n", "solution.py") or "")
    assert "Blocked builtin call" in (check_code_safety("exec('x=1')\n", "solution.py") or "")
    assert "Blocked builtin call" in (check_code_safety("open('secret.txt')\n", "solution.py") or "")


def test_catches_syntax_error():
    err = check_code_safety("def broken(\n", "test_solution.py")
    assert err is not None
    assert "SyntaxError" in err


def test_run_tests_in_sandbox_passes():
    sol = "def multiply(a: int, b: int) -> int:\n    return a * b\n"
    tst = "from solution import multiply\n\ndef test_multiply():\n    assert multiply(3, 4) == 12\n"
    passed, output = run_tests_in_sandbox(sol, tst, timeout_seconds=10)
    assert passed is True
    assert "1 passed" in output


def test_run_tests_in_sandbox_fails_on_assertion():
    sol = "def multiply(a: int, b: int) -> int:\n    return a + b\n"
    tst = "from solution import multiply\n\ndef test_multiply():\n    assert multiply(3, 4) == 12\n"
    passed, output = run_tests_in_sandbox(sol, tst, timeout_seconds=10)
    assert passed is False
    assert "FAILED" in output
    assert "assert 7 == 12" in output


def test_build_docker_command_has_hardened_flags():
    cmd = build_docker_command("/tmp/sample_dir")
    joined = " ".join(cmd)
    assert "--network none" in joined
    assert "--read-only" in joined
    assert "--user 65534:65534" in joined
    assert "--memory 256m" in joined
    assert "--cpus 0.5" in joined
    assert "--pids-limit 64" in joined
    assert "/tmp/sample_dir:/workspace:ro" in joined
