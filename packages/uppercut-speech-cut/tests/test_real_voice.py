"""A synthetic voice that makes a mistake, a real recogniser, the cut, and the recogniser again on the result.

Skipped without ffmpeg's flite voice or pocketsphinx.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from types import ModuleType
from typing import Protocol

import pytest
from uppercut_speech_check import read_levels
from uppercut_speech_cut import SOUND_FPS, Plan, Rendered, plan_cut, render_cut
from uppercut_transcript import Word

from .media import run

pocketsphinx: ModuleType = pytest.importorskip("pocketsphinx")


class Part(Protocol):
    word: str
    start_frame: int
    end_frame: int


class Decoder(Protocol):
    def start_utt(self) -> None: ...
    def end_utt(self) -> None: ...
    def process_raw(self, data: bytes, *, full_utt: bool) -> int: ...
    def seg(self) -> Iterable[Part]: ...


def listen(path: Path) -> list[Word]:
    decoder: Decoder = pocketsphinx.Decoder(samprate=16000)
    decoder.start_utt()
    raw: bytes = run("ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-")
    decoder.process_raw(raw, full_utt=True)
    decoder.end_utt()
    return [
        Word(part.word.split("(")[0], part.start_frame * 10, part.end_frame * 10)
        for part in decoder.seg()
        if part.word[0] not in "<["
    ]


def test_a_recogniser_hears_the_talk_without_the_mistake(tmp_path: Path) -> None:
    if b" flite " not in run("ffmpeg", "-hide_banner", "-filters"):
        pytest.skip("this ffmpeg has no flite voice")
    said: list[tuple[str, int]] = [
        ("Now the first step is to cut the video.", 1500),
        ("Sorry, let me start that again.", 5500),
        ("The first step is to read the words.", 8500),
    ]
    inputs: list[str] = []
    for text, _ in said:
        inputs += ["-f", "lavfi", "-i", f"flite=text='{text}':voice=slt"]
    chains: list[str] = [f"[{n}]adelay={at}[v{n}]" for n, (_, at) in enumerate(said)]
    chains.append("[v0][v1][v2]amix=inputs=3:normalize=0,volume=2,apad=pad_dur=2,aresample=48000[talk]")
    talk: Path = tmp_path / "talk.wav"
    run("ffmpeg", "-v", "error", *inputs, "-filter_complex", ";".join(chains), "-map", "[talk]", str(talk))

    plan: Plan = plan_cut(listen(talk), read_levels(talk), SOUND_FPS)
    result: Rendered = render_cut(plan.cut, {"talk": talk}, tmp_path / "cut.wav")
    heard: list[Word] = listen(tmp_path / "cut.wav")
    assert " ".join(word.text for word in heard) == "the first step is to read the words"
    assert result.loud_joins_ms == ()
    for planned, spoken in zip(plan.words, heard, strict=True):
        assert planned.text == spoken.text
        assert planned.start_ms == pytest.approx(spoken.start_ms, abs=60)
