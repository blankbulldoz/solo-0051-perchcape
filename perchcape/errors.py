class InputError(ValueError):
    """An invalid snapshot or rehearsal request."""


class MissingError(LookupError):
    """An archive or referenced snapshot is absent."""


class IntegrityError(RuntimeError):
    """Stored evidence no longer matches its content identifier."""
