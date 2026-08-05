"""Guard the second core promise: nothing the engine prints is non-ASCII.

Principle 2 says a story must be playable in any terminal, so every character
the engine emits -- structural or prose -- stays ASCII and a dumb terminal never
shows mojibake. This scans every string literal in every module of the
``nanorpg`` package and asserts it is ASCII, the sibling of
``test_imports.py``'s stdlib-import scan.

Docstrings are exempt: they are documentation for a reader with an editor, not
output, so the directory diagram in ``loader`` may keep its box-drawing. Story
*content* (art, scene text) is out of scope here -- it is data, not source, so
it is checked where it is parsed instead, by
:meth:`~nanorpg.engine.shapes.ShapeChecker.check_printable` (see
``test_shapes.py``). Between them the two halves cover everything printed.
"""

from __future__ import annotations

import ast
from pathlib import Path

import nanorpg


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """Identify, by object id, the constants that serve as docstrings."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def _non_ascii_literals(source: str) -> list[str]:
    """Every non-ASCII string literal in ``source``, docstrings excluded.

    An f-string is a ``JoinedStr`` whose literal segments are ordinary string
    constants, so walking the tree covers interpolated messages too.
    """
    tree = ast.parse(source)
    exempt = _docstring_nodes(tree)
    return [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in exempt
        and not node.value.isascii()
    ]


def test_engine_string_literals_are_ascii_only() -> None:
    package_dir = Path(nanorpg.__file__).parent

    offenders: dict[str, list[str]] = {}
    for path in sorted(package_dir.rglob("*.py")):
        found = _non_ascii_literals(path.read_text(encoding="utf-8"))
        if found:
            offenders[path.name] = found

    assert not offenders, f"non-ASCII string literals found: {offenders}"


def test_the_guard_actually_catches_a_non_ascii_literal() -> None:
    # Without this, a scan that silently matched nothing would still pass.
    assert _non_ascii_literals("x = 'choice 2 → goto'") == ["choice 2 → goto"]
    assert _non_ascii_literals("x = f'{n} → goto'") == [" → goto"]


def test_a_non_ascii_docstring_is_exempt() -> None:
    assert _non_ascii_literals('"""A tree: ├─ meta.json"""') == []
