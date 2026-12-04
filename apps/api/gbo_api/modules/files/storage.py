"""File storage backends. "local" keeps bytes on this machine and is refused outside
development and test (config.DeliverySettings); production needs private object storage
with malware scanning (docs/decisions/0008-delivery-provisional-rules.md, gap G-F1).
"""

from __future__ import annotations

from pathlib import Path

from gbo_api.config import DeliverySettings
from gbo_api.shared.errors import ApiError


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("Object key escapes the storage directory.")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()


def storage_for(settings: DeliverySettings) -> LocalStorage:
    if settings.file_storage != "local":
        raise ApiError(
            503,
            "FILE_STORAGE_NOT_CONFIGURED",
            "File storage is not configured in this environment.",
        )
    return LocalStorage(settings.file_storage_dir)
