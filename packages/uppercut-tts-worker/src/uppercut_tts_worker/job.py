"""Run a job file: many sentences through one resident worker, under the GPU lock, resumable."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from .lock import GpuLock, LockBusy
from .protocol import make_request
from .worker import WorkerError, WorkerProcess

SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
DEFAULT_SETTINGS = {"language": "English"}


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _request_sha(item: Dict[str, Any], voice: Any) -> str:
    """One hash over everything that decides how an item sounds."""
    request = {"text": item["text"], "seed": item.get("seed"), "settings": item.get("settings") or DEFAULT_SETTINGS,
               "voice_id": item.get("voice_id"), "voice": voice}
    return _sha(json.dumps(request, sort_keys=True, ensure_ascii=False))


def _save(path: str, data: Dict[str, Any]) -> None:
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def run_job(job: Dict[str, Any], *, log: Callable[[str], None] = lambda line: print(line, flush=True),
            lock_log: Callable[[str], None] = lambda line: print(line, file=sys.stderr, flush=True)) -> int:
    """Generate every item of the job that is not already done; returns 0, or 1 if any item failed.

    The job is a dict::

        {"worker": {"python": "...", "script": "...", "args": [...], "env": {...}},
         "lock": "path/to/.gpu.lock", "lock_wait_s": 2700, "ready_timeout_s": 900, "request_timeout_s": 600,
         "voice": {"reference_sha256": "...", "model_revision": "..."},
         "out_dir": "path",
         "items": [{"id": "s001", "text": "...", "seed": 123, "settings": {...}, "voice_id": "..."}]}

    Each item is written to `out_dir/<id>.wav` and recorded in `out_dir/results.json`: the worker's whole reply,
    its device, data type and versions, the SHA-256 of the text, the seed, and one hash over the full request. An
    item is skipped only when its WAV exists and that hash matches, so an interrupted job resumes and a change of
    text, seed, settings, voice id or `voice` is generated again. `settings` defaults to `{"language": "English"}`.

    `voice` is optional: what the worker must say about itself in the `voice` object of its ready line. A key that
    differs stops the job before anything is generated, so a moved or edited voice cannot pass for the one asked for.

    The lock is taken only when something is left to generate, and the worker's standard error goes to
    `out_dir/worker.log`. Raises LockBusy when the lock stays taken for `lock_wait_s` (default 2700) seconds, and
    WorkerError when the worker cannot start, dies, reports another voice, or sends nothing for `ready_timeout_s` or
    `request_timeout_s` (no limit by default).
    """
    out = job["out_dir"]
    os.makedirs(out, exist_ok=True)
    items: Sequence[Dict[str, Any]] = job["items"]
    for item in items:
        if not SAFE_ID.match(str(item.get("id", ""))):
            raise ValueError("item id %r is not filename safe" % (item.get("id"),))
    results_path = os.path.join(out, "results.json")
    results: Dict[str, Any] = {}
    if os.path.exists(results_path):
        with open(results_path, encoding="utf-8") as fh:
            results = json.load(fh)
    voice = job.get("voice")
    todo = [it for it in items
            if not (os.path.exists(os.path.join(out, it["id"] + ".wav")) and results.get(it["id"], {}).get("ok")
                    and results[it["id"]].get("request_sha256") == _request_sha(it, voice))]
    log("%d/%d items to generate" % (len(todo), len(items)))
    if not todo:
        return 0
    spec = job["worker"]
    with GpuLock(job["lock"], wait_s=float(job.get("lock_wait_s", 2700)), on_wait=lock_log):
        with WorkerProcess(spec["python"], spec["script"], spec.get("args", ()), env=spec.get("env"),
                           log_path=os.path.join(out, "worker.log"), raise_priority=True,
                           ready_timeout_s=job.get("ready_timeout_s"), request_timeout_s=job.get("request_timeout_s")) as worker:
            log("worker ready on %s (%s)" % (worker.ready.get("device"), worker.ready.get("dtype")))
            reported = worker.ready.get("voice") or {}
            differ = ["%s is %r, the job asks for %r" % (key, reported.get(key), want)
                      for key, want in (voice or {}).items() if reported.get(key) != want]
            if differ:
                raise WorkerError("the worker speaks in another voice: " + "; ".join(differ))
            failed = 0
            for item in todo:
                wav = os.path.join(out, item["id"] + ".wav")
                request = make_request(item["text"], wav, seed=item.get("seed"),
                                       settings=item.get("settings") or DEFAULT_SETTINGS,
                                       voice_id=item.get("voice_id"))
                started = time.time()
                response = worker.request(request)
                ok = bool(response.get("ok"))
                failed += not ok
                results[item["id"]] = {**response, "ok": ok, "error": response.get("error"), "seed": item.get("seed"),
                                       "text_sha256": _sha(item["text"]), "request_sha256": _request_sha(item, voice),
                                       **{key: worker.ready.get(key) for key in ("device", "dtype", "versions")}}
                _save(results_path, results)
                log("[%s] %s %ss  %s" % ("ok" if ok else "FAILED", item["id"], round(time.time() - started, 1),
                                         item["text"][:70] if ok else "%s  (%s)" % (item["text"][:70], response.get("error"))))
    return 1 if failed else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """`uppercut-tts-worker job.json`: run the job; exit 1 if an item failed or the job could not run."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1 or args[0] in ("-h", "--help"):
        sys.stderr.write((run_job.__doc__ or "") + "\nusage: uppercut-tts-worker job.json\n")
        return 0 if args[:1] in (["-h"], ["--help"]) else 2
    with open(args[0], encoding="utf-8") as fh:
        job = json.load(fh)
    try:
        return run_job(job)
    except (LockBusy, WorkerError) as exc:
        sys.stderr.write("%s\n" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
