"""The one exception every step raises when it cannot do what was asked."""


class BundleError(Exception):
    """Says in one sentence what is wrong, for the person who runs the build."""
