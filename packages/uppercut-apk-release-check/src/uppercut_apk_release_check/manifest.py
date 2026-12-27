"""AndroidManifest.xml as Android stores it in an APK: a binary form of XML.

The layout is in the platform's own source, `androidfw/ResourceTypes.h`. An attribute is known by
its resource id and not by its name, because a build tool may shorten or drop the names.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, TypeAlias

from uppercut_apk_release_check.archive import ApkUnreadable

STRING_POOL_CHUNK: Final[int] = 0x0001
XML_CHUNK: Final[int] = 0x0003
START_ELEMENT_CHUNK: Final[int] = 0x0102
END_ELEMENT_CHUNK: Final[int] = 0x0103
RESOURCE_MAP_CHUNK: Final[int] = 0x0180
UTF8_FLAG: Final[int] = 0x100
NO_STRING: Final[int] = 0xFFFFFFFF

TYPE_NULL: Final[int] = 0x00
TYPE_REFERENCE: Final[int] = 0x01
TYPE_STRING: Final[int] = 0x03
TYPE_DECIMAL: Final[int] = 0x10
TYPE_HEXADECIMAL: Final[int] = 0x11
TYPE_BOOLEAN: Final[int] = 0x12

NAME: Final[int] = 0x01010003
DEBUGGABLE: Final[int] = 0x0101000F
MIN_SDK: Final[int] = 0x0101020C
VERSION_CODE: Final[int] = 0x0101021B
VERSION_NAME: Final[int] = 0x0101021C
TARGET_SDK: Final[int] = 0x01010270
TEST_ONLY: Final[int] = 0x01010272
EXTRACT_NATIVE_LIBS: Final[int] = 0x010104EA
VERSION_CODE_MAJOR: Final[int] = 0x01010576
IS_SPLIT_REQUIRED: Final[int] = 0x01010591
REQUIRED_SPLIT_TYPES: Final[int] = 0x0101064E


@dataclass(frozen=True)
class ResourceReference:
    """A value kept in the app's resources, which this package does not read."""

    identifier: int


@dataclass(frozen=True)
class OtherValue:
    """A value of a kind this package does not read, such as a theme's attribute or a colour."""

    kind: int


AttributeValue: TypeAlias = str | int | bool | ResourceReference | OtherValue


@dataclass(frozen=True)
class Element:
    """One start tag. `path` is its place in the document, such as `manifest/application`."""

    path: str
    named: Mapping[str, AttributeValue]
    numbered: Mapping[int, AttributeValue]


@dataclass(frozen=True)
class Manifest:
    """What the manifest says about the app, as far as a release check needs it."""

    package: str
    split: str | None
    version_code: int | None
    version_name: str
    min_sdk: int
    target_sdk: int
    is_debuggable: bool
    is_test_only: bool
    needs_splits: bool
    extracts_native_libs: bool
    permissions: tuple[str, ...]
    features: tuple[str, ...]


def parse_manifest(data: bytes) -> Manifest:
    """Reads the binary manifest, or raises ApkUnreadable."""
    try:
        elements: list[Element] = _parse_elements(data)
    except (struct.error, IndexError, UnicodeDecodeError) as error:
        raise ApkUnreadable("AndroidManifest.xml is damaged") from error
    if not elements or elements[0].path != "manifest":
        raise ApkUnreadable("AndroidManifest.xml does not start with a manifest element")
    root: Element = elements[0]
    package: AttributeValue | None = root.named.get("package")
    if not isinstance(package, str) or not package:
        raise ApkUnreadable("AndroidManifest.xml names no package")
    sdk: Element = _first(elements, "manifest/uses-sdk")
    application: Element = _first(elements, "manifest/application")
    min_sdk: int = _number(sdk, MIN_SDK, "minSdkVersion") or 1
    split: AttributeValue | None = root.named.get("split")
    return Manifest(
        package=package,
        split=split if isinstance(split, str) else None,
        version_code=_version_code(root),
        version_name=_text(root, VERSION_NAME, "versionName"),
        min_sdk=min_sdk,
        target_sdk=_number(sdk, TARGET_SDK, "targetSdkVersion") or min_sdk,
        is_debuggable=_flag(application, DEBUGGABLE, "debuggable", default=False),
        is_test_only=_flag(application, TEST_ONLY, "testOnly", default=False),
        needs_splits=_flag(root, IS_SPLIT_REQUIRED, "isSplitRequired", default=False)
        or _flag(application, IS_SPLIT_REQUIRED, "isSplitRequired", default=False)
        or _text(root, REQUIRED_SPLIT_TYPES, "requiredSplitTypes") != "",
        extracts_native_libs=_flag(
            application, EXTRACT_NATIVE_LIBS, "extractNativeLibs", default=True
        ),
        permissions=_names(
            elements,
            "manifest/uses-permission",
            "manifest/uses-permission-sdk-23",
            "manifest/uses-permission-sdk-m",
        ),
        features=_names(elements, "manifest/uses-feature"),
    )


def _first(elements: list[Element], path: str) -> Element:
    return next((element for element in elements if element.path == path), Element(path, {}, {}))


def _names(elements: list[Element], *paths: str) -> tuple[str, ...]:
    values: set[str] = set()
    for element in elements:
        if element.path in paths:
            value: AttributeValue | None = element.numbered.get(NAME)
            if isinstance(value, str):
                values.add(value)
    return tuple(sorted(values))


def _number(element: Element, identifier: int, name: str) -> int | None:
    value: AttributeValue | None = element.numbered.get(identifier)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ApkUnreadable(f"{name} in AndroidManifest.xml is {_shown(value)}, not a number")
    return value


def _flag(element: Element, identifier: int, name: str, *, default: bool) -> bool:
    value: AttributeValue | None = element.numbered.get(identifier)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ApkUnreadable(f"{name} in AndroidManifest.xml is {_shown(value)}, not true or false")
    return value


def _text(element: Element, identifier: int, name: str) -> str:
    value: AttributeValue | None = element.numbered.get(identifier)
    if isinstance(value, ResourceReference | OtherValue):
        raise ApkUnreadable(f"{name} in AndroidManifest.xml is {_shown(value)}; write it out there")
    return "" if value is None else str(value)


def _shown(value: AttributeValue) -> str:
    if isinstance(value, ResourceReference):
        return f"the resource 0x{value.identifier:08x}"
    if isinstance(value, OtherValue):
        return f"a value of kind 0x{value.kind:02x}"
    return repr(value)


def _version_code(root: Element) -> int | None:
    low: int | None = _number(root, VERSION_CODE, "versionCode")
    if low is None:
        return None
    high: int = _number(root, VERSION_CODE_MAJOR, "versionCodeMajor") or 0
    return (high << 32) | low


def _parse_elements(data: bytes) -> list[Element]:
    kind: int
    header_size: int
    size: int
    kind, header_size, size = struct.unpack_from("<HHI", data, 0)
    if kind != XML_CHUNK or size > len(data):
        raise ApkUnreadable("AndroidManifest.xml is not in Android's binary form")
    strings: list[str] = []
    identifiers: tuple[int, ...] = ()
    elements: list[Element] = []
    open_names: list[str] = []
    position: int = header_size
    while position < size:
        chunk: int
        chunk_header: int
        chunk_size: int
        chunk, chunk_header, chunk_size = struct.unpack_from("<HHI", data, position)
        if chunk_size < 8 or position + chunk_size > size:
            raise ApkUnreadable("AndroidManifest.xml is damaged")
        if chunk == STRING_POOL_CHUNK:
            strings = _parse_strings(data[position : position + chunk_size])
        elif chunk == RESOURCE_MAP_CHUNK:
            count: int = (chunk_size - chunk_header) // 4
            identifiers = struct.unpack_from(f"<{count}I", data, position + chunk_header)
        elif chunk == START_ELEMENT_CHUNK:
            start: int = position + chunk_header
            open_names.append(strings[struct.unpack_from("<I", data, start + 4)[0]])
            path: str = "/".join(open_names)
            elements.append(_parse_element(data, start, path, strings, identifiers))
        elif chunk == END_ELEMENT_CHUNK:
            open_names.pop()
        position += chunk_size
    return elements


def _parse_element(
    data: bytes, start: int, path: str, strings: list[str], identifiers: tuple[int, ...]
) -> Element:
    first: int
    width: int
    count: int
    first, width, count = struct.unpack_from("<HHH", data, start + 8)
    named: dict[str, AttributeValue] = {}
    numbered: dict[int, AttributeValue] = {}
    for index in range(count):
        attribute: int = start + first + index * width
        name: int
        raw: int
        kind: int
        value: int
        name, raw, kind, value = struct.unpack_from("<IIxxxBI", data, attribute + 4)
        read: AttributeValue | None = _value_of(kind, value, raw, strings)
        if read is None:
            continue
        if name < len(identifiers) and identifiers[name] != 0:
            numbered[identifiers[name]] = read
        else:
            named[strings[name]] = read
    return Element(path, named, numbered)


def _value_of(kind: int, value: int, raw: int, strings: list[str]) -> AttributeValue | None:
    if kind == TYPE_STRING:
        return strings[value]
    if kind in (TYPE_DECIMAL, TYPE_HEXADECIMAL):
        return value
    if kind == TYPE_BOOLEAN:
        return value != 0
    if kind == TYPE_REFERENCE:
        return ResourceReference(value)
    if kind == TYPE_NULL:
        return None
    return OtherValue(kind) if raw == NO_STRING else strings[raw]


def _parse_strings(chunk: bytes) -> list[str]:
    count: int
    flags: int
    strings_start: int
    count, _styles, flags, strings_start = struct.unpack_from("<IIII", chunk, 8)
    header_size: int = struct.unpack_from("<H", chunk, 2)[0]
    offsets: tuple[int, ...] = struct.unpack_from(f"<{count}I", chunk, header_size)
    is_utf8: bool = bool(flags & UTF8_FLAG)
    return [_parse_string(chunk, strings_start + offset, is_utf8) for offset in offsets]


def _parse_string(chunk: bytes, start: int, is_utf8: bool) -> str:
    size: int
    position: int
    if is_utf8:
        # The length in characters comes first, then the length in bytes.
        _characters, position = _parse_length(chunk, start, 1)
        size, position = _parse_length(chunk, position, 1)
        return chunk[position : position + size].decode("utf-8", errors="surrogatepass")
    size, position = _parse_length(chunk, start, 2)
    return chunk[position : position + size * 2].decode("utf-16-le", errors="surrogatepass")


def _parse_length(chunk: bytes, position: int, width: int) -> tuple[int, int]:
    """A length of one unit, or of two when the first unit's top bit is set."""
    first: int = int.from_bytes(chunk[position : position + width], "little")
    top_bit: int = 1 << (8 * width - 1)
    if not first & top_bit:
        return first, position + width
    second: int = int.from_bytes(chunk[position + width : position + 2 * width], "little")
    return ((first & (top_bit - 1)) << (8 * width)) | second, position + 2 * width
