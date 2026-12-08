#!/usr/bin/env python3
"""
Notebook Library Management for NotebookLM
Manages a library of NotebookLM notebooks with metadata
Based on the MCP server implementation
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from typing import Any, Dict, List, Optional
import unicodedata

if __package__:
    from .config import (
        DATA_DIR,
        LIBRARY_FILE,
        NOTEBOOKLM_DEBUG,
        NOTEBOOKLM_URL_PATTERN,
        _env_bool,
    )
else:
    SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from config import (
        DATA_DIR,
        LIBRARY_FILE,
        NOTEBOOKLM_DEBUG,
        NOTEBOOKLM_URL_PATTERN,
        _env_bool,
    )


def slugify_notebook_id(name: str) -> str:
    """Normalize a display name into a URL- and filesystem-safe ASCII slug."""
    normalized = unicodedata.normalize("NFKD", name or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    if not slug:
        raise ValueError(f"Notebook name '{name}' does not produce a valid ID")
    return slug


def validate_notebook_url(url: str) -> str:
    """Validate that a notebook URL targets a recognized NotebookLM domain."""
    cleaned = (url or "").strip()
    if not NOTEBOOKLM_URL_PATTERN.match(cleaned):
        raise ValueError(
            f"Invalid NotebookLM URL '{url}'. Expected https://notebook.google.com/... "
            "or https://notebooklm.google.com/..."
        )
    return cleaned


def _parse_csv_list(raw: Optional[str]) -> Optional[List[str]]:
    """Split a comma-separated CLI option into non-empty stripped items."""
    if raw is None:
        return None
    return [item.strip() for item in raw.split(",") if item.strip()]


def _validate_topics(topics: List[str]) -> List[str]:
    """Ensure topics is a non-empty list of non-empty strings."""
    cleaned = [t.strip() for t in topics if isinstance(t, str) and t.strip()]
    if not cleaned:
        raise ValueError("At least one non-empty topic is required")
    return cleaned


class NotebookLibrary:
    """Manages a collection of NotebookLM notebooks with metadata"""

    def __init__(self, library_file: Optional[Path] = None):
        """Initialize the notebook library"""
        self.library_file = Path(library_file) if library_file else LIBRARY_FILE
        self.data_dir = self.library_file.parent if library_file else DATA_DIR
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.notebooks: Dict[str, Dict[str, Any]] = {}
        self.active_notebook_id: Optional[str] = None

        # Load existing library
        self._load_library()

    def _load_library(self) -> None:
        """Load library from disk"""
        if self.library_file.exists():
            try:
                with open(self.library_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    self.notebooks = data.get('notebooks', {})
                    self.active_notebook_id = data.get('active_notebook_id')
                    if _env_bool("NOTEBOOKLM_DEBUG", NOTEBOOKLM_DEBUG):
                        print(f"📚 Loaded library with {len(self.notebooks)} notebooks")
            except Exception as e:
                print(f"⚠️ Error loading library: {e}", file=sys.stderr)
                self.notebooks = {}
                self.active_notebook_id = None
        else:
            self._save_library()

    def _save_library(self) -> None:
        """Save library to disk atomically"""
        tmp_path: Optional[str] = None
        try:
            self.library_file.parent.mkdir(parents=True, exist_ok=True)
            data = {
                'notebooks': self.notebooks,
                'active_notebook_id': self.active_notebook_id,
                'updated_at': datetime.now().isoformat()
            }
            with tempfile.NamedTemporaryFile(
                mode='w',
                dir=str(self.library_file.parent),
                prefix='.library_',
                suffix='.tmp',
                delete=False,
                encoding='utf-8',
            ) as tmp_file:
                tmp_path = tmp_file.name
                json.dump(data, tmp_file, indent=2)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, self.library_file)
            tmp_path = None
        except Exception as e:
            print(f"❌ Error saving library: {e}", file=sys.stderr)
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass

    def add_notebook(
        self,
        url: str,
        name: str,
        description: str,
        topics: List[str],
        content_types: Optional[List[str]] = None,
        use_cases: Optional[List[str]] = None,
        tags: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        Add a new notebook to the library

        Args:
            url: NotebookLM notebook URL
            name: Display name for the notebook
            description: What's in this notebook
            topics: Topics covered
            content_types: Types of content (optional)
            use_cases: When to use this notebook (optional)
            tags: Additional tags for organization (optional)

        Returns:
            The created notebook object
        """
        validated_url = validate_notebook_url(url)
        validated_topics = _validate_topics(topics)
        notebook_id = slugify_notebook_id(name)

        # Check for duplicates
        if notebook_id in self.notebooks:
            raise ValueError(f"Notebook with ID '{notebook_id}' already exists")

        now_iso = datetime.now().isoformat()
        notebook = {
            'id': notebook_id,
            'url': validated_url,
            'name': name,
            'description': description,
            'topics': validated_topics,
            'content_types': content_types or [],
            'use_cases': use_cases or [],
            'tags': tags or [],
            'created_at': now_iso,
            'updated_at': now_iso,
            'use_count': 0,
            'last_used': None
        }

        # Add to library
        self.notebooks[notebook_id] = notebook

        # Set as active if it's the first notebook
        if len(self.notebooks) == 1:
            self.active_notebook_id = notebook_id

        self._save_library()

        print(f"✅ Added notebook: {name} ({notebook_id})")
        return notebook

    def remove_notebook(self, notebook_id: str) -> bool:
        """
        Remove a notebook from the library

        Args:
            notebook_id: ID of notebook to remove

        Returns:
            True if removed, False if not found
        """
        if notebook_id in self.notebooks:
            del self.notebooks[notebook_id]

            # Clear active if it was removed
            if self.active_notebook_id == notebook_id:
                self.active_notebook_id = None
                # Set new active if there are other notebooks
                if self.notebooks:
                    self.active_notebook_id = list(self.notebooks.keys())[0]

            self._save_library()
            print(f"✅ Removed notebook: {notebook_id}")
            return True

        print(f"⚠️ Notebook not found: {notebook_id}", file=sys.stderr)
        return False

    def update_notebook(
        self,
        notebook_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        topics: Optional[List[str]] = None,
        content_types: Optional[List[str]] = None,
        use_cases: Optional[List[str]] = None,
        tags: Optional[List[str]] = None,
        url: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Update notebook metadata

        Args:
            notebook_id: ID of notebook to update
            Other args: Fields to update (None = keep existing)

        Returns:
            Updated notebook object
        """
        if notebook_id not in self.notebooks:
            raise ValueError(f"Notebook not found: {notebook_id}")

        validated_url = validate_notebook_url(url) if url is not None else None
        validated_topics = _validate_topics(topics) if topics is not None else None

        notebook = self.notebooks[notebook_id]

        # Update fields if provided
        if name is not None:
            notebook['name'] = name
        if description is not None:
            notebook['description'] = description
        if validated_topics is not None:
            notebook['topics'] = validated_topics
        if content_types is not None:
            notebook['content_types'] = content_types
        if use_cases is not None:
            notebook['use_cases'] = use_cases
        if tags is not None:
            notebook['tags'] = tags
        if validated_url is not None:
            notebook['url'] = validated_url

        notebook['updated_at'] = datetime.now().isoformat()

        self._save_library()
        print(f"✅ Updated notebook: {notebook['name']}")
        return notebook

    def get_notebook(self, notebook_id: str) -> Optional[Dict[str, Any]]:
        """Get a specific notebook by ID"""
        return self.notebooks.get(notebook_id)

    def list_notebooks(self) -> List[Dict[str, Any]]:
        """List all notebooks in the library"""
        return list(self.notebooks.values())

    def search_notebooks(self, query: str) -> List[Dict[str, Any]]:
        """
        Search notebooks by query

        Args:
            query: Search query (searches name, description, topics, tags)

        Returns:
            List of matching notebooks
        """
        query_lower = query.lower()
        results = []

        for notebook in self.notebooks.values():
            # Search in various fields
            searchable = [
                notebook['name'].lower(),
                notebook['description'].lower(),
                ' '.join(notebook['topics']).lower(),
                ' '.join(notebook['tags']).lower(),
                ' '.join(notebook.get('use_cases', [])).lower()
            ]

            if any(query_lower in field for field in searchable):
                results.append(notebook)

        return results

    def select_notebook(self, notebook_id: str) -> Dict[str, Any]:
        """
        Set a notebook as active

        Args:
            notebook_id: ID of notebook to activate

        Returns:
            The activated notebook
        """
        if notebook_id not in self.notebooks:
            raise ValueError(f"Notebook not found: {notebook_id}")

        self.active_notebook_id = notebook_id
        self._save_library()

        notebook = self.notebooks[notebook_id]
        print(f"✅ Activated notebook: {notebook['name']}")
        return notebook

    def get_active_notebook(self) -> Optional[Dict[str, Any]]:
        """Get the currently active notebook"""
        if self.active_notebook_id:
            return self.notebooks.get(self.active_notebook_id)
        return None

    def increment_use_count(self, notebook_id: str) -> Dict[str, Any]:
        """
        Increment usage counter for a notebook

        Args:
            notebook_id: ID of notebook that was used

        Returns:
            Updated notebook
        """
        if notebook_id not in self.notebooks:
            raise ValueError(f"Notebook not found: {notebook_id}")

        notebook = self.notebooks[notebook_id]
        notebook['use_count'] += 1
        notebook['last_used'] = datetime.now().isoformat()

        self._save_library()
        return notebook

    def get_stats(self) -> Dict[str, Any]:
        """Get library statistics"""
        total_notebooks = len(self.notebooks)
        total_topics = set()
        total_use_count = 0

        for notebook in self.notebooks.values():
            total_topics.update(notebook['topics'])
            total_use_count += notebook['use_count']

        # Find most used
        most_used = None
        if self.notebooks:
            most_used = max(
                self.notebooks.values(),
                key=lambda n: n['use_count']
            )

        return {
            'total_notebooks': total_notebooks,
            'total_topics': len(total_topics),
            'total_use_count': total_use_count,
            'active_notebook': self.get_active_notebook(),
            'most_used_notebook': most_used,
            'library_path': str(self.library_file)
        }


def main() -> int:
    """Command-line interface for notebook management"""
    parser = argparse.ArgumentParser(description='Manage NotebookLM library')

    subparsers = parser.add_subparsers(dest='command', help='Commands')

    # Add command
    add_parser = subparsers.add_parser('add', help='Add a notebook')
    add_parser.add_argument('--url', required=True, help='NotebookLM URL')
    add_parser.add_argument('--name', required=True, help='Display name')
    add_parser.add_argument('--description', required=True, help='Description')
    add_parser.add_argument('--topics', required=True, help='Comma-separated topics')
    add_parser.add_argument('--content-types', help='Comma-separated content types')
    add_parser.add_argument('--use-cases', help='Comma-separated use cases')
    add_parser.add_argument('--tags', help='Comma-separated tags')

    # List command
    subparsers.add_parser('list', help='List all notebooks')

    # Search command
    search_parser = subparsers.add_parser('search', help='Search notebooks')
    search_parser.add_argument('--query', required=True, help='Search query')

    # Activate command
    activate_parser = subparsers.add_parser('activate', help='Set active notebook')
    activate_parser.add_argument('--id', required=True, help='Notebook ID')

    # Remove command
    remove_parser = subparsers.add_parser('remove', help='Remove a notebook')
    remove_parser.add_argument('--id', required=True, help='Notebook ID')

    # Update command
    update_parser = subparsers.add_parser('update', help='Update notebook metadata')
    update_parser.add_argument('--id', required=True, help='Notebook ID')
    update_parser.add_argument('--name', help='New display name')
    update_parser.add_argument('--description', help='New description')
    update_parser.add_argument('--topics', help='Comma-separated topics (replaces existing)')
    update_parser.add_argument('--content-types', help='Comma-separated content types (replaces existing)')
    update_parser.add_argument('--use-cases', help='Comma-separated use cases (replaces existing)')
    update_parser.add_argument('--tags', help='Comma-separated tags (replaces existing)')
    update_parser.add_argument('--url', help='New NotebookLM URL')

    # Stats command
    subparsers.add_parser('stats', help='Show library statistics')

    args = parser.parse_args()

    # Initialize library
    library = NotebookLibrary()

    try:
        if args.command == 'add':
            topics = _parse_csv_list(args.topics) or []
            content_types = _parse_csv_list(args.content_types)
            use_cases = _parse_csv_list(args.use_cases)
            tags = _parse_csv_list(args.tags)

            notebook = library.add_notebook(
                url=args.url,
                name=args.name,
                description=args.description,
                topics=topics,
                content_types=content_types,
                use_cases=use_cases,
                tags=tags
            )
            print(json.dumps(notebook, indent=2))
            return 0

        elif args.command == 'list':
            notebooks = library.list_notebooks()
            if notebooks:
                print("\n📚 Notebook Library:")
                for notebook in notebooks:
                    active = " [ACTIVE]" if notebook['id'] == library.active_notebook_id else ""
                    print(f"\n  📓 {notebook['name']}{active}")
                    print(f"     ID: {notebook['id']}")
                    print(f"     Topics: {', '.join(notebook['topics'])}")
                    print(f"     Uses: {notebook['use_count']}")
            else:
                print("📚 Library is empty. Add notebooks with: notebook_manager.py add")
            return 0

        elif args.command == 'search':
            results = library.search_notebooks(args.query)
            if results:
                print(f"\n🔍 Found {len(results)} notebooks:")
                for notebook in results:
                    print(f"\n  📓 {notebook['name']} ({notebook['id']})")
                    print(f"     {notebook['description']}")
            else:
                print(f"🔍 No notebooks found for: {args.query}")
            return 0

        elif args.command == 'activate':
            notebook = library.select_notebook(args.id)
            print(f"Now using: {notebook['name']}")
            return 0

        elif args.command == 'remove':
            if library.remove_notebook(args.id):
                print("Notebook removed from library")
                return 0
            return 1

        elif args.command == 'update':
            topics = _parse_csv_list(args.topics)
            content_types = _parse_csv_list(args.content_types)
            use_cases = _parse_csv_list(args.use_cases)
            tags = _parse_csv_list(args.tags)
            notebook = library.update_notebook(
                notebook_id=args.id,
                name=args.name,
                description=args.description,
                topics=topics,
                content_types=content_types,
                use_cases=use_cases,
                tags=tags,
                url=args.url
            )
            print(json.dumps(notebook, indent=2))
            return 0

        elif args.command == 'stats':
            stats = library.get_stats()
            print("\n📊 Library Statistics:")
            print(f"  Total notebooks: {stats['total_notebooks']}")
            print(f"  Total topics: {stats['total_topics']}")
            print(f"  Total uses: {stats['total_use_count']}")
            if stats['active_notebook']:
                print(f"  Active: {stats['active_notebook']['name']}")
            if stats['most_used_notebook']:
                print(f"  Most used: {stats['most_used_notebook']['name']} ({stats['most_used_notebook']['use_count']} uses)")
            print(f"  Library path: {stats['library_path']}")
            return 0

        else:
            parser.print_help()
            return 1
    except ValueError as e:
        print(f"❌ {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
