from collections import Counter
from pathlib import Path
import tempfile
import unittest

from scripts.ask_question import (
    ANSWER_SETTLE_SECONDS,
    ANSWER_STALL_FALLBACK_SECONDS,
    HISTORY_EMPTY_GRACE_SECONDS,
    HISTORY_QUIET_SECONDS,
    clean_answer_text,
    completed_answer,
    completion_reason,
    count_turn_parts,
    find_current_turn,
    format_submit_diagnostics,
    history_is_settled,
    load_questions_from_file,
    normalize_text,
)
from scripts.config import NOTEBOOKLM_AUTHENTICATED_URL_PATTERN, NOTEBOOKLM_URL_PATTERN


class FindCurrentTurnTests(unittest.TestCase):
    before_turns = [
        {"index": 0, "prompt": "Historical question", "answer": "Historical answer"}
    ]
    before_counts = (1, 1)
    before_prompt_counter = Counter(
        normalize_text(turn["prompt"]) for turn in before_turns
    )

    def associate(self, turns, target_prompt="Submitted question"):
        return find_current_turn(
            turns,
            self.before_counts,
            self.before_prompt_counter,
            target_prompt,
        )

    def test_exact_prompt_match(self):
        expected = {
            "index": 1,
            "prompt": "Submitted question",
            "answer": "Current answer",
        }

        turn, association = self.associate(self.before_turns + [expected])

        self.assertEqual((turn, association), (expected, "text"))

    def test_position_fallback_when_both_counts_increase_by_one(self):
        expected = {
            "index": 1,
            "prompt": "Submitted question more_horiz",
            "answer": "Recovered answer",
        }

        turn, association = self.associate(self.before_turns + [expected])

        self.assertEqual((turn, association), (expected, "position"))

    def test_unchanged_prompt_count_means_not_sent(self):
        turn, association = self.associate(self.before_turns)

        self.assertIsNone(turn)
        self.assertEqual(association, "not_sent")

    def test_empty_response_is_pending(self):
        turns = self.before_turns + [
            {"index": 1, "prompt": "Submitted question more_horiz", "answer": ""}
        ]

        turn, association = self.associate(turns)

        self.assertIsNone(turn)
        self.assertEqual(association, "pending")


class NotebookLMUrlPatternTests(unittest.TestCase):
    def test_accepts_both_domains_and_rejects_lookalikes(self):
        for url in (
            "https://notebooklm.google.com/notebook/id",
            "https://notebook.google.com/notebook/id",
        ):
            self.assertRegex(url, NOTEBOOKLM_URL_PATTERN)

        for url in (
            "https://evil.example/?next=https://notebook.google.com/notebook/id",
            "https://notebook.google.com.evil.example/notebook/id",
        ):
            self.assertNotRegex(url, NOTEBOOKLM_URL_PATTERN)

    def test_authenticated_pattern_rejects_public_landing(self):
        for url in (
            "https://notebook.google.com/",
            "https://notebooklm.google.com/?authuser=0",
            "https://notebook.google.com/notebook/id",
        ):
            self.assertRegex(url, NOTEBOOKLM_AUTHENTICATED_URL_PATTERN)

        for url in (
            "https://notebook.google.com/trynow",
            "https://accounts.google.com/v3/signin/identifier?continue=https://notebook.google.com/",
            "https://notebook.google.com.evil.example/",
        ):
            self.assertNotRegex(url, NOTEBOOKLM_AUTHENTICATED_URL_PATTERN)


class HistorySettleTests(unittest.TestCase):
    def settled(self, **overrides):
        state = dict(
            loading=False,
            seen_loader=False,
            quiet_for=HISTORY_QUIET_SECONDS,
            turn_count=0,
            elapsed=0.0,
        )
        state.update(overrides)
        return history_is_settled(**state)

    def test_visible_loader_never_settles(self):
        self.assertFalse(self.settled(loading=True, seen_loader=True, turn_count=10, elapsed=99))

    def test_transient_empty_history_without_loader_waits_for_grace(self):
        # Observado en vivo: input visible ~2 s antes de que el historial aparezca
        self.assertFalse(self.settled(elapsed=2.0))
        self.assertTrue(self.settled(elapsed=HISTORY_EMPTY_GRACE_SECONDS))

    def test_loader_seen_and_hidden_settles_even_when_empty(self):
        self.assertTrue(self.settled(seen_loader=True, elapsed=1.0))

    def test_loaded_history_settles_after_quiet_window(self):
        self.assertFalse(self.settled(turn_count=10, quiet_for=0.2, elapsed=1.0))
        self.assertTrue(self.settled(turn_count=10, elapsed=1.0))


class CompletionReasonTests(unittest.TestCase):
    def reason(self, turn, generating=False, stop_seen=True, stable_for=0.0):
        return completion_reason(
            turn, generating=generating, stop_seen=stop_seen, stable_for=stable_for
        )

    def test_action_bar_completes_immediately(self):
        turn = {"answer": "Respuesta final.", "has_actions": True}
        self.assertEqual(self.reason(turn, generating=True), "actions")

    def test_thinking_or_empty_answer_is_never_complete(self):
        for turn in (
            {"answer": "Analyzing your files...", "is_thinking": True, "has_actions": True},
            {"answer": "", "has_actions": True},
        ):
            with self.subTest(turn=turn):
                self.assertIsNone(self.reason(turn, stable_for=999))

    def test_stop_button_gone_completes_after_settle_without_action_bar(self):
        turn = {"answer": "Respuesta final.", "has_actions": False}
        self.assertIsNone(self.reason(turn, generating=True, stable_for=999))
        self.assertIsNone(self.reason(turn, stable_for=ANSWER_SETTLE_SECONDS / 2))
        self.assertEqual(self.reason(turn, stable_for=ANSWER_SETTLE_SECONDS), "stopped")

    def test_stall_fallback_only_when_no_stop_signal_was_ever_seen(self):
        turn = {"answer": "OBJETIVO-PASO: Paso 2, debido a que el", "has_actions": False}
        self.assertIsNone(self.reason(turn, stop_seen=False, stable_for=ANSWER_SETTLE_SECONDS))
        self.assertEqual(
            self.reason(turn, stop_seen=False, stable_for=ANSWER_STALL_FALLBACK_SECONDS),
            "stalled",
        )


class CompletedAnswerTests(unittest.TestCase):
    def test_rejects_reasoning_chips_and_accepts_completed_answer(self):
        chips = (
            "Evaluating the Context... expand_more",
            "Listed files... expand_more",
            "Initiating the Analysis... expand_more",
            "Defining the Objective... expand_more",
            "Developing Collection Analysis... expand_more",
        )

        for text in chips:
            with self.subTest(text=text):
                self.assertIsNone(completed_answer({
                    "answer": text,
                    "is_complete": False,
                }))

        self.assertEqual(
            completed_answer({
                "answer": "Thoughts expand_more\nComplete answer body.",
                "is_complete": True,
            }),
            "Thoughts expand_more\nComplete answer body.",
        )

    def test_preserves_multiline_formatting_and_code_blocks(self):
        raw = "Intro line.\r\n\r\n\r\n- Item 1  \n- Item 2\n\n```python\nprint('hi')\n```\n"
        self.assertEqual(
            completed_answer({"answer": raw, "is_complete": True}),
            "Intro line.\n\n- Item 1\n- Item 2\n\n```python\nprint('hi')\n```",
        )
        self.assertEqual(clean_answer_text("  line 1  \r\n\r\n\r\n\r\nline 2  "), "line 1\n\nline 2")

    def test_count_turn_parts_supports_has_answer_flag(self):
        turns = [
            {"prompt": "Q1", "answer": "", "has_answer": True},
            {"prompt": "Q2", "answer": "A2", "has_answer": True},
            {"prompt": "Q3", "answer": "", "has_answer": False},
        ]
        self.assertEqual(count_turn_parts(turns), (3, 2))

    def test_rejects_stable_but_incomplete_body(self):
        self.assertIsNone(completed_answer({
            "answer": "OBJETIVO-PASO: Paso 2, debido a que el objetivo declara evaluar el",
            "is_complete": False,
        }))


class QuestionsFileTests(unittest.TestCase):
    def test_loads_plain_lines_and_ignores_blank_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "questions.txt"
            path.write_text("\nFirst question?\n\n  Second question?  \n", encoding="utf-8")
            self.assertEqual(
                load_questions_from_file(path),
                ["First question?", "Second question?"],
            )

    def test_loads_json_array_of_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "questions.json"
            path.write_text('["Q1", "  Q2  ", ""]', encoding="utf-8")
            self.assertEqual(load_questions_from_file(path), ["Q1", "Q2"])

    def test_rejects_empty_or_invalid_questions_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_path = Path(tmp) / "empty.txt"
            empty_path.write_text("   \n\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_questions_from_file(empty_path)

            bad_json = Path(tmp) / "bad.json"
            bad_json.write_text("[1, 2]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_questions_from_file(bad_json)


class SubmitDiagnosticsTests(unittest.TestCase):
    def test_reports_observed_state_without_inventing_a_length_limit(self):
        report = format_submit_diagnostics("Pregunta breve de 33 caracteres", {
            "input": {
                "value": "Pregunta breve de 33 caracteres",
                "maxLength": -1,
                "classes": ["ng-dirty", "ng-valid"],
            },
            "button": {
                "disabled": True,
                "disabledAttribute": "",
                "ariaLabel": "Send",
            },
            "notices": [],
        })

        self.assertIn("sin maxlength", report)
        self.assertIn("disabled=True", report)
        self.assertIn("cuota u otra restricción", report)
        self.assertNotIn("excede", report)

    def test_flags_only_the_observed_angular_and_maxlength_signals(self):
        report = format_submit_diagnostics("12345", {
            "input": {
                "value": "12345",
                "maxLength": 5,
                "classes": ["ng-pristine", "ng-invalid"],
            },
            "button": {"disabled": True, "disabledAttribute": "", "ariaLabel": "Send"},
            "notices": ["Maximum length reached"],
        })

        self.assertIn("Angular no registró", report)
        self.assertIn("alcanzó el maxlength real", report)
        self.assertIn("Aviso visible: Maximum length reached", report)


if __name__ == "__main__":
    unittest.main()
