from pathlib import Path
import tempfile
import unittest

from scripts.cleanup_manager import CleanupManager


class CleanupManagerTests(unittest.TestCase):
    def _populate_data_dir(self, data_dir: Path) -> None:
        browser_state = data_dir / "browser_state"
        profile_dir = browser_state / "browser_profile"
        profile_dir.mkdir(parents=True)
        (browser_state / "state.json").write_text('{"cookies": []}', encoding="utf-8")
        (profile_dir / "Cookies").write_bytes(b"1234567890")
        (data_dir / "library.json").write_text('{"notebooks": {}}', encoding="utf-8")
        (data_dir / "auth_info.json").write_text('{"authenticated_at": 1}', encoding="utf-8")
        (data_dir / "extra.log").write_text("log", encoding="utf-8")

    def test_dry_run_and_preserve_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            self._populate_data_dir(data_dir)
            manager = CleanupManager(data_dir=data_dir)

            preview = manager.get_cleanup_paths(preserve_library=True)
            self.assertEqual(preview["categories"]["library"], [])
            self.assertNotIn("sessions", preview["categories"])
            self.assertGreater(preview["total_items"], 0)

            dry = manager.perform_cleanup(preserve_library=True, dry_run=True)
            self.assertTrue(dry["dry_run"])
            self.assertTrue((data_dir / "library.json").exists())
            self.assertTrue((data_dir / "auth_info.json").exists())

            result = manager.perform_cleanup(preserve_library=True, dry_run=False)
            self.assertEqual(result["failed_count"], 0)
            self.assertTrue((data_dir / "library.json").exists())
            self.assertFalse((data_dir / "auth_info.json").exists())
            self.assertFalse((data_dir / "extra.log").exists())
            self.assertTrue((data_dir / "browser_state").exists())
            self.assertEqual(list((data_dir / "browser_state").iterdir()), [])

    def test_full_cleanup_removes_library_and_ignores_symlink_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            self._populate_data_dir(data_dir)

            outside_file = root / "keep_me.txt"
            outside_file.write_text("do not delete target", encoding="utf-8")
            link_path = data_dir / "linked_file.txt"
            link_path.symlink_to(outside_file)

            manager = CleanupManager(data_dir=data_dir)
            self.assertEqual(manager._get_size(link_path), 0)

            result = manager.perform_cleanup(preserve_library=False, dry_run=False)
            self.assertEqual(result["failed_count"], 0)
            self.assertFalse((data_dir / "library.json").exists())
            self.assertFalse(link_path.exists())
            self.assertTrue(outside_file.exists())


if __name__ == "__main__":
    unittest.main()
