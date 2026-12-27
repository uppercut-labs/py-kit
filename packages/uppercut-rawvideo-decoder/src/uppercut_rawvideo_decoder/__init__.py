"""Read a video's frames from ffmpeg as numpy arrays, and fail when the file is damaged, cut off or too short."""

from .decoder import DecodeError, Frame, PixelFormat, RawVideoDecoder

__all__ = ["DecodeError", "Frame", "PixelFormat", "RawVideoDecoder"]
