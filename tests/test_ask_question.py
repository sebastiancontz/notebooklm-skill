import unittest
from collections import Counter

from scripts.ask_question import (
    completed_answer,
    find_current_turn,
    format_submit_diagnostics,
    normalize_text,
    update_history_stability,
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


class HistoryStabilityTests(unittest.TestCase):
    def test_transient_empty_history_does_not_settle(self):
        empty_snapshot = (Counter(), 0, 0)
        loaded_snapshot = (Counter({"Historical question": 10}), 10, 10)

        stable_polls, settled = update_history_stability(
            empty_snapshot, empty_snapshot, 0
        )
        self.assertEqual((stable_polls, settled), (1, False))

        stable_polls, settled = update_history_stability(
            empty_snapshot, loaded_snapshot, stable_polls
        )
        self.assertEqual((stable_polls, settled), (0, False))

        stable_polls, settled = update_history_stability(
            loaded_snapshot, loaded_snapshot, stable_polls
        )
        self.assertEqual((stable_polls, settled), (1, False))

        self.assertEqual(
            update_history_stability(loaded_snapshot, loaded_snapshot, stable_polls),
            (2, True),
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
            "Thoughts expand_more Complete answer body.",
        )

    def test_rejects_stable_but_incomplete_body(self):
        self.assertIsNone(completed_answer({
            "answer": "OBJETIVO-PASO: Paso 2, debido a que el objetivo declara evaluar el",
            "is_complete": False,
        }))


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
