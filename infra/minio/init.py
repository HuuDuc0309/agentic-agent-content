"""Idempotent MinIO bootstrap script for MVP 1.

1. Waits for MinIO S3 API readiness.
2. Creates canonical buckets: footage-raw, footage-proxy, footage-thumb, exports.
3. Generates a valid 3-second vertical MP4 (720x1280, silent stereo AAC audio)
   and uploads it to MOCK_AI_ASSET_URI (default: s3://footage-proxy/mock/placeholder.mp4).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


def env(key: str, default: str) -> str:
    return os.environ.get(key, default).strip() or default


def parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc or not parsed.path.lstrip("/"):
        raise ValueError(f"Invalid S3 URI: {uri!r}. Expected s3://<bucket>/<key>")
    return parsed.netloc, parsed.path.lstrip("/")


def wait_for_minio(client: BaseClient, timeout_s: int = 60) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            client.list_buckets()
            print("[minio-init] MinIO S3 endpoint is reachable.", flush=True)
            return
        except (BotoCoreError, ClientError, OSError) as exc:
            last_err = exc
            time.sleep(2)
    raise RuntimeError(f"MinIO did not become ready within {timeout_s}s: {last_err}")


def ensure_bucket(client: BaseClient, bucket: str) -> None:
    try:
        client.head_bucket(Bucket=bucket)
        print(f"[minio-init] Bucket already exists: {bucket}", flush=True)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchBucket", "NotFound"):
            client.create_bucket(Bucket=bucket)
            print(f"[minio-init] Created bucket: {bucket}", flush=True)
        else:
            raise


def object_exists(client: BaseClient, bucket: str, key: str) -> bool:
    try:
        resp = client.head_object(Bucket=bucket, Key=key)
        return int(resp.get("ContentLength", 0)) > 0
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def generate_placeholder_mp4(output_path: str) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=720x1280:rate=30:duration=3",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-t",
        "3",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        output_path,
    ]
    print(f"[minio-init] Generating 3s 720x1280 placeholder MP4 at {output_path}...", flush=True)
    subprocess.run(cmd, check=True)


def main() -> int:
    endpoint = env("MINIO_ENDPOINT", "http://minio:9000")
    access_key = env("MINIO_ACCESS_KEY", "minioadmin")
    secret_key = env("MINIO_SECRET_KEY", "minioadmin")
    region = env("MINIO_REGION", "us-east-1")

    buckets = [
        env("MINIO_BUCKET_RAW", "footage-raw"),
        env("MINIO_BUCKET_PROXY", "footage-proxy"),
        env("MINIO_BUCKET_THUMB", "footage-thumb"),
        env("MINIO_BUCKET_EXPORTS", "exports"),
    ]
    mock_uri = env("MOCK_AI_ASSET_URI", "s3://footage-proxy/mock/placeholder.mp4")
    mock_bucket, mock_key = parse_s3_uri(mock_uri)
    if mock_bucket not in buckets:
        buckets.append(mock_bucket)

    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )

    wait_for_minio(client)

    for bucket in buckets:
        ensure_bucket(client, bucket)

    if object_exists(client, mock_bucket, mock_key):
        print(f"[minio-init] Mock asset already exists: {mock_uri}", flush=True)
    else:
        with tempfile.TemporaryDirectory(prefix="minio-init-") as tmpdir:
            mp4_path = os.path.join(tmpdir, "placeholder.mp4")
            generate_placeholder_mp4(mp4_path)
            client.upload_file(
                mp4_path,
                mock_bucket,
                mock_key,
                ExtraArgs={"ContentType": "video/mp4"},
            )
            size_bytes = os.path.getsize(mp4_path)
            print(
                f"[minio-init] Uploaded mock placeholder ({size_bytes} bytes) to {mock_uri}",
                flush=True,
            )

    print("[minio-init] MinIO initialization complete.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
