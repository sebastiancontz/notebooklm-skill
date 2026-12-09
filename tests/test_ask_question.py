from collections import Counter
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts.ask_question import (
    ANSWER_SETTLE_SECONDS,
    ANSWER_STALL_FALLBACK_SECONDS,
    HISTORY_EMPTY_GRACE_SECONDS,
    HISTORY_QUIET_SECONDS,
    clean_answer_text,
    completed_answer,
    completion_reason,
    count_turn_parts,
    extract_answer_text_from_html,
    find_current_turn,
    format_submit_diagnostics,
    history_is_settled,
    load_questions_from_file,
    main as ask_main,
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


class AnswerHtmlExtractionTests(unittest.TestCase):
    REAL_TURN_HTML = """
    <labs-tailwind-doc-viewer>
      <element-list-renderer>
        <thinking-chain-view>
          <div class="thinking-chain thinking-chain--collapsed">
            <button type="button" class="thinking-chain__header" aria-expanded="false">
              <div class="thinking-chain__title-wrapper">
                <span class="thinking-chain__title"> Thoughts </span>
              </div>
              <span class="thinking-chain__expand-btn">
                <mat-icon class="mat-icon google-symbols">expand_more</mat-icon>
              </span>
            </button>
          </div>
        </thinking-chain-view>
        <labs-tailwind-structural-element-view-v2>
          <paragraph-element-view>
            <div dir="auto" class="paragraph normal">
              <span>El </span><b>sobreajuste (</b><b class="italic">overfitting</b><b>)</b>
              <span> ocurre cuando un modelo sigue demasiado de cerca el ruido aleatorio de entrenamiento que no existe en el resto de la población</span>
              <span><button data-testid="citation-marker" class="citation-marker"><span aria-label="1: ISLP.pdf">1</span></button></span>
              <span><button class="citation-marker"><mat-icon class="mat-icon google-symbols">more_horiz</mat-icon></button></span>
              <span>. Como resultado, falla en datos nuevos</span>
              <span><button data-testid="citation-marker" class="citation-marker"><span>2</span></button></span>
              <span><button class="citation-marker"><mat-icon class="mat-icon google-symbols">more_horiz</mat-icon></button></span>
              <span>.</span>
            </div>
          </paragraph-element-view>
        </labs-tailwind-structural-element-view-v2>
      </element-list-renderer>
    </labs-tailwind-doc-viewer>
    """

    def test_strips_thinking_panel_material_icons_and_citation_chips_without_breaking_sentences(self):
        extracted = extract_answer_text_from_html(self.REAL_TURN_HTML)
        self.assertEqual(
            extracted,
            "El sobreajuste (overfitting) ocurre cuando un modelo sigue demasiado de cerca el ruido "
            "aleatorio de entrenamiento que no existe en el resto de la población. Como resultado, "
            "falla en datos nuevos.",
        )
        self.assertNotIn("Thoughts", extracted)
        self.assertNotIn("expand_more", extracted)
        self.assertNotIn("more_horiz", extracted)

    def test_preserves_legitimate_words_and_numbers_in_answer_prose(self):
        html = """
        <thinking-chain-view>
          <div class="thinking-chain">
            <button><span> Thoughts </span><mat-icon>expand_more</mat-icon></button>
          </div>
        </thinking-chain-view>
        <div class="paragraph normal">
          <span>El capítulo 1 y el capítulo 2 explican Thoughts en </span>
          <code>expand_more</code>
          <span> como términos reales</span>
          <button data-testid="citation-marker" class="citation-marker"><span>3</span></button>
          <span>.</span>
        </div>
        """
        extracted = extract_answer_text_from_html(html)
        self.assertEqual(
            extracted,
            "El capítulo 1 y el capítulo 2 explican Thoughts en `expand_more` como términos reales.",
        )

    def test_preserves_headings_lists_code_blocks_and_tables(self):
        html = """
        <thinking-chain-view>
          <button><span>Thoughts</span><mat-icon>expand_more</mat-icon></button>
        </thinking-chain-view>
        <div class="paragraph heading3" role="heading" aria-level="3">Resumen técnico</div>
        <ul>
          <li class="paragraph list-item normal"><b>Punto 1</b><span>: detalle</span><button class="citation-marker"><span>1</span></button></li>
          <li class="paragraph list-item normal"><span>Punto 2</span></li>
        </ul>
        <ol>
          <li class="paragraph list-item normal"><span>Paso A</span></li>
          <li class="paragraph list-item normal"><span>Paso B</span></li>
        </ol>
        <pre><button class="copy-btn"><mat-icon>copy</mat-icon></button><code>def fit(x):
    return x * 2</code></pre>
        <table>
          <tr><th>Modelo</th><th>Sesgo</th></tr>
          <tr><td>Lineal</td><td>Alto</td></tr>
        </table>
        """
        extracted = extract_answer_text_from_html(html)
        self.assertEqual(
            extracted,
            "Resumen técnico\n\n"
            "- Punto 1: detalle\n"
            "- Punto 2\n\n"
            "1. Paso A\n"
            "2. Paso B\n\n"
            "```\n"
            "def fit(x):\n"
            "    return x * 2\n"
            "```\n\n"
            "Modelo | Sesgo\n"
            "Lineal | Alto",
        )

    def test_thinking_only_html_returns_empty_and_incomplete_returns_none(self):
        only_thinking = (
            "<thinking-chain-view><div class='thinking-chain'>"
            "<button><span>Thoughts</span><mat-icon>expand_more</mat-icon></button>"
            "</div></thinking-chain-view>"
        )
        self.assertEqual(extract_answer_text_from_html(only_thinking), "")
        self.assertIsNone(completed_answer({"answer_html": only_thinking, "is_complete": True}))
        self.assertEqual(
            completed_answer({"answer_html": self.REAL_TURN_HTML, "is_complete": True}),
            extract_answer_text_from_html(self.REAL_TURN_HTML),
        )

    def test_cli_normal_json_and_questions_file_emit_identical_clean_answers(self):
        clean_1 = extract_answer_text_from_html(self.REAL_TURN_HTML)
        clean_2 = "La validación cruzada estima el error fuera de muestra."

        def fake_batch(**kwargs):
            self.assertFalse(kwargs["include_reminder"])
            return [clean_1, clean_2]

        with tempfile.TemporaryDirectory() as tmp:
            q_file = Path(tmp) / "questions.json"
            q_file.write_text('["Q1", "Q2"]', encoding="utf-8")

            with patch("scripts.ask_question.ask_notebooklm_batch", side_effect=fake_batch):
                # Standard CLI output with repeated --question
                stdout_normal = io.StringIO()
                with patch.object(sys, "argv", [
                    "ask_question.py",
                    "--notebook-url", "https://notebook.google.com/notebook/test",
                    "--question", "Q1",
                    "--question", "Q2",
                    "--no-reminder",
                ]), patch("sys.stdout", stdout_normal):
                    rc_normal = ask_main()

                # --json output with --questions-file
                stdout_json = io.StringIO()
                with patch.object(sys, "argv", [
                    "ask_question.py",
                    "--notebook-url", "https://notebook.google.com/notebook/test",
                    "--questions-file", str(q_file),
                    "--no-reminder",
                    "--json",
                ]), patch("sys.stdout", stdout_json):
                    rc_json = ask_main()

        self.assertEqual(rc_normal, 0)
        self.assertEqual(rc_json, 0)
        self.assertIn(clean_1, stdout_normal.getvalue())
        self.assertIn(clean_2, stdout_normal.getvalue())
        self.assertNotIn("Thoughts", stdout_normal.getvalue())
        self.assertNotIn("expand_more", stdout_normal.getvalue())
        self.assertNotIn("more_horiz", stdout_normal.getvalue())

        parsed = json.loads(stdout_json.getvalue())
        self.assertEqual([item["answer"] for item in parsed], [clean_1, clean_2])
        self.assertEqual([item["status"] for item in parsed], ["ok", "ok"])


if __name__ == "__main__":
    unittest.main()
