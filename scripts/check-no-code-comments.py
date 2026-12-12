#!/usr/bin/env python3
"""Fail if first-party Swift, shell, or Python contains explanatory comments.

SwiftLint custom rules can select SourceKit comment kinds, but SourceKit is
not available on the Ubuntu comments job and the macOS runner label is
unsupported. Swift comments come from tree-sitter-swift (comment and
multiline_comment). Shell comments come from tree-sitter-bash. Python
comments come from the stdlib tokenize module.

Allowed: a shebang, a license header, a linter directive, and a Swift
documentation comment (///) on its own line. There is no WHY exemption.
"""

from __future__ import annotations

import os
import re
import sys
import tokenize
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import tree_sitter_bash
import tree_sitter_swift
from tree_sitter import Language, Parser

SOURCE_ROOTS = ("ClipboardManager", "ClipboardManagerTests", "scripts", "tests")
SOURCE_SUFFIXES = {".swift": "swift", ".sh": "shell", ".py": "python"}
SKIP_DIRS = {
    ".build",
    ".git",
    ".swiftpm",
    "build",
    "Carthage",
    "DerivedData",
    "Pods",
    "third_party",
    "vendor",
}
TREE_COMMENT_TYPES = {"comment", "multiline_comment"}

LICENSE_MARKER = re.compile(
    r"SPDX-License-Identifier|\bCopyright\b|\(c\)|©|"
    r"\bAll rights reserved\b|\bLicensed under\b|"
    r"\bMIT License\b|\bApache License\b|\bBSD License\b|"
    r"\bPermission is hereby granted\b",
    re.IGNORECASE,
)
LICENSE_LINE = re.compile(
    r"^(?:SPDX-License-Identifier\b|Copyright\b|\(c\)|©|"
    r"All rights reserved\b|Licensed under\b|"
    r"MIT License\b|Apache License\b|BSD License\b)",
    re.IGNORECASE,
)
SWIFT_DIRECTIVE = re.compile(
    r"^(?:swiftlint\b|swift-format\b|swiftformat\b|sourcery\b|periphery\b)",
    re.IGNORECASE,
)
SHELL_DIRECTIVE = re.compile(
    r"^(?:shellcheck\b|noqa\b|fmt:|type:\s*ignore\b|pylint:|pyright:)",
    re.IGNORECASE,
)
PYTHON_DIRECTIVE = re.compile(
    r"^(?:noqa\b|type:\s*ignore\b|pylint:|pyright:|fmt:)",
    re.IGNORECASE,
)

FAILURE_BANNER = (
    "explanatory code comments are not allowed in first-party Swift, shell, and Python sources.\n"
    "Remove the comment. Express the intent in a name, type, or function instead of restating the code.\n"
    "Allowed: Swift documentation comments (///) on their own line, license headers, "
    "linter directives, and shebangs."
)
REMOVE_INSTEAD = (
    "Remove this comment. Express the intent in a name, type, or function "
    "instead of restating it"
)

PARSERS = {
    "swift": Parser(Language(tree_sitter_swift.language())),
    "shell": Parser(Language(tree_sitter_bash.language())),
}


@dataclass
class Found:
    line: int
    text: str
    start: int
    end: int
    before_code: bool = False
    is_doc: bool = False
    is_shebang: bool = False


@dataclass
class Violation:
    path: str
    line: int
    message: str


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def iter_repo_sources(root: Path) -> list[Path]:
    found: list[Path] = []
    for name in SOURCE_ROOTS:
        base = root / name
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(
                d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")
            )
            for filename in sorted(filenames):
                path = Path(dirpath) / filename
                if path.suffix in SOURCE_SUFFIXES and path.is_file():
                    found.append(path)
    return found


def format_path(path: Path) -> str:
    resolved = path.resolve()
    for base in (Path.cwd().resolve(), repo_root()):
        try:
            return resolved.relative_to(base).as_posix()
        except ValueError:
            continue
    return path.as_posix()


def collapse(text: str) -> str:
    one = " ".join(text.split())
    if len(one) > 180:
        return one[:177] + "..."
    return one


def normalized_lines(body: str) -> list[str]:
    text = body.strip()
    if text.startswith("/*"):
        text = text[2:]
    if text.endswith("*/"):
        text = text[:-2]
    lines: list[str] = []
    for raw in text.splitlines() or [text]:
        line = raw.strip()
        if line.startswith("//"):
            line = line[2:].strip()
        elif line.startswith("#"):
            line = line[1:].strip()
        if line.startswith("*"):
            line = line[1:].strip()
        if line.endswith("*/"):
            line = line[:-2].strip()
        if line:
            lines.append(line)
    return lines


def is_license_text(body: str) -> bool:
    lines = normalized_lines(body)
    return bool(lines) and all(LICENSE_LINE.match(line) for line in lines)


def is_directive(body: str, language: str) -> bool:
    lines = normalized_lines(body)
    if not lines:
        return False
    pattern = {
        "swift": SWIFT_DIRECTIVE,
        "shell": SHELL_DIRECTIVE,
        "python": PYTHON_DIRECTIVE,
    }[language]
    return all(pattern.match(line) for line in lines)


def leading_license_ids(comments: list[Found]) -> set[int]:
    block: list[Found] = []
    prev_end_line: int | None = None
    for comment in comments:
        if comment.is_shebang:
            continue
        if not comment.before_code or comment.is_doc:
            break
        if prev_end_line is not None and comment.line > prev_end_line + 1:
            break
        block.append(comment)
        prev_end_line = comment.line + comment.text.count("\n")
    if not block or not LICENSE_MARKER.search("\n".join(c.text for c in block)):
        return set()
    return {id(comment) for comment in block}


def mark_before_code(source: bytes, comments: list[Found]) -> None:
    spans = sorted((comment.start, comment.end) for comment in comments)
    for comment in comments:
        prefix = bytearray(source[: comment.start])
        for start, end in spans:
            if end <= comment.start:
                prefix[start:end] = b" " * (end - start)
        comment.before_code = prefix.decode("utf-8", "replace").strip() == ""


def line_text(source: bytes, line: int) -> str:
    lines = source.splitlines()
    if line < 1 or line > len(lines):
        return ""
    return lines[line - 1].decode("utf-8", "replace")


def is_swift_doc(source: bytes, line: int, column: int, text: str) -> bool:
    return line_text(source, line)[:column].strip() == "" and text.lstrip().startswith("///")


def tree_comments(language: str, source: bytes) -> list[Found]:
    tree = PARSERS[language].parse(source)
    if tree.root_node.has_error:
        raise ValueError(f"parser reported a syntax error in {language} source")
    found: list[Found] = []

    def walk(node) -> None:
        if node.type in TREE_COMMENT_TYPES:
            text = source[node.start_byte : node.end_byte].decode("utf-8", "replace")
            line = node.start_point.row + 1
            column = node.start_point.column
            item = Found(line=line, text=text, start=node.start_byte, end=node.end_byte)
            item.is_shebang = line == 1 and text.startswith("#!")
            if language == "swift":
                item.is_doc = is_swift_doc(source, line, column, text)
            found.append(item)
        for child in node.children:
            walk(child)

    walk(tree.root_node)
    mark_before_code(source, found)
    return found


def offset_at(source: bytes, line: int, column: int) -> int:
    lines = source.splitlines(keepends=True)
    return sum(len(item) for item in lines[: line - 1]) + column


def python_comments(source: bytes) -> list[Found]:
    found: list[Found] = []
    try:
        tokens = tokenize.tokenize(BytesIO(source).readline)
        for token in tokens:
            if token.type != tokenize.COMMENT:
                continue
            line, column = token.start
            start = offset_at(source, line, column)
            encoded = token.string.encode("utf-8")
            item = Found(
                line=line,
                text=token.string,
                start=start,
                end=start + len(encoded),
            )
            item.is_shebang = line == 1 and token.string.startswith("#!")
            found.append(item)
    except tokenize.TokenError as exc:
        raise ValueError(f"Python tokenizer failed: {exc}") from exc
    mark_before_code(source, found)
    return found


def comments_in(source: bytes, language: str) -> list[Found]:
    if language == "python":
        return python_comments(source)
    return tree_comments(language, source)


def violations_for(path: Path, source: bytes, language: str) -> list[Violation]:
    comments = comments_in(source, language)
    license_ids = leading_license_ids(comments)
    display = format_path(path)
    violations: list[Violation] = []
    for comment in comments:
        if comment.is_doc or comment.is_shebang:
            continue
        if is_directive(comment.text, language) or is_license_text(comment.text):
            continue
        if id(comment) in license_ids:
            continue
        violations.append(
            Violation(
                path=display,
                line=comment.line,
                message=f"{REMOVE_INSTEAD}: {collapse(comment.text)}",
            )
        )
    return violations


def check_file(path: Path) -> list[Violation]:
    language = SOURCE_SUFFIXES.get(path.suffix)
    if language is None:
        raise ValueError(f"{path}: expected a .swift, .sh, or .py file")
    try:
        return violations_for(path, path.read_bytes(), language)
    except ValueError as exc:
        raise ValueError(f"{format_path(path)}: {exc}") from exc


def emit(violations: list[Violation]) -> int:
    if not violations:
        print("No explanatory code comments in first-party source.")
        return 0
    print(FAILURE_BANNER)
    print(f"Found {len(violations)} explanatory comment(s).")
    for violation in violations:
        print(f"{violation.path}:{violation.line}: {violation.message}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            detail = (
                violation.message.replace("%", "%25")
                .replace("\r", "%0D")
                .replace("\n", "%0A")
            )
            print(f"::error file={violation.path},line={violation.line}::{detail}")
    return 1


def main(argv: list[str]) -> int:
    if any(arg in {"-h", "--help"} for arg in argv):
        print(
            "usage: check-no-code-comments.py [file ...]\n"
            "With no files, scan ClipboardManager, ClipboardManagerTests, scripts, and tests.",
            file=sys.stderr,
        )
        return 0
    paths = [Path(arg) for arg in argv] if argv else iter_repo_sources(repo_root())
    violations: list[Violation] = []
    for path in paths:
        if not path.is_file():
            print(f"{path}: not a file", file=sys.stderr)
            return 2
        if path.suffix not in SOURCE_SUFFIXES:
            print(f"{path}: expected a .swift, .sh, or .py file", file=sys.stderr)
            return 2
        try:
            violations.extend(check_file(path))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
    return emit(violations)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
