#!/usr/bin/env python3
"""
Environment Setup for NotebookLM Skill
Manages virtual environment and dependencies automatically
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import venv
from pathlib import Path


class SkillEnvironment:
    """Manages skill-specific virtual environment"""

    def __init__(self, skill_dir: Path | None = None):
        # Skill directory paths
        self.skill_dir = Path(skill_dir) if skill_dir else Path(__file__).parent.parent
        self.venv_dir = self.skill_dir / ".venv"
        self.requirements_file = self.skill_dir / "requirements.txt"
        self.deps_stamp_file = self.venv_dir / ".deps-stamp"

        # Python executable in venv
        if os.name == 'nt':  # Windows
            self.venv_python = self.venv_dir / "Scripts" / "python.exe"
            self.venv_pip = self.venv_dir / "Scripts" / "pip.exe"
        else:  # Unix/Linux/Mac
            self.venv_python = self.venv_dir / "bin" / "python"
            self.venv_pip = self.venv_dir / "bin" / "pip"

    def requirements_hash(self) -> str:
        """Return SHA-256 hex digest of requirements.txt, or empty string if missing."""
        if not self.requirements_file.exists():
            return ""
        return hashlib.sha256(self.requirements_file.read_bytes()).hexdigest()

    def write_deps_stamp(self) -> None:
        """Record the current requirements hash inside the virtual environment."""
        self.venv_dir.mkdir(parents=True, exist_ok=True)
        self.deps_stamp_file.write_text(self.requirements_hash(), encoding="utf-8")

    def is_deps_stamp_current(self) -> bool:
        """Return True when the recorded stamp matches requirements.txt."""
        if not self.deps_stamp_file.exists():
            return False
        return self.deps_stamp_file.read_text(encoding="utf-8").strip() == self.requirements_hash()

    def ensure_venv(self, force_reinstall: bool = False) -> bool:
        """Ensure virtual environment exists and dependencies are installed."""
        if not force_reinstall and self.venv_python.exists() and self.is_deps_stamp_current():
            if self.is_in_skill_venv():
                print("✅ Already running in skill virtual environment")
            else:
                print("✅ Virtual environment is already up to date")
            return True

        # Create venv if it doesn't exist
        if not self.venv_dir.exists():
            print(f"🔧 Creating virtual environment in {self.venv_dir.name}/")
            try:
                venv.create(self.venv_dir, with_pip=True)
                print("✅ Virtual environment created")
            except Exception as e:
                print(f"❌ Failed to create venv: {e}", file=sys.stderr)
                return False

        # Install/update dependencies
        if self.requirements_file.exists():
            print("📦 Installing dependencies...")
            try:
                # Use python -m pip so Windows can replace pip.exe cleanly.
                subprocess.run(
                    [str(self.venv_python), "-m", "pip", "install", "--upgrade", "pip"],
                    check=True,
                    capture_output=True,
                    text=True
                )

                # Install requirements
                subprocess.run(
                    [str(self.venv_python), "-m", "pip", "install", "-r", str(self.requirements_file)],
                    check=True,
                    capture_output=True,
                    text=True
                )
                print("✅ Dependencies installed")
                self.write_deps_stamp()

                # Install Chrome for Patchright (not Chromium!)
                # Using real Chrome ensures cross-platform reliability and consistent browser fingerprinting
                # See: https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python#anti-detection
                print("🌐 Installing Google Chrome for Patchright...")
                try:
                    subprocess.run(
                        [str(self.venv_python), "-m", "patchright", "install", "chrome"],
                        check=True,
                        capture_output=True,
                        text=True
                    )
                    print("✅ Chrome installed")
                except subprocess.CalledProcessError as e:
                    print(f"⚠️ Warning: Failed to install Chrome: {e}", file=sys.stderr)
                    print("   You may need to run manually: python -m patchright install chrome", file=sys.stderr)
                    print("   Chrome is required (not Chromium) for reliability!", file=sys.stderr)

                return True
            except subprocess.CalledProcessError as e:
                print(f"❌ Failed to install dependencies: {e}", file=sys.stderr)
                output = getattr(e, 'stderr', None) or getattr(e, 'output', None) or 'No output'
                print(f"   Output: {output}", file=sys.stderr)
                return False
        else:
            print("⚠️ No requirements.txt found, skipping dependency installation")
            self.write_deps_stamp()
            return True

    def is_in_skill_venv(self) -> bool:
        """Check if we're already running in the skill's venv."""
        if hasattr(sys, 'real_prefix') or (hasattr(sys, 'base_prefix') and sys.base_prefix != sys.prefix):
            return Path(sys.prefix).resolve() == self.venv_dir.resolve()
        return False

    def get_python_executable(self) -> str:
        """Get the correct Python executable to use."""
        if self.venv_python.exists():
            return str(self.venv_python)
        return sys.executable

    def activate_instructions(self) -> str:
        """Get instructions for manual activation."""
        if os.name == 'nt':
            activate = self.venv_dir / "Scripts" / "activate.bat"
            return f"Run: {activate}"
        else:
            activate = self.venv_dir / "bin" / "activate"
            return f"Run: source {activate}"


def main() -> int:
    """Main entry point for environment setup."""
    parser = argparse.ArgumentParser(
        description='Setup NotebookLM skill environment'
    )

    parser.add_argument(
        '--check',
        action='store_true',
        help='Check if environment is set up'
    )

    parser.add_argument(
        '--force',
        action='store_true',
        help='Force reinstall dependencies and Chrome even if stamp matches'
    )

    args = parser.parse_args()

    env = SkillEnvironment()

    if args.check:
        if env.venv_dir.exists():
            print(f"✅ Virtual environment exists: {env.venv_dir}")
            print(f"   Python: {env.get_python_executable()}")
            print(f"   Deps stamp current: {'Yes' if env.is_deps_stamp_current() else 'No'}")
            print(f"   To activate manually: {env.activate_instructions()}")
        else:
            print("❌ No virtual environment found")
            print("   Run setup_environment.py to create it")
        return 0

    if env.ensure_venv(force_reinstall=args.force):
        print("\n✅ Environment ready!")
        print(f"   Virtual env: {env.venv_dir}")
        print(f"   Python: {env.get_python_executable()}")
        print(f"\nTo activate manually: {env.activate_instructions()}")
        print("Or run scripts via: python scripts/run.py <script_name>.py")
        return 0

    print("\n❌ Environment setup failed", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
