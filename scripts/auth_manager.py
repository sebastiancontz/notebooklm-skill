#!/usr/bin/env python3
"""
Authentication Manager for NotebookLM
Handles Google login and browser state persistence
Based on the MCP server implementation

Implements hybrid auth approach:
- Persistent browser profile (user_data_dir) for fingerprint consistency
- Manual cookie injection from state.json for session cookies (Playwright bug workaround)
See: https://github.com/microsoft/playwright/issues/36139
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import TYPE_CHECKING, Any, Dict, Optional

if TYPE_CHECKING:
    from patchright.sync_api import BrowserContext, Page

if __package__:
    from .browser_utils import BrowserFactory
    from .config import (
        AUTH_INFO_FILE,
        BROWSER_LOCK_FILE,
        BROWSER_PROFILE_DIR,
        BROWSER_STATE_DIR,
        DATA_DIR,
        LOGIN_TIMEOUT_MINUTES,
        NOTEBOOKLM_AUTHENTICATED_URL_PATTERN,
        PAGE_LOAD_TIMEOUT,
        STATE_FILE,
    )
else:
    SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from browser_utils import BrowserFactory
    from config import (
        AUTH_INFO_FILE,
        BROWSER_LOCK_FILE,
        BROWSER_PROFILE_DIR,
        BROWSER_STATE_DIR,
        DATA_DIR,
        LOGIN_TIMEOUT_MINUTES,
        NOTEBOOKLM_AUTHENTICATED_URL_PATTERN,
        PAGE_LOAD_TIMEOUT,
        STATE_FILE,
    )


class AuthManager:
    """
    Manages authentication and browser state for NotebookLM

    Features:
    - Interactive Google login
    - Browser state persistence
    - Session restoration
    - Account switching
    """

    def __init__(self, data_dir: Optional[Path] = None):
        """Initialize the authentication manager"""
        if data_dir is not None:
            resolved_data_dir = Path(data_dir)
            self.browser_state_dir = resolved_data_dir / "browser_state"
            self.browser_profile_dir = self.browser_state_dir / "browser_profile"
            self.browser_lock_file = self.browser_state_dir / ".profile.lock"
            self.state_file = self.browser_state_dir / "state.json"
            self.auth_info_file = resolved_data_dir / "auth_info.json"
        else:
            resolved_data_dir = DATA_DIR
            self.browser_state_dir = BROWSER_STATE_DIR
            self.browser_profile_dir = BROWSER_PROFILE_DIR
            self.browser_lock_file = BROWSER_LOCK_FILE
            self.state_file = STATE_FILE
            self.auth_info_file = AUTH_INFO_FILE

        resolved_data_dir.mkdir(parents=True, exist_ok=True)
        self.browser_state_dir.mkdir(parents=True, exist_ok=True)

    def is_authenticated(self) -> bool:
        """Check if valid authentication exists"""
        if not self.state_file.exists():
            return False

        # Check if state file is not too old (7 days)
        age_days = (time.time() - self.state_file.stat().st_mtime) / 86400
        if age_days > 7:
            print(
                f"⚠️ Browser state is {age_days:.1f} days old, may need re-authentication",
                file=sys.stderr,
            )

        return True

    def get_auth_info(self) -> Dict[str, Any]:
        """Get authentication information"""
        info: Dict[str, Any] = {
            'authenticated': self.is_authenticated(),
            'state_file': str(self.state_file),
            'state_exists': self.state_file.exists()
        }

        if self.auth_info_file.exists():
            try:
                with open(self.auth_info_file, 'r', encoding='utf-8') as f:
                    saved_info = json.load(f)
                    info.update(saved_info)
            except Exception:
                pass

        if info['state_exists']:
            age_hours = (time.time() - self.state_file.stat().st_mtime) / 3600
            info['state_age_hours'] = age_hours

        return info

    @staticmethod
    def _is_page_authenticated(page: Page, settle_ms: int = 2000) -> bool:
        """Wait briefly for client-side redirects before verifying NotebookLM URL."""
        try:
            page.wait_for_load_state("networkidle", timeout=settle_ms)
        except Exception:
            pass
        return bool(NOTEBOOKLM_AUTHENTICATED_URL_PATTERN.match(page.url))

    def setup_auth(
        self,
        headless: bool = False,
        timeout_minutes: float = LOGIN_TIMEOUT_MINUTES
    ) -> bool:
        """
        Perform interactive authentication setup

        Args:
            headless: Run browser in headless mode (False for login)
            timeout_minutes: Maximum time to wait for login

        Returns:
            True if authentication successful
        """
        print("🔐 Starting authentication setup...")
        print(f"  Timeout: {timeout_minutes} minutes")

        try:
            with BrowserFactory.session(
                headless=headless,
                user_data_dir=str(self.browser_profile_dir),
                lock_file=self.browser_lock_file,
            ) as context:
                # Navigate to NotebookLM
                page = context.new_page()
                page.goto(
                    "https://notebooklm.google.com",
                    wait_until="domcontentloaded",
                    timeout=PAGE_LOAD_TIMEOUT,
                )

                # Check if already authenticated (after allowing client-side redirect to settle)
                if self._is_page_authenticated(page):
                    print("  ✅ Already authenticated!")
                    self._save_browser_state(context)
                    self._save_auth_info()
                    return True

                # Wait for manual login
                print("\n  ⏳ Please log in to your Google account...")
                print(f"  ⏱️  Waiting up to {timeout_minutes} minutes for login...")

                try:
                    # Wait for a recognized NotebookLM domain, not one embedded in a parameter
                    timeout_ms = int(timeout_minutes * 60 * 1000)
                    page.wait_for_url(NOTEBOOKLM_AUTHENTICATED_URL_PATTERN, timeout=timeout_ms)

                    print("  ✅ Login successful!")

                    # Save authentication state
                    self._save_browser_state(context)
                    self._save_auth_info()
                    return True

                except Exception as e:
                    print(f"  ❌ Authentication timeout: {e}", file=sys.stderr)
                    return False

        except Exception as e:
            print(f"  ❌ Error: {e}", file=sys.stderr)
            return False

    def _save_browser_state(self, context: BrowserContext, quiet: bool = False) -> None:
        """Save browser state to disk"""
        try:
            # Save storage state (cookies, localStorage)
            context.storage_state(path=str(self.state_file))
            if not quiet:
                print(f"  💾 Saved browser state to: {self.state_file}")
        except Exception as e:
            print(f"  ❌ Failed to save browser state: {e}", file=sys.stderr)
            raise

    def _save_auth_info(self) -> None:
        """Save authentication metadata atomically"""
        tmp_path: Optional[str] = None
        try:
            self.auth_info_file.parent.mkdir(parents=True, exist_ok=True)
            info = {
                'authenticated_at': time.time(),
                'authenticated_at_iso': time.strftime('%Y-%m-%d %H:%M:%S')
            }
            with tempfile.NamedTemporaryFile(
                mode='w',
                dir=str(self.auth_info_file.parent),
                prefix='.auth_info_',
                suffix='.tmp',
                delete=False,
                encoding='utf-8',
            ) as tmp_file:
                tmp_path = tmp_file.name
                json.dump(info, tmp_file, indent=2)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, self.auth_info_file)
            tmp_path = None
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def clear_auth(self) -> bool:
        """
        Clear all authentication data

        Returns:
            True if cleared successfully
        """
        print("🗑️ Clearing authentication data...")

        try:
            if self.auth_info_file.exists():
                self.auth_info_file.unlink()
                print("  ✅ Removed auth info")

            if self.browser_state_dir.exists():
                shutil.rmtree(self.browser_state_dir)
                self.browser_state_dir.mkdir(parents=True, exist_ok=True)
                print("  ✅ Cleared browser state")

            return True

        except Exception as e:
            print(f"  ❌ Error clearing auth: {e}", file=sys.stderr)
            return False

    def re_auth(
        self,
        headless: bool = False,
        timeout_minutes: float = LOGIN_TIMEOUT_MINUTES
    ) -> bool:
        """
        Perform re-authentication (clear and setup)

        Args:
            headless: Run browser in headless mode
            timeout_minutes: Login timeout in minutes

        Returns:
            True if successful
        """
        print("🔄 Starting re-authentication...")

        self.clear_auth()
        return self.setup_auth(headless, timeout_minutes)

    def validate_auth(self) -> bool:
        """
        Validate that stored authentication works
        Uses persistent context to match actual usage pattern

        Returns:
            True if authentication is valid
        """
        if not self.is_authenticated():
            return False

        print("🔍 Validating authentication...")

        try:
            with BrowserFactory.session(
                headless=True,
                user_data_dir=str(self.browser_profile_dir),
                lock_file=self.browser_lock_file,
            ) as context:
                page = context.new_page()
                page.goto(
                    "https://notebooklm.google.com",
                    wait_until="domcontentloaded",
                    timeout=PAGE_LOAD_TIMEOUT,
                )

                if self._is_page_authenticated(page):
                    print("  ✅ Authentication is valid")
                    return True
                else:
                    print("  ❌ Authentication is invalid (redirected to login)", file=sys.stderr)
                    return False

        except Exception as e:
            print(f"  ❌ Validation failed: {e}", file=sys.stderr)
            return False


def main() -> int:
    """Command-line interface for authentication management"""
    parser = argparse.ArgumentParser(description='Manage NotebookLM authentication')

    subparsers = parser.add_subparsers(dest='command', help='Commands')

    # Setup command
    setup_parser = subparsers.add_parser('setup', help='Setup authentication')
    setup_parser.add_argument('--headless', action='store_true', help='Run in headless mode')
    setup_parser.add_argument(
        '--timeout',
        type=float,
        default=LOGIN_TIMEOUT_MINUTES,
        help=f'Login timeout in minutes (default: {LOGIN_TIMEOUT_MINUTES})'
    )

    # Status command
    status_parser = subparsers.add_parser('status', help='Check authentication status')
    status_parser.add_argument('--validate', action='store_true', help='Check stored auth against NotebookLM')

    # Validate command
    subparsers.add_parser('validate', help='Validate authentication')

    # Clear command
    subparsers.add_parser('clear', help='Clear authentication')

    # Re-auth command
    reauth_parser = subparsers.add_parser('reauth', help='Re-authenticate (clear + setup)')
    reauth_parser.add_argument(
        '--timeout',
        type=float,
        default=LOGIN_TIMEOUT_MINUTES,
        help=f'Login timeout in minutes (default: {LOGIN_TIMEOUT_MINUTES})'
    )

    args = parser.parse_args()

    # Initialize manager
    auth = AuthManager()

    # Execute command
    if args.command == 'setup':
        if auth.setup_auth(headless=args.headless, timeout_minutes=args.timeout):
            print("\n✅ Authentication setup complete!")
            print("You can now use ask_question.py to query NotebookLM")
            return 0
        print("\n❌ Authentication setup failed", file=sys.stderr)
        return 1

    elif args.command == 'status':
        info = auth.get_auth_info()
        print("\n🔐 Authentication Status:")
        print(f"  Authenticated: {'Yes' if info['authenticated'] else 'No'}")
        print("  Live validation: Not checked" if not args.validate else "  Live validation: Checking...")
        if info.get('state_age_hours'):
            print(f"  State age: {info['state_age_hours']:.1f} hours")
        if info.get('authenticated_at_iso'):
            print(f"  Last auth: {info['authenticated_at_iso']}")
        print(f"  State file: {info['state_file']}")
        if args.validate:
            valid = auth.validate_auth()
            print(f"  Validated: {'Yes' if valid else 'No'}")
            return 0 if valid else 1
        return 0

    elif args.command == 'validate':
        if auth.validate_auth():
            print("Authentication is valid and working")
            return 0
        print("Authentication is invalid or expired", file=sys.stderr)
        print("Run: auth_manager.py setup", file=sys.stderr)
        return 1

    elif args.command == 'clear':
        if auth.clear_auth():
            print("Authentication cleared")
            return 0
        return 1

    elif args.command == 'reauth':
        if auth.re_auth(timeout_minutes=args.timeout):
            print("\n✅ Re-authentication complete!")
            return 0
        print("\n❌ Re-authentication failed", file=sys.stderr)
        return 1

    else:
        parser.print_help()
        return 1


if __name__ == "__main__":
    sys.exit(main())
