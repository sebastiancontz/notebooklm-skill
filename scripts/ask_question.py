#!/usr/bin/env python3
"""
Simple NotebookLM Question Interface
Based on MCP server implementation - simplified without persistent server sessions

Implements hybrid auth approach:
- Persistent browser profile (user_data_dir) for fingerprint consistency
- Manual cookie injection from state.json for session cookies (Playwright bug workaround)
See: https://github.com/microsoft/playwright/issues/36139
"""

from __future__ import annotations

import argparse
from collections import Counter
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

if __package__:
    from .auth_manager import AuthManager
    from .browser_utils import BrowserFactory, StealthUtils
    from .config import (
        DEFAULT_HEADLESS,
        DEFAULT_NOTEBOOK_ID,
        NOTEBOOKLM_AUTHENTICATED_URL_PATTERN,
        NOTEBOOKLM_DEBUG,
        PAGE_LOAD_TIMEOUT,
        QUERY_INPUT_SELECTORS,
        QUERY_TIMEOUT_SECONDS,
        SHOW_BROWSER_DEFAULT,
    )
    from .notebook_manager import NotebookLibrary
else:
    SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from auth_manager import AuthManager
    from browser_utils import BrowserFactory, StealthUtils
    from config import (
        DEFAULT_HEADLESS,
        DEFAULT_NOTEBOOK_ID,
        NOTEBOOKLM_AUTHENTICATED_URL_PATTERN,
        NOTEBOOKLM_DEBUG,
        PAGE_LOAD_TIMEOUT,
        QUERY_INPUT_SELECTORS,
        QUERY_TIMEOUT_SECONDS,
        SHOW_BROWSER_DEFAULT,
    )
    from notebook_manager import NotebookLibrary


# Follow-up reminder (adapted from MCP server for stateless operation)
# Since we don't have persistent sessions, we encourage comprehensive questions
FOLLOW_UP_REMINDER = (
    "\n\nEXTREMELY IMPORTANT: Is that ALL you need to know? "
    "You can always ask another question! Think about it carefully: "
    "before you reply to the user, review their original request and this answer. "
    "If anything is still unclear or missing, ask me another comprehensive question "
    "that includes all necessary context (since each question opens a new browser session)."
)

# Tiempos de espera (segundos). Polling corto: page.evaluate es barato frente a la latencia.
POLL_SECONDS = 0.25
HISTORY_QUIET_SECONDS = 0.6
HISTORY_EMPTY_GRACE_SECONDS = 4.0
HISTORY_SETTLE_MAX_SECONDS = 12.0
SEND_DISABLED_SECONDS = 1.0
SEND_BUTTON_TIMEOUT_SECONDS = 8.0
SUBMIT_CONFIRMATION_SECONDS = 10.0
ANSWER_SETTLE_SECONDS = 1.0
ANSWER_STALL_FALLBACK_SECONDS = 30.0

_JS_HELPERS = """
    const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
    const visible = (element) => Boolean(
        element && (element.offsetWidth || element.offsetHeight || element.getClientRects().length)
    );
    const iconNames = (button) => Array.from(button.querySelectorAll('mat-icon, [fonticon]'))
        .map((icon) => clean(icon.getAttribute('fonticon') || icon.textContent));
    const isSendButton = (button) => {
        const label = button.getAttribute('aria-label') || '';
        const names = iconNames(button);
        return /send|submit/i.test(label)
            || names.some((name) => ['send', 'arrow_forward', 'arrow_upward'].includes(name));
    };
    const EXCLUDED_ANSWER_SELECTOR = [
        'thinking-chain-view',
        '.thinking-chain',
        '.thinking-message',
        '.thinking-animation',
        'mat-icon',
        '.mat-icon',
        '.google-symbols',
        '.material-icons',
        '[class*="material-symbols"]',
        '[fonticon]',
        'button',
        '.citation-marker',
        '[data-testid="citation-marker"]',
        'chat-actions',
        '.actions-container',
        '.message-actions',
        'nb-button',
        'nb-icon-button',
        'debug-log-link',
        'follow-up',
        'script',
        'style',
        'svg',
    ].join(', ');
    const hasCleanAnswerText = (answerEl) => {
        if (!answerEl) return false;
        const clone = answerEl.cloneNode(true);
        clone.querySelectorAll(EXCLUDED_ANSWER_SELECTOR).forEach((el) => el.remove());
        return Boolean(clean(clone.textContent));
    };
"""

# Snapshot del chat en una sola llamada: turnos, si está generando y si el historial carga.
# Las señales de "terminado" se excluyen del cuerpo de la respuesta para que un botón
# "copiar" de un bloque de código no marque la respuesta como completa a mitad del stream.
# Acepta answerStartIndex para omitir la serialización completa de turnos históricos en cada poll.
CHAT_STATE_JS = f"""(answerStartIndex) => {{
{_JS_HELPERS}
    const startIdx = typeof answerStartIndex === 'number' ? answerStartIndex : 0;
    const ACTION_ICONS = ['content_copy', 'copy_all', 'copy', 'thumb_up', 'thumb_down'];
    const ACTION_LABEL = /copy model response|rate response|copiar|calificar/i;
    const turns = Array.from(document.querySelectorAll('.chat-message-pair'))
        .map((pair, index) => {{
            const promptEl = pair.querySelector('.from-user-container .message-text-content');
            const answerContainer = pair.querySelector('.to-user-container');
            const answerEl = answerContainer
                ? answerContainer.querySelector('.message-text-content')
                : null;
            const hasAnswer = hasCleanAnswerText(answerEl);
            const includeDetails = index >= startIdx;
            let hasActions = false;
            let isThinking = false;
            if (includeDetails && answerContainer) {{
                const outsideBody = (element) => !answerEl || !answerEl.contains(element);
                hasActions = (
                    Array.from(answerContainer.querySelectorAll('chat-actions')).some(outsideBody)
                    || Array.from(answerContainer.querySelectorAll('button'))
                        .filter(outsideBody)
                        .some((button) => ACTION_LABEL.test(button.getAttribute('aria-label') || '')
                            || iconNames(button).some((name) => ACTION_ICONS.includes(name)))
                );
                isThinking = Boolean(answerContainer.querySelector(
                    '.thinking-animation, .thinking-message'
                ));
            }}
            return {{
                index,
                prompt: clean(promptEl ? promptEl.innerText : ''),
                answer: '',
                answer_html: includeDetails && answerEl ? answerEl.innerHTML : '',
                has_answer: hasAnswer,
                has_actions: hasActions,
                is_thinking: isThinking,
            }};
        }})
        .filter((turn) => turn.prompt || turn.has_answer);
    const queryBox = document.querySelector('query-box') || document;
    const generating = Array.from(queryBox.querySelectorAll('button'))
        .filter(visible)
        .some((button) => /stop|detener/i.test(button.getAttribute('aria-label') || '')
            || iconNames(button).some((name) => ['stop', 'stop_circle'].includes(name)));
    const historyLoading = Array.from(
        document.querySelectorAll('.chat-history-loading, [class*="chat-history-loading"]')
    ).some(visible);
    return {{turns, generating, history_loading: historyLoading}};
}}"""

SEND_BUTTON_FINDER_JS = f"""() => {{
{_JS_HELPERS}
    const candidates = Array.from(document.querySelectorAll('button')).filter(isSendButton);
    return candidates.find(visible) || candidates[0] || null;
}}"""

SUBMIT_STATE_JS = f"""(selector) => {{
{_JS_HELPERS}
    const input = document.querySelector(selector);
    const buttons = Array.from(document.querySelectorAll('button'));
    const button = buttons.find((candidate) => visible(candidate) && isSendButton(candidate));
    const container = input
        ? input.closest('chat-panel, .chat-panel, [class*="chat"]')
            || (input.parentElement ? input.parentElement.parentElement : null)
        : document.body;
    const notices = container
        ? Array.from(container.querySelectorAll(
            '[role="alert"], [aria-live], .mat-mdc-form-field-error, .mat-mdc-form-field-hint'
        ))
            .filter(visible)
            .map((element) => clean(element.innerText))
            .filter(Boolean)
            .slice(0, 3)
        : [];
    return {{
        input: input ? {{
            value: input.value || '',
            maxLength: input.maxLength,
            classes: Array.from(input.classList),
        }} : null,
        button: button ? {{
            disabled: button.disabled,
            disabledAttribute: button.getAttribute('disabled'),
            ariaLabel: button.getAttribute('aria-label'),
        }} : null,
        notices,
    }};
}}"""


_VOID_HTML_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
})
_EXCLUDED_HTML_TAGS = frozenset({
    "thinking-chain-view", "mat-icon", "button", "chat-actions",
    "nb-button", "nb-icon-button", "debug-log-link", "follow-up",
    "script", "style", "svg",
})
_EXCLUDED_HTML_CLASSES = frozenset({
    "thinking-chain", "thinking-message", "thinking-animation",
    "citation-marker", "mat-icon", "google-symbols", "material-icons",
    "actions-container", "message-actions",
})
_BLOCK_HTML_TAGS = frozenset({
    "p", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6",
})
_PUNCTUATION_NO_LEADING_SPACE = frozenset(".,;:!?)]}")


class _AnswerHTMLParser(HTMLParser):
    """Extract clean answer text and Markdown formatting from NotebookLM HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: List[str] = []
        self._skip_depth = 0
        self._tag_stack: List[Tuple[str, bool, bool]] = []
        self._list_stack: List[List[Any]] = []
        self._pre_depth = 0
        self._inline_code_depth = 0
        self._inline_code_parts: List[str] = []
        self._table_depth = 0
        self._table_row_cells = 0
        self._just_skipped_inline = False
        self._at_list_item_start = False

    def _current_text(self) -> str:
        return "".join(self._parts)

    def _ensure_newlines(self, count: int) -> None:
        if not self._parts:
            return
        text = self._current_text()
        if not text.strip():
            self._parts.clear()
            return
        trailing = len(text) - len(text.rstrip("\n"))
        if trailing < count:
            self._parts.append("\n" * (count - trailing))

    def _ensure_block_break(self) -> None:
        if self._at_list_item_start or self._table_depth > 0:
            return
        self._ensure_newlines(2)

    @staticmethod
    def _is_excluded(tag: str, attr_map: Dict[str, Optional[str]], classes: set) -> bool:
        if tag in _EXCLUDED_HTML_TAGS:
            return True
        if attr_map.get("data-testid") == "citation-marker":
            return True
        if "fonticon" in attr_map:
            return True
        if classes & _EXCLUDED_HTML_CLASSES:
            return True
        return any(cls.startswith("material-symbols") for cls in classes)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        if tag in _VOID_HTML_TAGS:
            if self._skip_depth == 0:
                if tag == "br":
                    self._parts.append("\n")
                    self._just_skipped_inline = False
                elif tag == "hr":
                    self._ensure_block_break()
                    self._parts.append("---\n\n")
                    self._just_skipped_inline = False
            return

        attr_map = dict(attrs)
        classes = set((attr_map.get("class") or "").split())

        if self._skip_depth > 0 or self._is_excluded(tag, attr_map, classes):
            self._skip_depth += 1
            self._tag_stack.append((tag, True, False))
            return

        is_block = False
        if tag == "pre":
            if self._pre_depth == 0:
                self._ensure_block_break()
                self._parts.append("```\n")
            self._pre_depth += 1
        elif tag == "code" and self._pre_depth == 0:
            if self._inline_code_depth == 0:
                self._inline_code_parts = []
            self._inline_code_depth += 1
        elif tag in ("ul", "ol"):
            if not self._list_stack:
                self._ensure_block_break()
            self._list_stack.append([tag, 0])
        elif tag == "li":
            if self._list_stack:
                self._list_stack[-1][1] += 1
                list_type, item_num = self._list_stack[-1]
            else:
                list_type, item_num = "ul", 1
            if self._parts:
                self._ensure_newlines(1)
            indent = "  " * max(0, len(self._list_stack) - 1)
            prefix = "- " if list_type == "ul" else f"{item_num}. "
            self._parts.append(f"{indent}{prefix}")
            self._at_list_item_start = True
            self._just_skipped_inline = False
        elif tag == "table":
            self._ensure_block_break()
            self._table_depth += 1
        elif tag == "tr":
            self._table_row_cells = 0
            if self._parts and not self._current_text().endswith("\n"):
                self._parts.append("\n")
        elif tag in ("th", "td"):
            if self._table_row_cells > 0:
                self._parts.append(" | ")
            self._table_row_cells += 1
        elif tag in _BLOCK_HTML_TAGS or (
            tag == "div" and ("paragraph" in classes or attr_map.get("role") == "heading")
        ):
            is_block = True
            self._ensure_block_break()

        self._tag_stack.append((tag, False, is_block))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_HTML_TAGS:
            return

        was_skipped = False
        is_block = False
        if self._tag_stack:
            _, was_skipped, is_block = self._tag_stack.pop()

        if was_skipped:
            self._skip_depth = max(0, self._skip_depth - 1)
            if self._skip_depth == 0:
                self._just_skipped_inline = True
            return

        if self._skip_depth > 0:
            return

        if tag == "pre" and self._pre_depth > 0:
            self._pre_depth -= 1
            if self._pre_depth == 0:
                self._ensure_newlines(1)
                self._parts.append("```\n\n")
                self._at_list_item_start = False
        elif tag == "code" and self._pre_depth == 0 and self._inline_code_depth > 0:
            self._inline_code_depth -= 1
            if self._inline_code_depth == 0:
                code_text = re.sub(r"[ \t\r\n\xa0]+", " ", "".join(self._inline_code_parts)).strip()
                self._inline_code_parts = []
                if code_text:
                    self._emit_inline_text(f"`{code_text}`")
        elif tag in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            if not self._list_stack:
                self._ensure_newlines(2)
        elif tag == "li":
            self._at_list_item_start = False
            self._ensure_newlines(1)
        elif tag == "tr":
            self._ensure_newlines(1)
        elif tag == "table":
            if self._table_depth > 0:
                self._table_depth -= 1
            self._ensure_newlines(2)
        elif is_block:
            self._ensure_block_break()

    def _emit_inline_text(self, text: str) -> None:
        if not text:
            return

        if not text.strip():
            current = self._current_text()
            if not current or current.endswith("\n") or self._at_list_item_start:
                return
            if current.endswith(" "):
                return
            self._parts.append(" ")
            return

        if self._just_skipped_inline:
            self._just_skipped_inline = False
            if text[0] in _PUNCTUATION_NO_LEADING_SPACE:
                while self._parts and self._parts[-1].endswith(" "):
                    trimmed = self._parts[-1][:-1]
                    if trimmed:
                        self._parts[-1] = trimmed
                        break
                    self._parts.pop()
            elif text.startswith(" ") and self._current_text().endswith(" "):
                text = text.lstrip(" ")

        if self._at_list_item_start:
            text = text.lstrip(" ")
            if not text:
                return
            self._at_list_item_start = False
        elif text.startswith(" ") and (not self._parts or self._current_text().endswith((" ", "\n"))):
            text = text.lstrip(" ")
            if not text:
                return

        self._parts.append(text)

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return

        if self._pre_depth > 0:
            self._parts.append(data.replace("\r\n", "\n").replace("\r", "\n"))
            self._at_list_item_start = False
            self._just_skipped_inline = False
            return

        if self._inline_code_depth > 0:
            self._inline_code_parts.append(data)
            return

        collapsed = re.sub(r"[ \t\r\n\xa0]+", " ", data)
        self._emit_inline_text(collapsed)

    def get_text(self) -> str:
        return clean_answer_text("".join(self._parts))


def extract_answer_text_from_html(html: Optional[str]) -> str:
    """Extract clean answer prose and Markdown from NotebookLM's answer HTML."""
    if not html:
        return ""
    parser = _AnswerHTMLParser()
    parser.feed(html)
    parser.close()
    return parser.get_text()


def _hydrate_turn_answers(turns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Populate clean answer text from answer_html on turns returned by CHAT_STATE_JS."""
    for turn in turns:
        answer_html = turn.get("answer_html")
        if answer_html:
            turn["answer"] = extract_answer_text_from_html(answer_html)
    return turns


def normalize_text(text: Optional[str]) -> str:
    """Collapse all whitespace into single spaces for comparisons and matching."""
    return re.sub(r"\s+", " ", (text or "")).strip()


def clean_answer_text(text: Optional[str]) -> str:
    """Clean answer text while preserving paragraphs, lists, tables, and code blocks."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    normalized = re.sub(r"[ \t]+\n", "\n", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def preview(text: Optional[str], max_len: int = 90) -> str:
    text = normalize_text(text)
    return text if len(text) <= max_len else text[:max_len - 3] + "..."


def make_debug_logger(enabled: bool) -> Callable[[str], None]:
    """Return a logger that writes diagnostics to stderr when enabled."""
    def log(message: str) -> None:
        if enabled:
            print(message, file=sys.stderr)
    return log


def count_turn_parts(turns: List[Dict[str, Any]]) -> Tuple[int, int]:
    prompts = sum(1 for turn in turns if turn.get("prompt"))
    answers = sum(1 for turn in turns if turn.get("has_answer") or turn.get("answer"))
    return prompts, answers


def history_is_settled(*, loading: bool, seen_loader: bool, quiet_for: float, turn_count: int, elapsed: float) -> bool:
    """Decide si el historial del chat ya cargó, sin esperas fijas.

    Observado en vivo (2026-11): el input aparece ~1 s antes que el historial, que llega en
    un solo bloque mientras `.chat-history-loading` está visible. Señales, en orden:
    - Spinner visible: aún cargando.
    - Snapshot cambiando: esperar HISTORY_QUIET_SECONDS sin cambios.
    - Spinner visto y ya oculto, o turnos presentes: cargado.
    - Sin spinner ni turnos (selector renombrado o cuaderno vacío): esperar un margen de gracia.
    """
    if loading or quiet_for < HISTORY_QUIET_SECONDS:
        return False
    return seen_loader or turn_count > 0 or elapsed >= HISTORY_EMPTY_GRACE_SECONDS


def completion_reason(
    turn: Optional[Dict[str, Any]],
    *,
    generating: bool,
    stop_seen: bool,
    stable_for: float,
) -> Optional[str]:
    """Devuelve por qué la respuesta está completa, o None si sigue en curso.

    Señales independientes para que un renombre de Google no rompa la detección:
    - "actions": NotebookLM montó la barra final (chat-actions / copiar / calificar).
    - "stopped": se vio el botón "Stop generating", ya desapareció y el texto está quieto.
    - "stalled": último recurso si ninguna señal existe; texto quieto por mucho tiempo.
    """
    if not turn or not normalize_text(turn.get("answer")) or turn.get("is_thinking"):
        return None
    if turn.get("has_actions"):
        return "actions"
    if generating:
        return None
    if stop_seen and stable_for >= ANSWER_SETTLE_SECONDS:
        return "stopped"
    if not stop_seen and stable_for >= ANSWER_STALL_FALLBACK_SECONDS:
        return "stalled"
    return None


def completed_answer(turn: Optional[Dict[str, Any]]) -> Optional[str]:
    """Devuelve texto limpio (preservando saltos de línea) cuando el turno está completo."""
    if not turn or not turn.get("is_complete"):
        return None
    if turn.get("answer_html") and not turn.get("answer"):
        return extract_answer_text_from_html(turn.get("answer_html")) or None
    return clean_answer_text(turn.get("answer")) or None


def format_submit_diagnostics(question: str, state: Dict[str, Any]) -> str:
    """Format observed chat state without guessing why submission is disabled."""
    input_state = state.get("input") or {}
    button_state = state.get("button") or {}
    value = input_state.get("value") or ""
    classes = input_state.get("classes") or []
    max_length = input_state.get("maxLength", -1)
    notices = state.get("notices") or []
    angular_state = ", ".join(
        name for name in ("ng-pristine", "ng-dirty", "ng-invalid", "ng-valid")
        if name in classes
    ) or "clases Angular no encontradas"
    max_length_text = "sin maxlength" if max_length < 0 else f"maxlength={max_length}"
    lines = [
        "  ❌ El botón de envío sigue deshabilitado; la causa no se puede afirmar sin evidencia.",
        f"  🔎 Textarea DOM: {value!r} ({len(value)} caracteres; {max_length_text})",
        f"  🔎 Angular: {angular_state}",
        "  🔎 Botón: "
        f"disabled={button_state.get('disabled')!r}; "
        f"atributo disabled={button_state.get('disabledAttribute')!r}; "
        f"aria-label={button_state.get('ariaLabel')!r}",
    ]
    if notices:
        lines.append(f"  🔎 Aviso visible: {' | '.join(notices)}")
    if value != question:
        lines.append("  ⚠️ El DOM no conserva exactamente la pregunta enviada.")
    if "ng-dirty" not in classes or "ng-pristine" in classes:
        lines.append("  ⚠️ Angular no registró el cambio como modificado.")
    if max_length >= 0 and len(value) >= max_length:
        lines.append("  ⚠️ El texto alcanzó el maxlength real del textarea.")
    if not notices and value == question and "ng-dirty" in classes:
        lines.append(
            "  ⚠️ No hay un aviso visible que explique el bloqueo; la cuota u otra restricción "
            "del chat siguen sin confirmar."
        )
    return "\n".join(lines)


def find_current_turn(
    turns: List[Dict[str, Any]],
    before_counts: Tuple[int, int],
    before_prompt_counter: Counter,
    target_prompt: str,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Associate the submitted prompt with its rendered turn without browser state."""
    before_prompts, before_answers = before_counts
    prompt_count, answer_count = count_turn_parts(turns)
    target_prompt = normalize_text(target_prompt)

    if prompt_count == before_prompts:
        return None, "not_sent"

    current_prompt_counter = Counter(
        normalize_text(turn.get("prompt"))
        for turn in turns
        if turn.get("prompt")
    )
    matching_turns = [
        turn for turn in turns
        if normalize_text(turn.get("prompt")) == target_prompt
    ]
    if (
        matching_turns
        and current_prompt_counter[target_prompt] > before_prompt_counter[target_prompt]
    ):
        turn = matching_turns[-1]
        has_answer = bool(turn.get("answer") or turn.get("has_answer"))
        return (turn, "text") if has_answer else (None, "pending")

    if (
        prompt_count == before_prompts + 1
        and answer_count == before_answers + 1
        and (turns[-1].get("answer") or turns[-1].get("has_answer"))
    ):
        return turns[-1], "position"

    if prompt_count == before_prompts + 1 and answer_count == before_answers:
        return None, "pending"

    return None, "unassociated"


def load_questions_from_file(path: Path) -> List[str]:
    """Load questions from a JSON array file or newline-delimited text file."""
    content = path.read_text(encoding="utf-8").strip()
    if not content:
        raise ValueError(f"Questions file is empty: {path}")

    if content.startswith("["):
        data = json.loads(content)
        if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
            raise ValueError(f"JSON questions file must contain an array of strings: {path}")
        questions = [item.strip() for item in data if item.strip()]
    else:
        questions = [line.strip() for line in content.splitlines() if line.strip()]

    if not questions:
        raise ValueError(f"No non-empty questions found in: {path}")
    return questions


def _history_snapshot(turns: List[Dict[str, Any]]) -> Tuple[Counter, Tuple[int, int]]:
    prompt_counter = Counter(
        normalize_text(turn.get("prompt"))
        for turn in turns
        if turn.get("prompt")
    )
    return prompt_counter, count_turn_parts(turns)


def _click_send_button(page: Any) -> str:
    disabled_since = None
    deadline = time.time() + SEND_BUTTON_TIMEOUT_SECONDS
    while time.time() < deadline:
        try:
            button = page.evaluate_handle(SEND_BUTTON_FINDER_JS).as_element()
            if button:
                if not button.is_enabled():
                    disabled_since = disabled_since or time.time()
                    if time.time() - disabled_since >= SEND_DISABLED_SECONDS:
                        return "disabled"
                else:
                    button.click(timeout=2000)
                    return "clicked"
        except Exception:
            pass
        time.sleep(POLL_SECONDS)
    return "missing"


def _ask_single_on_page(
    page: Any,
    question: str,
    input_selector: str,
    debug_log: Callable[[str], None],
    include_reminder: bool,
) -> Optional[str]:
    debug_log(f"💬 Asking: {question}")
    debug_log("  ⏳ Typing question...")

    if not StealthUtils.human_type(page, input_selector, question):
        print("  ❌ Could not confirm question text before submit", file=sys.stderr)
        return None

    # Snapshot de referencia justo antes de enviar (incluye cualquier cambio durante el tipeo)
    before_turns = page.evaluate(CHAT_STATE_JS, 1_000_000)["turns"]
    before_prompt_counter, (before_prompts, before_answers) = _history_snapshot(before_turns)
    answer_start_index = max(0, len(before_turns) - 1)
    debug_log(f"  🔎 Before submit: prompts={before_prompts}, responses={before_answers}")

    debug_log("  📤 Submitting...")
    send_status = _click_send_button(page)
    if send_status == "disabled":
        submit_state = page.evaluate(SUBMIT_STATE_JS, input_selector)
        print(format_submit_diagnostics(question, submit_state), file=sys.stderr)
        return None
    if send_status == "missing":
        debug_log("  ⚠️ Send button not found/enabled; falling back to Enter")
        page.keyboard.press("Enter")

    debug_log("  ⏳ Waiting for answer...")
    submitted_at = time.time()

    answer = None
    captured_turn = None
    captured_reason = None
    last_current_turn = None
    last_turns = before_turns
    warned_positional_fallback = False
    stop_seen = False
    tracked_answer = None
    tracked_answer_since = time.time()
    target_prompt = normalize_text(question)
    submit_confirmation_deadline = time.time() + SUBMIT_CONFIRMATION_SECONDS
    deadline = time.time() + QUERY_TIMEOUT_SECONDS

    while time.time() < deadline:
        state = page.evaluate(CHAT_STATE_JS, answer_start_index)
        turns = _hydrate_turn_answers(state["turns"])
        last_turns = turns
        stop_seen = stop_seen or state["generating"]
        current_turn, association = find_current_turn(
            turns,
            (before_prompts, before_answers),
            before_prompt_counter,
            target_prompt,
        )
        if association == "not_sent":
            if time.time() >= submit_confirmation_deadline:
                prompt_count, response_count = count_turn_parts(turns)
                debug_log(
                    f"  🔎 After submit attempt: prompts={prompt_count}, "
                    f"responses={response_count}"
                )
                print(
                    "  ❌ La pregunta no se envió a NotebookLM "
                    "(el contador de preguntas no cambió)",
                    file=sys.stderr,
                )
                return None
            time.sleep(POLL_SECONDS)
            continue

        if association == "position" and not warned_positional_fallback:
            print(
                "  ⚠️ Associated the latest answer by position because the "
                "rendered prompt did not match the submitted text",
                file=sys.stderr,
            )
            warned_positional_fallback = True

        if current_turn:
            last_current_turn = current_turn
            current_text = normalize_text(current_turn.get("answer"))
            if current_text != tracked_answer:
                tracked_answer = current_text
                tracked_answer_since = time.time()
            captured_reason = completion_reason(
                current_turn,
                generating=state["generating"],
                stop_seen=stop_seen,
                stable_for=time.time() - tracked_answer_since,
            )
            current_turn["is_complete"] = captured_reason is not None
            answer = completed_answer(current_turn)
            if answer:
                captured_turn = current_turn
                break
        elif association == "unassociated":
            prompt_count, response_count = count_turn_parts(turns)
            if prompt_count > before_prompts:
                last_prompt = next(
                    (turn.get("prompt") for turn in reversed(turns) if turn.get("prompt")),
                    ""
                )
                debug_log(
                    "  ↩️ Discarded unassociated turn candidate: "
                    f"prompts={prompt_count}, responses={response_count}, "
                    f"last_prompt={preview(last_prompt)}"
                )

        time.sleep(POLL_SECONDS)

    if not answer:
        prompt_count, response_count = count_turn_parts(last_turns)
        debug_log(f"  🔎 After timeout: prompts={prompt_count}, responses={response_count}")
        if prompt_count == before_prompts:
            print(
                "  ❌ La pregunta no se envió a NotebookLM "
                "(el contador de preguntas no cambió)",
                file=sys.stderr,
            )
            return None
        if last_current_turn and last_current_turn.get("answer"):
            print(
                "  Error: la pregunta se envió, pero NotebookLM no terminó de "
                "generar la respuesta antes del límite de espera",
                file=sys.stderr,
            )
            return None
        if response_count == before_answers:
            print(
                "  ❌ La pregunta se envió, pero NotebookLM no produjo una "
                "respuesta antes del límite de espera",
                file=sys.stderr,
            )
            return None
        print(
            "  ❌ NotebookLM produjo una respuesta, pero no fue posible "
            "asociarla con la pregunta enviada",
            file=sys.stderr,
        )
        return None

    prompt_count, response_count = count_turn_parts(last_turns)
    debug_log(f"  🔎 After submit: prompts={prompt_count}, responses={response_count}")
    debug_log(
        f"  ⏱️ Answer complete in {time.time() - submitted_at:.2f}s "
        f"(signal={captured_reason}, stop button seen={stop_seen})"
    )
    if captured_reason == "stalled":
        print(
            "  ⚠️ No se detectó la señal de fin de NotebookLM; se devuelve la respuesta "
            f"tras {ANSWER_STALL_FALLBACK_SECONDS:.0f} s sin cambios (podría estar incompleta)",
            file=sys.stderr,
        )
    if captured_turn:
        debug_log(
            "  🔎 Captured turn: "
            f"index={captured_turn.get('index')}, "
            f"prompt={preview(captured_turn.get('prompt'))}, "
            f"answer={preview(answer)}"
        )

    debug_log("  ✅ Got answer!")
    return answer + FOLLOW_UP_REMINDER if include_reminder else answer


def ask_notebooklm_batch(
    questions: List[str],
    notebook_url: str,
    headless: bool = True,
    debug: bool = False,
    include_reminder: bool = True,
) -> List[Optional[str]]:
    """
    Ask one or more questions to NotebookLM within a single browser session.
    """
    from patchright.sync_api import TimeoutError as PlaywrightTimeoutError

    debug_enabled = debug or NOTEBOOKLM_DEBUG
    debug_log = make_debug_logger(debug_enabled)

    auth = AuthManager()

    if not auth.is_authenticated():
        print("⚠️ Not authenticated. Run: python scripts/run.py auth_manager.py setup", file=sys.stderr)
        return [None] * len(questions)

    debug_log(f"📚 Notebook: {notebook_url}")

    try:
        with BrowserFactory.session(headless=headless) as context:
            page = context.new_page()
            debug_log("  🌐 Opening notebook...")
            page.goto(notebook_url, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT)

            # Sin sesión, NotebookLM redirige a /trynow o a accounts.google.com: fallar rápido y claro
            try:
                page.wait_for_url(NOTEBOOKLM_AUTHENTICATED_URL_PATTERN, timeout=10000)
            except PlaywrightTimeoutError:
                print(f"  ❌ NotebookLM no abrió el cuaderno (URL actual: {page.url})", file=sys.stderr)
                print("     La sesión pudo expirar. Ejecuta: python scripts/run.py auth_manager.py reauth", file=sys.stderr)
                return [None] * len(questions)

            debug_log("  ⏳ Waiting for query input...")
            input_selector = ", ".join(QUERY_INPUT_SELECTORS)
            try:
                page.wait_for_selector(input_selector, timeout=15000, state="visible")
            except PlaywrightTimeoutError:
                print("  ❌ Could not find query input", file=sys.stderr)
                return [None] * len(questions)
            input_ready_at = time.time()

            # Esperar a que el historial cargue (spinner .chat-history-loading) en vez de dormir fijo
            state = page.evaluate(CHAT_STATE_JS, 1_000_000)
            snapshot = _history_snapshot(state["turns"])
            seen_loader = state["history_loading"]
            last_change_at = time.time()
            while True:
                now = time.time()
                if history_is_settled(
                    loading=state["history_loading"],
                    seen_loader=seen_loader,
                    quiet_for=now - last_change_at,
                    turn_count=len(state["turns"]),
                    elapsed=now - input_ready_at,
                ):
                    break
                if now - input_ready_at >= HISTORY_SETTLE_MAX_SECONDS:
                    debug_log("  ⚠️ History did not settle in time; continuing with current snapshot")
                    break
                time.sleep(POLL_SECONDS)
                state = page.evaluate(CHAT_STATE_JS, 1_000_000)
                seen_loader = seen_loader or state["history_loading"]
                new_snapshot = _history_snapshot(state["turns"])
                if new_snapshot != snapshot:
                    snapshot = new_snapshot
                    last_change_at = time.time()

            debug_log(
                f"  ⏱️ History settled in {time.time() - input_ready_at:.2f}s "
                f"(loader seen={seen_loader})"
            )

            results: List[Optional[str]] = []
            for question in questions:
                results.append(
                    _ask_single_on_page(
                        page=page,
                        question=question,
                        input_selector=input_selector,
                        debug_log=debug_log,
                        include_reminder=include_reminder,
                    )
                )

            if any(results):
                try:
                    auth._save_browser_state(context, quiet=not debug_enabled)
                except Exception as e:
                    print(f"  ⚠️ Could not refresh saved session (non-fatal): {e}", file=sys.stderr)

            return results

    except Exception as e:
        print(f"  ❌ Error: {e}", file=sys.stderr)
        if debug_enabled:
            import traceback
            traceback.print_exc()
        return [None] * len(questions)


def ask_notebooklm(
    question: str,
    notebook_url: str,
    headless: bool = True,
    debug: bool = False,
    include_reminder: bool = True,
) -> Optional[str]:
    """
    Ask a single question to NotebookLM.

    Args:
        question: Question to ask
        notebook_url: NotebookLM notebook URL
        headless: Run browser in headless mode
        debug: Emit detailed diagnostics to stderr
        include_reminder: Append follow-up reminder text

    Returns:
        Answer text from NotebookLM, or None on failure
    """
    return ask_notebooklm_batch(
        questions=[question],
        notebook_url=notebook_url,
        headless=headless,
        debug=debug,
        include_reminder=include_reminder,
    )[0]


def main() -> int:
    parser = argparse.ArgumentParser(description='Ask NotebookLM a question')

    parser.add_argument(
        '--question',
        action='append',
        default=[],
        help='Question to ask (may be repeated for single-session batching)'
    )
    parser.add_argument(
        '--questions-file',
        type=Path,
        help='Path to a file of questions (JSON array or one question per line)'
    )
    parser.add_argument('--notebook-url', help='NotebookLM notebook URL')
    parser.add_argument('--notebook-id', help='Notebook ID from library')
    parser.add_argument('--show-browser', action='store_true', help='Show browser')
    parser.add_argument('--debug', action='store_true', help='Show detailed capture diagnostics')
    parser.add_argument('--json', action='store_true', dest='json_output', help='Output JSON to stdout')
    parser.add_argument('--no-reminder', action='store_true', help='Omit follow-up reminder text')

    args = parser.parse_args()

    questions = [q.strip() for q in args.question if q and q.strip()]
    if args.questions_file:
        try:
            questions.extend(load_questions_from_file(args.questions_file))
        except Exception as e:
            print(f"❌ Failed to read questions file: {e}", file=sys.stderr)
            return 1

    if not questions:
        parser.error("Provide at least one --question or --questions-file")

    debug_enabled = args.debug or NOTEBOOKLM_DEBUG
    debug_log = make_debug_logger(debug_enabled)

    # Resolve notebook URL
    notebook_url = args.notebook_url
    notebook_id = args.notebook_id or DEFAULT_NOTEBOOK_ID
    notebook_id_used = None
    library = None

    if not notebook_url and notebook_id:
        library = NotebookLibrary()
        notebook = library.get_notebook(notebook_id)
        if notebook:
            notebook_url = notebook['url']
            notebook_id_used = notebook_id
        else:
            if args.notebook_id:
                print(f"❌ Notebook '{args.notebook_id}' not found", file=sys.stderr)
            else:
                print(f"❌ DEFAULT_NOTEBOOK_ID '{notebook_id}' (from .env) not found in library", file=sys.stderr)
                print("   Fix or remove DEFAULT_NOTEBOOK_ID, or pass --notebook-id / --notebook-url", file=sys.stderr)
            return 1

    if not notebook_url:
        if library is None:
            library = NotebookLibrary()
        active = library.get_active_notebook()
        if active:
            notebook_url = active['url']
            notebook_id_used = active['id']
            print(f"📚 Using active notebook: {active['name']}", file=sys.stderr)
        else:
            notebooks = library.list_notebooks()
            if notebooks:
                print("\n📚 Available notebooks:", file=sys.stderr)
                for nb in notebooks:
                    mark = " [ACTIVE]" if nb.get('id') == library.active_notebook_id else ""
                    print(f"  {nb['id']}: {nb['name']}{mark}", file=sys.stderr)
                print("\nSpecify with --notebook-id or set active:", file=sys.stderr)
                print("python scripts/run.py notebook_manager.py activate --id ID", file=sys.stderr)
            else:
                print("❌ No notebooks in library. Add one first:", file=sys.stderr)
                print("python scripts/run.py notebook_manager.py add --url URL --name NAME --description DESC --topics TOPICS", file=sys.stderr)
            return 1

    answers = ask_notebooklm_batch(
        questions=questions,
        notebook_url=notebook_url,
        headless=not (args.show_browser or SHOW_BROWSER_DEFAULT or not DEFAULT_HEADLESS),
        debug=args.debug,
        include_reminder=not args.no_reminder,
    )

    if notebook_id_used and library:
        for answer in answers:
            if answer:
                try:
                    library.increment_use_count(notebook_id_used)
                except Exception as e:
                    debug_log(f"⚠️ Could not update notebook use count: {e}")

    if args.json_output:
        payload = [
            {
                "question": q,
                "answer": a,
                "status": "ok" if a is not None else "error",
                "notebook_url": notebook_url,
            }
            for q, a in zip(questions, answers)
        ]
        print(json.dumps(payload[0] if len(payload) == 1 else payload, ensure_ascii=False, indent=2))
        return 0 if all(a is not None for a in answers) else 1

    all_ok = True
    for index, (question, answer) in enumerate(zip(questions, answers), start=1):
        if answer:
            print("\n" + "=" * 60)
            prefix = f"[{index}/{len(questions)}] " if len(questions) > 1 else ""
            print(f"{prefix}Question: {question}")
            print("=" * 60)
            print()
            print(answer)
            print()
            print("=" * 60)
        else:
            all_ok = False
            print(f"\n❌ Failed to get answer for: {question}", file=sys.stderr)

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
