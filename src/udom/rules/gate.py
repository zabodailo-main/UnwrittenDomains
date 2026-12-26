"""AST static gate for untrusted ruleset Python code (RULES_API.md §2).

Defense in depth only: the security boundary is the ``bwrap`` sandbox.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from udom.rules.api import __all__ as API_EXPORTS

MAX_FILE_LINES = 2000
MAX_FUNCTION_LINES = 150
MAX_NESTING_DEPTH = 12
MAX_STRING_BYTES = 2048
MAX_LAMBDA_NODES = 10
MAX_CONST_POW = 100
MAX_CONST_REPEAT = 10000

ALLOWED_API_NAMES: frozenset[str] = frozenset(API_EXPORTS)

FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        "exec",
        "eval",
        "compile",
        "open",
        "getattr",
        "setattr",
        "delattr",
        "hasattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "type",
        "object",
        "super",
        "classmethod",
        "staticmethod",
        "property",
        "breakpoint",
        "input",
        "print",
        "memoryview",
        "bytearray",
        "bytes",
        "format",
        "help",
        "license",
        "credits",
        "copyright",
        "exit",
        "quit",
        "__import__",
        "__build_class__",
        "__loader__",
        "__spec__",
        "__builtins__",
    }
)

FORBIDDEN_ATTRS: frozenset[str] = frozenset({"format", "format_map"})

_DISALLOWED_NODES: tuple[type[ast.AST], ...] = (
    ast.Global,
    ast.Nonlocal,
    ast.AsyncFunctionDef,
    ast.Await,
    ast.AsyncFor,
    ast.AsyncWith,
    ast.With,
    ast.Yield,
    ast.YieldFrom,
    ast.Delete,
)

_ALLOWED_MODULE_NODES: tuple[type[ast.AST], ...] = (
    ast.ImportFrom,
    ast.FunctionDef,
    ast.ClassDef,
    ast.Assign,
    ast.AnnAssign,
)

_NESTING_NODES: tuple[type[ast.AST], ...] = (
    ast.If,
    ast.For,
    ast.While,
    ast.Try,
    ast.FunctionDef,
    ast.ClassDef,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


@dataclass(frozen=True)
class GateViolation:
    """A single AST gate rejection reason."""

    file: str
    line: int
    code: str
    message: str

    def format(self) -> str:
        return f"{self.file}:{self.line} [{self.code}] {self.message}"


@dataclass
class GateReport:
    """Aggregated AST gate check result."""

    violations: list[GateViolation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations


def _is_base_exception_handler(exc_type: ast.expr | None) -> bool:
    if exc_type is None:
        return True
    if isinstance(exc_type, ast.Name) and exc_type.id == "BaseException":
        return True
    if isinstance(exc_type, ast.Tuple):
        return any(_is_base_exception_handler(elt) for elt in exc_type.elts)
    return False


def _const_int(node: ast.expr) -> int | None:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        return int(node.value)
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, ast.USub)
        and isinstance(node.operand, ast.Constant)
        and isinstance(node.operand.value, int)
    ):
        return -int(node.operand.value)
    return None


def _is_pure_const_expr(node: ast.expr) -> bool:
    """Verify module-level constant assignments do not execute arbitrary calls."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return True
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_is_pure_const_expr(elt) for elt in node.elts)
    if isinstance(node, ast.Dict):
        return all(
            (k is None or _is_pure_const_expr(k)) and _is_pure_const_expr(v)
            for k, v in zip(node.keys, node.values, strict=True)
        )
    if isinstance(node, ast.UnaryOp):
        return _is_pure_const_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_pure_const_expr(node.left) and _is_pure_const_expr(node.right)
    return False


class _GateVisitor(ast.NodeVisitor):
    def __init__(self, filename: str) -> None:
        self.filename = filename
        self.violations: list[GateViolation] = []
        self._depth = 0
        self._class_depth = 0

    def _err(self, node: ast.AST, code: str, message: str) -> None:
        line = int(getattr(node, "lineno", 0) or 0)
        self.violations.append(GateViolation(self.filename, line, code, message))

    def generic_visit(self, node: ast.AST) -> None:
        if isinstance(node, _DISALLOWED_NODES):
            self._err(node, "disallowed_node", f"Disallowed syntax: {type(node).__name__}")
            return
        is_nest = isinstance(node, _NESTING_NODES)
        if is_nest:
            self._depth += 1
            if self._depth > MAX_NESTING_DEPTH:
                self._err(
                    node,
                    "nesting_depth",
                    f"Nesting depth exceeds {MAX_NESTING_DEPTH}",
                )
        super().generic_visit(node)
        if is_nest:
            self._depth -= 1

    def visit_Import(self, node: ast.Import) -> None:
        self._err(node, "disallowed_import", "Only 'from udom_api import ...' is allowed.")

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level and node.level > 0:
            self._err(node, "relative_import", "Relative imports are forbidden.")
            return
        if node.module == "__future__":
            for alias in node.names:
                if alias.name != "annotations":
                    self._err(
                        node,
                        "disallowed_import",
                        f"Disallowed __future__ import: {alias.name}",
                    )
            return
        if node.module != "udom_api":
            self._err(
                node,
                "disallowed_import",
                f"Disallowed import module: {node.module!r}; only 'udom_api' is permitted.",
            )
            return
        for alias in node.names:
            if alias.name == "*":
                self._err(node, "star_import", "Star imports are forbidden.")
            elif alias.name not in ALLOWED_API_NAMES:
                self._err(
                    node,
                    "unknown_api_import",
                    f"Import {alias.name!r} is not exported by udom_api.",
                )

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr.startswith("_"):
            self._err(node, "private_attr", f"Attribute {node.attr!r} starting with '_' forbidden.")
        elif node.attr in FORBIDDEN_ATTRS:
            self._err(node, "forbidden_attr", f"Attribute {node.attr!r} is forbidden.")
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id.startswith("__"):
            self._err(node, "dunder_name", f"Dunder name {node.id!r} is forbidden.")
        elif node.id in FORBIDDEN_NAMES:
            self._err(node, "forbidden_name", f"Name {node.id!r} is forbidden.")
        self.generic_visit(node)

    def visit_arg(self, node: ast.arg) -> None:
        if node.arg.startswith("__"):
            self._err(node, "dunder_arg", f"Dunder argument {node.arg!r} is forbidden.")
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if node.decorator_list:
            self._err(node, "decorator", f"Decorators are forbidden on {node.name!r}.")
        is_allowed_init = node.name == "__init__" and self._class_depth > 0
        if node.name.startswith("__") and not is_allowed_init:
            self._err(node, "dunder_def", f"Dunder function {node.name!r} is forbidden.")
        if node.name in FORBIDDEN_NAMES:
            self._err(node, "forbidden_def", f"Function name {node.name!r} shadows forbidden name.")
        end_line = int(getattr(node, "end_lineno", node.lineno) or node.lineno)
        length = end_line - node.lineno + 1
        if length > MAX_FUNCTION_LINES:
            self._err(
                node,
                "function_size",
                f"Function {node.name!r} is {length} lines (max {MAX_FUNCTION_LINES}).",
            )
        prev_cls = self._class_depth
        self._class_depth = 0
        self.generic_visit(node)
        self._class_depth = prev_cls

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if node.decorator_list:
            self._err(node, "decorator", f"Decorators are forbidden on class {node.name!r}.")
        if node.keywords:
            self._err(node, "metaclass", f"Class keywords/metaclasses forbidden on {node.name!r}.")
        if node.name.startswith("__"):
            self._err(node, "dunder_class", f"Dunder class {node.name!r} is forbidden.")
        if node.name in FORBIDDEN_NAMES:
            self._err(node, "forbidden_class", f"Class name {node.name!r} is forbidden.")
        self._class_depth += 1
        self.generic_visit(node)
        self._class_depth -= 1

    def visit_Lambda(self, node: ast.Lambda) -> None:
        if node.args.defaults or node.args.kw_defaults:
            self._err(node, "lambda_defaults", "Lambda default arguments are forbidden.")
        node_count = sum(1 for _ in ast.walk(node))
        if node_count > MAX_LAMBDA_NODES:
            self._err(
                node,
                "lambda_complexity",
                f"Lambda has {node_count} AST nodes (max {MAX_LAMBDA_NODES}).",
            )
        self.generic_visit(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if _is_base_exception_handler(node.type):
            self._err(node, "bare_except", "Bare except or BaseException handler is forbidden.")
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        if isinstance(node.value, bytes):
            self._err(node, "bytes_literal", "Bytes literals are forbidden.")
        elif isinstance(node.value, str):
            size = len(node.value.encode("utf-8"))
            if size > MAX_STRING_BYTES:
                self._err(
                    node,
                    "string_size",
                    f"String literal is {size} bytes (max {MAX_STRING_BYTES}).",
                )

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, ast.Pow):
            exp = _const_int(node.right)
            if exp is not None and exp > MAX_CONST_POW:
                self._err(node, "pow_dos", f"Exponent {exp} exceeds max {MAX_CONST_POW}.")
        if isinstance(node.op, ast.Mult):
            for side in (node.left, node.right):
                other = node.right if side is node.left else node.left
                if isinstance(side, (ast.Constant, ast.List, ast.Tuple)) and (
                    isinstance(side, (ast.List, ast.Tuple)) or isinstance(side.value, str)
                ):
                    rep = _const_int(other)
                    if rep is not None and rep > MAX_CONST_REPEAT:
                        self._err(
                            node,
                            "repeat_dos",
                            f"Sequence repetition {rep} exceeds max {MAX_CONST_REPEAT}.",
                        )
        self.generic_visit(node)


def check_source(source: str, filename: str = "<rule>") -> GateReport:
    """Validate a single Python ruleset source string against the AST gate."""
    lines = source.splitlines()
    if len(lines) > MAX_FILE_LINES:
        return GateReport(
            [
                GateViolation(
                    filename,
                    len(lines),
                    "file_size",
                    f"File has {len(lines)} lines (max {MAX_FILE_LINES}).",
                )
            ]
        )

    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return GateReport([GateViolation(filename, exc.lineno or 0, "syntax_error", str(exc.msg))])

    violations: list[GateViolation] = []
    for idx, stmt in enumerate(tree.body):
        if (
            idx == 0
            and isinstance(stmt, ast.Expr)
            and isinstance(stmt.value, ast.Constant)
            and isinstance(stmt.value.value, str)
        ):
            continue
        if not isinstance(stmt, _ALLOWED_MODULE_NODES):
            violations.append(
                GateViolation(
                    filename,
                    int(getattr(stmt, "lineno", 0) or 0),
                    "module_stmt",
                    f"Top-level {type(stmt).__name__} is forbidden; "
                    "only definitions and constants allowed.",
                )
            )
            continue
        if isinstance(stmt, ast.Assign) and not _is_pure_const_expr(stmt.value):
            violations.append(
                GateViolation(
                    filename,
                    stmt.lineno,
                    "module_expr",
                    "Module-level assignment must be a constant literal expression.",
                )
            )
        if (
            isinstance(stmt, ast.AnnAssign)
            and stmt.value is not None
            and not _is_pure_const_expr(stmt.value)
        ):
            violations.append(
                GateViolation(
                    filename,
                    stmt.lineno,
                    "module_expr",
                    "Module-level annotated assignment must be a constant literal expression.",
                )
            )

    visitor = _GateVisitor(filename)
    visitor.visit(tree)
    violations.extend(visitor.violations)
    return GateReport(violations)


def check_ruleset_dir(rules_dir: Path) -> GateReport:
    """Validate ``core.py`` and every ``laws/*.py`` file in ``rules_dir``."""
    target = Path(rules_dir)
    all_violations: list[GateViolation] = []

    core = target / "core.py"
    if not core.is_file():
        return GateReport([GateViolation(str(core), 0, "missing_core", "core.py not found.")])
    all_violations.extend(check_source(core.read_text(encoding="utf-8"), "core.py").violations)

    laws_dir = target / "laws"
    if laws_dir.is_dir():
        for py_file in sorted(laws_dir.glob("*.py")):
            if py_file.name == "__init__.py":
                continue
            rel = f"laws/{py_file.name}"
            all_violations.extend(check_source(py_file.read_text(encoding="utf-8"), rel).violations)

    # Also reject unexpected top-level .py files outside core.py.
    for extra in sorted(target.glob("*.py")):
        if extra.name not in ("core.py", "__init__.py"):
            all_violations.append(
                GateViolation(extra.name, 0, "unexpected_file", "Unexpected top-level .py file.")
            )

    return GateReport(all_violations)
