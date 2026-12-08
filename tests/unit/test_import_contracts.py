"""D-8: scoring never reads relationship data (design section 11.5).

import-linter checks the module graph in CI; this test checks the running interpreter too.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import careerseer

PACKAGE = Path(careerseer.__file__).parent
CODE = """
import importlib, pkgutil, sys
import careerseer.score as score
for module in pkgutil.walk_packages(score.__path__, "careerseer.score."):
    importlib.import_module(module.name)
loaded = sorted(name for name in sys.modules if name.startswith("careerseer.relationships"))
print(",".join(loaded))
"""


def test_importing_scoring_never_loads_relationship_data() -> None:
    result = subprocess.run(
        [sys.executable, "-c", CODE], capture_output=True, check=True, encoding="utf-8"
    )
    assert result.stdout.strip() == ""


def test_no_scoring_module_names_relationship_data() -> None:
    for path in sorted((PACKAGE / "score").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            assert not any("relationships" in name for name in names), path
