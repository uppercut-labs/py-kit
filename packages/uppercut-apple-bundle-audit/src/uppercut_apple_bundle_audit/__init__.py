"""Read a built Apple app and check what is really in it."""

from .bundle import BundleError, Item, Profile, opened, read_items
from .check import problems_of
from .macho import Library, MachOError, Signature, Slice, read_macho
from .policy import Policy, PolicyError, read_policy

__all__: list[str] = [
    "BundleError",
    "Item",
    "Library",
    "MachOError",
    "Policy",
    "PolicyError",
    "Profile",
    "Signature",
    "Slice",
    "opened",
    "problems_of",
    "read_items",
    "read_macho",
    "read_policy",
]
