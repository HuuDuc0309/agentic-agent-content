import asyncio
from pathlib import Path
from typing import BinaryIO

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from contracts.enums import ErrorCode
from contracts.errors import ErrorDetail
from fastapi import Request

from footage_service.config import Settings
from footage_service.errors import AppError


def build_s3_uri(bucket: str, key: str) -> str:
    return f"s3://{bucket}/{key.lstrip('/')}"


def parse_s3_uri(uri: str) -> tuple[str, str]:
    if not uri.startswith("s3://"):
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message=f"Invalid S3 URI: {uri}",
            details=[ErrorDetail(field="s3_uris", reason="INVALID_S3_URI", extra={"uri": uri})],
        )
    rest = uri[len("s3://") :]
    if "/" not in rest:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message=f"Invalid S3 URI (missing key): {uri}",
            details=[ErrorDetail(field="s3_uris", reason="INVALID_S3_URI", extra={"uri": uri})],
        )
    bucket, key = rest.split("/", 1)
    key = key.lstrip("/")
    if not bucket or not key:
        raise AppError(
            code=ErrorCode.VALIDATION_ERROR,
            status_code=422,
            message=f"Invalid S3 URI (empty bucket or key): {uri}",
            details=[ErrorDetail(field="s3_uris", reason="INVALID_S3_URI", extra={"uri": uri})],
        )
    return bucket, key


def extract_file_extension(filename: str | None) -> str:
    if not filename:
        return "mp4"
    ext = Path(filename).suffix.lstrip(".").lower()
    if not ext or not ext.isalnum() or len(ext) > 10:
        return "mp4"
    return ext


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        client_config = Config(signature_version="s3v4", s3={"addressing_style": "path"})
        self._internal_client = boto3.client(
            "s3",
            endpoint_url=settings.minio_endpoint,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name=settings.minio_region,
            config=client_config,
        )
        self._public_client = boto3.client(
            "s3",
            endpoint_url=settings.minio_public_endpoint,
            aws_access_key_id=settings.minio_access_key,
            aws_secret_access_key=settings.minio_secret_key,
            region_name=settings.minio_region,
            config=client_config,
        )

    async def upload_raw(
        self, key: str, file_obj: BinaryIO, content_type: str | None = None
    ) -> None:
        extra_args = {"ContentType": content_type} if content_type else None

        def _upload() -> None:
            file_obj.seek(0)
            if extra_args:
                self._internal_client.upload_fileobj(
                    file_obj, self.settings.minio_bucket_raw, key, ExtraArgs=extra_args
                )
            else:
                self._internal_client.upload_fileobj(
                    file_obj, self.settings.minio_bucket_raw, key
                )

        try:
            await asyncio.to_thread(_upload)
        except (BotoCoreError, ClientError, OSError) as exc:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"MinIO upload failed: {exc}",
            ) from exc

    async def delete_object(self, bucket: str, key: str) -> None:
        def _delete() -> None:
            self._internal_client.delete_object(Bucket=bucket, Key=key)

        try:
            await asyncio.to_thread(_delete)
        except (BotoCoreError, ClientError):
            pass

    async def object_exists(self, bucket: str, key: str) -> bool:
        def _head() -> bool:
            self._internal_client.head_object(Bucket=bucket, Key=key)
            return True

        try:
            return await asyncio.to_thread(_head)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"MinIO head_object failed: {exc}",
            ) from exc
        except BotoCoreError as exc:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"MinIO connection failed: {exc}",
            ) from exc

    def presign_get(self, bucket: str, key: str, expires_in: int | None = None) -> str:
        ttl = expires_in if expires_in is not None else self.settings.presign_expiry_seconds
        try:
            return self._public_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": bucket, "Key": key.lstrip("/")},
                ExpiresIn=ttl,
            )
        except (BotoCoreError, ClientError) as exc:
            raise AppError(
                code=ErrorCode.UPSTREAM_UNAVAILABLE,
                status_code=503,
                message=f"Failed to generate presigned URL: {exc}",
            ) from exc

    def presign_uri(self, s3_uri: str, expires_in: int | None = None) -> str:
        bucket, key = parse_s3_uri(s3_uri)
        return self.presign_get(bucket, key, expires_in=expires_in)

    def presign_item_urls(
        self, proxy_key: str | None, thumbnail_key: str | None
    ) -> tuple[str | None, str | None]:
        proxy_url = (
            self.presign_get(self.settings.minio_bucket_proxy, proxy_key) if proxy_key else None
        )
        thumbnail_url = (
            self.presign_get(self.settings.minio_bucket_thumb, thumbnail_key)
            if thumbnail_key
            else None
        )
        return proxy_url, thumbnail_url


def get_s3(request: Request) -> S3Storage:
    return request.app.state.s3
