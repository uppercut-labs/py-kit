"""Reading a manifest: the rule's own shape, and five older ones.

Every shape is first turned into the same loose record, and one place then checks it.
"""

import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, NoReturn, TypeAlias

from uppercut_app_update_manifest.address import file_address, is_page, origin_of
from uppercut_app_update_manifest.versions import is_system, is_version

MAX_MANIFEST_BYTES: Final[int] = 256 * 1024
"""A manifest is a few kilobytes. Anything past this is not one."""

Shape: TypeAlias = Literal[
    "app-update", "files-map", "apps-map", "hub-release", "feed-release", "product-release"
]
"""`app-update` is the rule. The README shows the others."""

RefusedRule: TypeAlias = Literal[
    "too-large", "not-json", "format", "signed", "unknown-shape", "app", "field", "address", "twice"
]

_FORMAT: Final[str] = "app-update/1"
_MAX_VERSION_CODE: Final[int] = 2_100_000_000
_MAX_FILE_BYTES: Final[int] = 4 * 1024**3
_MOST_FILES: Final[int] = 64
_DEEPEST: Final[int] = 64
_MISSING: Final[object] = object()
_SURROGATE: Final[re.Pattern[str]] = re.compile("[\ud800-\udfff]")
_TARGET: Final[re.Pattern[str]] = re.compile(r"[a-z0-9_]+(-[a-z0-9_]+)*")
_NAME: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,127}")
_DIGEST: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")
_RELEASED: Final[re.Pattern[str]] = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?Z)?"
)


@dataclass(frozen=True)
class UpdateFile:
    target: str
    """Which computer or phone it is for, such as `android` or `windows-x64`."""
    name: str
    size: int
    sha256: str
    """64 small-letter hex digits."""
    url: str | None = None
    """The full address, already held against what the app allows. None when only a page is offered."""
    min_system: str | None = None
    """The oldest system it runs on, as that system counts: an Android API level, `13.0`, `10.0.19041`."""
    signer_sha256: str | None = None
    """SHA-256 of the certificate the file is signed with."""


@dataclass(frozen=True)
class Update:
    shape: Shape
    version: str
    """A semantic version in the rule's own shape. The older Android shapes may say anything."""
    files: Sequence[UpdateFile]
    app: str | None = None
    channel: str | None = None
    version_code: int | None = None
    released: str | None = None
    notes: str | None = None
    notes_url: str | None = None
    page: str | None = None
    """A page a person can open to get the new version."""


@dataclass(frozen=True)
class NoUpdate:
    """The manifest is fine and has nothing for this app."""


@dataclass(frozen=True)
class RefusedManifest:
    rule: RefusedRule
    where: str
    """The field, by the name it has in the file, such as `files[0].sha256`. Empty for the file as a whole."""
    message: str


@dataclass(frozen=True)
class _Field:
    where: str
    value: object


@dataclass(frozen=True)
class _LooseFile:
    where: str
    target: _Field
    size: _Field
    sha256: _Field
    name: _Field | None = None
    url: _Field | None = None
    min_system: _Field | None = None
    signer_sha256: _Field | None = None


@dataclass(frozen=True)
class _LooseUpdate:
    shape: Shape
    version: _Field
    files: Sequence[_LooseFile]
    apps: Sequence[_Field] = field(default_factory=tuple)
    channel: _Field | None = None
    version_code: _Field | None = None
    released: _Field | None = None
    notes: _Field | None = None
    notes_url: _Field | None = None
    page: _Field | None = None


class _RefusalError(Exception):
    def __init__(self, rule: RefusedRule, where: str, message: str) -> None:
        super().__init__(message)
        self.refused: RefusedManifest = RefusedManifest(rule, where, message)


def read_update(
    text: str,
    *,
    app: str,
    manifest_url: str,
    allow: Sequence[str] | None = None,
    max_file_bytes: int = _MAX_FILE_BYTES,
) -> Update | NoUpdate | RefusedManifest:
    """Reads a manifest. Never raises for what it holds; raises ValueError when the app's own arguments are wrong.

    `app` is the app that asks, and a manifest that names another is refused. Files are looked for on the manifest's own
    host, or at addresses that begin with one of `allow`, each ending in `/`.
    """
    allowed: Sequence[str] = [origin_of(manifest_url)] if allow is None else allow
    for prefix in allowed:
        if not prefix.endswith("/"):
            raise ValueError(f"an allowed address ends in /, and this does not: {prefix}")
    try:
        loose: _LooseUpdate | None = _loosen(_parse_object(text), app)
        if loose is None:
            return NoUpdate()
        return _check(loose, app, manifest_url, allowed, max_file_bytes)
    except _RefusalError as refusal:
        return refusal.refused


def is_intact(path: Path, file: UpdateFile) -> bool:
    """Whether a download is the file the manifest promised."""
    if path.stat().st_size != file.size:
        return False
    digest: hashlib._Hash = hashlib.sha256()
    with path.open("rb") as download:
        while chunk := download.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest() == file.sha256


def _parse_object(text: str) -> Mapping[str, object]:
    if len(text.encode("utf-8", "surrogatepass")) > MAX_MANIFEST_BYTES:
        raise _RefusalError("too-large", "", f"over {MAX_MANIFEST_BYTES} bytes")
    try:
        value: object = json.loads(text, parse_constant=_refuse_constant)
    except (ValueError, RecursionError):
        raise _RefusalError("not-json", "", "not JSON") from None
    if not _is_plain_json(value, 1):
        raise _RefusalError("not-json", "", "JSON that some readers do not take")
    if not isinstance(value, dict):
        raise _RefusalError("not-json", "", "not a JSON object")
    return value


def _is_plain_json(value: object, depth: int) -> bool:
    """JSON that every language reads the same.

    No number past what a double holds, no half of a character such as `\\ud800`, and nothing nested more than 64 deep.
    """
    if isinstance(value, (int, float)):
        try:
            return math.isfinite(value)
        except OverflowError:
            return False
    if isinstance(value, str):
        return _SURROGATE.search(value) is None
    items: Iterable[object] = ()
    if isinstance(value, dict):
        items = [*value.keys(), *value.values()]
    elif isinstance(value, list):
        items = value
    else:
        return True
    return depth <= _DEEPEST and all(_is_plain_json(item, depth + 1) for item in items)


def _refuse_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def _loosen(root: Mapping[str, object], app: str) -> _LooseUpdate | None:
    """Tells the shapes apart by the fields that only one of them has."""
    if "format" in root:
        shape: object = root["format"]
        if shape == _FORMAT:
            return _from_rule(root)
        if isinstance(shape, str) and re.fullmatch(r"[a-z0-9-]+-envelope/[0-9]+", shape):
            message: str = "a signed envelope: open it first, with the keys the app trusts"
            raise _RefusalError("signed", "format", message)
        if isinstance(shape, str) and re.fullmatch(r"[a-z0-9-]+-release/1", shape):
            return _from_product_release(root)
        raise _RefusalError("format", "format", f"format {shape!r}, and this reader knows {_FORMAT}")
    if "apps" in root:
        return _from_apps_map(root, app)
    if "version_code" in root:
        return _from_hub_release(root)
    if "versionCode" in root:
        return _from_feed_release(root)
    if "version" in root:
        return _from_files_map(root)
    raise _RefusalError("unknown-shape", "", "none of the known shapes")


def _at(fields: Mapping[str, object], name: str, path: str = "") -> _Field:
    return _Field(f"{path}.{name}" if path else name, fields.get(name, _MISSING))


def _from_rule(root: Mapping[str, object]) -> _LooseUpdate:
    files: list[_LooseFile] = []
    for item in _list_of(_at(root, "files")):
        file: Mapping[str, object] = _fields_of(item)
        files.append(
            _LooseFile(
                where=item.where,
                target=_at(file, "target", item.where),
                name=_at(file, "name", item.where),
                url=_at(file, "url", item.where),
                size=_at(file, "size", item.where),
                sha256=_at(file, "sha256", item.where),
                min_system=_at(file, "min_system", item.where),
                signer_sha256=_at(file, "signer_sha256", item.where),
            )
        )
    return _LooseUpdate(
        shape="app-update",
        apps=[_at(root, "app")],
        channel=_at(root, "channel"),
        version=_at(root, "version"),
        version_code=_at(root, "version_code"),
        released=_at(root, "released"),
        notes=_at(root, "notes"),
        notes_url=_at(root, "notes_url"),
        page=_at(root, "page"),
        files=files,
    )


def _from_files_map(root: Mapping[str, object]) -> _LooseUpdate:
    """`{version, released, notes, download, files: {target: {name, sha256, size}}}`: a notice, and a page to go to."""
    notes: _Field = _at(root, "notes")
    is_link: bool = isinstance(notes.value, str) and is_page(notes.value)
    files: list[_LooseFile] = []
    targets: Mapping[str, object] = _fields_of(_at(root, "files")) if "files" in root else {}
    # Not every language keeps the order of the file, so the targets are taken by name.
    for target in sorted(targets):
        where: str = f"files.{target}"
        file: Mapping[str, object] = _fields_of(_Field(where, targets[target]))
        files.append(
            _LooseFile(
                where=where,
                target=_Field(where, target),
                name=_at(file, "name", where),
                size=_at(file, "size", where),
                sha256=_at(file, "sha256", where),
            )
        )
    return _LooseUpdate(
        shape="files-map",
        version=_at(root, "version"),
        released=_at(root, "released"),
        notes=None if is_link else notes,
        notes_url=notes if is_link else None,
        page=_at(root, "download"),
        files=files,
    )


def _from_apps_map(root: Mapping[str, object], app: str) -> _LooseUpdate | None:
    """`{schemaVersion, apps: {package: {versionCode, versionName, url, sha256, sizeBytes}}}`: several apps in one."""
    schema_version: object = root.get("schemaVersion")
    if isinstance(schema_version, bool) or schema_version != 1:
        raise _RefusalError("format", "schemaVersion", "schemaVersion is not 1")
    apps: Mapping[str, object] = _fields_of(_at(root, "apps"))
    if app not in apps:
        return None
    where: str = f"apps.{app}"
    entry: Mapping[str, object] = _fields_of(_Field(where, apps[app]))
    return _LooseUpdate(
        shape="apps-map",
        apps=[_Field(where, app)],
        version=_at(entry, "versionName", where),
        version_code=_at(entry, "versionCode", where),
        files=[_android_file(entry, where, url="url", size="sizeBytes")],
    )


def _from_hub_release(root: Mapping[str, object]) -> _LooseUpdate:
    """`{version_code, version_name, sha256, size, url, published_at}`: one app on a private network."""
    return _LooseUpdate(
        shape="hub-release",
        version=_at(root, "version_name"),
        version_code=_at(root, "version_code"),
        released=_at(root, "published_at"),
        files=[_android_file(root, "", url="url", size="size")],
    )


def _from_feed_release(root: Mapping[str, object]) -> _LooseUpdate:
    """`{versionCode, versionName, size, sha256, notes, downloadPath}`, with `certSha256` and more where stored."""
    return _LooseUpdate(
        shape="feed-release",
        apps=[_at(root, name) for name in ("appId", "packageName") if name in root],
        version=_at(root, "versionName"),
        version_code=_at(root, "versionCode"),
        released=_at(root, "publishedAt"),
        notes=_at(root, "notes"),
        files=[_android_file(root, "", url="downloadPath", size="size", signer="certSha256")],
    )


def _android_file(
    fields: Mapping[str, object], path: str, *, url: str, size: str, signer: str | None = None
) -> _LooseFile:
    return _LooseFile(
        where=path,
        target=_Field(path, "android"),
        url=_at(fields, url, path),
        size=_at(fields, size, path),
        sha256=_at(fields, "sha256", path),
        signer_sha256=None if signer is None else _at(fields, signer, path),
    )


def _from_product_release(root: Mapping[str, object]) -> _LooseUpdate:
    """`{format: "NAME-release/1", product, channel, version, published_at, artifacts: [{target, kind, file, ...}]}`."""
    files: list[_LooseFile] = []
    for item in _list_of(_at(root, "artifacts")):
        file: Mapping[str, object] = _fields_of(item)
        system: str = re.sub("^darwin-", "macos-", re.sub("^win32-", "windows-", _word_of(file.get("target"))))
        kind: str = _word_of(file.get("kind")).rsplit("-", 1)[-1]
        files.append(
            _LooseFile(
                where=item.where,
                target=_Field(f"{item.where}.target", f"{system}-{kind}"),
                name=_at(file, "file", item.where),
                size=_at(file, "size", item.where),
                sha256=_at(file, "sha256", item.where),
            )
        )
    return _LooseUpdate(
        shape="product-release",
        apps=[_at(root, "product")],
        channel=_at(root, "channel"),
        version=_at(root, "version"),
        released=_at(root, "published_at"),
        files=files,
    )


def _word_of(value: object) -> str:
    """A missing word leaves a blank in the target, which is then refused."""
    return value if isinstance(value, str) else ""


def _check(
    loose: _LooseUpdate, app: str, manifest_url: str, allowed: Sequence[str], max_file_bytes: int
) -> Update:
    is_rule: bool = loose.shape == "app-update"
    named_app: str | None = _check_app(loose, app)
    has_code: bool = loose.shape in ("apps-map", "hub-release", "feed-release")
    version: str = _text_of(loose.version)
    if not has_code and not is_version(version):
        _refuse(loose.version, "is not a version like 1.2.3")
    version_code: int | None = None
    if has_code or _is_given(loose.version_code):
        version_code = _whole_of(loose.version_code or loose.version, _MAX_VERSION_CODE)
    channel: str | None = _optional_text(loose.channel)
    released: str | None = _optional_text(loose.released)
    if is_rule and released is not None and _RELEASED.fullmatch(released) is None:
        _refuse(loose.released, "is not a date, or a time that ends in Z")
    notes: str | None = _any_text_of(loose.notes) if loose.notes and _is_given(loose.notes) else None
    notes_url: str | None = _optional_page(loose.notes_url)
    page: str | None = _optional_page(loose.page)
    if len(loose.files) > _MOST_FILES:
        raise _RefusalError("field", "files", f"more than {_MOST_FILES} files")
    files: list[UpdateFile] = []
    for file in loose.files:
        checked: UpdateFile = _check_file(file, manifest_url, allowed, max_file_bytes)
        if is_rule and checked.url is None and page is None:
            message: str = "has no url, and the manifest has no page to go to instead"
            raise _RefusalError("field", file.where, message)
        files.append(checked)
    if is_rule and not files and page is None:
        raise _RefusalError("field", "files", "no files and no page")
    targets: list[str] = [file.target for file in files]
    for index, target in enumerate(targets):
        if targets.index(target) != index:
            raise _RefusalError("twice", loose.files[index].target.where, f"two files for {target}")
    return Update(
        shape=loose.shape,
        app=named_app,
        channel=channel,
        version=version,
        version_code=version_code,
        released=released,
        notes=notes or None,
        notes_url=notes_url,
        page=page,
        files=files,
    )


def _check_app(loose: _LooseUpdate, app: str) -> str | None:
    """A shape that names its app has to name the one that asks. Some give an id and a package name: either will do."""
    if not loose.apps:
        return None
    names: list[str] = [_text_of(name) for name in loose.apps]
    if app not in names:
        raise _RefusalError("app", loose.apps[0].where, f"for {', '.join(names)}, not {app}")
    return app


def _check_file(
    file: _LooseFile, manifest_url: str, allowed: Sequence[str], max_file_bytes: int
) -> UpdateFile:
    target: str = _text_of(file.target)
    if _TARGET.fullmatch(target) is None:
        _refuse(file.target, "is not a target like windows-x64")
    place: str | None = _optional_text(file.url)
    url: str | None = None if place is None else file_address(place, manifest_url, allowed)
    if file.url is not None and place is not None and url is None:
        raise _RefusalError("address", file.url.where, "not an address this app downloads from")
    if file.name is None and url is None:
        _refuse(file.url, "is required")
    name: str = (url or "").rsplit("/", 1)[-1] if file.name is None else _text_of(file.name)
    if _NAME.fullmatch(name) is None or ".." in name:
        _refuse(file.name or file.url, "is not a plain file name")
    min_system: str | None = _optional_text(file.min_system)
    if min_system is not None and not is_system(min_system):
        _refuse(file.min_system, "is not a system like 26 or 10.0.1")
    signer: _Field | None = file.signer_sha256
    signer_sha256: str | None = _digest_of(signer) if signer and _is_given(signer) else None
    return UpdateFile(
        target=target,
        name=name,
        url=url,
        size=_whole_of(file.size, max_file_bytes),
        sha256=_digest_of(file.sha256),
        min_system=min_system,
        signer_sha256=signer_sha256,
    )


def _refuse(at: _Field | None, problem: str) -> NoReturn:
    raise _RefusalError("field", at.where if at else "", problem)


def _is_given(at: _Field | None) -> bool:
    return at is not None and at.value is not _MISSING


def _any_text_of(at: _Field) -> str:
    return at.value if isinstance(at.value, str) else _refuse(at, "is not text")


def _text_of(at: _Field) -> str:
    if not _is_given(at):
        _refuse(at, "is required")
    text: str = _any_text_of(at)
    return text if text.strip(" \t\r\n") else _refuse(at, "is blank")


def _optional_text(at: _Field | None) -> str | None:
    return _text_of(at) if at and _is_given(at) else None


def _optional_page(at: _Field | None) -> str | None:
    text: str | None = _optional_text(at)
    return text if text is None or is_page(text) else _refuse(at, "is not an https address")


def _whole_of(at: _Field, largest: int) -> int:
    value: object = at.value
    # JSON has one kind of number, so 14.0 is 14. True is not 1.
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= largest:
        _refuse(at, f"is not a whole number from 1 to {largest}")
    return value


def _digest_of(at: _Field) -> str:
    """Capitals are the same digits, and certificate tools put colons between the bytes."""
    digest: str = _text_of(at).replace(":", "").lower()
    return digest if _DIGEST.fullmatch(digest) else _refuse(at, "is not a SHA-256 of 64 hex digits")


def _list_of(at: _Field) -> Sequence[_Field]:
    if not isinstance(at.value, list):
        _refuse(at, "is not a list")
    return [_Field(f"{at.where}[{index}]", value) for index, value in enumerate(at.value)]


def _fields_of(at: _Field) -> Mapping[str, object]:
    return at.value if isinstance(at.value, dict) else _refuse(at, "is not an object")
