#!/usr/bin/env python3
"""
Simple NotebookLM Question Interface
Based on MCP server implementation - simplified without sessions

Implements hybrid auth approach:
- Persistent browser profile (user_data_dir) for fingerprint consistency
- Manual cookie injection from state.json for session cookies (Playwright bug workaround)
See: https://github.com/microsoft/playwright/issues/36139
"""

import argparse
import sys
import time
import re
from collections import Counter
from pathlib import Path

from patchright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent))

from auth_manager import AuthManager
from notebook_manager import NotebookLibrary
from config import (
    DEFAULT_HEADLESS,
    DEFAULT_NOTEBOOK_ID,
    NOTEBOOKLM_AUTHENTICATED_URL_PATTERN,
    NOTEBOOKLM_DEBUG,
    QUERY_TIMEOUT_SECONDS,
    QUERY_INPUT_SELECTORS,
    SHOW_BROWSER_DEFAULT,
)
from browser_utils import BrowserFactory, StealthUtils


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

# Snapshot del chat en una sola llamada: turnos, si está generando y si el historial carga.
# Las señales de "terminado" se excluyen del cuerpo de la respuesta para que un botón
# "copiar" de un bloque de código no marque la respuesta como completa a mitad del stream.
CHAT_STATE_JS = """() => {
    const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
    const visible = (element) => Boolean(
        element && (element.offsetWidth || element.offsetHeight || element.getClientRects().length)
    );
    const iconNames = (button) => Array.from(button.querySelectorAll('mat-icon, [fonticon]'))
        .map((icon) => clean(icon.getAttribute('fonticon') || icon.textContent));
    const ACTION_ICONS = ['content_copy', 'copy_all', 'copy', 'thumb_up', 'thumb_down'];
    const ACTION_LABEL = /copy model response|rate response|copiar|calificar/i;
    const turns = Array.from(document.querySelectorAll('.chat-message-pair'))
        .map((pair, index) => {
            const promptEl = pair.querySelector('.from-user-container .message-text-content');
            const answerContainer = pair.querySelector('.to-user-container');
            const answerEl = answerContainer
                ? answerContainer.querySelector('.message-text-content')
                : null;
            const outsideBody = (element) => !answerEl || !answerEl.contains(element);
            const hasActions = Boolean(answerContainer) && (
                Array.from(answerContainer.querySelectorAll('chat-actions')).some(outsideBody)
                || Array.from(answerContainer.querySelectorAll('button'))
                    .filter(outsideBody)
                    .some((button) => ACTION_LABEL.test(button.getAttribute('aria-label') || '')
                        || iconNames(button).some((name) => ACTION_ICONS.includes(name)))
            );
            const isThinking = Boolean(answerContainer && answerContainer.querySelector(
                '.thinking-animation, .thinking-message'
            ));
            return {
                index,
                prompt: clean(promptEl ? promptEl.innerText : ''),
                answer: clean(answerEl ? answerEl.innerText : ''),
                has_actions: hasActions,
                is_thinking: isThinking,
            };
        })
        .filter((turn) => turn.prompt || turn.answer);
    const queryBox = document.querySelector('query-box') || document;
    const generating = Array.from(queryBox.querySelectorAll('button'))
        .filter(visible)
        .some((button) => /stop|detener/i.test(button.getAttribute('aria-label') || '')
            || iconNames(button).some((name) => ['stop', 'stop_circle'].includes(name)));
    const historyLoading = Array.from(
        document.querySelectorAll('.chat-history-loading, [class*="chat-history-loading"]')
    ).some(visible);
    return {turns, generating, history_loading: historyLoading};
}"""


def normalize_text(text):
    return re.sub(r"\s+", " ", (text or "")).strip()


def preview(text, max_len=90):
    text = normalize_text(text)
    return text if len(text) <= max_len else text[:max_len - 3] + "..."


def count_turn_parts(turns):
    prompts = sum(1 for turn in turns if turn.get("prompt"))
    answers = sum(1 for turn in turns if turn.get("answer"))
    return prompts, answers


def history_is_settled(*, loading, seen_loader, quiet_for, turn_count, elapsed):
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


def completion_reason(turn, *, generating, stop_seen, stable_for):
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


def completed_answer(turn):
    """Devuelve texto solo cuando el turno fue marcado como completo."""
    if not turn or not turn.get("is_complete"):
        return None
    return normalize_text(turn.get("answer")) or None


def format_submit_diagnostics(question, state):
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


def find_current_turn(turns, before_counts, before_prompt_counter, target_prompt):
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
        return (turn, "text") if turn.get("answer") else (None, "pending")

    if (
        prompt_count == before_prompts + 1
        and answer_count == before_answers + 1
        and turns[-1].get("answer")
    ):
        return turns[-1], "position"

    if prompt_count == before_prompts + 1 and answer_count == before_answers:
        return None, "pending"

    return None, "unassociated"


def ask_notebooklm(
    question: str,
    notebook_url: str,
    headless: bool = True,
    debug: bool = False
) -> str:
    """
    Ask a question to NotebookLM

    Args:
        question: Question to ask
        notebook_url: NotebookLM notebook URL
        headless: Run browser in headless mode

    Returns:
        Answer text from NotebookLM
    """
    debug_enabled = debug or NOTEBOOKLM_DEBUG

    def debug_log(message: str):
        if debug_enabled:
            print(message)

    auth = AuthManager()

    if not auth.is_authenticated():
        print("⚠️ Not authenticated. Run: python auth_manager.py setup")
        return None

    debug_log(f"💬 Asking: {question}")
    debug_log(f"📚 Notebook: {notebook_url}")

    playwright = None
    context = None

    try:
        # Start playwright
        playwright = sync_playwright().start()

        # Launch persistent browser context using factory
        context = BrowserFactory.launch_persistent_context(
            playwright,
            headless=headless
        )

        # Navigate to notebook
        page = context.new_page()
        debug_log("  🌐 Opening notebook...")
        page.goto(notebook_url, wait_until="domcontentloaded")

        # Sin sesión, NotebookLM redirige a /trynow o a accounts.google.com: fallar rápido y claro
        try:
            page.wait_for_url(NOTEBOOKLM_AUTHENTICATED_URL_PATTERN, timeout=10000)
        except PlaywrightTimeoutError:
            print(f"  ❌ NotebookLM no abrió el cuaderno (URL actual: {page.url})")
            print("     La sesión pudo expirar. Ejecuta: python scripts/run.py auth_manager.py reauth")
            return None

        # Una sola espera para todos los selectores (antes: hasta 10 s por selector en serie)
        debug_log("  ⏳ Waiting for query input...")
        input_selector = ", ".join(QUERY_INPUT_SELECTORS)
        try:
            page.wait_for_selector(input_selector, timeout=15000, state="visible")
        except PlaywrightTimeoutError:
            print("  ❌ Could not find query input")
            return None
        input_ready_at = time.time()

        def read_chat_state():
            return page.evaluate(CHAT_STATE_JS)

        def history_snapshot(turns):
            prompt_counter = Counter(
                normalize_text(turn.get("prompt"))
                for turn in turns
                if turn.get("prompt")
            )
            return prompt_counter, count_turn_parts(turns)

        # Esperar a que el historial cargue (spinner .chat-history-loading) en vez de dormir fijo
        state = read_chat_state()
        snapshot = history_snapshot(state["turns"])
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
            state = read_chat_state()
            seen_loader = seen_loader or state["history_loading"]
            new_snapshot = history_snapshot(state["turns"])
            if new_snapshot != snapshot:
                snapshot = new_snapshot
                last_change_at = time.time()

        debug_log(
            f"  ⏱️ History settled in {time.time() - input_ready_at:.2f}s "
            f"(loader seen={seen_loader})"
        )

        # Type question (human-like, fast)
        debug_log("  ⏳ Typing question...")

        if not StealthUtils.human_type(page, input_selector, question):
            print("  ❌ Could not confirm question text before submit")
            return None

        # Snapshot de referencia justo antes de enviar (incluye cualquier cambio durante el tipeo)
        before_turns = read_chat_state()["turns"]
        before_prompt_counter, (before_prompts, before_answers) = history_snapshot(before_turns)
        debug_log(f"  🔎 Before submit: prompts={before_prompts}, responses={before_answers}")

        def click_send_button():
            find_send_button = """() => {
                const buttons = Array.from(document.querySelectorAll('button'));
                const candidates = buttons.filter((button) => {
                    const label = button.getAttribute('aria-label') || '';
                    const icon = button.querySelector('mat-icon');
                    const iconText = icon
                        ? ((icon.getAttribute('fonticon') || icon.textContent) || '').trim()
                        : '';
                    return /send|submit/i.test(label)
                        || ['send', 'arrow_forward', 'arrow_upward'].includes(iconText);
                });
                return candidates.find((button) => button.getClientRects().length)
                    || candidates[0]
                    || null;
            }"""

            # "disabled" solo si el botón sigue deshabilitado de forma continua un rato:
            # Angular puede tardar unos ms en habilitarlo tras el input.
            disabled_since = None
            deadline = time.time() + SEND_BUTTON_TIMEOUT_SECONDS
            while time.time() < deadline:
                try:
                    button = page.evaluate_handle(find_send_button).as_element()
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

        def capture_submit_state():
            return page.evaluate("""(selector) => {
                const clean = (text) => (text || '').replace(/\\s+/g, ' ').trim();
                const visible = (element) => Boolean(
                    element && (element.offsetWidth || element.offsetHeight || element.getClientRects().length)
                );
                const input = document.querySelector(selector);
                const buttons = Array.from(document.querySelectorAll('button'));
                const button = buttons.find((candidate) => {
                    const label = candidate.getAttribute('aria-label') || '';
                    const icon = candidate.querySelector('mat-icon');
                    const iconText = icon
                        ? clean(icon.getAttribute('fonticon') || icon.textContent)
                        : '';
                    return visible(candidate) && (
                        /send|submit/i.test(label)
                        || ['send', 'arrow_forward', 'arrow_upward'].includes(iconText)
                    );
                });
                const container = input
                    ? input.closest('chat-panel, .chat-panel, [class*="chat"]')
                        || input.parentElement?.parentElement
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
                return {
                    input: input ? {
                        value: input.value || '',
                        maxLength: input.maxLength,
                        classes: Array.from(input.classList),
                    } : null,
                    button: button ? {
                        disabled: button.disabled,
                        disabledAttribute: button.getAttribute('disabled'),
                        ariaLabel: button.getAttribute('aria-label'),
                    } : null,
                    notices,
                };
            }""", input_selector)

        # Submit
        debug_log("  📤 Submitting...")
        send_status = click_send_button()
        if send_status == "disabled":
            print(format_submit_diagnostics(question, capture_submit_state()))
            return None
        if send_status == "missing":
            debug_log("  ⚠️ Send button not found/enabled; falling back to Enter")
            page.keyboard.press("Enter")

        # Esperar a que la respuesta termine (barra de acciones, fin del botón Stop o estancamiento)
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
            state = read_chat_state()
            turns = state["turns"]
            last_turns = turns
            stop_seen = stop_seen or state["generating"]
            current_turn, association = find_current_turn(
                turns,
                (before_prompts, before_answers),
                before_prompt_counter,
                target_prompt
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
                        "(el contador de preguntas no cambió)"
                    )
                    return None
                time.sleep(POLL_SECONDS)
                continue

            if association == "position" and not warned_positional_fallback:
                print(
                    "  ⚠️ Associated the latest answer by position because the "
                    "rendered prompt did not match the submitted text"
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
                    "(el contador de preguntas no cambió)"
                )
                return None
            if last_current_turn and last_current_turn.get("answer"):
                print(
                    "  Error: la pregunta se envió, pero NotebookLM no terminó de "
                    "generar la respuesta antes del límite de espera"
                )
                return None
            if response_count == before_answers:
                print(
                    "  ❌ La pregunta se envió, pero NotebookLM no produjo una "
                    "respuesta antes del límite de espera"
                )
                return None
            print(
                "  ❌ NotebookLM produjo una respuesta, pero no fue posible "
                "asociarla con la pregunta enviada"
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
                f"tras {ANSWER_STALL_FALLBACK_SECONDS:.0f} s sin cambios (podría estar incompleta)"
            )
        if captured_turn:
            debug_log(
                "  🔎 Captured turn: "
                f"index={captured_turn.get('index')}, "
                f"prompt={preview(captured_turn.get('prompt'))}, "
                f"answer={preview(answer)}"
            )
            other_answers = [
                turn for turn in last_turns
                if turn.get("answer") and turn.get("index") != captured_turn.get("index")
            ]
            if other_answers:
                longest_other = max(other_answers, key=lambda turn: len(turn.get("answer", "")))
                if len(longest_other.get("answer", "")) > len(answer):
                    debug_log(
                        "  ↩️ Discarded historical answer candidate: "
                        f"index={longest_other.get('index')}, "
                        f"preview={preview(longest_other.get('answer'))}"
                    )

        debug_log("  ✅ Got answer!")
        try:
            auth._save_browser_state(context, quiet=not debug_enabled)
        except Exception as e:
            print(f"  ⚠️ Could not refresh saved session (non-fatal): {e}")

        # Add follow-up reminder to encourage Claude to ask more questions
        return answer + FOLLOW_UP_REMINDER

    except Exception as e:
        print(f"  ❌ Error: {e}")
        import traceback
        traceback.print_exc()
        return None

    finally:
        # Always clean up
        if context:
            try:
                context.close()
            except:
                pass

        if playwright:
            try:
                playwright.stop()
            except:
                pass


def main():
    parser = argparse.ArgumentParser(description='Ask NotebookLM a question')

    parser.add_argument('--question', required=True, help='Question to ask')
    parser.add_argument('--notebook-url', help='NotebookLM notebook URL')
    parser.add_argument('--notebook-id', help='Notebook ID from library')
    parser.add_argument('--show-browser', action='store_true', help='Show browser')
    parser.add_argument('--debug', action='store_true', help='Show detailed capture diagnostics')

    args = parser.parse_args()

    debug_enabled = args.debug or NOTEBOOKLM_DEBUG

    def debug_log(message: str):
        if debug_enabled:
            print(message)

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
                print(f"❌ Notebook '{args.notebook_id}' not found")
            else:
                print(f"❌ DEFAULT_NOTEBOOK_ID '{notebook_id}' (from .env) not found in library")
                print("   Fix or remove DEFAULT_NOTEBOOK_ID, or pass --notebook-id / --notebook-url")
            return 1

    if not notebook_url:
        # Check for active notebook first
        if library is None:
            library = NotebookLibrary()
        active = library.get_active_notebook()
        if active:
            notebook_url = active['url']
            notebook_id_used = active['id']
            print(f"📚 Using active notebook: {active['name']}")
        else:
            # Show available notebooks
            notebooks = library.list_notebooks()
            if notebooks:
                print("\n📚 Available notebooks:")
                for nb in notebooks:
                    mark = " [ACTIVE]" if nb.get('id') == library.active_notebook_id else ""
                    print(f"  {nb['id']}: {nb['name']}{mark}")
                print("\nSpecify with --notebook-id or set active:")
                print("python scripts/run.py notebook_manager.py activate --id ID")
            else:
                print("❌ No notebooks in library. Add one first:")
                print("python scripts/run.py notebook_manager.py add --url URL --name NAME --description DESC --topics TOPICS")
            return 1

    # Ask the question
    answer = ask_notebooklm(
        question=args.question,
        notebook_url=notebook_url,
        headless=not (args.show_browser or SHOW_BROWSER_DEFAULT or not DEFAULT_HEADLESS),
        debug=args.debug
    )

    if answer:
        if notebook_id_used and library:
            try:
                library.increment_use_count(notebook_id_used)
            except Exception as e:
                debug_log(f"⚠️ Could not update notebook use count: {e}")
        print("\n" + "=" * 60)
        print(f"Question: {args.question}")
        print("=" * 60)
        print()
        print(answer)
        print()
        print("=" * 60)
        return 0
    else:
        print("\n❌ Failed to get answer")
        return 1


if __name__ == "__main__":
    sys.exit(main())
