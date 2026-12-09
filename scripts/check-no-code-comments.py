#!/usr/bin/env python3
"""Fail if first-party Swift or shell sources contain explanatory comments.

PR #10 removed restating // comments from Swift and # comments from shell
scripts. This check stops those comments from coming back.

Allowed:
- Swift documentation comments (///) on their own line. This repo uses them.
- License headers before the first line of code, when that leading run contains
  a copyright, SPDX, or license-name marker.
- Linter and formatter directives (swiftlint, swift-format, shellcheck, noqa).
- A shell shebang on line 1.

Anything else should be deleted. Express the intent in a name, type, or function.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

SOURCE_ROOTS = ("ClipboardManager", "ClipboardManagerTests", "scripts")
SOURCE_SUFFIXES = {".swift": "swift", ".sh": "shell"}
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
SHELL_COMMENT_PREVIOUS = set(" \t\r\n;|&()<>")
SWIFT_EXPR_KEYWORDS = {
    "as",
    "async",
    "await",
    "case",
    "catch",
    "defer",
    "else",
    "for",
    "guard",
    "if",
    "in",
    "inout",
    "is",
    "repeat",
    "return",
    "switch",
    "throw",
    "try",
    "where",
    "while",
}

FAILURE_BANNER = (
    "explanatory code comments are not allowed in first-party Swift and shell sources.\n"
    "Remove the comment. Express the intent in a name, type, or function instead of restating the code.\n"
    "Allowed: Swift documentation comments (///) on their own line, license headers, "
    "linter directives, and shebangs."
)
REMOVE_INSTEAD = (
    "Remove this comment. Express the intent in a name, type, or function "
    "instead of restating it"
)


@dataclass
class Found:
    line: int
    body: str
    display: str
    before_code: bool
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


def collapse(prefix: str, body: str) -> str:
    text = " ".join(f"{prefix}{body}".split())
    if len(text) > 180:
        return text[:177] + "..."
    return text


def normalized_lines(body: str) -> list[str]:
    lines: list[str] = []
    for raw in body.splitlines() or [body]:
        line = raw.strip()
        if line.startswith("*"):
            line = line[1:].strip()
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
    pattern = SWIFT_DIRECTIVE if language == "swift" else SHELL_DIRECTIVE
    return bool(pattern.match(lines[0]))


def leading_run_is_license(comments: list[Found]) -> bool:
    leading = [
        comment.body
        for comment in comments
        if comment.before_code and not comment.is_doc and not comment.is_shebang
    ]
    if not leading:
        return False
    return bool(LICENSE_MARKER.search("\n".join(leading)))


def violations_for(path: Path, text: str, language: str) -> list[Violation]:
    comments = scan_swift(text) if language == "swift" else scan_shell(text)
    header_is_license = leading_run_is_license(comments)
    display_path = format_path(path)
    violations: list[Violation] = []
    for comment in comments:
        if comment.is_doc or comment.is_shebang:
            continue
        if is_directive(comment.body, language) or is_license_text(comment.body):
            continue
        if comment.before_code and header_is_license:
            continue
        snippet = comment.display
        violations.append(
            Violation(
                path=display_path,
                line=comment.line,
                message=f"{REMOVE_INSTEAD}: {snippet}",
            )
        )
    return violations


class SwiftScanner:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0
        self.line = 1
        self.seen_code = False
        self.line_has_code = False
        self.last_word = ""
        self.found: list[Found] = []

    def peek(self, offset: int = 0) -> str:
        index = self.i + offset
        if index >= self.n:
            return ""
        return self.text[index]

    def bump(self) -> str:
        char = self.text[self.i]
        self.i += 1
        if char == "\n":
            self.line += 1
            self.line_has_code = False
        return char

    def mark_code(self) -> None:
        self.seen_code = True
        self.line_has_code = True

    def scan(self) -> list[Found]:
        self.scan_code(stop_paren=False, allow_doc=True)
        return self.found

    def scan_code(self, stop_paren: bool, allow_doc: bool) -> None:
        depth = 1 if stop_paren else 0
        expr_start = True
        while self.i < self.n:
            char = self.peek()
            if char in " \t\r":
                self.bump()
                continue
            if char == "\n":
                self.bump()
                expr_start = True
                continue
            if char == "/" and self.peek(1) in "/*" and self.slash_is_escaped():
                self.bump()
                self.mark_code()
                expr_start = True
                continue
            if char == "/" and self.peek(1) == "/":
                self.scan_line_comment(allow_doc)
                continue
            if char == "/" and self.peek(1) == "*":
                self.scan_block_comment()
                continue
            if self.at_string():
                self.scan_string()
                expr_start = False
                continue
            if self.at_extended_regex():
                self.scan_extended_regex()
                expr_start = False
                continue
            if char == "/" and expr_start and self.peek(1) not in " \t\r\n)":
                if self.scan_basic_regex():
                    expr_start = False
                    continue
            if char.isalpha() or char == "_":
                self.scan_identifier()
                word = self.last_word
                expr_start = word in SWIFT_EXPR_KEYWORDS
                continue
            if char.isdigit():
                self.scan_number()
                expr_start = False
                continue
            if char == "(":
                depth += 1
                self.bump()
                self.mark_code()
                expr_start = True
                continue
            if char == ")":
                if stop_paren and depth == 1:
                    self.bump()
                    return
                if depth > 0:
                    depth -= 1
                self.bump()
                self.mark_code()
                expr_start = False
                continue
            if char == "]":
                self.bump()
                self.mark_code()
                expr_start = False
                continue
            if char == ".":
                self.bump()
                self.mark_code()
                expr_start = False
                continue
            self.bump()
            self.mark_code()
            expr_start = True

    def scan_identifier(self) -> None:
        start = self.i
        self.bump()
        while self.peek().isalnum() or self.peek() == "_":
            self.bump()
        self.last_word = self.text[start:self.i]
        self.mark_code()

    def scan_number(self) -> None:
        self.bump()
        while self.peek().isalnum() or self.peek() in "._":
            if self.peek() == "." and not self.peek(1).isdigit():
                break
            self.bump()
        self.mark_code()

    def at_extended_regex(self) -> bool:
        index = self.i
        hashes = 0
        while index < self.n and self.text[index] == "#":
            hashes += 1
            index += 1
        return hashes > 0 and index < self.n and self.text[index] == "/"

    def scan_extended_regex(self) -> None:
        hashes = 0
        while self.peek() == "#":
            hashes += 1
            self.bump()
        self.bump()
        self.mark_code()
        closer = "/" + ("#" * hashes)
        while self.i < self.n:
            if self.peek() == "\\":
                self.bump()
                if self.i < self.n:
                    self.bump()
                continue
            if self.text.startswith(closer, self.i) and self.peek(len(closer)) != "#":
                for _ in range(len(closer)):
                    self.bump()
                self.mark_code()
                return
            self.bump()

    def scan_basic_regex(self) -> bool:
        end = self.basic_regex_end()
        if end is None:
            return False
        while self.i < end:
            self.bump()
        self.mark_code()
        return True

    def slash_is_escaped(self) -> bool:
        return self.i > 0 and self.text[self.i - 1] == "\\"

    def basic_regex_end(self) -> int | None:
        index = self.i + 1
        if index >= self.n or self.text[index] in " \t\r\n)":
            return None
        while index < self.n and self.text[index] not in "\n\r":
            char = self.text[index]
            if char == "\\":
                index += 2
                continue
            if char == "/":
                nxt = self.text[index + 1] if index + 1 < self.n else ""
                if nxt in "/*":
                    return None
                return index + 1
            index += 1
        return None

    def at_string(self) -> bool:
        index = self.i
        while index < self.n and self.text[index] == "#":
            index += 1
        return index < self.n and self.text[index] == '"'

    def scan_string(self) -> None:
        hashes = 0
        while self.peek() == "#":
            hashes += 1
            self.bump()
        multiline = self.text.startswith('"""', self.i)
        opener = 3 if multiline else 1
        for _ in range(opener):
            self.bump()
        self.mark_code()
        closer = ('"""' if multiline else '"') + ("#" * hashes)
        interpolation = "\\" + ("#" * hashes) + "("
        while self.i < self.n:
            if self.text.startswith(interpolation, self.i):
                for _ in range(len(interpolation)):
                    self.bump()
                self.scan_code(stop_paren=True, allow_doc=False)
                self.mark_code()
                continue
            if hashes == 0 and self.peek() == "\\":
                self.bump()
                if self.i < self.n:
                    self.bump()
                continue
            if self.text.startswith(closer, self.i):
                for _ in range(len(closer)):
                    self.bump()
                self.mark_code()
                return
            self.bump()

    def scan_line_comment(self, allow_doc: bool) -> None:
        start_line = self.line
        before_code = not self.seen_code
        at_line_start = not self.line_has_code
        self.bump()
        self.bump()
        body_start = self.i
        while self.i < self.n and self.peek() != "\n":
            self.bump()
        body = self.text[body_start:self.i]
        is_doc = allow_doc and at_line_start and body.startswith("/")
        self.found.append(
            Found(
                line=start_line,
                body=body,
                display=collapse("//", body),
                before_code=before_code,
                is_doc=is_doc,
            )
        )

    def scan_block_comment(self) -> None:
        start_line = self.line
        before_code = not self.seen_code
        self.bump()
        self.bump()
        body_start = self.i
        while self.i + 1 < self.n:
            if self.peek() == "*" and self.peek(1) == "/":
                body = self.text[body_start:self.i]
                self.bump()
                self.bump()
                self.found.append(
                    Found(
                        line=start_line,
                        body=body,
                        display=collapse("/*", body + "*/"),
                        before_code=before_code,
                    )
                )
                return
            self.bump()
        body = self.text[body_start:]
        self.i = self.n
        self.found.append(
            Found(
                line=start_line,
                body=body,
                display=collapse("/*", body),
                before_code=before_code,
            )
        )


class ShellScanner:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0
        self.line = 1
        self.seen_code = False
        self.found: list[Found] = []

    def peek(self, offset: int = 0) -> str:
        index = self.i + offset
        if index >= self.n:
            return ""
        return self.text[index]

    def bump(self) -> str:
        char = self.text[self.i]
        self.i += 1
        if char == "\n":
            self.line += 1
        return char

    def scan(self) -> list[Found]:
        self.scan_code(stop_chars=set())
        return self.found

    def scan_code(
        self,
        stop_chars: set[str],
        arith_groups: list[int] | None = None,
        stop_when_arith_done: bool = False,
    ) -> None:
        last = "\n"
        pending: list[tuple[str, bool]] = []
        if arith_groups is None:
            arith_groups = []
        while self.i < self.n:
            char = self.peek()
            if char == ")" and arith_groups:
                if arith_groups[-1] > 0:
                    arith_groups[-1] -= 1
                else:
                    arith_groups.pop()
                    self.bump()
                    if self.peek() == ")":
                        self.bump()
                    self.seen_code = True
                    last = ")"
                    if stop_when_arith_done and not arith_groups:
                        return
                    continue
                self.bump()
                self.seen_code = True
                last = ")"
                continue
            if char in stop_chars and not (char == "\n" and pending):
                self.bump()
                return
            if char == "\n":
                self.bump()
                if pending:
                    self.consume_heredocs(pending)
                    pending.clear()
                last = "\n"
                continue
            if char == "\\" :
                self.bump()
                if self.i < self.n:
                    escaped = self.bump()
                    if escaped not in " \t\r\n":
                        self.seen_code = True
                    last = escaped
                continue
            if char == "'":
                self.scan_single()
                self.seen_code = True
                last = "'"
                continue
            if char == '"':
                self.scan_double()
                self.seen_code = True
                last = '"'
                continue
            if char == "#" and last in SHELL_COMMENT_PREVIOUS:
                self.scan_comment()
                last = "\n"
                continue
            if char == "`":
                self.bump()
                self.seen_code = True
                self.scan_code(stop_chars={"`"})
                last = "`"
                continue
            if char == "$" and self.peek(1) == "{":
                self.scan_parameter_expansion()
                last = "}"
                continue
            if char == "$" and self.peek(1) == "(" and self.peek(2) == "(":
                self.bump()
                self.bump()
                self.bump()
                arith_groups.append(0)
                self.seen_code = True
                last = "("
                continue
            if char == "$" and self.peek(1) == "(":
                self.bump()
                self.bump()
                self.seen_code = True
                self.scan_code(stop_chars={")"})
                last = ")"
                continue
            if char == "(" and self.peek(1) == "(" and not arith_groups:
                self.bump()
                self.bump()
                arith_groups.append(0)
                self.seen_code = True
                last = "("
                continue
            if char == "(" and arith_groups:
                arith_groups[-1] += 1
                self.bump()
                self.seen_code = True
                last = "("
                continue
            if char == "<" and self.peek(1) == "<" and not arith_groups:
                heredoc = self.scan_heredoc_opener()
                self.seen_code = True
                if heredoc is not None:
                    pending.append(heredoc)
                    last = "<"
                    continue
                last = "<"
                continue
            self.bump()
            if char not in " \t\r\n":
                self.seen_code = True
            last = char
        if pending:
            self.consume_heredocs(pending)

    def scan_parameter_expansion(self) -> None:
        self.seen_code = True
        self.bump()
        self.bump()
        depth = 1
        while self.i < self.n and depth:
            char = self.peek()
            if char == "\\":
                self.bump()
                if self.i < self.n:
                    self.bump()
                continue
            if char == "'":
                self.scan_single()
                continue
            if char == '"':
                self.scan_double()
                continue
            if char == "$" and self.peek(1) == "{":
                self.scan_parameter_expansion()
                continue
            if char == "$" and self.peek(1) == "(" and self.peek(2) == "(":
                self.bump()
                self.bump()
                self.bump()
                self.scan_code(stop_chars=set(), arith_groups=[0], stop_when_arith_done=True)
                continue
            if char == "$" and self.peek(1) == "(":
                self.bump()
                self.bump()
                self.scan_code(stop_chars={")"})
                continue
            if char == "`":
                self.bump()
                self.scan_code(stop_chars={"`"})
                continue
            if char == "}":
                depth -= 1
            self.bump()

    def scan_heredoc_opener(self) -> tuple[str, bool] | None:
        self.bump()
        self.bump()
        if self.peek() == "<":
            self.bump()
            return None
        strip_tabs = False
        if self.peek() == "-":
            strip_tabs = True
            self.bump()
        while self.peek() in " \t":
            self.bump()
        delimiter = self.read_heredoc_word()
        if not delimiter:
            return None
        return delimiter, strip_tabs

    def read_heredoc_word(self) -> str:
        chars: list[str] = []
        if self.peek() in "'\"":
            quote = self.bump()
            while self.peek() not in {quote, "\n", ""}:
                chars.append(self.bump())
            if self.peek() == quote:
                self.bump()
            return "".join(chars)
        while self.peek() not in " \t\r\n;&|<>()`":
            char = self.peek()
            if char == "\\":
                self.bump()
                if self.peek() not in {"\n", ""}:
                    chars.append(self.bump())
                continue
            if char in "'\"":
                quote = self.bump()
                while self.peek() not in {quote, "\n", ""}:
                    chars.append(self.bump())
                if self.peek() == quote:
                    self.bump()
                continue
            chars.append(self.bump())
        return "".join(chars)

    def consume_heredocs(self, pending: list[tuple[str, bool]]) -> None:
        for delimiter, strip_tabs in pending:
            while self.i < self.n:
                start = self.i
                while self.peek() not in {"\n", ""}:
                    self.bump()
                line = self.text[start:self.i]
                if self.peek() == "\n":
                    self.bump()
                if strip_tabs:
                    line = line.lstrip("\t")
                if line == delimiter:
                    break

    def scan_single(self) -> None:
        self.bump()
        while self.i < self.n and self.peek() != "'":
            self.bump()
        if self.i < self.n:
            self.bump()

    def scan_double(self) -> None:
        self.seen_code = True
        self.bump()
        while self.i < self.n:
            char = self.peek()
            if char == "\\":
                self.bump()
                if self.i < self.n:
                    self.bump()
                continue
            if char == '"':
                self.bump()
                return
            if char == "$" and self.i + 1 < self.n and self.text[self.i + 1] == "(":
                self.bump()
                self.bump()
                self.scan_code(stop_chars={")"})
                continue
            if char == "`":
                self.bump()
                self.scan_code(stop_chars={"`"})
                continue
            self.bump()

    def scan_comment(self) -> None:
        start_line = self.line
        before_code = not self.seen_code
        hash_index = self.i
        self.bump()
        body_start = self.i
        while self.i < self.n and self.peek() != "\n":
            self.bump()
        body = self.text[body_start:self.i]
        is_shebang = (
            start_line == 1
            and hash_index == 0
            and body.startswith("!")
            and before_code
        )
        self.found.append(
            Found(
                line=start_line,
                body=body,
                display=collapse("#", body),
                before_code=before_code,
                is_shebang=is_shebang,
            )
        )


def scan_swift(text: str) -> list[Found]:
    return SwiftScanner(text).scan()


def scan_shell(text: str) -> list[Found]:
    return ShellScanner(text).scan()


def check_file(path: Path) -> list[Violation]:
    language = SOURCE_SUFFIXES.get(path.suffix)
    if language is None:
        raise ValueError(f"{path}: expected a .swift or .sh file")
    text = path.read_text(encoding="utf-8")
    return violations_for(path, text, language)


def emit(violations: list[Violation]) -> int:
    if not violations:
        print("No explanatory code comments in first-party source.")
        return 0
    print(FAILURE_BANNER)
    print(f"Found {len(violations)} explanatory comment(s).")
    for violation in violations:
        print(f"{violation.path}:{violation.line}: {violation.message}")
        if os.environ.get("GITHUB_ACTIONS") == "true":
            detail = violation.message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            print(f"::error file={violation.path},line={violation.line}::{detail}")
    return 1


def main(argv: list[str]) -> int:
    if any(arg in {"-h", "--help"} for arg in argv):
        print(
            "usage: check-no-code-comments.py [file ...]\n"
            "With no files, scan ClipboardManager, ClipboardManagerTests, and scripts.",
            file=sys.stderr,
        )
        return 0
    if argv:
        paths = [Path(arg) for arg in argv]
    else:
        paths = iter_repo_sources(repo_root())
    violations: list[Violation] = []
    for path in paths:
        if not path.is_file():
            print(f"{path}: not a file", file=sys.stderr)
            return 2
        if path.suffix not in SOURCE_SUFFIXES:
            print(f"{path}: expected a .swift or .sh file", file=sys.stderr)
            return 2
        violations.extend(check_file(path))
    return emit(violations)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
