"""Builds small APKs for the tests: a binary manifest, a zip and a v2 or v3 signature.

The tests in test_against_android_tools.py hold the package against Android's own tools, so this
builder and the reader cannot agree on the same mistake.
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import cache
from typing import Final, TypeAlias

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.x509.oid import NameOID
from uppercut_apk_release_check import manifest as manifest_ids

ANDROID: Final[str] = "http://schemas.android.com/apk/res/android"
NONE: Final[int] = 0xFFFFFFFF
PACKAGE: Final[str] = "com.example.notes"

PrivateKey: TypeAlias = rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey


@dataclass(frozen=True)
class Reference:
    """An attribute whose value is in the app's resources."""

    identifier: int


@dataclass(frozen=True)
class OtherKind:
    """A value of a kind the package does not read, with no text beside it."""

    kind: int


Value: TypeAlias = str | int | bool | Reference | OtherKind


@dataclass(frozen=True)
class Tag:
    name: str
    named: Mapping[str, Value] = field(default_factory=dict)
    numbered: Mapping[int, Value] = field(default_factory=dict)
    children: tuple[Tag, ...] = ()


@dataclass(frozen=True)
class App:
    """The facts a test wants in the APK."""

    package: str = PACKAGE
    version_code: int | None = 12
    version_name: Value | None = "1.2.0"
    version_code_major: int | None = None
    min_sdk: Value = 26
    target_sdk: int = 35
    debuggable: Value | None = None
    test_only: bool = False
    extract_native_libs: bool | None = False
    split: str | None = None
    split_required: bool = False
    required_split_types: str | None = None
    permissions: tuple[str, ...] = ("android.permission.INTERNET",)
    permissions_from_sdk_23: tuple[str, ...] = ()
    features: tuple[str, ...] = ()
    utf8: bool = False


@dataclass(frozen=True)
class File:
    """One zip entry. When it is stored, its bytes start `shift` after a multiple of `alignment`."""

    name: str
    content: bytes
    is_stored: bool = False
    alignment: int = 4
    shift: int = 0


@dataclass(frozen=True)
class Identity:
    """A signing key and its certificate."""

    key: PrivateKey
    certificate: bytes

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.certificate).hexdigest()


@cache
def identity(kind: str = "rsa", name: str = "release") -> Identity:
    """A key made once for each name, since RSA keys take a while."""
    key: PrivateKey
    if kind == "rsa":
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    elif kind == "rsa-4096":
        key = rsa.generate_private_key(public_exponent=65537, key_size=4096)
    else:
        curves: dict[str, ec.EllipticCurve] = {
            "p256": ec.SECP256R1(),
            "p384": ec.SECP384R1(),
            "p521": ec.SECP521R1(),
        }
        key = ec.generate_private_key(curves[kind])
    subject: x509.Name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    start: datetime = datetime(2026, 1, 1, tzinfo=timezone.utc)
    certificate: x509.Certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + timedelta(days=10000))
        .sign(key, hashes.SHA256())
    )
    return Identity(key, certificate.public_bytes(serialization.Encoding.DER))


def binary_manifest(app: App) -> bytes:
    root: dict[int, Value] = {}
    if app.version_code is not None:
        root[manifest_ids.VERSION_CODE] = app.version_code
    if app.version_code_major is not None:
        root[manifest_ids.VERSION_CODE_MAJOR] = app.version_code_major
    if app.version_name is not None:
        root[manifest_ids.VERSION_NAME] = app.version_name
    if app.split_required:
        root[manifest_ids.IS_SPLIT_REQUIRED] = True
    if app.required_split_types is not None:
        root[manifest_ids.REQUIRED_SPLIT_TYPES] = app.required_split_types
    application: dict[int, Value] = {}
    if app.debuggable is not None:
        application[manifest_ids.DEBUGGABLE] = app.debuggable
    if app.test_only:
        application[manifest_ids.TEST_ONLY] = True
    if app.extract_native_libs is not None:
        application[manifest_ids.EXTRACT_NATIVE_LIBS] = app.extract_native_libs
    sdk: dict[int, Value] = {
        manifest_ids.MIN_SDK: app.min_sdk,
        manifest_ids.TARGET_SDK: app.target_sdk,
    }
    # A library's own tag inside the application must not count as the app's permission.
    decoy: Tag = Tag("uses-permission", numbered={manifest_ids.NAME: "decoy.permission.INSIDE"})
    named: dict[str, Value] = {"package": app.package}
    if app.split is not None:
        named["split"] = app.split
    children: tuple[Tag, ...] = (
        Tag("uses-sdk", numbered=sdk),
        *(Tag("uses-permission", numbered={manifest_ids.NAME: name}) for name in app.permissions),
        # Android reads this older name of uses-permission-sdk-23 as well.
        *(
            Tag("uses-permission-sdk-m", numbered={manifest_ids.NAME: name})
            for name in app.permissions_from_sdk_23
        ),
        *(Tag("uses-feature", numbered={manifest_ids.NAME: name}) for name in app.features),
        Tag("application", numbered=application, children=(decoy,)),
    )
    return encode_xml(Tag("manifest", named, root, children), utf8=app.utf8)


def encode_xml(root: Tag, *, utf8: bool) -> bytes:
    """Android's binary XML. Attribute names with an id come first in the string pool."""
    identifiers: list[int] = sorted(_identifiers(root))
    # A build tool may drop the names, so these are nonsense on purpose.
    strings: list[str] = [f"attribute{index}" for index, _identifier in enumerate(identifiers)]
    body: bytes = _encode_tag(root, strings, identifiers)
    resource_map: bytes = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(identifiers)) + struct.pack(
        f"<{len(identifiers)}I", *identifiers
    )
    content: bytes = _encode_strings(strings, utf8=utf8) + resource_map + body
    return struct.pack("<HHI", 0x0003, 8, 8 + len(content)) + content


def _identifiers(tag: Tag) -> set[int]:
    found: set[int] = set(tag.numbered)
    for child in tag.children:
        found |= _identifiers(child)
    return found


def _index(strings: list[str], text: str) -> int:
    if text not in strings:
        strings.append(text)
    return strings.index(text)


def _encode_tag(tag: Tag, strings: list[str], identifiers: list[int]) -> bytes:
    attributes: list[bytes] = []
    for identifier, value in tag.numbered.items():
        attributes.append(_encode_attribute(identifiers.index(identifier), value, strings))
    for name, value in tag.named.items():
        attributes.append(_encode_attribute(_index(strings, name), value, strings))
    name_index: int = _index(strings, tag.name)
    joined: bytes = b"".join(attributes)
    start: bytes = struct.pack("<HHIII", 0x0102, 16, 36 + len(joined), 1, NONE)
    start += struct.pack("<IIHHHHHH", NONE, name_index, 20, 20, len(attributes), 0, 0, 0)
    inside: bytes = b"".join(_encode_tag(child, strings, identifiers) for child in tag.children)
    end: bytes = struct.pack("<HHIIIII", 0x0103, 16, 24, 1, NONE, NONE, name_index)
    return start + joined + inside + end


def _encode_attribute(name: int, value: Value, strings: list[str]) -> bytes:
    raw: int = NONE
    kind: int
    data: int
    if isinstance(value, bool):
        kind, data = 0x12, 0xFFFFFFFF if value else 0
    elif isinstance(value, int):
        kind, data = 0x10, value
    elif isinstance(value, Reference):
        kind, data = 0x01, value.identifier
    elif isinstance(value, OtherKind):
        kind, data = value.kind, 1
    else:
        raw = _index(strings, value)
        kind, data = 0x03, raw
    return struct.pack("<IIIHBBI", NONE, name, raw, 8, 0, kind, data)


def _encode_strings(strings: list[str], *, utf8: bool) -> bytes:
    encoded: list[bytes] = [_encode_string(text, utf8=utf8) for text in strings]
    offsets: list[int] = [sum(map(len, encoded[:index])) for index, _text in enumerate(encoded)]
    data: bytes = b"".join(encoded)
    data += bytes(-len(data) % 4)
    start: int = 28 + 4 * len(strings)
    flags: int = 0x100 if utf8 else 0
    header: bytes = struct.pack(
        "<HHIIIIII", 0x0001, 28, start + len(data), len(strings), 0, flags, start, 0
    )
    return header + struct.pack(f"<{len(strings)}I", *offsets) + data


def _encode_string(text: str, *, utf8: bool) -> bytes:
    if utf8:
        content: bytes = text.encode("utf-8")
        return _length8(len(text)) + _length8(len(content)) + content + b"\x00"
    units: int = len(text.encode("utf-16-le")) // 2
    return struct.pack("<H", units) + text.encode("utf-16-le") + b"\x00\x00"


def _length8(size: int) -> bytes:
    return bytes([size]) if size < 0x80 else bytes([0x80 | size >> 8, size & 0xFF])


def library(alignment: int = 16384, *, is_64_bit: bool = True) -> bytes:
    """The smallest ELF file with one loaded segment that asks for `alignment`."""
    if is_64_bit:
        header: bytes = b"\x7fELF\x02\x01\x01" + bytes(9)
        header += struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0)
        # The first segment is not a loaded one, and its small alignment must not count.
        note: bytes = struct.pack("<IIQQQQQQ", 4, 4, 0, 0, 0, 0, 0, 4)
        return header + note + struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 176, 176, alignment)
    header = b"\x7fELF\x01\x01\x01" + bytes(9)
    header += struct.pack("<HHIIIIIHHHHHH", 3, 40, 1, 0, 52, 0, 0, 52, 32, 1, 0, 0, 0)
    return header + struct.pack("<IIIIIIII", 1, 0, 0, 0, 84, 84, 5, alignment)


def pack(files: list[File], comment: bytes = b"") -> bytes:
    """An unsigned zip in which every stored file starts at a multiple of its alignment."""
    output: bytearray = bytearray()
    directory: bytearray = bytearray()
    for file in files:
        name: bytes = file.name.encode()
        data: bytes = file.content if file.is_stored else _deflate(file.content)
        method: int = 0 if file.is_stored else 8
        start: int = len(output)
        extra: int = (file.shift - start - 30 - len(name)) % file.alignment if file.is_stored else 0
        common: bytes = struct.pack(
            "<HHHHHIII",
            20,
            0,
            method,
            0,
            0x21,
            zlib.crc32(file.content),
            len(data),
            len(file.content),
        )
        output += b"PK\x03\x04" + common + struct.pack("<HH", len(name), extra) + name
        output += bytes(extra) + data
        directory += b"PK\x01\x02" + struct.pack("<H", 20) + common
        directory += struct.pack("<HHHHHII", len(name), 0, 0, 0, 0, 0, start) + name
    end: bytes = b"PK\x05\x06" + struct.pack(
        "<HHHHIIH", 0, 0, len(files), len(files), len(directory), len(output), len(comment)
    )
    return bytes(output + directory) + end + comment


def _deflate(content: bytes) -> bytes:
    packer: zlib._Compress = zlib.compressobj(9, zlib.DEFLATED, -15)
    return packer.compress(content) + packer.flush()


def empty_resource_table() -> bytes:
    strings: bytes = _encode_strings([""], utf8=True)
    return struct.pack("<HHII", 0x0002, 12, 12 + len(strings), 0) + strings


def app_files(app: App) -> list[File]:
    """What even a small app has: a manifest, code and a resource table."""
    return [
        File("AndroidManifest.xml", binary_manifest(app)),
        File("classes.dex", b"dex\n035\x00" + bytes(200)),
        File("resources.arsc", empty_resource_table(), is_stored=True),
    ]


@dataclass(frozen=True)
class Signing:
    """How to sign. The last fields each make one kind of broken signature."""

    signers: tuple[Identity, ...]
    scheme: str = "v2"
    algorithm: int | None = None
    attributes: tuple[tuple[int, bytes], ...] = ()
    certificate_of: Identity | None = None
    sdk_range_outside: tuple[int, int] | None = None


SCHEME_IDS: Final[dict[str, int]] = {"v2": 0x7109871A, "v3": 0xF05368C0, "v3.1": 0x1B93AD61}


def sign(unsigned: bytes, *signings: Signing) -> bytes:
    """Puts an APK Signing Block before the zip directory."""
    end: int = unsigned.rindex(b"PK\x05\x06")
    directory: int = struct.unpack_from("<I", unsigned, end + 16)[0]
    parts: tuple[bytes, bytes, bytes] = (
        unsigned[:directory],
        unsigned[directory:end],
        unsigned[end:],
    )
    pairs: bytes = b""
    for signing in signings:
        value: bytes = _list([_signer(parts, signing, one) for one in signing.signers])
        pairs += _pair(SCHEME_IDS[signing.scheme], value)
    return with_block(unsigned, pairs)


def with_block(unsigned: bytes, pairs: bytes) -> bytes:
    end: int = unsigned.rindex(b"PK\x05\x06")
    directory: int = struct.unpack_from("<I", unsigned, end + 16)[0]
    size: bytes = struct.pack("<Q", len(pairs) + 24)
    block: bytes = size + pairs + size + b"APK Sig Block 42"
    moved: bytearray = bytearray(unsigned[end:])
    struct.pack_into("<I", moved, 16, directory + len(block))
    return unsigned[:directory] + block + unsigned[directory:end] + bytes(moved)


def _pair(identifier: int, value: bytes) -> bytes:
    return struct.pack("<QI", len(value) + 4, identifier) + value


def _sized(data: bytes) -> bytes:
    return struct.pack("<I", len(data)) + data


def _list(values: list[bytes]) -> bytes:
    return _sized(b"".join(_sized(value) for value in values))


def _signer(parts: tuple[bytes, bytes, bytes], signing: Signing, signer: Identity) -> bytes:
    algorithm: int = signing.algorithm or (
        0x0103 if isinstance(signer.key, rsa.RSAPrivateKey) else 0x0201
    )
    hash_name: str = "sha512" if algorithm in (0x0102, 0x0104, 0x0202) else "sha256"
    digest: bytes = _content_digest(parts, hash_name)
    is_v2: bool = signing.scheme == "v2"
    sdk_range: bytes = b"" if is_v2 else struct.pack("<II", 28, 0x7FFFFFFF)
    outside: bytes = sdk_range
    if signing.sdk_range_outside is not None:
        outside = struct.pack("<II", *signing.sdk_range_outside)
    signed_data: bytes = (
        _list([struct.pack("<I", algorithm) + _sized(digest)])
        + _list([(signing.certificate_of or signer).certificate])
        + sdk_range
        + _list([struct.pack("<I", number) + value for number, value in signing.attributes])
    )
    signature: bytes = _signature(signer.key, algorithm, signed_data)
    public_key: bytes = signer.key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    signatures: bytes = _list([struct.pack("<I", algorithm) + _sized(signature)])
    return _sized(signed_data) + outside + signatures + _sized(public_key)


def _signature(key: PrivateKey, algorithm: int, data: bytes) -> bytes:
    hashed: hashes.HashAlgorithm = (
        hashes.SHA512() if algorithm in (0x0102, 0x0104, 0x0202) else hashes.SHA256()
    )
    if isinstance(key, ec.EllipticCurvePrivateKey):
        return key.sign(data, ec.ECDSA(hashed))
    if algorithm in (0x0101, 0x0102):
        return key.sign(data, padding.PSS(padding.MGF1(hashed), hashed.digest_size), hashed)
    return key.sign(data, padding.PKCS1v15(), hashed)


def _content_digest(parts: tuple[bytes, bytes, bytes], hash_name: str) -> bytes:
    size: int = 1024 * 1024
    chunks: list[bytes] = [
        part[start : start + size] for part in parts for start in range(0, len(part), size)
    ]
    digests: list[bytes] = [
        hashlib.new(hash_name, b"\xa5" + struct.pack("<I", len(chunk)) + chunk).digest()
        for chunk in chunks
    ]
    top: bytes = b"\x5a" + struct.pack("<I", len(digests)) + b"".join(digests)
    return hashlib.new(hash_name, top).digest()


DEFAULT_APP: Final[App] = App()


def build(app: App = DEFAULT_APP, extra: tuple[File, ...] = (), **changes: Value | None) -> bytes:
    """A signed v2 APK of `app` with some facts changed."""
    changed: App = replace(app, **changes)  # type: ignore[arg-type]  # a test names real fields
    return sign(pack([*app_files(changed), *extra]), Signing((identity(),)))
