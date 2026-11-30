"""Catch dependency and layer mistakes before they become another repository convention."""

import argparse
import ast
from dataclasses import dataclass
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
QUERY_METHODS = {"execute", "executemany", "fetch", "fetchrow", "fetchval"}
HTTP_MODULES = {"fastapi", "httpx", "requests", "uvicorn"}


@dataclass(frozen=True)
class StructureViolation:
    """One actionable failure, including the file and line a contributor should open."""

    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def imported_modules(node: ast.AST) -> list[str]:
    """Read normal and relative import statements without importing application code."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        module = node.module or ""
        return [module, *[f"{module}.{alias.name}".lstrip(".") for alias in node.names]]
    return []


def is_repository(path: Path) -> bool:
    return path.name == "repository.py" or path.name.endswith("_repository.py")


def check_python_module(relative_path: Path, source: str) -> list[StructureViolation]:
    """Inspect a module's boundaries; this supplements behavior tests, rather than proving correctness."""
    violations = []
    path_text = relative_path.as_posix()
    try:
        tree = ast.parse(source, filename=path_text)
    except SyntaxError as error:
        return [StructureViolation(path_text, error.lineno or 1, f"Invalid Python: {error.msg}")]

    for node in ast.walk(tree):
        modules = imported_modules(node)
        line_number = node.lineno if isinstance(node, (ast.Import, ast.ImportFrom)) else 1
        for module in modules:
            if relative_path.parts[0] == "shared" and module.split(".")[0] == "services":
                violations.append(
                    StructureViolation(path_text, line_number, "Shared code must not import a service.")
                )
            if (is_repository(relative_path) or relative_path.name == "service.py") and module.split(".")[
                0
            ] in HTTP_MODULES:
                violations.append(
                    StructureViolation(
                        path_text, line_number, "Keep HTTP handling outside services and repositories."
                    )
                )
            if relative_path.name == "routes.py" and module.split(".")[-1].endswith("repository"):
                violations.append(
                    StructureViolation(
                        path_text, line_number, "Routes call a feature service, not a repository."
                    )
                )

        # Shared infrastructure owns its persistence primitives (outbox, migrations,
        # idempotent consumption). Business services keep queries in repositories.
        if relative_path.parts[0] == "services" and not is_repository(relative_path):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in QUERY_METHODS:
                    violations.append(
                        StructureViolation(
                            path_text, node.lineno, "Move database queries into a repository module."
                        )
                    )

        if (
            relative_path.name == "routes.py"
            and isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
        ):
            if node.func.attr == "transaction":
                violations.append(
                    StructureViolation(path_text, node.lineno, "Feature services own transaction boundaries.")
                )
    return violations


def check_repository(root: Path) -> list[StructureViolation]:
    """Check every runtime module, so unchanged code cannot quietly develop a second structure."""
    violations = []
    for directory in ("services", "shared"):
        for path in sorted((root / directory).rglob("*.py")):
            violations.extend(check_python_module(path.relative_to(root), path.read_text()))
    return violations


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPOSITORY_ROOT)
    arguments = parser.parse_args()
    violations = check_repository(arguments.root)
    for violation in violations:
        print(violation)
    if violations:
        print(f"Repository structure: {len(violations)} violation(s).")
        return 1
    print("Repository structure: passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
