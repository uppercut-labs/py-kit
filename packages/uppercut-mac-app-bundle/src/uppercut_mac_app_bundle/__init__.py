"""Turn a built binary into a signed Mac app, and get it to people."""

from .bundle import AppSpec, BuiltApp, Signing, build_app, sign_app, signing_order
from .checks import check_app
from .errors import BundleError
from .icns import make_icon
from .libraries import BundledLibrary
from .macho import MachO, read_macho
from .ship import Package, install_app, notarize, pack_disk_image, pack_zip

__all__ = [
    "AppSpec",
    "BuiltApp",
    "BundleError",
    "BundledLibrary",
    "MachO",
    "Package",
    "Signing",
    "build_app",
    "check_app",
    "install_app",
    "make_icon",
    "notarize",
    "pack_disk_image",
    "pack_zip",
    "read_macho",
    "sign_app",
    "signing_order",
]
