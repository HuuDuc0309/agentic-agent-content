import asyncio
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from contracts.enums import Orientation


class MediaProcessingError(RuntimeError):
    """Raised when ffprobe or ffmpeg fails or produces invalid media metadata."""


@dataclass(frozen=True, slots=True)
class VideoProbeResult:
    duration_s: float
    width: int
    height: int
    orientation: Orientation


def compute_orientation(width: int, height: int) -> Orientation:
    """Determine canonical clip orientation from video pixel dimensions."""
    if width <= 0 or height <= 0:
        raise MediaProcessingError(f"Video dimensions must be positive, got {width}x{height}")
    if width > height:
        return Orientation.HORIZONTAL
    if height > width:
        return Orientation.VERTICAL
    return Orientation.SQUARE


def parse_ffprobe_output(payload: dict[str, Any]) -> VideoProbeResult:
    """Validate and extract video metadata from parsed ffprobe JSON output."""
    streams = payload.get("streams")
    if not isinstance(streams, list):
        raise MediaProcessingError("ffprobe output missing 'streams' list")

    video_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
        None,
    )
    if video_stream is None:
        raise MediaProcessingError("No video stream present in media file")

    raw_width = video_stream.get("width")
    raw_height = video_stream.get("height")
    try:
        width = int(raw_width)
        height = int(raw_height)
    except (TypeError, ValueError) as exc:
        raise MediaProcessingError(
            f"Invalid video dimensions in ffprobe stream: "
            f"width={raw_width!r}, height={raw_height!r}"
        ) from exc

    orientation = compute_orientation(width, height)

    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    raw_duration = fmt.get("duration") if fmt else None
    if raw_duration is None:
        raw_duration = video_stream.get("duration")

    try:
        duration_s = float(raw_duration)
    except (TypeError, ValueError) as exc:
        raise MediaProcessingError(f"Invalid or missing video duration: {raw_duration!r}") from exc

    if not math.isfinite(duration_s) or duration_s <= 0.0:
        raise MediaProcessingError(f"Video duration must be > 0, got {duration_s!r}")

    return VideoProbeResult(
        duration_s=duration_s,
        width=width,
        height=height,
        orientation=orientation,
    )


async def _run_subprocess(cmd: list[str], tool_name: str) -> tuple[bytes, bytes]:
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    if process.returncode != 0:
        err_msg = stderr.decode("utf-8", errors="replace").strip()
        raise MediaProcessingError(
            f"{tool_name} failed with exit code {process.returncode}: {err_msg or 'unknown error'}"
        )
    return stdout, stderr


async def probe_video(local_path: Path, ffprobe_bin: str = "ffprobe") -> VideoProbeResult:
    """Run ffprobe to extract duration, resolution, and orientation."""
    cmd = [
        ffprobe_bin,
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(local_path),
    ]
    stdout, _ = await _run_subprocess(cmd, "ffprobe")
    try:
        payload = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MediaProcessingError(f"Failed to parse ffprobe JSON output: {exc}") from exc
    if not isinstance(payload, dict):
        raise MediaProcessingError("ffprobe JSON root must be an object")
    return parse_ffprobe_output(payload)


async def generate_thumbnail(
    local_path: Path,
    out_thumb_path: Path,
    duration_s: float | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> Path:
    """Extract a single JPEG thumbnail frame from the video."""
    out_thumb_path.parent.mkdir(parents=True, exist_ok=True)
    seek_s = min(1.0, duration_s / 2.0) if duration_s and duration_s > 0.0 else 0.5

    async def _extract(at_seconds: float) -> None:
        cmd = [
            ffmpeg_bin,
            "-y",
            "-ss",
            f"{at_seconds:.3f}",
            "-i",
            str(local_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(out_thumb_path),
        ]
        await _run_subprocess(cmd, "ffmpeg thumbnail")

    await _extract(seek_s)
    if (not out_thumb_path.exists() or out_thumb_path.stat().st_size == 0) and seek_s > 0.0:
        await _extract(0.0)

    if not out_thumb_path.exists() or out_thumb_path.stat().st_size == 0:
        raise MediaProcessingError(f"Thumbnail file was not created: {out_thumb_path}")
    return out_thumb_path


async def generate_proxy(
    local_path: Path,
    out_proxy_path: Path,
    ffmpeg_bin: str = "ffmpeg",
) -> Path:
    """Transcode a 480p H.264/AAC MP4 proxy with faststart atom placement."""
    out_proxy_path.parent.mkdir(parents=True, exist_ok=True)
    scale_filter = "scale=w='trunc(if(gt(iw,ih),min(854,iw),min(480,iw))/2)*2':h=-2"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(local_path),
        "-vf",
        scale_filter,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(out_proxy_path),
    ]
    await _run_subprocess(cmd, "ffmpeg proxy")
    if not out_proxy_path.exists() or out_proxy_path.stat().st_size == 0:
        raise MediaProcessingError(f"Proxy MP4 file was not created: {out_proxy_path}")
    return out_proxy_path
