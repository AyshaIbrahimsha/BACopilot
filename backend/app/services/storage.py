"""Binary storage for uploaded source documents. Azure Blob in cloud environments, local disk for dev/test."""

import shutil
from functools import lru_cache
from pathlib import Path
from typing import Protocol

import anyio

from app.core.config import get_settings


class BlobStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> str: ...
    async def get(self, uri: str) -> bytes: ...
    async def delete(self, uri: str) -> None: ...
    async def delete_prefix(self, prefix: str) -> None: ...


class LocalStorage:
    def __init__(self, root: str) -> None:
        self._root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            raise ValueError("Invalid storage key")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        path = self._path(key)
        await anyio.Path(path.parent).mkdir(parents=True, exist_ok=True)
        await anyio.Path(path).write_bytes(data)
        return f"local://{key}"

    async def get(self, uri: str) -> bytes:
        return await anyio.Path(self._path(uri.removeprefix("local://"))).read_bytes()

    async def delete(self, uri: str) -> None:
        path = anyio.Path(self._path(uri.removeprefix("local://")))
        if await path.exists():
            await path.unlink()

    async def delete_prefix(self, prefix: str) -> None:
        """Remove a whole folder, e.g. '<project-id>/'. Refuses the storage root itself."""
        path = self._path(prefix.strip("/"))
        if path == self._root or not prefix.strip("/"):
            raise ValueError("Refusing to delete the storage root")
        if path.exists():
            await anyio.to_thread.run_sync(shutil.rmtree, path)


class AzureBlobStorage:
    """Uses Managed Identity (DefaultAzureCredential) - no storage keys in config."""

    def __init__(self, account_url: str, container: str) -> None:
        from azure.identity.aio import DefaultAzureCredential
        from azure.storage.blob.aio import BlobServiceClient

        self._container = container
        self._client = BlobServiceClient(account_url, credential=DefaultAzureCredential())

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        from azure.storage.blob import ContentSettings

        blob = self._client.get_blob_client(self._container, key)
        await blob.upload_blob(
            data, overwrite=False, content_settings=ContentSettings(content_type=content_type)
        )
        return f"azblob://{self._container}/{key}"

    def _split(self, uri: str) -> tuple[str, str]:
        container, _, key = uri.removeprefix("azblob://").partition("/")
        return container, key

    async def get(self, uri: str) -> bytes:
        container, key = self._split(uri)
        stream = await self._client.get_blob_client(container, key).download_blob()
        return await stream.readall()

    async def delete(self, uri: str) -> None:
        container, key = self._split(uri)
        await self._client.get_blob_client(container, key).delete_blob(delete_snapshots="include")

    async def delete_prefix(self, prefix: str) -> None:
        if not prefix.strip("/"):
            raise ValueError("Refusing to delete the whole container")
        container = self._client.get_container_client(self._container)
        async for blob in container.list_blobs(name_starts_with=prefix):
            await container.delete_blob(blob.name, delete_snapshots="include")


@lru_cache
def get_storage() -> BlobStorage:
    s = get_settings()
    if s.storage_backend == "azure":
        return AzureBlobStorage(s.azure_storage_account_url, s.azure_storage_container)
    return LocalStorage(s.local_storage_path)
