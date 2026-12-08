# NotebookLM Skill API Reference

Complete API documentation for all NotebookLM skill modules.

## Important: Always Use `run.py` Wrapper

**All commands should use the `run.py` wrapper to ensure proper environment:**

```bash
# ✅ CORRECT:
python scripts/run.py [script_name].py [arguments]

# ❌ WRONG:
python scripts/[script_name].py [arguments]  # Fails without venv for browser scripts!
```

## Core Scripts

### `ask_question.py`
Query NotebookLM with automated Chrome interaction via Patchright.

```bash
# Basic usage (uses active notebook or DEFAULT_NOTEBOOK_ID)
python scripts/run.py ask_question.py --question "Your question"

# With specific notebook or direct URL
python scripts/run.py ask_question.py --question "..." --notebook-id notebook-id
python scripts/run.py ask_question.py --question "..." --notebook-url "https://..."

# Single-session batching (reuses one Chrome instance & page)
python scripts/run.py ask_question.py --question "Q1" --question "Q2" --no-reminder --json
python scripts/run.py ask_question.py --questions-file questions.json --json

# Debugging
python scripts/run.py ask_question.py --question "..." --show-browser --debug
```

**Parameters:**
- `--question` (repeatable): Question to ask
- `--questions-file`: Path to a JSON array of strings or newline-delimited text file
- `--notebook-id`: Use notebook from library
- `--notebook-url`: Use URL directly
- `--show-browser`: Make browser visible
- `--debug`: Show detailed DOM capture diagnostics on `stderr`
- `--json`: Output structured JSON (`{question, answer, status, notebook_url}` or array for batch) to `stdout`
- `--no-reminder`: Omit the follow-up prompt reminder

**Returns:** Clean answer text (preserving paragraphs, lists, and code blocks) on `stdout`; diagnostics and errors go to `stderr`. Exit code is `0` when all questions succeed, `1` otherwise.

### `notebook_manager.py`
Manage notebook library with atomic JSON persistence.

```bash
# Smart Add (discover content first)
python scripts/run.py ask_question.py --question "What is the content of this notebook? What topics are covered? Provide a complete overview briefly and concisely" --notebook-url "[URL]"
python scripts/run.py notebook_manager.py add \
  --url "https://notebook.google.com/notebook/..." \
  --name "Name" \
  --description "Description" \
  --topics "topic1,topic2"

# Direct add
python scripts/run.py notebook_manager.py add \
  --url "https://notebooklm.google.com/notebook/..." \
  --name "Name" \
  --description "What it contains" \
  --topics "topic1,topic2" \
  --content-types "docs,pdfs" \
  --use-cases "debugging,architecture" \
  --tags "reference"

# List, search, activate, update, remove, stats
python scripts/run.py notebook_manager.py list
python scripts/run.py notebook_manager.py search --query "keyword"
python scripts/run.py notebook_manager.py activate --id notebook-id
python scripts/run.py notebook_manager.py remove --id notebook-id
python scripts/run.py notebook_manager.py update --id notebook-id --name "New name" --use-cases "testing"
python scripts/run.py notebook_manager.py stats
```

**Commands:**
- `add`: Add notebook (requires `--url`, `--name`, `--description`, `--topics`)
- `list`: Show all notebooks
- `search`: Find notebooks by keyword
- `activate`: Set default notebook
- `remove`: Delete from library (exits `1` if ID not found)
- `update`: Update notebook metadata (`--name`, `--description`, `--topics`, `--content-types`, `--use-cases`, `--tags`, `--url`)
- `stats`: Display library statistics

### `auth_manager.py`
Handle Google authentication and browser state.

```bash
python scripts/run.py auth_manager.py setup [--headless] [--timeout 10]
python scripts/run.py auth_manager.py status [--validate]
python scripts/run.py auth_manager.py validate
python scripts/run.py auth_manager.py reauth [--timeout 10]
python scripts/run.py auth_manager.py clear
```

**Commands:**
- `setup`: Initial authentication (browser visible by default)
- `status`: Check local auth metadata; `--validate` performs live verification (exits `1` if invalid)
- `validate`: Live-check stored auth against NotebookLM (exits `1` if invalid)
- `reauth`: Clear and re-setup
- `clear`: Remove all auth data

### `cleanup_manager.py`
Clean skill data with preservation options (`.venv` is never touched).

```bash
python scripts/run.py cleanup_manager.py                              # Preview cleanup
python scripts/run.py cleanup_manager.py --confirm                    # Execute cleanup
python scripts/run.py cleanup_manager.py --confirm --preserve-library # Keep library.json
python scripts/run.py cleanup_manager.py --confirm --force            # Skip confirmation prompt
```

### `run.py`
Script wrapper that validates script names against an allowlist and manages `.venv`.

```bash
python scripts/run.py [script_name].py [arguments]
python scripts/run.py --repair
```

**Behavior:**
1. Pure-stdlib scripts (`notebook_manager.py`, `cleanup_manager.py`) run immediately without creating `.venv` if it doesn't exist yet.
2. Browser scripts check `.venv/.deps-stamp` in O(1), creating or repairing `.venv` and Chrome only when needed.

## Python API Usage

### Using subprocess with `run.py`

```python
import json
import subprocess

result = subprocess.run([
    "python", "scripts/run.py", "ask_question.py",
    "--question", "Your question",
    "--notebook-id", "notebook-id",
    "--no-reminder",
    "--json",
], capture_output=True, text=True)

if result.returncode == 0:
    payload = json.loads(result.stdout)
    answer = payload["answer"]
else:
    print("Error:", result.stderr)
```

### Direct imports (after `.venv` exists)

```python
from notebook_manager import NotebookLibrary
from auth_manager import AuthManager

library = NotebookLibrary()
notebooks = library.list_notebooks()

auth = AuthManager()
is_auth = auth.is_authenticated()
```

## Data Storage

Location: `data/` inside the skill directory:

```
data/
├── library.json       # Notebook metadata
├── auth_info.json     # Auth metadata
└── browser_state/     # Browser profile, lock, and state.json
```

**Security:** Protected by `.gitignore`, never commit.

## Environment Variables

Optional `.env` file configuration:

```env
HEADLESS=true                  # Default headless mode
SHOW_BROWSER=false             # Default browser display
DEFAULT_NOTEBOOK_ID=           # Default notebook (must exist in library; fails explicitly if not)
NOTEBOOKLM_DEBUG=0             # Detailed diagnostics on stderr
LOGIN_TIMEOUT_MINUTES=10       # Auth login timeout
QUERY_TIMEOUT_SECONDS=300      # Per-question answer timeout
PAGE_LOAD_TIMEOUT=30000        # Navigation timeout in ms
NOTEBOOKLM_USER_AGENT=         # Optional User-Agent override (native Chrome UA used if empty)
NOTEBOOKLM_NO_SANDBOX=0        # Enable --no-sandbox (auto-enabled when running as root)
```

## Batch Processing & Concurrency

Because `BrowserFactory.session()` acquires a file lock on `data/browser_state/.profile.lock` to protect Chrome's persistent profile, do **not** run parallel threads/processes against the same profile expecting concurrent execution. Instead, pass multiple questions to a single session:

```python
import json
import subprocess

result = subprocess.run([
    "python", "scripts/run.py", "ask_question.py",
    "--question", "First question",
    "--question", "Second question",
    "--notebook-id", "my-notebook",
    "--no-reminder",
    "--json",
], capture_output=True, text=True)

answers = json.loads(result.stdout)
```

## Module Classes

### `NotebookLibrary` (`scripts/notebook_manager.py`)
- `add_notebook(url, name, description, topics, content_types=None, use_cases=None, tags=None)`
- `update_notebook(notebook_id, name=None, description=None, topics=None, content_types=None, use_cases=None, tags=None, url=None)`
- `list_notebooks()`
- `search_notebooks(query)`
- `get_notebook(notebook_id)`
- `select_notebook(notebook_id)`
- `get_active_notebook()`
- `remove_notebook(notebook_id)`
- `increment_use_count(notebook_id)`
- `get_stats()`

### `AuthManager` (`scripts/auth_manager.py`)
- `is_authenticated()`
- `setup_auth(headless=False, timeout_minutes=LOGIN_TIMEOUT_MINUTES)`
- `get_auth_info()`
- `clear_auth()`
- `re_auth(headless=False, timeout_minutes=LOGIN_TIMEOUT_MINUTES)`
- `validate_auth()`

### `BrowserFactory` & `StealthUtils` (`scripts/browser_utils.py`)
- `BrowserFactory.session(headless=True, ...)` — Context manager handling profile lock, Playwright lifecycle, and cookie injection
- `StealthUtils.human_type(page, selector, text, timeout=30.0)` — Sets Angular textarea value and verifies `ng-dirty` state
