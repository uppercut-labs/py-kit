"""Line up two recordings by their sound, and find speech edges by pitch."""

from .align import (
    HALF_FRAME,
    Alignment,
    Window,
    align,
    align_files,
    best_match,
    fit_windows,
    write_synced,
)
from .audio import decode_mono, media_seconds
from .speech import HOP, REACH, SPEECH_RATE, MovedWord, Speech, decode_speech, describe

__all__ = [
    "HALF_FRAME",
    "HOP",
    "REACH",
    "SPEECH_RATE",
    "Alignment",
    "MovedWord",
    "Speech",
    "Window",
    "align",
    "align_files",
    "best_match",
    "decode_mono",
    "decode_speech",
    "describe",
    "fit_windows",
    "media_seconds",
    "write_synced",
]

__version__ = "1.1.0"
