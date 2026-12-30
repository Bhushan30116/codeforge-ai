"""Isolated sandbox for executing generated Python code with pytest.

Defense-in-depth layers:
1. AST-based static analysis (`check_code_safety`) to catch syntax errors and block
   dangerous imports (`os`, `subprocess`, `socket`, etc.) and builtins (`eval`, `exec`, `open`).
2. Ephemeral `tempfile.TemporaryDirectory()` for isolated workspace files.
3. Hardened throwaway Docker container (`--network none`, `--read-only`, `--user 65534:65534`,
   `--memory 256m`, `--cpus 0.5`, `--pids-limit 64`) when Docker is available (`SANDBOX_MODE=auto|docker`),
   with clean fallback to local `subprocess` timeout (`SANDBOX_MODE=local` or when no Docker daemon exists).
"""

import ast
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BLOCKED_MODULES: set[str] = {
    "os",
    "sys",
    "subprocess",
    "shutil",
    "socket",
    "http",
    "urllib",
    "requests",
    "pathlib",
    "importlib",
    "ctypes",
    "multiprocessing",
    "threading",
    "pty",
    "fcntl",
    "signal",
}

BLOCKED_CALLS: set[str] = {"eval", "exec", "compile", "__import__", "open"}

DEFAULT_SANDBOX_IMAGE = os.getenv("CODEFORGE_SANDBOX_IMAGE", "codeforge-sandbox:latest")


def check_code_safety(code: str, filename: str) -> str | None:
    """Parse Python code into an AST and check for blocked imports or calls."""
    try:
        tree = ast.parse(code, filename=filename)
    except SyntaxError as exc:
        return f"SyntaxError in {filename} (line {exc.lineno}): {exc.msg}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg in BLOCKED_MODULES:
                    return f"Blocked import '{alias.name}' detected in {filename}."
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_pkg = node.module.split(".")[0]
            if root_pkg in BLOCKED_MODULES:
                return f"Blocked import 'from {node.module}' detected in {filename}."
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALLS:
                return f"Blocked builtin call '{node.func.id}()' detected in {filename}."

    return None


def build_docker_command(tmp_dir: str, image: str = DEFAULT_SANDBOX_IMAGE) -> list[str]:
    """Build a hardened `docker run` command for untrusted pytest execution."""
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--user",
        "65534:65534",
        "--memory",
        "256m",
        "--cpus",
        "0.5",
        "--pids-limit",
        "64",
        "-v",
        f"{tmp_dir}:/workspace:ro",
        "-w",
        "/workspace",
        image,
        "python",
        "-m",
        "pytest",
        "-v",
        "--tb=short",
        "-o",
        "cache_dir=/tmp/.pytest_cache",
    ]


def is_docker_available() -> bool:
    """Return True if Docker CLI and daemon are both reachable."""
    if not shutil.which("docker"):
        return False
    try:
        probe = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return probe.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_tests_in_sandbox(
    solution_code: str,
    test_code: str,
    timeout_seconds: int = 10,
) -> tuple[bool, str]:
    """Write solution & test files to a temp directory and run pytest safely."""
    for code, fname in ((solution_code, "solution.py"), (test_code, "test_solution.py")):
        violation = check_code_safety(code, fname)
        if violation:
            return False, f"Sandbox Security/Syntax Check Failed:\n{violation}"

    mode = os.getenv("SANDBOX_MODE", "auto").lower()
    use_docker = mode == "docker" or (mode == "auto" and is_docker_available())

    with tempfile.TemporaryDirectory(prefix="codeforge_sandbox_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        (tmp_path / "solution.py").write_text(solution_code, encoding="utf-8")
        (tmp_path / "test_solution.py").write_text(test_code, encoding="utf-8")

        cmd = (
            build_docker_command(tmp_dir)
            if use_docker
            else [sys.executable, "-m", "pytest", "-v", "--tb=short"]
        )

        try:
            result = subprocess.run(
                cmd,
                cwd=None if use_docker else tmp_dir,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired:
            return False, f"Sandbox Timeout: pytest exceeded the {timeout_seconds}s limit."
        except OSError as exc:
            return False, f"Sandbox Execution Error: {exc}"

        combined_output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        combined_output = combined_output.strip()

        if len(combined_output) > 6000:
            combined_output = "...[truncated]...\n" + combined_output[-6000:]

        return result.returncode == 0, combined_output
