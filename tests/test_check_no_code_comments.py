#!/usr/bin/env python3
"""Parser-backed checks for explanatory comments.

Fixtures are strings. tree-sitter finds Swift and shell comment nodes, and
tokenize finds Python comments. These tests do not reimplement a lexer.
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "check_no_code_comments",
    ROOT / "scripts" / "check-no-code-comments.py",
)
CHECK = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = CHECK
SPEC.loader.exec_module(CHECK)


def texts(source: str, language: str) -> list[str]:
    violations = CHECK.violations_for(
        Path(f"sample.{language}"),
        source.encode(),
        language,
    )
    return [item.message for item in violations]


class ParserCommentTests(unittest.TestCase):
    def test_swift_parser_ignores_strings_regex_and_docs(self) -> None:
        source = """
/// Document the value.
let url = "https://example.com"
let pattern = #/https://example.com/#
let tagged = 1 // 120ms
/* block */
"""
        found = texts(source, "swift")
        self.assertEqual(len(found), 2)
        self.assertTrue(any("120ms" in item for item in found))
        self.assertTrue(any("block" in item for item in found))
        self.assertFalse(any("example.com" in item for item in found))
        self.assertFalse(any("Document" in item for item in found))

    def test_bash_parser_ignores_heredoc_quotes_and_shebang(self) -> None:
        source = """#!/usr/bin/env bash
echo "foo # bar"
echo ${#arr[@]}
cat <<EOF
# body
EOF
# real comment
"""
        found = texts(source, "shell")
        self.assertEqual(found, [CHECK.REMOVE_INSTEAD + ": # real comment"])

    def test_python_tokenize_ignores_strings_and_shebang(self) -> None:
        source = '''#!/usr/bin/env python3
text = "hash # inside"
# real comment
'''
        found = texts(source, "python")
        self.assertEqual(found, [CHECK.REMOVE_INSTEAD + ": # real comment"])

    def test_license_header_is_allowed(self) -> None:
        source = """# Copyright (c) 2024 Example
# Permission is hereby granted, free of charge
echo ok
"""
        self.assertEqual(texts(source, "shell"), [])

    def test_license_header_does_not_exempt_later_comment_before_code(self) -> None:
        source = """// SPDX-License-Identifier: MIT

// Explains the import below.
import Foundation
"""
        found = texts(source, "swift")
        self.assertEqual(
            found,
            [CHECK.REMOVE_INSTEAD + ": // Explains the import below."],
        )

    def test_swift_block_comment_keeps_directive_and_license(self) -> None:
        source = """/* Copyright (c) 2024 Example */
let value = 1
/* swiftlint:disable:next force_cast */
let forced = value as! Int
/* explanatory */
"""
        found = texts(source, "swift")
        self.assertEqual(found, [CHECK.REMOVE_INSTEAD + ": /* explanatory */"])

    def test_directive_block_rejects_an_explanation_line(self) -> None:
        source = """
let value = 1
/* swiftlint:disable force_cast
Explains the next cast.
*/
let forced = value as! Int
/* swiftlint:disable force_cast
swiftlint:disable line_length */
let other = 1
"""
        found = texts(source, "swift")
        self.assertEqual(len(found), 1)
        self.assertIn("Explains the next cast", found[0])


if __name__ == "__main__":
    unittest.main()
