from pathlib import Path
from shutil import rmtree
from typing import Protocol
from uuid import UUID

from starlette.concurrency import run_in_threadpool

from app.core.config import PROJECT_ROOT, Settings


class StorageProvider(Protocol):
    async def put(self, workspace_id: UUID, artifact_id: UUID, data: bytes) -> None: ...
    async def read(self, workspace_id: UUID, artifact_id: UUID) -> bytes: ...
    async def remove(self, workspace_id: UUID, artifact_id: UUID) -> None: ...
    async def remove_workspace(self, workspace_id: UUID) -> None: ...


class LocalDiskStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, workspace_id: UUID, artifact_id: UUID) -> Path:
        path = (self.root / str(workspace_id) / str(artifact_id)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Artifact path escapes storage root")
        return path

    async def put(self, workspace_id: UUID, artifact_id: UUID, data: bytes) -> None:
        path = self._path(workspace_id, artifact_id)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                file.write(data)

        await run_in_threadpool(write)

    async def read(self, workspace_id: UUID, artifact_id: UUID) -> bytes:
        return await run_in_threadpool(self._path(workspace_id, artifact_id).read_bytes)

    async def remove(self, workspace_id: UUID, artifact_id: UUID) -> None:
        await run_in_threadpool(self._path(workspace_id, artifact_id).unlink, missing_ok=True)

    async def remove_workspace(self, workspace_id: UUID) -> None:
        path = self.root / str(workspace_id)
        if path.resolve() != path:
            raise ValueError("Workspace path is redirected")
        try:
            await run_in_threadpool(rmtree, path)
        except FileNotFoundError:
            if path.exists():
                raise


def create_storage(settings: Settings) -> StorageProvider:
    if settings.storage_backend != "local":
        raise ValueError("Only STORAGE_BACKEND=local is available in this scaffold")
    return LocalDiskStorage(PROJECT_ROOT / settings.storage_root)
