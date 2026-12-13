import subprocess
import sys

def test_lint_clean():
    """Evaluate that the repository is clean via ruff check (lint)."""
    result = subprocess.run([sys.executable, "-m", "ruff", "check", "."], capture_output=True, text=True)
    assert result.returncode == 0, f"Ruff failed: {result.stdout}"
