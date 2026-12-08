# NotebookLM Skill Usage Patterns

Advanced patterns for using the NotebookLM skill effectively.

## Always Use `run.py`

```bash
python scripts/run.py auth_manager.py status
python scripts/run.py ask_question.py --question "..."
```

## Pattern 1: Initial Setup

```bash
# 1. Check authentication
python scripts/run.py auth_manager.py status

# 2. If not authenticated, setup (browser opens visibly)
python scripts/run.py auth_manager.py setup

# 3. Add first notebook (ask user for metadata if unknown)
python scripts/run.py notebook_manager.py add \
  --url "https://notebook.google.com/notebook/..." \
  --name "User provided name" \
  --description "User provided description" \
  --topics "user,provided,topics"
```

## Pattern 2: Smart Discovery Add

When the user shares a NotebookLM URL without metadata:

```bash
# 1. Query the notebook to discover its content
python scripts/run.py ask_question.py \
  --question "What is the content of this notebook? What topics are covered? Provide a complete overview briefly and concisely" \
  --notebook-url "[URL]" \
  --no-reminder

# 2. Add with discovered info (never guess generic metadata)
python scripts/run.py notebook_manager.py add \
  --url "[URL]" \
  --name "[Based on content]" \
  --description "[From discovery]" \
  --topics "[Extracted topics]"
```

## Pattern 3: Single-Session Batch Research & JSON Output

When you have multiple questions for the same notebook, pass them in one call so they share a single Chrome launch and page load:

```bash
# Multiple --question flags
python scripts/run.py ask_question.py \
  --notebook-id api-docs \
  --question "Explain authentication flow" \
  --question "List error codes and retry semantics" \
  --no-reminder \
  --json

# Or from a file (JSON array or one question per line)
python scripts/run.py ask_question.py \
  --notebook-id api-docs \
  --questions-file questions.json \
  --no-reminder \
  --json
```

## Pattern 4: Follow-Up Questions

When NotebookLM responds with `EXTREMELY IMPORTANT: Is that ALL you need to know?`:
1. Stop and compare the answer against the user's request.
2. If gaps exist, ask a focused follow-up including full context:
   ```bash
   python scripts/run.py ask_question.py --question "Follow-up with previous context..."
   ```
3. Repeat until complete, then synthesize all answers.

## Pattern 5: Multi-Notebook Comparison

```bash
python scripts/run.py notebook_manager.py activate --id notebook-1
python scripts/run.py ask_question.py --question "Question" --no-reminder

python scripts/run.py notebook_manager.py activate --id notebook-2
python scripts/run.py ask_question.py --question "Same question" --no-reminder
```

## Pattern 6: Error Recovery

```bash
# Expired or invalid auth
python scripts/run.py auth_manager.py reauth

# Corrupted browser profile / lock timeout
python scripts/run.py cleanup_manager.py --confirm --preserve-library
python scripts/run.py auth_manager.py setup
```

## Best Practices

1. **Always use `run.py`** — Handles `.venv` creation/verification and avoids overhead for stdlib tools.
2. **Batch related questions** — Use repeated `--question` or `--questions-file` to avoid repeated browser cold starts.
3. **Include context** — Each CLI invocation starts a fresh browser session.
4. **Never parallelize against the same profile** — `BrowserFactory.session()` locks `data/browser_state/.profile.lock` so concurrent processes serialize safely rather than corrupting Chrome state.
5. **Use a dedicated Google account** and keep `data/` uncommitted.
