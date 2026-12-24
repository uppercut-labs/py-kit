"""Compiler, linter and toolchain settings that the guides ask for by name."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Final

from ._model import Finding, ProjectCheck, Source
from ._project import Project, read_jsonc

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - only Python 3.10 takes this branch
    import tomli as tomllib

_STRICT_FLAGS: Final[tuple[str, ...]] = (
    "strict",
    "noUncheckedIndexedAccess",
    "exactOptionalPropertyTypes",
    "noImplicitOverride",
    "noFallthroughCasesInSwitch",
    "noImplicitReturns",
    "noPropertyAccessFromIndexSignature",
)
_GODOT_WARNINGS: Final[tuple[str, ...]] = (
    "untyped_declaration",
    "inferred_declaration",
    "inference_on_variant",
    "unsafe_call_argument",
    "unsafe_cast",
    "unsafe_method_access",
    "unsafe_property_access",
    "unsafe_void_return",
)
_DART_MODES: Final[tuple[str, ...]] = ("strict-casts", "strict-inference", "strict-raw-types")
_JAVASCRIPT: Final[frozenset[str]] = frozenset({".js", ".mjs", ".cjs", ".jsx"})


def _table(value: object) -> dict[str, object]:
    """The value when it is a table, else an empty one."""
    return {str(key): item for key, item in value.items()} if isinstance(value, dict) else {}


def _toml(project: Project, path: str) -> dict[str, object]:
    try:
        return _table(tomllib.loads(project.read(path)))
    except tomllib.TOMLDecodeError:
        return {}


def _line_with(text: str, pattern: str) -> int:
    match: re.Match[str] | None = re.search(pattern, text, re.MULTILINE)
    return 1 if match is None else text.count("\n", 0, match.start()) + 1


def _sources(project: Project, *suffixes: str) -> list[Source]:
    return [source for source in project.sources if source.suffix in suffixes]


def _compiler_options(project: Project, path: str) -> tuple[dict[str, object], str | None]:
    """The options after following `extends`, and the first base that cannot be read here."""
    try:
        config: dict[str, object] = _table(read_jsonc(project.read(path)))
    except (ValueError, OSError):
        return {}, path
    bases: object = config.get("extends", [])
    merged: dict[str, object] = {}
    unreadable: str | None = None
    for base in [bases] if isinstance(bases, str) else bases if isinstance(bases, list) else []:
        folder: PurePosixPath = PurePosixPath(path).parent
        target: str = str(folder / str(base)) if str(base).startswith(".") else str(folder / "node_modules" / str(base))
        readable: str | None = next(
            (option for option in (target, f"{target}.json", f"{target}/tsconfig.json") if (project.root / option).is_file()),
            None,
        )
        if readable is None:
            unreadable = str(base)
            continue
        inherited, missing = _compiler_options(project, readable)
        merged.update(inherited)
        unreadable = unreadable or missing
    merged.update(_table(config.get("compilerOptions")))
    return merged, unreadable


def check_typescript_flags(project: Project) -> Iterator[Finding]:
    """D003: every tsconfig that compiles code turns on the whole safety baseline."""
    if not _sources(project, ".ts", ".tsx", ".mts", ".cts"):
        return
    for path in project.configs("tsconfig*.json"):
        text: str = project.read(path)
        try:
            config: dict[str, object] = _table(read_jsonc(text))
        except ValueError:
            yield Finding(path, 1, "D003", "this file is not valid JSON, so its flags cannot be read")
            continue
        if config.get("files") == [] and "references" in config:
            continue
        options, unreadable = _compiler_options(project, path)
        missing: list[str] = [flag for flag in _STRICT_FLAGS if options.get(flag) is not True]
        line: int = _line_with(text, r'"compilerOptions"')
        if missing and unreadable is None:
            yield Finding(path, line, "D003", f"turn on {', '.join(missing)}")
        elif missing:
            yield Finding(
                path, line, "D003", f"install or open {unreadable} and confirm it sets {', '.join(missing)}", is_review=True
            )


def _covers(project: Project, config_path: str, source: Source) -> bool:
    """Whether a config's folder and include patterns reach a file."""
    folder: str = str(PurePosixPath(config_path).parent)
    relative: str = source.path if folder == "." else source.path.removeprefix(f"{folder}/")
    if folder != "." and relative == source.path:
        return False
    try:
        config: dict[str, object] = _table(read_jsonc(project.read(config_path)))
    except ValueError:
        return False
    wanted: object = config.get("include", config.get("files", ["**/*"]))
    patterns: list[str] = [str(item).removeprefix("./").rstrip("/") for item in wanted] if isinstance(wanted, list) else []
    for pattern in patterns:
        expression: str = re.escape(pattern).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
        if re.fullmatch(rf"{expression}(?:/.*)?", relative):
            return True
    return False


def check_javascript_is_typed(project: Project) -> Iterator[Finding]:
    """JS022: a type check reaches every JavaScript file that ships."""
    configs: list[str] = [
        path
        for path in (*project.configs("tsconfig*.json"), *project.configs("jsconfig*.json"))
        if _compiler_options(project, path)[0].get("checkJs") is True
    ]
    unchecked: list[Source] = [
        source
        for source in project.sources
        if source.suffix in _JAVASCRIPT
        and "@ts-check" not in "\n".join(source.lines[:10])
        and not any(_covers(project, path, source) for path in configs)
    ]
    if unchecked:
        count: str = f"{len(unchecked)} JavaScript file{'s are' if len(unchecked) > 1 else ' is'}"
        yield Finding(
            unchecked[0].path,
            1,
            "JS022",
            f"{count} outside type checking; include them in a config with allowJs, checkJs and noEmit",
        )


def _is_strict_python(project: Project) -> bool:
    for path in project.configs("pyproject.toml"):
        tool: dict[str, object] = _table(_toml(project, path).get("tool"))
        mypy: dict[str, object] = _table(tool.get("mypy"))
        if mypy.get("strict") is True or mypy.get("disallow_untyped_defs") is True:
            return True
        if any(
            _table(tool.get(name)).get("typeCheckingMode") in ("strict", "all", "recommended")
            for name in ("pyright", "basedpyright")
        ):
            return True
    for path in project.configs("pyrightconfig.json"):
        if re.search(r'"typeCheckingMode"\s*:\s*"strict"|"strict"\s*:\s*\[', project.read(path)):
            return True
    names: tuple[str, ...] = ("mypy.ini", ".mypy.ini", "setup.cfg")
    return any(
        re.search(r"^(?:strict|disallow_untyped_defs)\s*=\s*[Tt]rue", project.read(path), re.MULTILINE)
        for name in names
        for path in project.configs(name)
    )


def check_python_types(project: Project) -> Iterator[Finding]:
    """PY002: a static type checker runs in a strict mode."""
    sources: list[Source] = _sources(project, ".py")
    if not sources or _is_strict_python(project):
        return
    configs: list[str] = sorted(project.configs("pyproject.toml"), key=lambda path: (path.count("/"), path))
    yield Finding(
        configs[0] if configs else sources[0].path,
        1,
        "PY002",
        "configure mypy or pyright in strict mode for the first-party code",
    )


def check_rust_settings(project: Project) -> Iterator[Finding]:
    """RS031, RS032 and RS034: the formatter width, an exact toolchain and the lint policy."""
    rust: list[Source] = _sources(project, ".rs")
    manifests: list[str] = sorted(project.configs("Cargo.toml"), key=lambda path: (path.count("/"), path))
    if not rust or not manifests:
        return
    for path in (*project.configs("rustfmt.toml"), *project.configs(".rustfmt.toml")):
        width: object = _toml(project, path).get("max_width", 100)
        if width != 100:
            yield Finding(path, _line_with(project.read(path), r"^\s*max_width"), "RS031", "set max_width to 100")
    toolchains: list[str] = [*project.configs("rust-toolchain.toml"), *project.configs("rust-toolchain")]
    if not toolchains:
        yield Finding(manifests[0], 1, "RS032", "pin the exact compiler in rust-toolchain.toml")
    for path in toolchains:
        if not re.search(r"\b1\.\d+(?:\.\d+)?\b|nightly-\d{4}-\d\d-\d\d", project.read(path)):
            yield Finding(
                path,
                _line_with(project.read(path), r"channel"),
                "RS032",
                "name an exact version, such as 1.90.0, not a floating channel",
            )
    policy: str = "\n".join([project.read(path) for path in manifests] + ["\n".join(source.lines[:60]) for source in rust])
    if not re.search(r"clippy::unused_unit|^\s*unused_unit\s*=", policy, re.MULTILINE):
        yield Finding(manifests[0], 1, "RS034", "allow clippy::unused_unit, which contradicts the explicit -> () rule")
    if not re.search(r"\((?:[^)]*,\s*)?unsafe_code\b|^\s*unsafe_code\s*=", policy, re.MULTILINE):
        yield Finding(manifests[0], 1, "RS034", "state the unsafe_code policy: forbid it, or deny it and allow named exceptions")


def check_dart_analyzer(project: Project) -> Iterator[Finding]:
    """DF033: the analyzer's three strict modes are on."""
    if not _sources(project, ".dart"):
        return
    configs: list[str] = project.configs("analysis_options.yaml")
    if not configs:
        yield from (
            Finding(path, 1, "DF033", f"add analysis_options.yaml with {', '.join(_DART_MODES)}")
            for path in project.configs("pubspec.yaml")[:1]
        )
    for path in configs:
        text: str = project.read(path)
        missing: list[str] = [mode for mode in _DART_MODES if not re.search(rf"^\s*{mode}:\s*true\b", text, re.MULTILINE)]
        if missing:
            yield Finding(
                path, _line_with(text, r"^analyzer:"), "DF033", f"turn on {', '.join(missing)} under analyzer: language:"
            )


def check_godot_warnings(project: Project) -> Iterator[Finding]:
    """G002: the static-safety warnings are errors."""
    for path in project.configs("project.godot"):
        text: str = project.read(path)
        missing: list[str] = [
            name for name in _GODOT_WARNINGS if not re.search(rf"^gdscript/warnings/{name}=2\b", text, re.MULTILINE)
        ]
        if missing and _sources(project, ".gd"):
            yield Finding(path, _line_with(text, r"^\[debug\]"), "G002", f"set these warnings to error (2): {', '.join(missing)}")


def check_build_flags(project: Project) -> Iterator[Finding]:
    """C038 and CPP038: no warning is switched off, and C is built as C23."""
    has_c: bool = bool(_sources(project, ".c"))
    if not has_c and not _sources(project, ".cpp", ".cc", ".cxx"):
        return
    builds: list[str] = [
        path for name in ("Makefile", "makefile", "*.mk", "CMakeLists.txt", "*.cmake") for path in project.configs(name)
    ]
    for path in builds:
        for number, line in enumerate(project.read(path).splitlines(), 1):
            code: str = line.split("#", 1)[0]
            disabled: re.Match[str] | None = re.search(r"-Wno-(?!error)[\w-]+", code)
            if disabled is not None:
                yield Finding(
                    path, number, "C038" if has_c else "CPP038", f"fix what {disabled[0]} hides instead of switching it off"
                )
            older: re.Match[str] | None = re.search(
                r"-std=(?:c|gnu)(?:89|90|99|11|17|18)\b|\bC_STANDARD\s+(?:90|99|11|17)\b", code
            )
            if older is not None and has_c:
                yield Finding(path, number, "C038", f"build C as C23, not {older[0]}")


def check_gradle_versions(project: Project) -> Iterator[Finding]:
    """K035: dependency versions are exact."""
    for path in (*project.configs("*.gradle"), *project.configs("*.gradle.kts")):
        for number, line in enumerate(project.read(path).splitlines(), 1):
            if re.search(r"""["'][\w.-]+:[\w.-]+:(?:[\d.]*\+|latest\.\w+)["']""", line.split("//", 1)[0]):
                yield Finding(path, number, "K035", "pin the dependency to an exact version")


CHECKS: Final[tuple[ProjectCheck, ...]] = (
    check_typescript_flags,
    check_javascript_is_typed,
    check_python_types,
    check_rust_settings,
    check_dart_analyzer,
    check_godot_warnings,
    check_build_flags,
    check_gradle_versions,
)
