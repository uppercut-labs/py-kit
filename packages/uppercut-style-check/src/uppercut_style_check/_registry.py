"""Which checks run on which files. Each language module lists its own checks; this file only joins them."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from . import _c, _configs, _cpp, _dart, _godot, _javascript, _kotlin, _markup, _python, _react, _rust, _swift, _typescript
from ._model import Check, ProjectCheck, Source

_TYPESCRIPT: Final[tuple[Check, ...]] = _typescript.CHECKS
_JAVASCRIPT: Final[tuple[Check, ...]] = _javascript.CHECKS

CHECKS: Final[dict[str, tuple[Check, ...]]] = {
    ".ts": (*_TYPESCRIPT, *_react.HOOK_CHECKS),
    ".mts": _TYPESCRIPT,
    ".cts": _TYPESCRIPT,
    ".tsx": (*_TYPESCRIPT, *_react.HOOK_CHECKS, *_react.COMPONENT_CHECKS),
    ".js": (*_JAVASCRIPT, *_react.HOOK_CHECKS),
    ".mjs": _JAVASCRIPT,
    ".cjs": _JAVASCRIPT,
    ".jsx": (*_JAVASCRIPT, *_react.HOOK_CHECKS, *_react.COMPONENT_CHECKS),
    ".py": _python.CHECKS,
    ".rs": _rust.CHECKS,
    ".kt": _kotlin.CHECKS,
    ".kts": _kotlin.CHECKS,
    ".swift": _swift.CHECKS,
    ".dart": _dart.CHECKS,
    ".gd": _godot.CHECKS,
    ".c": _c.CHECKS,
    ".h": _c.CHECKS,
    ".inl": _c.CHECKS,
    ".cpp": _cpp.CHECKS,
    ".cc": _cpp.CHECKS,
    ".cxx": _cpp.CHECKS,
    ".hpp": _cpp.CHECKS,
    ".hh": _cpp.CHECKS,
    ".css": _markup.CHECKS,
    ".scss": _markup.CHECKS,
    ".html": _markup.CHECKS,
    ".htm": _markup.CHECKS,
}

# Names learned from every source before the checks run, such as the enums a crate declares.
FACTS: Final[dict[str, Callable[[list[Source]], frozenset[str]]]] = {
    **_typescript.FACTS,
    **_python.FACTS,
    **_godot.FACTS,
    **_rust.FACTS,
    **_kotlin.FACTS,
    **_swift.FACTS,
    **_dart.FACTS,
    **_c.FACTS,
    **_cpp.FACTS,
}

PROJECT_CHECKS: Final[tuple[ProjectCheck, ...]] = (*_configs.CHECKS, *_c.PROJECT_CHECKS, *_godot.PROJECT_CHECKS)
