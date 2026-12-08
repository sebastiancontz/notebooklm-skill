import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts.notebook_manager import (
    NotebookLibrary,
    slugify_notebook_id,
    validate_notebook_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class SlugAndUrlValidationTests(unittest.TestCase):
    def test_slugify_normalizes_accents_symbols_and_spaces(self):
        self.assertEqual(slugify_notebook_id("Guía API / v2 (Core)!"), "guia-api-v2-core")
        self.assertEqual(slugify_notebook_id("my_react_docs"), "my-react-docs")

    def test_slugify_rejects_empty_output(self):
        with self.assertRaises(ValueError):
            slugify_notebook_id("!!!")

    def test_validate_notebook_url_accepts_valid_domains_and_rejects_invalid(self):
        self.assertEqual(
            validate_notebook_url("  https://notebook.google.com/notebook/abc  "),
            "https://notebook.google.com/notebook/abc",
        )
        self.assertEqual(
            validate_notebook_url("https://notebooklm.google.com/notebook/abc"),
            "https://notebooklm.google.com/notebook/abc",
        )
        for bad in (
            "http://notebook.google.com/notebook/abc",
            "https://evil.example/?next=https://notebook.google.com/",
            "not-a-url",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_notebook_url(bad)


class NotebookLibraryTests(unittest.TestCase):
    def test_crud_search_stats_and_atomic_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib_file = Path(tmp) / "library.json"
            lib = NotebookLibrary(library_file=lib_file)

            nb1 = lib.add_notebook(
                url="https://notebook.google.com/notebook/1",
                name="React Docs",
                description="React hooks and concurrency",
                topics=["react", "hooks"],
                content_types=["docs"],
                use_cases=["frontend"],
                tags=["ui"],
            )
            self.assertEqual(nb1["id"], "react-docs")
            self.assertEqual(lib.get_active_notebook()["id"], "react-docs")

            nb2 = lib.add_notebook(
                url="https://notebooklm.google.com/notebook/2",
                name="Python Guide",
                description="Asyncio and typing",
                topics=["python", "typing"],
            )
            self.assertEqual(len(lib.list_notebooks()), 2)

            # Duplicate ID fails
            with self.assertRaises(ValueError):
                lib.add_notebook(
                    url="https://notebook.google.com/notebook/3",
                    name="React Docs!",
                    description="Dup",
                    topics=["react"],
                )

            # Search & update
            matches = lib.search_notebooks("asyncio")
            self.assertEqual([m["id"] for m in matches], ["python-guide"])

            updated = lib.update_notebook("python-guide", use_cases=["backend"], tags=["py"])
            self.assertEqual(updated["use_cases"], ["backend"])
            self.assertEqual(updated["tags"], ["py"])

            # Activate & increment
            lib.select_notebook("python-guide")
            self.assertEqual(lib.get_active_notebook()["id"], "python-guide")
            lib.increment_use_count("python-guide")
            stats = lib.get_stats()
            self.assertEqual(stats["total_notebooks"], 2)
            self.assertEqual(stats["total_use_count"], 1)
            self.assertEqual(stats["most_used_notebook"]["id"], "python-guide")

            # Remove active switches active to remaining notebook
            self.assertTrue(lib.remove_notebook("python-guide"))
            self.assertEqual(lib.get_active_notebook()["id"], nb1["id"])
            self.assertFalse(lib.remove_notebook("nonexistent"))

            # Reload from disk and verify no leftover temp files
            reloaded = NotebookLibrary(library_file=lib_file)
            self.assertEqual([n["id"] for n in reloaded.list_notebooks()], ["react-docs"])
            leftover_tmps = list(Path(tmp).glob("*.tmp"))
            self.assertEqual(leftover_tmps, [])

    def test_corrupted_json_resets_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib_file = Path(tmp) / "library.json"
            lib_file.write_text("{corrupt json", encoding="utf-8")
            lib = NotebookLibrary(library_file=lib_file)
            self.assertEqual(lib.list_notebooks(), [])
            self.assertIsNone(lib.active_notebook_id)

    def test_cli_returns_nonzero_on_missing_remove(self):
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "notebook_manager.py"), "remove", "--id", "does-not-exist-xyz"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
