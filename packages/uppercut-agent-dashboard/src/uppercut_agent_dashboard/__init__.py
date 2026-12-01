"""Render an agent's status.json as STATUS.md and an escaped HTML page, and check a served dashboard's identity."""

from .endpoint import CheckError, check_port, verify_endpoint
from .files import atomic_write_text, load_status, render_dir
from .htmlview import DEFAULT_CSS, esc, polling_script, render_html
from .links import LinkError, safe_output_link
from .markdown import render_markdown
from .status import StatusError, format_time, normalize_status

__all__ = [
    "CheckError",
    "DEFAULT_CSS",
    "LinkError",
    "StatusError",
    "atomic_write_text",
    "check_port",
    "esc",
    "format_time",
    "load_status",
    "normalize_status",
    "polling_script",
    "render_dir",
    "render_html",
    "render_markdown",
    "safe_output_link",
    "verify_endpoint",
]
__version__ = "1.0.0"
