"""
Configuration for NotebookLM Skill
Centralizes constants, selectors, and paths
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# Paths
SKILL_DIR = Path(__file__).parent.parent
DATA_DIR = SKILL_DIR / "data"
BROWSER_STATE_DIR = DATA_DIR / "browser_state"
BROWSER_PROFILE_DIR = BROWSER_STATE_DIR / "browser_profile"
BROWSER_LOCK_FILE = BROWSER_STATE_DIR / ".profile.lock"
STATE_FILE = BROWSER_STATE_DIR / "state.json"
AUTH_INFO_FILE = DATA_DIR / "auth_info.json"
LIBRARY_FILE = DATA_DIR / "library.json"

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

if load_dotenv:
    load_dotenv(SKILL_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        return int(value.strip())
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        return float(value.strip())
    except ValueError:
        return default


# NotebookLM URLs
NOTEBOOKLM_URL_PATTERN = re.compile(r"^https://notebook(?:lm)?\.google\.com/")
# Sin sesión, la raíz redirige a la landing pública (/trynow), que también calza con el patrón
# anterior; con sesión queda en la raíz o en un cuaderno.
NOTEBOOKLM_AUTHENTICATED_URL_PATTERN = re.compile(
    r"^https://notebook(?:lm)?\.google\.com/(?:notebook/|[?#]|$)"
)

# NotebookLM Selectors
QUERY_INPUT_SELECTORS = [
    "textarea.query-box-input",  # Primary
    'textarea[aria-label="Feld für Anfragen"]',  # Fallback German
    'textarea[aria-label="Input for queries"]',  # Fallback English
]

# Browser Configuration
BROWSER_ARGS = [
    '--disable-blink-features=AutomationControlled',  # Patches navigator.webdriver
    '--disable-dev-shm-usage',
    '--no-first-run',
    '--no-default-browser-check',
]
if _env_bool("NOTEBOOKLM_NO_SANDBOX", False) or (hasattr(os, "geteuid") and os.geteuid() == 0):
    BROWSER_ARGS.append('--no-sandbox')

# Do not spoof a stale UA by default so Chrome's native UA matches Client Hints.
USER_AGENT = os.getenv("NOTEBOOKLM_USER_AGENT", "").strip() or None

# Runtime Configuration
DEFAULT_HEADLESS = _env_bool("HEADLESS", True)
SHOW_BROWSER_DEFAULT = _env_bool("SHOW_BROWSER", False)
DEFAULT_NOTEBOOK_ID = os.getenv("DEFAULT_NOTEBOOK_ID", "").strip() or None
NOTEBOOKLM_DEBUG = _env_bool("NOTEBOOKLM_DEBUG", False)

# Timeouts
LOGIN_TIMEOUT_MINUTES = _env_float("LOGIN_TIMEOUT_MINUTES", 10.0)
QUERY_TIMEOUT_SECONDS = _env_int("QUERY_TIMEOUT_SECONDS", 300)
PAGE_LOAD_TIMEOUT = _env_int("PAGE_LOAD_TIMEOUT", 30000)
