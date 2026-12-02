import asyncio
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config as BotoConfig


def parse_s3_location(key_or_uri: str, default_bucket: str) -> tuple[str, str]:
    """Resolve a canonical key or s3://bucket/key URI into (bucket, key)."""
    if key_or_uri.startswith("s3://"):
        without_scheme = key_or_uri[len("s3://") :]
        bucket, _, key = without_scheme.partition("/")
        if not bucket or not key:
            raise ValueError(f"Invalid S3 URI: {key_or_uri!r}")
        return bucket, key
    clean_key = key_or_uri.lstrip("/")
    if not clean_key:
        raise ValueError("S3 object key must not be empty")
    return default_bucket, clean_key


class S3Storage:
    """Async wrapper around boto3 S3 client for MinIO object transfers."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        region_name: str = "us-east-1",
        client: Any | None = None,
    ) -> None:
        self._client = client or boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region_name,
            config=BotoConfig(signature_version="s3v4"),
        )

    async def download_file(self, bucket: str, key: str, dest_path: Path) -> Path:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(self._client.download_file, bucket, key, str(dest_path))
        return dest_path

    async def upload_file(
        self,
        src_path: Path,
        bucket: str,
        key: str,
        content_type: str | None = None,
    ) -> str:
        extra_args = {"ContentType": content_type} if content_type else None
        if extra_args is not None:
            await asyncio.to_thread(
                self._client.upload_file,
                str(src_path),
                bucket,
                key,
                ExtraArgs=extra_args,
            )
        else:
            await asyncio.to_thread(
                self._client.upload_file,
                str(src_path),
                bucket,
                key,
            )
        return f"s3://{bucket}/{key}"
