"""Read the text on video frames: find private text that shows past a cover, and measure whether it reads on a phone."""

from .leaks import Leak, LeakReport, check, cover_command, merge
from .legibility import cap_height, punch_in
from .patterns import PRIVATE_NETWORK, compile_patterns, load_patterns, matches, normalise
from .reader import Line, Reader, spans
from .video import frames, grab, probe

__all__ = [
    "PRIVATE_NETWORK",
    "Leak",
    "LeakReport",
    "Line",
    "Reader",
    "cap_height",
    "check",
    "compile_patterns",
    "cover_command",
    "frames",
    "grab",
    "load_patterns",
    "matches",
    "merge",
    "normalise",
    "probe",
    "punch_in",
    "spans",
]
__version__ = "1.0.0"
