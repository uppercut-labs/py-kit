# uppercut-canonical-json

One JSON text for a value, so that everyone who hashes, signs or compares it gets the same bytes.

The usual hand-written version sorts the keys and dumps the rest. Two of those rarely agree: they sort `orderId` and `orderedAt` differently, put `"9"` before `"10"`, or write `1.0` or `1`. The rule is written down here, with cases that the TypeScript version, [`@uppercut-labs/canonical-json`](https://github.com/uppercut-labs/js-kit/tree/main/packages/canonical-json), passes too.

```sh
pip install uppercut-canonical-json
```

macOS, Linux and Windows, Python 3.10 or later, standard library only.

## Use

```python
from uppercut_canonical_json import canonical_json, canonical_json_sha256

canonical_json({"orderedAt": "2026-01-02", "orderId": 7, "total": 4.50})
# '{"orderId":7,"orderedAt":"2026-01-02","total":4.5}'
canonical_json_sha256({"orderedAt": "2026-01-02", "orderId": 7, "total": 4.50})
# 'bd22f450bc3b8ab6277bffed077280cc025abf9902f6f505dbcf10d9d57dfdf1'
```

Both raise `CanonicalJsonError`, a `ValueError` with `path`, for a value that has no canonical text. The digest is 64 small-letter hex digits. For another form, hash `canonical_json(value).encode()` yourself.

## The rule

The text is [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785), the JSON Canonicalization Scheme, encoded as UTF-8:

1. No white space.
2. Object members sorted by name, comparing UTF-16 units. Not by locale, not by code point, and names such as `"10"` and `"9"` are text like any other.
3. Array order kept.
4. Numbers written the way JavaScript writes them: `1.0` is `1`, `-0` is `0`, `1E30` is `1e+30`.
5. In text, only `"`, `\` and the control characters below U+0020 are escaped, with `\b \t \n \f \r` where they exist and small-letter `\u00xx` otherwise. Everything else is written as it is, and text is not normalized.
6. `NaN`, infinity and half of a surrogate pair have no canonical text and are refused.

It is stricter than the RFC in two places:

- A whole number beyond 9007199254740991 in either direction, and below 1e21, is refused. JavaScript has already rounded it, so two different ids would get one digest. Send such a number as a string.
- Arrays and objects nested more than 100 deep are refused.

Values that are not JSON are refused rather than guessed at: dates, class instances, functions, bytes, sets, member names that are not text, and values that contain themselves. Turn a date into the text you mean before you hash it.

## Which canonical JSON to use

[`uppercut-json-records`](https://github.com/uppercut-labs/py-kit/tree/main/packages/uppercut-json-records) has a function called `canonical_json` too, with another rule, so the two give different digests for some values.

| | This package | `uppercut-json-records` |
| --- | --- | --- |
| Rule | RFC 8785, the same in every language | Python's `json.dumps` with sorted keys and no white space |
| `1.0`, `1e-7` | `1`, `1e-7` | `1.0`, `1e-07` |
| Key order | UTF-16 units | Code points, which differs only for characters beyond U+FFFF |
| Whole numbers beyond 9007199254740991 | Refused | Written in full |
| Characters beyond ASCII | Written as they are | Written as they are, or as `\uXXXX` with `ensure_ascii=True` |
| Digest | `canonical_json_sha256` gives 64 hex digits | `canonical_hash` puts `sha256:` in front |

Use this one when another language, or somebody else's program, has to get the same digest. Use the other for records that only Python writes and reads. Do not change a project from one to the other without looking at the digests it has stored.

## Limits

- A JSON parser has already dropped repeated member names before a value gets here.
- Build the text from a value, never from another program's text: read the JSON first, then canonicalize.
- Changing a project over changes a stored digest only where its old text differed. Before you do it, run old and new over the stored values and compare.

## License

MIT
