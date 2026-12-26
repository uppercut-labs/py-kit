# py-kit

Small, focused Python packages from Uppercut Labs. Every package is at version 1.0.0 and published on its own on PyPI with the `uppercut-` prefix.

| Package | What it does |
| --- | --- |
| [`uppercut-actions-policy`](packages/uppercut-actions-policy) | Check GitHub Actions workflow files by line: which runners a public or private repository may use, actions pinned to a commit, read-only permissions, time limits and cancelled old runs |
| [`uppercut-agent-cli-run`](packages/uppercut-agent-cli-run) | Run one headless turn of Claude Code, Codex, Grok Build or Antigravity with the model, effort and time limit named, stop everything it started, and get one result shape |
| [`uppercut-agent-dashboard`](packages/uppercut-agent-dashboard) | Render an agent's `status.json` as `STATUS.md` and an escaped HTML page that polls for changes, and check that a served dashboard is the one expected |
| [`uppercut-agent-transcripts`](packages/uppercut-agent-transcripts) | Find the session files that Claude Code, Codex, Grok Build, Cursor and Antigravity write, and read messages, tool calls, token usage and subagents into one shape |
| [`uppercut-av-align`](packages/uppercut-av-align) | Line up two recordings of the same event by their sound, with clock drift and coverage, and find where speech starts and stops by pitch |
| [`uppercut-beat-grid`](packages/uppercut-beat-grid) | Detect beats, downbeats and tempo into a JSON beat grid, align cut times to it, and render a beat-synced music bed |
| [`uppercut-canonical-json`](packages/uppercut-canonical-json) | One JSON text and SHA-256 for a value by RFC 8785, the same bytes as the TypeScript version, with inexact numbers and values that are not JSON refused |
| [`uppercut-caption-groups`](packages/uppercut-caption-groups) | Caption lines from word timings: numbers as numerals, names kept together, every line up long enough to read, the same for burned captions, SRT and WebVTT |
| [`uppercut-committed-tree-gate`](packages/uppercut-committed-tree-gate) | Run a repository's checks on a commit in a clean checkout, by hand or as a pre-push hook that stops a push of a commit that fails |
| [`uppercut-contact-sheet`](packages/uppercut-contact-sheet) | Build labelled contact-sheet grids from images and video frames with Pillow |
| [`uppercut-contact-sheet`](packages/uppercut-contact-sheet) | Build labelled contact-sheet grids from images and video frames with Pillow, and strips that show frames, sound level and words around a cut |
| [`uppercut-env-file`](packages/uppercut-env-file) | Read named keys from a `.env` file by one written rule, with one error for every key that is missing, empty or malformed and no value in it |
| [`uppercut-grounded-answers`](packages/uppercut-grounded-answers) | Answer from retrieved evidence: decode a model's JSON reply, reject citations that were never supplied, raise typed provider failures that say whether to fail over, and try providers in order |
| [`uppercut-ffmpeg-loudness`](packages/uppercut-ffmpeg-loudness) | Measure integrated loudness and true peak with ffmpeg, then apply gain or normalize to a target |
| [`uppercut-grounded-answers`](packages/uppercut-grounded-answers) | Answer from retrieved evidence: decode a model's JSON reply, reject citations that were never supplied, raise typed provider failures that say whether to fail over, and try providers in order |
| [`uppercut-http-retry`](packages/uppercut-http-retry) | Retry HTTP calls on 429 and 5xx with exponential backoff and Retry-After, and poll an asynchronous operation until it finishes; works with urllib, requests and httpx |
| [`uppercut-json-records`](packages/uppercut-json-records) | Canonical JSON and SHA-256 hashes, stable prefixed IDs, JSON and JSONL batch loading with clear errors, and JSON Schema validators (jsonschema is an optional extra) |
| [`uppercut-loopback-api`](packages/uppercut-loopback-api) | A small JSON API on 127.0.0.1 for a private app behind Tailscale Serve: Host allowlist, strict bodies, redacted request log, exclusive port bind, optional PWA client |
| [`uppercut-model-prices`](packages/uppercut-model-prices) | Token prices of language models with their source and date, a cost function that refuses an unknown model, and a check that fails when a price is old |
| [`uppercut-pixel-art-sheets`](packages/uppercut-pixel-art-sheets) | Pillow helpers for indexed pixel-art sheets: palettes, pattern fills, a bitmap font and sheet packing |
| [`uppercut-planted-breaks`](packages/uppercut-planted-breaks) | Prove that a check can fail: plant a named break in a scratch copy, run the check and require the expected words; also finds test files nothing runs |
| [`uppercut-presentmon-measure`](packages/uppercut-presentmon-measure) | Run startup, idle and workload scenarios against a desktop app, record frame timing with Intel PresentMon and summarize it to JSON |
| [`uppercut-public-tree-export`](packages/uppercut-public-tree-export) | Build the public copy of a private repository from one commit and a list that places every file, scan it and make one clean commit; it pushes nothing |
| [`uppercut-publish-scan`](packages/uppercut-publish-scan) | Look for private words, home folders, emails, tokens and env values in a tree, staged changes, history, a commit message, a build or a packed archive before it goes out |
| [`uppercut-rawvideo-encoder`](packages/uppercut-rawvideo-encoder) | Pipe RGB frames from Pillow renders to ffmpeg as H.264, check ffmpeg's exit code, plus a nearest-neighbour upscale and a cached font loader |
| [`uppercut-redact`](packages/uppercut-redact) | Scrub bearer tokens, key=value secrets and URL passwords from text, and mask or drop sensitive keys in dictionaries before they reach logs, errors or telemetry |
| [`uppercut-revisioned-file`](packages/uppercut-revisioned-file) | Atomic file writes, and a whole-file store with opaque revisions, conflict errors and fsynced backups |
| [`uppercut-run-receipt`](packages/uppercut-run-receipt) | Write and verify one JSON record of a run: the commit, whether the tree was clean, tool versions, and every input and output with its SHA-256 |
| [`uppercut-scratch-runs`](packages/uppercut-scratch-runs) | Disposable run directories with an ownership marker: allocate one, run a command in it, and remove exactly that directory without following links or Windows junctions |
| [`uppercut-screen-text`](packages/uppercut-screen-text) | OCR the text on video frames: fail a video when private text is readable past a cover, with the window that hides it, and measure whether screen text reads on a phone |
| [`uppercut-sound-effect-synth`](packages/uppercut-sound-effect-synth) | Deterministic procedural sound effects: envelopes, filtered noise, sweeps, seeded variation and WAV output |
| [`uppercut-speech-text`](packages/uppercut-speech-text) | Compare a script with a recogniser's transcript and tell a wrong word from another spelling, and turn written text into the line a text-to-speech voice should read |
| [`uppercut-sqlite-backup-set`](packages/uppercut-sqlite-backup-set) | Back up a SQLite database in use: a checked copy with a checksum, a verified second copy in a folder or on an rclone remote, rotation and a safe restore |
| [`uppercut-sqlite-schema-ladder`](packages/uppercut-sqlite-schema-ladder) | Bring an app's SQLite file to its newest schema by `user_version` in one transaction, and refuse a file from a newer build or another app |
| [`uppercut-style-check`](packages/uppercut-style-check) | Check TypeScript, React, JavaScript, Python, Rust, Kotlin, Swift, Dart, Godot, C and C++ against the Uppercut style guides, one finding per line with the guide's rule number |
| [`uppercut-subprocess-runner`](packages/uppercut-subprocess-runner) | Run a subprocess with a timeout, an output cap and cancellation, and kill its whole process tree |
| [`uppercut-tailscale-serve-mac`](packages/uppercut-tailscale-serve-mac) | Add, remove and list Tailscale Serve paths on macOS and Linux, tailnet only, without disturbing other paths |
| [`uppercut-text-replace`](packages/uppercut-text-replace) | Replace exact text in files, all or nothing: every old text must occur the expected number of times, line endings are kept, and a miss names the closest line |
| [`uppercut-tts-worker`](packages/uppercut-tts-worker) | The JSON-lines protocol for a resident text-to-speech worker, a GPU lock that queues, a worker-side loop and a resumable job runner; no voice or model included |
| [`uppercut-video-checks`](packages/uppercut-video-checks) | Find the faults of a rendered video that show between frames: jitter, stutter, one-frame spikes, ungraded first frames, blank stretches, drift against the mix and the captions, and changes outside a repair |
| [`uppercut-wave-gate`](packages/uppercut-wave-gate) | Run one prompt over many pieces with a pluggable model runner, count only output that passes a gate, resume safely, and refuse to start unless the gate rejects a known-bad sample |
| [`uppercut-win-ssh`](packages/uppercut-win-ssh) | Run PowerShell or cmd on a Windows machine over ssh with nothing to quote, readable errors and the script's real exit code |
| [`uppercut-windows-window-capture`](packages/uppercut-windows-window-capture) | Capture one window on Windows with PrintWindow, as a Python module and a command line tool, to PNG or BMP |

Game development packages, `uppercut-pixel-art-sheets` and `uppercut-sound-effect-synth` among them, live in [game-kit](https://github.com/uppercut-labs/game-kit). They keep their PyPI names, so installing them is unchanged.

## Working in this repo

```sh
uv sync --all-packages
uv run pytest
```

Each package lives in `packages/<name>` with its own `pyproject.toml`, `README.md`, `src/` and `tests/`.

See [RELEASING.md](RELEASING.md) for how a version is published.

## License

MIT
