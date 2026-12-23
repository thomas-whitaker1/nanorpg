"""Build-time hook: ship the authoring docs inside the MCP package.

The story format and the author's guide live in ``docs/`` because that is where
a reader of the repository looks for them, and the README links them there. The
MCP server serves them section by section (``get_reference``), so an installed
wheel needs a copy -- and package data can only reach files under a package
directory.

So the copy is made here, into the *build* tree, never into ``src/``: the
repository keeps exactly one copy of each, and the wheel gets fresh ones on
every build. An editable install skips this copy (setuptools maps the
package straight onto ``src/``), which is why the server also falls back to
reading ``docs/`` from the checkout.

Registered by ``setup.py``.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

#: The documents the server serves, in ``docs/``.
DOCUMENTS = ("STORY_FORMAT.md", "AUTHORING.md")


def copy_docs(project_root: Path, build_lib: Path) -> list[Path]:
    """Copy the documents from ``project_root`` into the built package."""
    package = build_lib / "nanorpg_mcp"
    package.mkdir(parents=True, exist_ok=True)
    return [
        Path(shutil.copyfile(project_root / "docs" / name, package / name))
        for name in DOCUMENTS
    ]


def build_py_with_docs() -> Any:
    """A ``build_py`` command that also places the documents in the MCP package.

    Built on demand so this module imports without setuptools -- only a build
    has it installed, and the test of :func:`copy_docs` runs without one.
    """
    from setuptools.command.build_py import build_py

    class BuildPyWithDocs(build_py):  # type: ignore[misc]
        def run(self) -> None:
            super().run()
            if not self.editable_mode:
                copy_docs(Path.cwd(), Path(self.build_lib))

    return BuildPyWithDocs
