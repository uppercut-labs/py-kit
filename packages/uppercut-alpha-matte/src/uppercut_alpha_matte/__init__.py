"""Real transparency from renders over flat backgrounds, and video files that keep it."""

from .defects import Defect, cutout_defects
from .files import AlphaFacts, AlphaFileError, AlphaWriter, Output, check_alpha, matte_videos
from .pixels import Color, MatteError, Picture, corner_color, difference_matte, key_matte, over, recomposite_error

__all__ = [
    "AlphaFacts",
    "AlphaFileError",
    "AlphaWriter",
    "Color",
    "Defect",
    "MatteError",
    "Output",
    "Picture",
    "check_alpha",
    "corner_color",
    "cutout_defects",
    "difference_matte",
    "key_matte",
    "matte_videos",
    "over",
    "recomposite_error",
]
