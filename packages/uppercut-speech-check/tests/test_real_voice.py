"""A synthetic voice, a real recogniser and the check. Skipped without ffmpeg's flite voice or pocketsphinx."""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from pathlib import Path
from types import ModuleType
from typing import Protocol

import pytest
from uppercut_speech_check import SpeechReport, check_speech, read_levels
from uppercut_transcript import Word


class Part(Protocol):
    word: str
    start_frame: int
    end_frame: int


class Decoder(Protocol):
    def start_utt(self) -> None: ...
    def end_utt(self) -> None: ...
    def process_raw(self, data: bytes, *, full_utt: bool) -> int: ...
    def seg(self) -> Iterable[Part]: ...


pocketsphinx: ModuleType = pytest.importorskip("pocketsphinx")


def speak(text: str, path: Path) -> Path:
    voices: str = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"], check=True, capture_output=True, text=True
    ).stdout
    if " flite " not in voices:
        pytest.skip("this ffmpeg has no flite voice")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"flite=text='{text}':voice=slt", str(path)], check=True
    )
    return path


def listen(path: Path) -> list[Word]:
    command: list[str] = ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    decoder: Decoder = pocketsphinx.Decoder(samprate=16000)
    decoder.start_utt()
    decoder.process_raw(subprocess.run(command, check=True, capture_output=True).stdout, full_utt=True)
    decoder.end_utt()
    return [
        Word(part.word.split("(")[0], part.start_frame * 10, part.end_frame * 10)
        for part in decoder.seg()
        if part.word[0] not in "<["
    ]


def test_finds_the_words_a_voice_left_out_or_said_twice(tmp_path: Path) -> None:
    script: list[str] = ["The company sold 150 units.", "We started with nothing but a good idea."]
    good: Path = speak(
        "The company sold one hundred fifty units. We started with nothing but a good idea.", tmp_path / "a.wav"
    )
    report: SpeechReport = check_speech(script, listen(good), read_levels(good))
    assert not report.failed
    assert report.sound == ()

    bad: Path = speak(
        "The company sold units. We started with we started with nothing but a good idea.", tmp_path / "b.wav"
    )
    report = check_speech(script, listen(bad))
    assert [(d.kind, d.expected) for line in report.lines for d in line.differences] == [
        ("missing", "150"),
        ("repeated", ""),
    ]
