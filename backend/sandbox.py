"""Isolated sandbox for executing generated Python code with pytest.

Security layers implemented here:
1. AST-based static analysis to block dangerous imports (os, subprocess, socket, etc.)
   and dangerous builtins (eval, exec, __import__, open).
2. Ephemeral `tempfile.TemporaryDirectory()` so files are isolated and auto-cleaned.
3. Hard subprocess timeout (default 10s) to prevent infinite loops from hanging the server.
"""

import ast
import subprocess
import sys
import tempfile
from pathlib import Path

# Modules that generated code is NOT allowed to import in the sandbox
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

# Builtin functions that could bypass static import checks or touch the filesystem
BLOCKED_CALLS: set[str] = {"eval", "exec", "compile", "__import__", "open"}


def check_code_safety(code: str, filename: str) -> str | None:
    """Parse Python code into an AST and check for blocked imports or calls.

    Returns an error message string if unsafe/invalid, or `None` if safe.
    """
    try:
        tree = ast.parse(code, filename=filename)
    except SyntaxError as exc:
        return f"SyntaxError in {filename} (line {exc.lineno}): {exc.msg}"

    for node in ast.walk(tree):
        # Check `import foo` / `import foo.bar`
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_pkg = alias.name.split(".")[0]
                if root_pkg in BLOCKED_MODULES:
                    return f"Blocked import '{alias.name}' detected in {filename}."

        # Check `from foo.bar import baz`
        elif isinstance(node, ast.ImportFrom) and node.module:
            root_pkg = node.module.split(".")[0]
            if root_pkg in BLOCKED_MODULES:
                return f"Blocked import 'from {node.module}' detected in {filename}."

        # Check dangerous function calls like `eval(...)` or `open(...)`
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in BLOCKED_CALLS:
                return f"Blocked builtin call '{node.func.id}()' detected in {filename}."

    return None


def run_tests_in_sandbox(
    solution_code: str,
    test_code: str,
    timeout_seconds: int = 10,
) -> tuple[bool, str]:
    """Write solution & test files to a temp directory and run pytest safely.

    Returns:
        (tests_passed, test_output): Boolean pass/fail and combined pytest output.
    """
    # 1. Static safety & syntax check before executing anything
    for code, fname in ((solution_code, "solution.py"), (test_code, "test_solution.py")):
        violation = check_code_safety(code, fname)
        if violation:
            return False, f"Sandbox Security/Syntax Check Failed:\n{violation}"

    # 2. Execute inside an isolated temporary directory that auto-deletes on exit
    with tempfile.TemporaryDirectory(prefix="codeforge_sandbox_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        (tmp_path / "solution.py").write_text(solution_code, encoding="utf-8")
        (tmp_path / "test_solution.py").write_text(test_code, encoding="utf-8")

        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-v", "--tb=short"],
                cwd=tmp_dir,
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

        # Keep output bounded so LLM context doesn't blow up on huge tracebacks
        if len(combined_output) > 6000:
            combined_output = "...[truncated]...\n" + combined_output[-6000:]

        tests_passed = result.returncode == 0
        return tests_passed, combined_output
