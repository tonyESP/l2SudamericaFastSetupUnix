#!/usr/bin/env python3
"""Guard for docs/architecture/: every tracked script is indexed, no dead entries, and AGENTS.md stays compact."""

import os
import re
import subprocess
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
INDEX_PATH = os.path.join(ROOT, "docs", "architecture", "INDEX.md")
AGENTS_PATH = os.path.join(ROOT, "AGENTS.md")
CLAUDE_PATH = os.path.join(ROOT, "CLAUDE.md")

REQUIRED_DOCS = (
    "docs/architecture/INDEX.md",
    "docs/architecture/STANDARDS.md",
    "docs/architecture/CONTRACTS.md",
    "docs/architecture/REVIEW.md",
    "docs/architecture/specs/TEMPLATE.md",
)

EXTRA_INDEXED_FILES = (
    "quick_setup.sh",
    "setup_windows.ps1",
    "setup_windows.cmd",
    "tools/shims/l2_auth_redir.c",
)

_SCRIPT_REF_RE = re.compile(r"scripts/[A-Za-z0-9_./-]+\.(?:py|sh)")


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _tracked_scripts() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "scripts/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    tracked = [
        p for p in out.stdout.splitlines()
        if p.endswith((".py", ".sh"))
    ]
    for extra in EXTRA_INDEXED_FILES:
        if os.path.isfile(os.path.join(ROOT, extra)):
            tracked.append(extra)
    return sorted(set(tracked))


class TestArchitectureDocs(unittest.TestCase):
    def test_sdd_docs_exist_and_are_non_empty(self) -> None:
        for rel in REQUIRED_DOCS:
            path = os.path.join(ROOT, rel)
            with self.subTest(doc=rel):
                self.assertTrue(os.path.isfile(path), f"Falta documento SDD: {rel}")
                self.assertGreater(os.path.getsize(path), 0, f"Documento SDD vacío: {rel}")

    def test_every_script_is_indexed_and_no_dead_entries(self) -> None:
        self.assertTrue(os.path.isfile(INDEX_PATH), f"Falta {INDEX_PATH}")
        index_text = _read(INDEX_PATH)
        missing = [rel for rel in _tracked_scripts() if rel not in index_text]
        self.assertEqual(
            missing,
            [],
            f"Scripts no indexados en docs/architecture/INDEX.md: {missing}",
        )
        dead = sorted({
            ref for ref in _SCRIPT_REF_RE.findall(index_text)
            if not os.path.isfile(os.path.join(ROOT, ref))
        })
        self.assertEqual(
            dead,
            [],
            f"Entradas muertas en docs/architecture/INDEX.md: {dead}",
        )

    def test_context_root_stays_compact_and_routes_to_architecture(self) -> None:
        agents_size = os.path.getsize(AGENTS_PATH)
        self.assertLess(
            agents_size,
            9000,
            f"AGENTS.md supera 9000 bytes ({agents_size} bytes); mover detalle a docs/architecture/ o docs/DECISIONS.md",
        )
        agents_text = _read(AGENTS_PATH)
        for target in (
            "docs/architecture/INDEX.md",
            "docs/architecture/STANDARDS.md",
            "docs/architecture/CONTRACTS.md",
            "docs/architecture/REVIEW.md",
            "docs/DECISIONS.md",
        ):
            with self.subTest(file="AGENTS.md", target=target):
                self.assertIn(target, agents_text)
        claude_text = _read(CLAUDE_PATH)
        self.assertIn("docs/architecture/INDEX.md", claude_text)

    def test_index_documents_implemented_patterns(self) -> None:
        index_text = _read(INDEX_PATH)
        for symbol in ("MsnContactPlugin", "select_option_ini"):
            with self.subTest(symbol=symbol):
                self.assertIn(symbol, index_text)


if __name__ == "__main__":
    unittest.main()
