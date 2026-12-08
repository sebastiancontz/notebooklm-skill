import importlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import config
from scripts.browser_utils import profile_lock
from scripts.run import ALLOWED_SCRIPTS, STDLIB_ONLY_SCRIPTS, resolve_script_name
from scripts.setup_environment import SkillEnvironment

REPO_ROOT = Path(__file__).resolve().parent.parent


class ImportAndConfigTests(unittest.TestCase):
    def test_importing_scripts_package_has_no_venv_side_effects(self):
        import scripts  # noqa: F401

        self.assertFalse(hasattr(scripts, "ensure_venv_and_run"))
        with patch("venv.create") as mock_venv_create, patch("subprocess.run") as mock_run:
            importlib.reload(scripts)
        mock_venv_create.assert_not_called()
        mock_run.assert_not_called()

    def test_env_parsers_handle_valid_and_invalid_values(self):
        with patch.dict(
            os.environ,
            {
                "TEST_BOOL_ON": "Yes",
                "TEST_BOOL_OFF": "0",
                "TEST_INT_OK": "42",
                "TEST_INT_BAD": "abc",
                "TEST_FLOAT_OK": "7.5",
                "TEST_FLOAT_BAD": "nope",
            },
            clear=False,
        ):
            self.assertTrue(config._env_bool("TEST_BOOL_ON", False))
            self.assertFalse(config._env_bool("TEST_BOOL_OFF", True))
            self.assertEqual(config._env_int("TEST_INT_OK", 10), 42)
            self.assertEqual(config._env_int("TEST_INT_BAD", 10), 10)
            self.assertEqual(config._env_float("TEST_FLOAT_OK", 1.0), 7.5)
            self.assertEqual(config._env_float("TEST_FLOAT_BAD", 1.0), 1.0)


class RunWrapperAndEnvironmentTests(unittest.TestCase):
    def test_resolve_script_name_accepts_allowed_formats(self):
        self.assertEqual(resolve_script_name("ask_question"), "ask_question.py")
        self.assertEqual(resolve_script_name("scripts/notebook_manager.py"), "notebook_manager.py")
        self.assertEqual(resolve_script_name(r"scripts\cleanup_manager"), "cleanup_manager.py")
        self.assertIn("notebook_manager.py", STDLIB_ONLY_SCRIPTS)
        self.assertIn("ask_question.py", ALLOWED_SCRIPTS)

    def test_resolve_script_name_rejects_traversal_and_unknown_scripts(self):
        for bad in (
            "../etc/passwd",
            "scripts/../ask_question.py",
            "sub/script.py",
            "unknown_script.py",
            "",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    resolve_script_name(bad)

    def test_deps_stamp_tracks_requirements_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp)
            req = skill_dir / "requirements.txt"
            req.write_text("patchright==1.55.2\n", encoding="utf-8")

            env = SkillEnvironment(skill_dir=skill_dir)
            self.assertFalse(env.is_deps_stamp_current())

            env.write_deps_stamp()
            self.assertTrue(env.is_deps_stamp_current())

            req.write_text("patchright==1.56.0\n", encoding="utf-8")
            self.assertFalse(env.is_deps_stamp_current())

    def test_profile_lock_acquires_and_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / ".profile.lock"
            with profile_lock(lock_file=lock_path, timeout=1.0):
                self.assertTrue(lock_path.exists())
            with profile_lock(lock_file=lock_path, timeout=1.0):
                self.assertTrue(lock_path.exists())


if __name__ == "__main__":
    unittest.main()
