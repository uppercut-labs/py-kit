"""What can go wrong with a phone, by what the caller should do about it."""


class PhoneError(Exception):
    """A step on the phone failed."""


class PhoneUnavailable(PhoneError):
    """The phone cannot be used now, and a person or a later time may change that."""


class PhoneNotFound(PhoneUnavailable):
    """The phone you named is not connected, or which one you mean is not clear."""


class PhoneLost(PhoneUnavailable):
    """The phone was there and stopped answering."""


class PhoneLocked(PhoneUnavailable):
    """The lock screen is showing. Only a person may open it."""


class PhoneInUse(PhoneUnavailable):
    """Its owner, or another run, is using the phone."""


class NotOnScreen(PhoneError):
    """What was to be tapped or read is not there, or is there more than once."""


class AppNotInFront(PhoneError):
    """Something else covers the app, so nothing was pressed or photographed."""
