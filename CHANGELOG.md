# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.4.0] - 2026-12-08

### Added
- **Single-session batching & JSON output** in `ask_question.py` (`--question` repeatable, `--questions-file`, `--json`, `--no-reminder`)
- **Cross-platform browser profile lock** (`profile_lock` and `BrowserFactory.session` context manager in `browser_utils.py`)
- **Fast `.deps-stamp` check** in `run.py` / `setup_environment.py`, bypassing `.venv` creation for stdlib-only scripts
- **Expanded offline unit test suite** covering `notebook_manager.py`, `cleanup_manager.py`, `auth_manager.py`, `run.py`, `config.py`, and `ask_question.py`
- **`pyproject.toml`** declaring Python >=3.9 compatibility and Ruff settings

### Changed
- **Preserved multiline formatting** (paragraphs, lists, code blocks) in `ask_question.py` answers
- **Optimized `CHAT_STATE_JS` polling** with `answerStartIndex` to skip re-serializing historical turn bodies on every poll
- **Centralized config & atomic JSON writes** in `notebook_manager.py` and `auth_manager.py`, with URL validation, ASCII slugification, `stderr` error routing, and consistent CLI exit codes
- **Removed default stale `USER_AGENT` spoofing** so real Chrome's native UA matches Client Hints

### Fixed
- **Removed import-time side effect** in `scripts/__init__.py` (`ensure_venv_and_run` no longer triggers on `import scripts`)
- **Hardened `auth_manager.py`** against client-side redirects post-`domcontentloaded`
- **Synchronized documentation** (`SKILL.md`, `AUTHENTICATION.md`, `README.md`, `references/*.md`) with actual flags, env vars, and APIs

### Removed
- Dead `scripts/browser_session.py` module and unused constants/helpers (`RESPONSE_SELECTORS`, `realistic_click`, `sessions.json` cleanup references)

## [1.3.0] - 2025-11-21

### Added
- **Modular Architecture** - Refactored codebase for better maintainability
  - New `config.py` - Centralized configuration (paths, selectors, timeouts)
  - New `browser_utils.py` - BrowserFactory and StealthUtils classes
  - Cleaner separation of concerns across all scripts

### Changed
- **Timeout increased to 120 seconds** - Long queries no longer timeout prematurely
  - `ask_question.py`: 30s → 120s
  - `browser_session.py`: 30s → 120s
  - Resolves Issue #4

### Fixed
- **Thinking Message Detection** - Fixed incomplete answers showing placeholder text
  - Now waits for `div.thinking-message` element to disappear before reading answer
  - Answers like "Reviewing the content..." or "Looking for answers..." no longer returned prematurely
  - Works reliably across all languages and NotebookLM UI changes

- **Correct CSS Selectors** - Updated to match current NotebookLM UI
  - Changed from `.response-content, .message-content` to `.to-user-container .message-text-content`
  - Consistent selectors across all scripts

- **Stability Detection** - Improved answer completeness check
  - Now requires 3 consecutive stable polls instead of 1 second wait
  - Prevents truncated responses during streaming

## [1.2.0] - 2025-10-28

### Added
- Initial public release
- NotebookLM integration via browser automation
- Session-based conversations with Gemini 2.5
- Notebook library management
- Knowledge base preparation tools
- Google authentication with persistent sessions
