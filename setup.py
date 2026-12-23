"""Register the build hook that ships the authoring docs (see _build_hooks.py).

All project metadata lives in pyproject.toml. This file exists only because a
custom build command kept in a module beside it cannot be named from
pyproject.toml in a src layout (setuptools resolves it against the package
directory), and a PEP 517 build runs this file without its own directory on
``sys.path``.
"""

import sys
from pathlib import Path

from setuptools import setup

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _build_hooks import build_py_with_docs

setup(cmdclass={"build_py": build_py_with_docs()})
