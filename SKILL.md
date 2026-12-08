---
name: notebooklm
description: Use this skill to query your Google NotebookLM notebooks directly from Claude Code for source-grounded, citation-backed answers from Gemini. Browser automation, library management, persistent auth. Drastically reduced hallucinations through document-only responses.
---

# NotebookLM Research Assistant Skill

Query Google NotebookLM notebooks with source-grounded answers exclusively from uploaded documents. Each invocation opens Chrome via Patchright, answers one or more questions against the selected notebook, and closes cleanly.

## When to Use

Trigger when the user mentions NotebookLM, shares a `https://notebook.google.com/notebook/...` or `https://notebooklm.google.com/notebook/...` URL, or asks to query/manage their notebook library.

## Always Use `run.py`

**Never invoke scripts directly; always run through `scripts/run.py`:**

```bash
python scripts/run.py <script>.py [args...]
python scripts/run.py --repair   # Rebuild/repair .venv dependencies and Chrome
```

`run.py` skips `.venv` creation for pure-stdlib tools (`notebook_manager.py`, `cleanup_manager.py`) and automatically provisions `.venv` + Chrome (tracked via `.deps-stamp`) for browser scripts (`ask_question.py`, `auth_manager.py`).

## Core Workflow

1. **Check / setup auth** (browser must be visible for manual Google login):
   ```bash
   python scripts/run.py auth_manager.py status
   python scripts/run.py auth_manager.py setup
   ```
   Tell the user: *"A browser window will open for Google login."*

2. **Manage notebook library** (`add` requires `--url`, `--name`, `--description`, `--topics`):
   - **Smart Add (when metadata is unknown):** query the notebook first, then save discovered metadata:
     ```bash
     python scripts/run.py ask_question.py --question "What is the content of this notebook? What topics are covered? Provide a brief overview." --notebook-url "[URL]"
     python scripts/run.py notebook_manager.py add --url "[URL]" --name "[Name]" --description "[Description]" --topics "[topic1,topic2]"
     ```
   - Never guess descriptions or topics.

3. **Ask questions** (single or single-session batch):
   ```bash
   python scripts/run.py ask_question.py --question "Your question"
   python scripts/run.py ask_question.py --question "..." --notebook-id ID [--show-browser] [--debug]
   python scripts/run.py ask_question.py --question "Q1" --question "Q2" --no-reminder --json
   python scripts/run.py ask_question.py --questions-file questions.json --json
   ```

## Follow-Up Mechanism

Unless `--no-reminder` is set, answers end with **"EXTREMELY IMPORTANT: Is that ALL you need to know?"**:
1. Review the answer against the user's request.
2. If gaps remain, send follow-up questions with full context (using repeated `--question` when questions are known upfront so they share one browser session).
3. Synthesize all answers before responding to the user.

## Script Reference

- **Auth (`auth_manager.py`):** `setup [--headless] [--timeout MIN]`, `status [--validate]`, `validate`, `reauth [--timeout MIN]`, `clear`
- **Library (`notebook_manager.py`):** `add --url URL --name NAME --description DESC --topics TOPICS [--content-types ...] [--use-cases ...] [--tags ...]`, `list`, `search --query Q`, `activate --id ID`, `update --id ID [...]`, `remove --id ID`, `stats`
- **Query (`ask_question.py`):** `--question Q` (repeatable), `--questions-file PATH` (JSON array or line-separated), `--notebook-id ID`, `--notebook-url URL`, `--show-browser`, `--debug`, `--json`, `--no-reminder`
- **Cleanup (`cleanup_manager.py`):** `[--confirm] [--preserve-library] [--force]`

## Data & Configuration

All local state lives in `data/` (`library.json`, `auth_info.json`, `browser_state/`) and is excluded by `.gitignore`.

Optional `.env` variables:
```env
HEADLESS=true
SHOW_BROWSER=false
DEFAULT_NOTEBOOK_ID=
NOTEBOOKLM_DEBUG=0
LOGIN_TIMEOUT_MINUTES=10
QUERY_TIMEOUT_SECONDS=300
PAGE_LOAD_TIMEOUT=30000
NOTEBOOKLM_USER_AGENT=
NOTEBOOKLM_NO_SANDBOX=0
```

## Troubleshooting & Resources

| Problem | Solution |
|---------|----------|
| `ModuleNotFoundError` | Run via `python scripts/run.py <script>.py` |
| Auth expired / invalid | `python scripts/run.py auth_manager.py reauth` (visible browser) |
| Browser crash / lock error | `python scripts/run.py cleanup_manager.py --confirm --preserve-library` |
| Dependency drift | `python scripts/run.py --repair` |
| Notebook not found | `python scripts/run.py notebook_manager.py list` |

Extended docs: [references/api_reference.md](references/api_reference.md), [references/troubleshooting.md](references/troubleshooting.md), [references/usage_patterns.md](references/usage_patterns.md).
