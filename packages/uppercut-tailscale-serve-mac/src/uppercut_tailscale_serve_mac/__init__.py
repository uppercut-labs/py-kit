"""Tailscale Serve path mappings from macOS or Linux, tailnet only.

from uppercut_tailscale_serve_mac import add_serve_path, remove_serve_path

print(add_serve_path("/docs", "http://127.0.0.1:8766/docs").url)
remove_serve_path("/docs", target="http://127.0.0.1:8766/docs")
"""

from uppercut_tailscale_serve_mac.serve import (
    AddResult,
    RemoveResult,
    ServePath,
    Tailscale,
    TailscaleServeError,
    WrongArgumentError,
    add_serve_path,
    assert_no_funnel,
    free_https_port,
    get_serve_paths,
    remove_serve_path,
)

__all__ = [
    "AddResult",
    "RemoveResult",
    "ServePath",
    "Tailscale",
    "TailscaleServeError",
    "WrongArgumentError",
    "add_serve_path",
    "assert_no_funnel",
    "free_https_port",
    "get_serve_paths",
    "remove_serve_path",
]
