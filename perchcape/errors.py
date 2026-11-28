class InputError(ValueError):
    """An invalid snapshot or rehearsal request."""


class MissingError(LookupError):
    """An archive or referenced snapshot is absent."""


class MethodNotAllowed(LookupError):
    """A read-only instance rejected a mutating request."""


class IntegrityError(RuntimeError):
    """Stored evidence no longer matches its content identifier."""
