"""Compares what a recogniser heard with the script, and checks the recording's sound."""

from .check import DEFAULT_LIMITS, Limits, SoundProblem, SpeechReport, best_take, check_speech, failing
from .compare import Difference, LineResult, ScriptLine, compare
from .files import read_same_as, read_script
from .levels import Levels, SpeechCheckError, read_levels
from .normal import Token, normalise

__all__ = [
    "DEFAULT_LIMITS",
    "Difference",
    "Levels",
    "Limits",
    "LineResult",
    "ScriptLine",
    "SoundProblem",
    "SpeechCheckError",
    "SpeechReport",
    "Token",
    "best_take",
    "check_speech",
    "compare",
    "failing",
    "normalise",
    "read_levels",
    "read_same_as",
    "read_script",
]
