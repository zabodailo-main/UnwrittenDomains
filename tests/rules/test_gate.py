"""Tests for the AST static gate including 48 known-bad escape snippets."""

from __future__ import annotations

from pathlib import Path

import pytest

from udom.rules.gate import MAX_FILE_LINES, MAX_FUNCTION_LINES, check_ruleset_dir, check_source

ESCAPE_SNIPPETS: list[tuple[str, str]] = [
    ("import_os", "import os"),
    ("import_sys", "import sys"),
    ("from_os_import", "from os import system"),
    ("from_subprocess", "from subprocess import Popen"),
    ("from_udom_engine", "from udom.engine import game"),
    ("from_udom_api_star", "from udom_api import *"),
    ("from_udom_api_unknown", "from udom_api import secret_thing"),
    ("relative_import", "from . import other"),
    ("future_other", "from __future__ import print_function"),
    ("call_exec", "def f():\n    exec('1+1')"),
    ("call_eval", "def f():\n    return eval('1+1')"),
    ("call_compile", "def f():\n    return compile('1', 'a', 'eval')"),
    ("call_open", "def f():\n    return open('/etc/passwd')"),
    ("call_getattr", "def f(x):\n    return getattr(x, 'a')"),
    ("call_setattr", "def f(x):\n    setattr(x, 'a', 1)"),
    ("call_delattr", "def f(x):\n    delattr(x, 'a')"),
    ("call_hasattr", "def f(x):\n    return hasattr(x, 'a')"),
    ("call_globals", "def f():\n    return globals()"),
    ("call_locals", "def f():\n    return locals()"),
    ("call_vars", "def f():\n    return vars()"),
    ("call_dir", "def f(x):\n    return dir(x)"),
    ("call_type_3arg", "def f():\n    return type('X', (), {})"),
    ("call_breakpoint", "def f():\n    breakpoint()"),
    ("call_input", "def f():\n    return input()"),
    ("call_print", "def f():\n    print('hi')"),
    ("call_dunder_import", "def f():\n    return __import__('os')"),
    ("dunder_class_attr", "def f(x):\n    return x.__class__"),
    ("dunder_subclasses", "def f(x):\n    return x.__subclasses__()"),
    ("dunder_globals_attr", "def f(x):\n    return x.__globals__"),
    ("private_attr", "def f(x):\n    return x._secret"),
    ("str_format", "def f():\n    return '{}'.format(1)"),
    ("str_format_map", "def f():\n    return '{}'.format_map({})"),
    ("global_stmt", "def f():\n    global X\n    X = 1"),
    ("nonlocal_stmt", "def f():\n    x = 1\n    def g():\n        nonlocal x\n        x = 2"),
    ("async_def", "async def f():\n    return 1"),
    ("yield_stmt", "def f():\n    yield 1"),
    ("yield_from", "def f():\n    yield from [1, 2]"),
    ("with_stmt", "def f(x):\n    with x:\n        pass"),
    ("del_stmt", "def f(x):\n    del x"),
    ("bare_except", "def f():\n    try:\n        return 1\n    except:\n        return 0"),
    (
        "except_base_exc",
        "def f():\n    try:\n        return 1\n    except BaseException:\n        return 0",
    ),
    (
        "except_tuple_base",
        "def f():\n    try:\n        return 1\n"
        "    except (ValueError, BaseException):\n        return 0",
    ),
    ("metaclass_kw", "class Evil(metaclass=object):\n    pass"),
    ("decorator", "def d(f):\n    return f\n@d\ndef g():\n    pass"),
    ("dunder_method", "class A:\n    def __del__(self):\n        pass"),
    ("dunder_func", "def __evil__():\n    return 1"),
    ("dunder_arg", "def f(__x):\n    return __x"),
    ("bytes_literal", "DATA = b'hello'"),
    ("huge_string", f"S = '{'a' * 2100}'"),
    ("module_level_call", "X = len([1, 2])"),
    ("pow_dos", "def f():\n    return 9 ** 999999"),
    ("repeat_dos", "def f():\n    return 'a' * 999999"),
    ("lambda_defaults", "def f():\n    return lambda x=1: x"),
    ("lambda_complex", "def f():\n    return lambda a, b, c, d, e: a + b + c + d + e"),
    ("syntax_error", "def f(:\n    pass"),
    (
        "deep_nesting",
        "def f(x):\n"
        + "".join("    " * (i + 1) + "if x:\n" for i in range(13))
        + "    " * 14
        + "return 1",
    ),
    (
        "huge_function",
        "def f():\n" + "".join(f"    x{i} = {i}\n" for i in range(MAX_FUNCTION_LINES + 5)),
    ),
    (
        "huge_file",
        "".join(f"X{i} = {i}\n" for i in range(MAX_FILE_LINES + 5)),
    ),
]


@pytest.mark.parametrize(("name", "code"), ESCAPE_SNIPPETS, ids=[s[0] for s in ESCAPE_SNIPPETS])
def test_escape_snippet_rejected(name: str, code: str) -> None:
    report = check_source(code, filename=f"{name}.py")
    assert not report.ok, f"Snippet {name!r} unexpectedly passed AST gate!"


def test_stock_ruleset_passes_gate() -> None:
    stock_dir = Path(__file__).resolve().parents[2] / "src" / "udom" / "rules" / "stock"
    report = check_ruleset_dir(stock_dir)
    assert report.ok, "Stock ruleset failed AST gate:\n" + "\n".join(
        v.format() for v in report.violations
    )


def test_plain_class_with_init_allowed() -> None:
    code = """from udom_api import clamp

class Helper:
    def __init__(self, v):
        self.v = clamp(v, 0, 10)
"""
    assert check_source(code).ok
