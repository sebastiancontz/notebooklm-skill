"""
Browser Utilities for NotebookLM Skill
Handles browser launching, profile locking, stealth features, and common interactions
"""

from __future__ import annotations

import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterator

if TYPE_CHECKING:
    from patchright.sync_api import BrowserContext, Page, Playwright

if __package__:
    from .config import (
        BROWSER_ARGS,
        BROWSER_LOCK_FILE,
        BROWSER_PROFILE_DIR,
        STATE_FILE,
        USER_AGENT,
    )
else:
    SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from config import (
        BROWSER_ARGS,
        BROWSER_LOCK_FILE,
        BROWSER_PROFILE_DIR,
        STATE_FILE,
        USER_AGENT,
    )


@contextmanager
def profile_lock(lock_file: Path = BROWSER_LOCK_FILE, timeout: float = 30.0) -> Iterator[None]:
    """Serialize access to the persistent Chrome profile across concurrent processes."""
    lock_file = Path(lock_file)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
    acquired = False
    deadline = time.monotonic() + timeout

    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out waiting for browser profile lock ({lock_file}); "
                        "another NotebookLM browser session may still be running."
                    ) from exc
                time.sleep(0.1)

        yield
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


class BrowserFactory:
    """Factory for creating configured browser contexts"""

    @staticmethod
    def launch_persistent_context(
        playwright: Playwright,
        headless: bool = True,
        user_data_dir: str = str(BROWSER_PROFILE_DIR),
    ) -> BrowserContext:
        """
        Launch a persistent browser context with anti-detection features
        and cookie workaround.
        """
        launch_kwargs: Dict[str, Any] = {
            "user_data_dir": user_data_dir,
            "channel": "chrome",  # Use real Chrome
            "headless": headless,
            "no_viewport": True,
            "ignore_default_args": ["--enable-automation"],
            "args": BROWSER_ARGS,
        }
        if USER_AGENT:
            launch_kwargs["user_agent"] = USER_AGENT

        context = playwright.chromium.launch_persistent_context(**launch_kwargs)

        # Cookie Workaround for Playwright bug #36139
        # Session cookies (expires=-1) don't persist in user_data_dir automatically
        BrowserFactory._inject_cookies(context)

        return context

    @staticmethod
    @contextmanager
    def session(
        headless: bool = True,
        user_data_dir: str = str(BROWSER_PROFILE_DIR),
        lock_file: Path = BROWSER_LOCK_FILE,
        lock_timeout: float = 30.0,
    ) -> Iterator[BrowserContext]:
        """Manage browser profile locking, Playwright startup, context launch, and cleanup."""
        from patchright.sync_api import sync_playwright

        with profile_lock(lock_file=lock_file, timeout=lock_timeout):
            playwright = None
            context = None
            try:
                playwright = sync_playwright().start()
                context = BrowserFactory.launch_persistent_context(
                    playwright,
                    headless=headless,
                    user_data_dir=user_data_dir,
                )
                yield context
            finally:
                if context:
                    try:
                        context.close()
                    except Exception:
                        pass
                if playwright:
                    try:
                        playwright.stop()
                    except Exception:
                        pass

    @staticmethod
    def _inject_cookies(context: BrowserContext) -> None:
        """Inject cookies from state.json if available"""
        if STATE_FILE.exists():
            try:
                with open(STATE_FILE, 'r', encoding='utf-8') as f:
                    state = json.load(f)
                    if 'cookies' in state and len(state['cookies']) > 0:
                        context.add_cookies(state['cookies'])
            except Exception as e:
                print(f"  ⚠️  Could not load state.json: {e}", file=sys.stderr)


class StealthUtils:
    """Human-like interaction utilities"""

    @staticmethod
    def human_type(page: Page, selector: str, text: str, timeout: float = 30.0) -> bool:
        """Set a query value and confirm that Angular observed the change."""
        deadline = time.time() + timeout
        attempt = 0
        last_error = None
        last_state = None

        while time.time() < deadline:
            attempt += 1
            try:
                loc = page.locator(selector).first
                loc.wait_for(state="visible", timeout=5000)
                # Focusing in page context cannot be intercepted by Angular's overlay.
                loc.evaluate("""(element, value) => {
                    const setter = Object.getOwnPropertyDescriptor(
                        HTMLTextAreaElement.prototype, 'value'
                    ).set;
                    element.focus();
                    setter.call(element, value);
                    element.dispatchEvent(new InputEvent('input', {
                        bubbles: true, inputType: 'insertText', data: value
                    }));
                    element.dispatchEvent(new Event('change', {bubbles: true}));
                }""", text)
                last_state = loc.evaluate("""element => ({
                    value: element.value,
                    classes: Array.from(element.classList),
                })""")
                if (
                    last_state["value"].strip() == text.strip()
                    and "ng-dirty" in last_state["classes"]
                ):
                    return True
            except Exception as e:
                last_error = e
            time.sleep(0.6)

        print(
            f"⚠️ human_type failed after {attempt} attempts: {last_error}; "
            f"input state={last_state}",
            file=sys.stderr,
        )
        return False
