#!/usr/bin/env python3
"""
GitHub Library Usage Finder
Searches GitHub for Python files using a specific library and extracts code blocks
where the library is used, handling imports and aliases intelligently.
"""

import ast
import argparse
import os
import sys
import time
from typing import List, Dict, Set, Tuple
import requests


class LibraryUsageExtractor(ast.NodeVisitor):
    """AST visitor to extract code blocks where a library is used."""

    def __init__(self, library_name: str, source_lines: List[str]):
        self.library_name = library_name
        self.source_lines = source_lines
        self.aliases = {library_name}  # Set of names the library is imported as
        self.usage_blocks = []  # List of (start_line, end_line, code) tuples
        self.current_function = None
        self.library_used_in_function = False

    def visit_Import(self, node: ast.Import):
        """Handle 'import library' and 'import library as alias'."""
        for alias in node.names:
            if alias.name == self.library_name or alias.name.startswith(f"{self.library_name}."):
                if alias.asname:
                    self.aliases.add(alias.asname)
                else:
                    self.aliases.add(alias.name.split('.')[0])
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        """Handle 'from library import ...'."""
        if node.module and (node.module == self.library_name or node.module.startswith(f"{self.library_name}.")):
            for alias in node.names:
                if alias.asname:
                    self.aliases.add(alias.asname)
                else:
                    self.aliases.add(alias.name)
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef):
        """Visit function definitions to track library usage within them."""
        parent_function = self.current_function
        parent_library_used = self.library_used_in_function

        self.current_function = node
        self.library_used_in_function = False

        # Visit all child nodes
        self.generic_visit(node)

        # If library was used in this function, extract it
        if self.library_used_in_function:
            self._extract_block(node)

        self.current_function = parent_function
        self.library_used_in_function = parent_library_used

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef):
        """Visit async function definitions."""
        self.visit_FunctionDef(node)

    def visit_ClassDef(self, node: ast.ClassDef):
        """Visit class definitions to check for library usage."""
        # Check if any methods use the library
        has_usage = False
        for item in node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # Temporarily visit to check for usage
                saved_blocks = len(self.usage_blocks)
                self.generic_visit(item)
                if len(self.usage_blocks) > saved_blocks:
                    has_usage = True

        # If class uses library, extract the whole class
        if has_usage:
            self._extract_block(node)
        else:
            self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute):
        """Visit attribute access (e.g., library.function())."""
        if isinstance(node.value, ast.Name) and node.value.id in self.aliases:
            self.library_used_in_function = True
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name):
        """Visit name references."""
        if node.id in self.aliases:
            self.library_used_in_function = True
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        """Visit function calls to detect library usage."""
        # Check if it's a call to the library
        if isinstance(node.func, ast.Name) and node.func.id in self.aliases:
            self.library_used_in_function = True
        elif isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name) and node.func.value.id in self.aliases:
                self.library_used_in_function = True
        self.generic_visit(node)

    def _extract_block(self, node: ast.AST):
        """Extract the code block for a given AST node."""
        start_line = node.lineno - 1  # 0-indexed
        end_line = node.end_lineno  # Inclusive, 1-indexed

        if start_line < len(self.source_lines) and end_line <= len(self.source_lines):
            code_block = '\n'.join(self.source_lines[start_line:end_line])
            self.usage_blocks.append({
                'start_line': start_line + 1,
                'end_line': end_line,
                'code': code_block
            })

    def extract_top_level_usage(self, tree: ast.AST):
        """Extract top-level code that uses the library (not in functions/classes)."""
        for node in ast.walk(tree):
            # Skip import statements as we already processed them
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                continue

            # Skip function and class definitions (handled separately)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue

            # Check for library usage in top-level statements
            if isinstance(node, (ast.Expr, ast.Assign, ast.AugAssign)):
                if self._node_uses_library(node):
                    self._extract_block(node)

    def _node_uses_library(self, node: ast.AST) -> bool:
        """Check if a node uses the library."""
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and child.id in self.aliases:
                return True
            if isinstance(child, ast.Attribute):
                if isinstance(child.value, ast.Name) and child.value.id in self.aliases:
                    return True
        return False


class GitHubLibrarySearch:
    """Search GitHub for files using a specific library."""

    def __init__(self, github_token: str = None):
        self.github_token = github_token or os.environ.get('GITHUB_TOKEN')
        self.base_url = "https://api.github.com"
        self.headers = {
            'Accept': 'application/vnd.github.v3+json'
        }
        if self.github_token:
            self.headers['Authorization'] = f'token {self.github_token}'

    def search_code(self, library_name: str, max_results: int = 10) -> List[Dict]:
        """Search GitHub for Python files importing the library."""
        query = f'import {library_name} language:python'
        url = f"{self.base_url}/search/code"
        params = {
            'q': query,
            'per_page': min(max_results, 100)
        }

        try:
            response = requests.get(url, headers=self.headers, params=params)
            response.raise_for_status()

            data = response.json()
            items = data.get('items', [])

            print(f"Found {data.get('total_count', 0)} files on GitHub")
            print(f"Fetching up to {len(items)} files...\n")

            return items
        except requests.exceptions.RequestException as e:
            print(f"Error searching GitHub: {e}")
            if hasattr(e, 'response') and e.response is not None:
                print(f"Response: {e.response.text}")
            return []

    def get_file_content(self, url: str) -> str:
        """Fetch the raw content of a file from GitHub."""
        try:
            response = requests.get(url, headers=self.headers)
            response.raise_for_status()

            # GitHub API returns base64 encoded content
            import base64
            content_data = response.json()
            content = base64.b64decode(content_data['content']).decode('utf-8')
            return content
        except Exception as e:
            print(f"Error fetching file content: {e}")
            return None


def analyze_file(content: str, library_name: str) -> Dict:
    """Analyze a Python file and extract library usage blocks."""
    try:
        tree = ast.parse(content)
        source_lines = content.split('\n')

        extractor = LibraryUsageExtractor(library_name, source_lines)

        # First pass: collect imports and visit all nodes
        extractor.visit(tree)

        # Second pass: extract top-level usage
        extractor.extract_top_level_usage(tree)

        return {
            'success': True,
            'aliases': list(extractor.aliases),
            'usage_blocks': extractor.usage_blocks
        }
    except SyntaxError as e:
        return {
            'success': False,
            'error': f'Syntax error: {e}'
        }
    except Exception as e:
        return {
            'success': False,
            'error': str(e)
        }


def main():
    parser = argparse.ArgumentParser(
        description='Search GitHub for files using a Python library and extract usage blocks'
    )
    parser.add_argument(
        'library',
        help='Name of the Python library to search for (e.g., requests, numpy, pandas)'
    )
    parser.add_argument(
        '--max-files',
        type=int,
        default=5,
        help='Maximum number of files to analyze (default: 5)'
    )
    parser.add_argument(
        '--github-token',
        help='GitHub personal access token (or set GITHUB_TOKEN env variable)'
    )
    parser.add_argument(
        '--output',
        choices=['detailed', 'summary', 'json'],
        default='detailed',
        help='Output format (default: detailed)'
    )

    args = parser.parse_args()

    # Initialize GitHub searcher
    searcher = GitHubLibrarySearch(args.github_token)

    if not searcher.github_token:
        print("Warning: No GitHub token provided. API rate limits will be restrictive.")
        print("Set GITHUB_TOKEN environment variable or use --github-token flag.\n")

    # Search for files
    print(f"Searching GitHub for files using '{args.library}'...\n")
    files = searcher.search_code(args.library, args.max_files)

    if not files:
        print("No files found or error occurred.")
        return

    # Analyze each file
    results = []
    for idx, file_info in enumerate(files, 1):
        print(f"\n{'='*80}")
        print(f"File {idx}/{len(files)}: {file_info['path']}")
        print(f"Repository: {file_info['repository']['full_name']}")
        print(f"URL: {file_info['html_url']}")
        print('='*80)

        # Fetch file content
        content = searcher.get_file_content(file_info['url'])
        if not content:
            print("Failed to fetch file content.\n")
            continue

        # Analyze the file
        analysis = analyze_file(content, args.library)

        if not analysis['success']:
            print(f"Error analyzing file: {analysis['error']}\n")
            continue

        # Store results
        result = {
            'file': file_info['path'],
            'repository': file_info['repository']['full_name'],
            'url': file_info['html_url'],
            'analysis': analysis
        }
        results.append(result)

        # Display results based on output format
        if args.output == 'detailed':
            print(f"\nAliases found: {', '.join(analysis['aliases'])}")
            print(f"Number of usage blocks: {len(analysis['usage_blocks'])}\n")

            for block_idx, block in enumerate(analysis['usage_blocks'], 1):
                print(f"\n--- Usage Block {block_idx} (lines {block['start_line']}-{block['end_line']}) ---")
                print(block['code'])
                print()

        elif args.output == 'summary':
            print(f"Aliases: {', '.join(analysis['aliases'])}")
            print(f"Usage blocks found: {len(analysis['usage_blocks'])}\n")

        # Rate limiting delay
        if idx < len(files):
            time.sleep(1)

    # JSON output
    if args.output == 'json':
        import json
        print("\n" + json.dumps(results, indent=2))

    print(f"\n{'='*80}")
    print(f"Analysis complete. Processed {len(results)} files successfully.")
    print('='*80)


if __name__ == '__main__':
    main()
