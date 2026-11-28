class InputError(ValueError):
    """An invalid snapshot or rehearsal request."""


class SourceRejected(InputError):
    """A collection source adapter refused a payload before normalization.

    ``source`` identifies the collection team/adapter that made the decision so
    operators can trace a rejection back to the producing boundary rather than
    the shared Schema 1 contract.
    """

    def __init__(self, message, source, field=None):
        super().__init__(message)
        self.source = source
        self.field = field

    def details(self):
        result = {'source': self.source, 'error': str(self)}
        if self.field is not None:
            result['field'] = self.field
        return result


class MissingError(LookupError):
    """An archive or referenced snapshot is absent."""


class IntegrityError(RuntimeError):
    """Stored evidence no longer matches its content identifier."""
