class InputError(ValueError):
    """An invalid snapshot or rehearsal request."""


class MissingError(LookupError):
    """An archive, referenced snapshot, or route is absent."""


class IntegrityError(RuntimeError):
    """Stored evidence no longer matches its content identifier."""


class StateUnavailable(RuntimeError):
    """The evidence directory cannot be used by this process identity.

    Raised instead of falling back to another directory, so that a changed
    user, image, or working directory cannot quietly start a second history.
    """
