"""Isolated sandbox for executing generated Python code with pytest.

Defense-in-depth layers:
1. AST-based static analysis (`check_code_safety`) to catch syntax errors and block
   dangerous imports (`os`, `subprocess`, `socket`, etc.) and builtins (`eval`, `exec`, `open`).
2. Ephemeral `tempfile.TemporaryDirectory()` for isolated workspace files.
3. Hardened throwaway Docker container (`--network none`, `--read-only`, `--cap-drop ALL`,
   `--security-opt no-new-privileges`, `--user 65534:65534`, `--memory 256m`, `--cpus 0.5`,
   `--pids-limit 64`, plus `docker rm -f` on timeout).
4. Explicit `SANDBOX_MODE=docker|subprocess|auto`:
   - `docker`: fails closed if Docker is unavailable (never falls back silently).
   - `subprocess`: runs in an isolated TemporaryDirectory subprocess with timeout.
   - `auto` (default): uses Docker when reachable, otherwise subprocess fallback.
"""

import ast
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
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


def build_docker_command(
    tmp_dir: str,
    image: str = DEFAULT_SANDBOX_IMAGE,
    container_name: str | None = None,
) -> list[str]:
    """Build a hardened `docker run` command for untrusted pytest execution."""
    cname = container_name or f"codeforge_sbx_{uuid.uuid4().hex[:12]}"
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        cname,
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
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
    """Return True if Docker CLI, daemon, and the sandbox image are all ready."""
    if not shutil.which("docker"):
        return False
    try:
        probe = subprocess.run(
            ["docker", "image", "inspect", DEFAULT_SANDBOX_IMAGE],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return probe.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _kill_container(container_name: str) -> None:
    """Best-effort force removal of a timed-out sandbox container."""
    try:
        subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_tests_with_metadata(
    solution_code: str,
    test_code: str,
    timeout_seconds: int = 10,
) -> tuple[bool, str, str]:
    """Run pytest safely and return `(tests_passed, test_output, sandbox_mode)`."""
    for code, fname in ((solution_code, "solution.py"), (test_code, "test_solution.py")):
        violation = check_code_safety(code, fname)
        if violation:
            return False, f"Sandbox Security/Syntax Check Failed:\n{violation}", "AST Filter"

    mode = os.getenv("SANDBOX_MODE", "auto").lower()
    docker_ok = is_docker_available()

    if mode == "docker" and not docker_ok:
        return (
            False,
            "Sandbox Error: SANDBOX_MODE=docker is required, but Docker daemon is unavailable (fail-closed).",
            "Docker (unavailable)",
        )

    use_docker = mode == "docker" or (mode == "auto" and docker_ok)
    sandbox_label = "Docker" if use_docker else "Subprocess"

    with tempfile.TemporaryDirectory(prefix="codeforge_sandbox_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        (tmp_path / "solution.py").write_text(solution_code, encoding="utf-8")
        (tmp_path / "test_solution.py").write_text(test_code, encoding="utf-8")

        container_name = f"codeforge_sbx_{uuid.uuid4().hex[:12]}"
        cmd = (
            build_docker_command(tmp_dir, container_name=container_name)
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
            if use_docker:
                _kill_container(container_name)
            return False, f"Sandbox Timeout: pytest exceeded the {timeout_seconds}s limit.", sandbox_label
        except OSError as exc:
            return False, f"Sandbox Execution Error: {exc}", sandbox_label

        combined_output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        combined_output = combined_output.strip()

        if len(combined_output) > 6000:
            combined_output = "...[truncated]...\n" + combined_output[-6000:]

        return result.returncode == 0, combined_output, sandbox_label


def run_tests_in_sandbox(
    solution_code: str,
    test_code: str,
    timeout_seconds: int = 10,
) -> tuple[bool, str]:
    """Compatibility wrapper returning `(tests_passed, test_output)`."""
    passed, output, _ = run_tests_with_metadata(solution_code, test_code, timeout_seconds)
    return passed, output
