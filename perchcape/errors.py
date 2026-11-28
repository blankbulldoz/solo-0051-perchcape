class InputError(ValueError):
    """An invalid snapshot or rehearsal request."""


class MissingError(LookupError):
    """An archive or referenced snapshot is absent."""


class IntegrityError(RuntimeError):
    """Stored evidence no longer matches its content identifier."""


class ConflictError(RuntimeError):
    """A proposal cannot be approved because it conflicts with the shared schedule."""

    def __init__(self, message, conflicts=None):
        super().__init__(message)
        self.conflicts = conflicts or []
