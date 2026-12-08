# NotebookLM Skill Troubleshooting Guide

## Quick Fix Table

| Error | Solution |
|-------|----------|
| `ModuleNotFoundError` | Use `python scripts/run.py [script].py` |
| Authentication failed / expired | Run `python scripts/run.py auth_manager.py reauth` (visible browser) |
| Browser crash or profile lock timeout | `python scripts/run.py cleanup_manager.py --confirm --preserve-library` |
| Rate limit hit (50/day) | Wait for reset or switch Google accounts (`reauth`) |
| Notebook not found | `python scripts/run.py notebook_manager.py list` |
| Dependency issues | `python scripts/run.py --repair` |

## Critical: Always Use `run.py`

Most environment issues are solved by using the `run.py` wrapper:

```bash
# ✅ CORRECT - Always:
python scripts/run.py auth_manager.py status
python scripts/run.py ask_question.py --question "..."

# ❌ WRONG - Never:
python scripts/auth_manager.py status  # ModuleNotFoundError without active .venv!
```

## Common Issues and Solutions

### Authentication Issues

#### Not authenticated error
```
⚠️ Not authenticated. Run: python scripts/run.py auth_manager.py setup
```

**Solution:**
```bash
python scripts/run.py auth_manager.py status --validate
python scripts/run.py auth_manager.py setup
# Log in manually in the Chrome window that opens
```

#### Authentication expires frequently
**Solution:**
```bash
python scripts/run.py cleanup_manager.py --confirm --preserve-library
python scripts/run.py auth_manager.py setup --timeout 15
```

#### Google blocks automated login
**Solution:**
1. Use a dedicated Google account for automation.
2. Always use the default visible browser for `setup` / `reauth` (do not pass `--headless` during interactive login):
   ```bash
   python scripts/run.py auth_manager.py setup
   ```

### Browser Issues

#### Browser crashes, hangs, or profile lock timeout
**Solution:**
```bash
# Kill hanging Chrome processes if any remain
pkill -f chrome

# Clean browser state (preserves library.json)
python scripts/run.py cleanup_manager.py --confirm --preserve-library

# Re-authenticate
python scripts/run.py auth_manager.py reauth
```

#### Browser not found error
**Solution:**
```bash
# Repair environment and reinstall Chrome
python scripts/run.py --repair
```

### Rate Limiting

#### Rate limit exceeded (50 queries/day on free accounts)
**Solutions:**
1. Wait for daily quota reset (midnight PST).
2. Switch Google accounts:
   ```bash
   python scripts/run.py auth_manager.py reauth
   ```

### Notebook Access Issues

#### Notebook not found
```bash
python scripts/run.py notebook_manager.py list
python scripts/run.py notebook_manager.py search --query "keyword"

python scripts/run.py notebook_manager.py add \
  --url "https://notebook.google.com/notebook/..." \
  --name "Name" \
  --description "What this notebook contains" \
  --topics "topic1,topic2"
```

#### Wrong notebook being used
```bash
python scripts/run.py notebook_manager.py list | grep "\[ACTIVE\]"
python scripts/run.py notebook_manager.py activate --id correct-id
```

### Virtual Environment Issues

#### Corrupted `.venv` or missing packages
```bash
python scripts/run.py --repair
```

#### Wrong Python version (needs 3.9+)
```bash
python3 --version
python3 scripts/run.py auth_manager.py status
```

### Network & Timeout Issues

#### Connection or slow-answer timeouts
```bash
export QUERY_TIMEOUT_SECONDS=420
export PAGE_LOAD_TIMEOUT=60000
export LOGIN_TIMEOUT_MINUTES=15
```

### Data Issues

#### Corrupted notebook library
`NotebookLibrary` resets cleanly if `library.json` is unreadable, or you can restore/re-add:
```bash
cp data/library.json library.backup.json
rm data/library.json
python scripts/run.py notebook_manager.py add --url ... --name ... --description ... --topics ...
```

#### Disk space full
```bash
python scripts/run.py cleanup_manager.py --confirm --preserve-library
```

## Debugging Techniques

### Enable verbose capture diagnostics
```bash
export NOTEBOOKLM_DEBUG=1
python scripts/run.py ask_question.py --question "Test" --show-browser --debug
```

### Test individual components
```bash
python scripts/run.py auth_manager.py status --validate
python scripts/run.py notebook_manager.py list
python scripts/run.py ask_question.py --question "test" --show-browser --debug
```

## Recovery Procedures

### Complete reset
```bash
pkill -f chrome
cp data/library.json ~/library.backup.json 2>/dev/null || true
python scripts/run.py cleanup_manager.py --confirm --force
rm -rf .venv
python scripts/run.py auth_manager.py setup
mkdir -p data && mv ~/library.backup.json data/library.json 2>/dev/null || true
```

### Partial recovery (keep data)
```bash
rm -rf .venv
python scripts/run.py --repair
```
