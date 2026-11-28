class InputError(ValueError):
    """An invalid snapshot or rehearsal request."""


class PullBlockedError(Exception):
    """镜像层在目标区无可用吞吐且无缓存，无法完成准备。"""

    def __init__(self, code, zone, node, image, layers):
        super().__init__(code)
        self.detail = dict(code=code, zone=zone, node=node, image=image, layers=layers)


class MissingError(LookupError):
    """An archive or referenced snapshot is absent."""


class IntegrityError(RuntimeError):
    """Stored evidence no longer matches its content identifier."""
