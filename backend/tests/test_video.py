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


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg non disponibile")
def test_extension_matches_color_and_removes_padding_at_32_fps(tmp_path):
       source = tmp_path / "source.mp4"
       segment = tmp_path / "segment.mp4"
       output = tmp_path / "extended.mp4"
       ffmpeg("-f", "lavfi", "-i", "color=c=0x688090:s=320x240:r=32:d=2", "-c:v", "libx264", str(source), timeout=30)
       ffmpeg("-f", "lavfi", "-i", "color=c=0x825c72:s=256x192:r=32", "-vf", "pad=256:256:0:32",
              "-frames:v", "193", "-c:v", "libx264", str(segment), timeout=30)
       context = tmp_path / "context.mp4"
       context.write_bytes(extension_context(source, 256, 256, 13))
       assert int(video_info(context, count=True)["nb_read_frames"]) == 13
       output.write_bytes(join_extension(source, segment.read_bytes(), 13))

       def region_rgb(path, timestamp):
              data = ffmpeg("-ss", timestamp, "-i", str(path), "-vf", "crop=32:16:112:4,scale=1:1:flags=area",
                                     "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1", timeout=15)
              assert len(data) == 3
              return data

       original = region_rgb(source, "1.9")
       before = region_rgb(output, "1.9")
       after = region_rgb(output, "2.1")
       assert max(abs(first - second) for first, second in zip(original, before)) <= 5
       assert max(abs(first - second) for first, second in zip(before, after)) <= 12
       info = video_info(output, count=True)
       assert (info["width"], info["height"], info["avg_frame_rate"], int(info["nb_read_frames"])) == (320, 240, "32/1", 224)