#!/usr/bin/env python3
"""
Universal runner for NotebookLM skill scripts
Ensures all scripts run with the correct virtual environment
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

# Keep emoji/status output from crashing on Windows consoles using cp1252.
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent

if __package__:
    from .setup_environment import SkillEnvironment
else:
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from setup_environment import SkillEnvironment

ALLOWED_SCRIPTS = {
    "ask_question.py",
    "notebook_manager.py",
    "auth_manager.py",
    "cleanup_manager.py",
    "setup_environment.py",
}
STDLIB_ONLY_SCRIPTS = {
    "notebook_manager.py",
    "cleanup_manager.py",
}


def resolve_script_name(raw_name: str, scripts_dir: Path = SCRIPTS_DIR) -> str:
    """Validate and normalize a script name to an allowed script inside scripts/."""
    normalized = raw_name.strip().replace("\\", "/")
    if normalized.startswith("scripts/"):
        normalized = normalized[len("scripts/"):]

    if not normalized or "/" in normalized or ".." in normalized:
        raise ValueError(f"Invalid script path: {raw_name}")

    if not normalized.endswith(".py"):
        normalized += ".py"

    if normalized not in ALLOWED_SCRIPTS:
        raise ValueError(f"Script not allowed or unknown: {normalized}")

    resolved_scripts_dir = scripts_dir.resolve()
    script_path = (resolved_scripts_dir / normalized).resolve()
    if not script_path.is_relative_to(resolved_scripts_dir) or not script_path.exists():
        raise ValueError(f"Script not found: {normalized}")

    return normalized


def get_venv_python() -> Path:
    """Get the virtual environment Python executable."""
    return SkillEnvironment(SKILL_DIR).venv_python


def run_setup(setup_script: Path, force: bool = False) -> int:
    """Run environment setup with UTF-8-safe output."""
    setup_env = os.environ.copy()
    setup_env.setdefault('PYTHONIOENCODING', 'utf-8')
    cmd = [sys.executable, str(setup_script)]
    if force:
        cmd.append("--force")
    return subprocess.run(cmd, env=setup_env).returncode


def venv_has_required_packages(venv_python: Path) -> bool:
    """Check that an existing venv can import the runtime dependencies."""
    if not venv_python.exists():
        return False

    result = subprocess.run(
        [str(venv_python), "-c", "import patchright, dotenv"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def ensure_venv() -> Path:
    """Ensure virtual environment exists and dependencies match requirements.txt."""
    env = SkillEnvironment(SKILL_DIR)
    setup_script = SCRIPTS_DIR / "setup_environment.py"
    venv_python = env.venv_python

    if not env.venv_dir.exists():
        print("🔧 First-time setup: Creating virtual environment...")
        print("   This may take a minute...")

        if run_setup(setup_script) != 0:
            print("❌ Failed to set up environment", file=sys.stderr)
            sys.exit(1)

        print("✅ Environment ready!")
        return venv_python

    if venv_python.exists() and env.is_deps_stamp_current():
        return venv_python

    if venv_python.exists() and venv_has_required_packages(venv_python):
        env.write_deps_stamp()
        return venv_python

    print("🔧 Repairing virtual environment dependencies...")
    if run_setup(setup_script, force=True) != 0:
        print("❌ Failed to repair environment", file=sys.stderr)
        sys.exit(1)
    print("✅ Environment repaired!")
    return venv_python


def main() -> int:
    """Main runner."""
    if len(sys.argv) < 2:
        print("Usage: python run.py <script_name> [args...]")
        print("       python run.py --repair")
        print("\nAvailable scripts:")
        print("  ask_question.py     - Query NotebookLM")
        print("  notebook_manager.py - Manage notebook library")
        print("  auth_manager.py     - Handle authentication")
        print("  cleanup_manager.py  - Clean up skill data")
        print("  setup_environment.py - Manage .venv dependencies")
        return 1

    raw_script = sys.argv[1]
    script_args = sys.argv[2:]
    setup_script = SCRIPTS_DIR / "setup_environment.py"

    if raw_script == "--repair":
        return run_setup(setup_script, force=True)

    try:
        script_name = resolve_script_name(raw_script)
    except ValueError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1

    script_path = SCRIPTS_DIR / script_name

    if script_name in STDLIB_ONLY_SCRIPTS:
        venv_python = get_venv_python()
        python_exe = str(venv_python) if venv_python.exists() else sys.executable
    else:
        python_exe = str(ensure_venv())

    cmd = [python_exe, str(script_path)] + script_args

    child_env = os.environ.copy()
    child_env.setdefault('PYTHONIOENCODING', 'utf-8')

    try:
        result = subprocess.run(cmd, env=child_env)
        return result.returncode
    except KeyboardInterrupt:
        print("\n⚠️ Interrupted by user", file=sys.stderr)
        return 130
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
