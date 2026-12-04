import json
import shutil
import subprocess

import pytest

from app.video import extension_context, ffmpeg, join_extension, validate_upscale_source, video_info


def test_upscale_guard_uses_source_frame_count_and_factor(monkeypatch):
       monkeypatch.setattr("app.video.video_info", lambda path: {"width": 480, "height": 640, "nb_frames": "160"})
       validate_upscale_source("source.mp4", 2)
       with pytest.raises(ValueError, match="riduci il fattore"):
              validate_upscale_source("source.mp4", 4)


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg non disponibile")
def test_repeated_video_extensions_add_five_seconds_and_keep_audio(tmp_path):
    source = tmp_path / "source.mp4"
    segment = tmp_path / "segment.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=256x256:r=32:d=5", "-f", "lavfi", "-i", "sine=d=5",
           "-c:v", "libx264", "-threads", "2", "-c:a", "aac", str(source), timeout=30)
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=256x256:r=16", "-frames:v", "89",
           "-c:v", "libx264", "-threads", "2", str(segment), timeout=30)
    for seconds in (10, 15, 20):
        context = tmp_path / "context.mp4"
        context.write_bytes(extension_context(source, 256, 256))
        assert int(video_info(context, count=True)["nb_read_frames"]) == 9
        output = tmp_path / f"extended-{seconds}.mp4"
        output.write_bytes(join_extension(source, segment.read_bytes()))
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration,avg_frame_rate",
                                "-of", "json", str(output)], capture_output=True, check=True, timeout=15)
        streams = {stream["codec_type"]: stream for stream in json.loads(probe.stdout)["streams"]}
        assert float(streams["video"]["duration"]) == seconds
        assert streams["video"]["avg_frame_rate"] == "32/1"
        assert float(streams["audio"]["duration"]) == pytest.approx(seconds, abs=0.05)
        source = output