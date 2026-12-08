from pathlib import Path
import tempfile
import unittest

from scripts.auth_manager import AuthManager


class AuthManagerTests(unittest.TestCase):
    def test_auth_state_lifecycle_without_browser(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            auth = AuthManager(data_dir=data_dir)

            self.assertFalse(auth.is_authenticated())
            info_empty = auth.get_auth_info()
            self.assertFalse(info_empty["authenticated"])
            self.assertFalse(info_empty["state_exists"])

            auth.state_file.write_text('{"cookies": [{"name": "SID"}]}', encoding="utf-8")
            auth._save_auth_info()

            self.assertTrue(auth.is_authenticated())
            info_saved = auth.get_auth_info()
            self.assertTrue(info_saved["authenticated"])
            self.assertTrue(info_saved["state_exists"])
            self.assertIn("authenticated_at", info_saved)
            self.assertIn("state_age_hours", info_saved)
            self.assertEqual(list(data_dir.glob("*.tmp")), [])

            self.assertTrue(auth.clear_auth())
            self.assertFalse(auth.is_authenticated())
            self.assertFalse(auth.auth_info_file.exists())
            self.assertTrue(auth.browser_state_dir.exists())


if __name__ == "__main__":
    unittest.main()
