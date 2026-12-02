import asyncio
import json
import shutil
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from contracts.enums import Orientation

from media_worker.ffmpeg import (
    MediaProcessingError,
    compute_orientation,
    generate_proxy,
    generate_thumbnail,
    parse_ffprobe_output,
    probe_video,
)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


class TestOrientation:
    @pytest.mark.parametrize(
        ("width", "height", "expected"),
        [
            (1920, 1080, Orientation.HORIZONTAL),
            (1080, 1920, Orientation.VERTICAL),
            (1080, 1080, Orientation.SQUARE),
            (1, 2, Orientation.VERTICAL),
            (2, 1, Orientation.HORIZONTAL),
        ],
    )
    def test_compute_orientation(self, width: int, height: int, expected: Orientation) -> None:
        assert compute_orientation(width, height) is expected

    @pytest.mark.parametrize(("width", "height"), [(0, 1080), (1920, 0), (-1, 100)])
    def test_compute_orientation_rejects_non_positive(self, width: int, height: int) -> None:
        with pytest.raises(MediaProcessingError):
            compute_orientation(width, height)


class TestParseFFprobeOutput:
    def test_parses_valid_format_duration(self) -> None:
        payload = {
            "streams": [
                {"index": 0, "codec_type": "audio", "sample_rate": "48000"},
                {"index": 1, "codec_type": "video", "width": 1080, "height": 1920},
            ],
            "format": {"duration": "12.345"},
        }
        result = parse_ffprobe_output(payload)
        assert result.width == 1080
        assert result.height == 1920
        assert result.duration_s == pytest.approx(12.345)
        assert result.orientation is Orientation.VERTICAL

    def test_falls_back_to_stream_duration(self) -> None:
        payload = {
            "streams": [
                {
                    "index": 0,
                    "codec_type": "video",
                    "width": 1280,
                    "height": 720,
                    "duration": "4.5",
                }
            ],
            "format": {},
        }
        result = parse_ffprobe_output(payload)
        assert result.duration_s == pytest.approx(4.5)
        assert result.orientation is Orientation.HORIZONTAL

    def test_rejects_missing_video_stream(self) -> None:
        payload = {
            "streams": [{"index": 0, "codec_type": "audio"}],
            "format": {"duration": "5.0"},
        }
        with pytest.raises(MediaProcessingError, match="No video stream"):
            parse_ffprobe_output(payload)

    @pytest.mark.parametrize("bad_duration", [None, "0", "-1.5", "nan", "inf", "N/A"])
    def test_rejects_invalid_duration(self, bad_duration: str | None) -> None:
        payload = {
            "streams": [{"index": 0, "codec_type": "video", "width": 640, "height": 640}],
            "format": {"duration": bad_duration} if bad_duration is not None else {},
        }
        with pytest.raises(MediaProcessingError):
            parse_ffprobe_output(payload)

    def test_rejects_missing_dimensions(self) -> None:
        payload = {
            "streams": [{"index": 0, "codec_type": "video"}],
            "format": {"duration": "3.0"},
        }
        with pytest.raises(MediaProcessingError, match="dimensions"):
            parse_ffprobe_output(payload)


class TestProbeSubprocessErrors:
    async def test_probe_video_nonzero_exit_raises(self, tmp_path: Path) -> None:
        fake_proc = AsyncMock()
        fake_proc.returncode = 1
        fake_proc.communicate.return_value = (b"", b"Invalid data found when processing input")

        with patch("media_worker.ffmpeg.asyncio.create_subprocess_exec", return_value=fake_proc):
            with pytest.raises(MediaProcessingError, match="ffprobe failed"):
                await probe_video(tmp_path / "broken.mp4")

    async def test_probe_video_invalid_json_raises(self, tmp_path: Path) -> None:
        fake_proc = AsyncMock()
        fake_proc.returncode = 0
        fake_proc.communicate.return_value = (b"not-json", b"")

        with patch("media_worker.ffmpeg.asyncio.create_subprocess_exec", return_value=fake_proc):
            with pytest.raises(MediaProcessingError, match="parse ffprobe JSON"):
                await probe_video(tmp_path / "weird.mp4")

    async def test_probe_video_parses_mock_stdout(self, tmp_path: Path) -> None:
        sample = {
            "streams": [{"codec_type": "video", "width": 720, "height": 720}],
            "format": {"duration": "2.5"},
        }
        fake_proc = AsyncMock()
        fake_proc.returncode = 0
        fake_proc.communicate.return_value = (json.dumps(sample).encode("utf-8"), b"")

        with patch("media_worker.ffmpeg.asyncio.create_subprocess_exec", return_value=fake_proc):
            result = await probe_video(tmp_path / "square.mp4")
        assert result.orientation is Orientation.SQUARE
        assert result.duration_s == pytest.approx(2.5)


async def _make_synthetic_clip(
    dest: Path, width: int, height: int, duration_s: float = 1.2
) -> Path:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration_s}:size={width}x{height}:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_s}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(dest),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode("utf-8", errors="replace")
    return dest


@pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not installed in environment")
class TestFFmpegIntegration:
    async def test_probe_thumb_and_proxy_horizontal(self, tmp_path: Path) -> None:
        raw_path = await _make_synthetic_clip(tmp_path / "raw_horiz.mp4", 1280, 720, 1.2)
        probe = await probe_video(raw_path)

        assert probe.width == 1280
        assert probe.height == 720
        assert probe.orientation is Orientation.HORIZONTAL
        assert probe.duration_s > 0.5

        thumb_path = await generate_thumbnail(
            raw_path, tmp_path / "thumb.jpg", duration_s=probe.duration_s
        )
        assert thumb_path.exists()
        assert thumb_path.stat().st_size > 0

        proxy_path = await generate_proxy(raw_path, tmp_path / "proxy.mp4")
        assert proxy_path.exists()
        assert proxy_path.stat().st_size > 0

        proxy_probe = await probe_video(proxy_path)
        assert proxy_probe.width == 854
        assert proxy_probe.height == 480
        assert proxy_probe.orientation is Orientation.HORIZONTAL

    async def test_probe_and_proxy_vertical(self, tmp_path: Path) -> None:
        raw_path = await _make_synthetic_clip(tmp_path / "raw_vert.mp4", 720, 1280, 1.0)
        probe = await probe_video(raw_path)
        assert probe.orientation is Orientation.VERTICAL

        proxy_path = await generate_proxy(raw_path, tmp_path / "proxy_vert.mp4")
        proxy_probe = await probe_video(proxy_path)
        assert proxy_probe.width == 480
        assert proxy_probe.height == 854
        assert proxy_probe.orientation is Orientation.VERTICAL
