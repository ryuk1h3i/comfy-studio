import json
import subprocess
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import DATA
from .storage import MAX_VIDEO_BYTES
from .workflows import EXTEND_CONTEXT, EXTEND_FPS, EXTEND_FRAMES

MP4_INPUT = ["-protocol_whitelist", "file", "-f", "mov", "-threads", "1"]
MP4_OUTPUT = ["-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
MAX_UPSCALE_BATCH_PIXELS = 250_000_000


def ffmpeg(*args, timeout):
    return subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1",
                           "-filter_complex_threads", "1", *args], capture_output=True, check=True, timeout=timeout).stdout


def video_info(path, count=False):
    command = ["ffprobe", "-v", "error", *MP4_INPUT, "-select_streams", "v:0",
               "-show_entries", "stream=width,height,avg_frame_rate,nb_frames,nb_read_frames", "-of", "json"]
    if count:
        command.append("-count_frames")
    result = subprocess.run([*command, str(path)], capture_output=True, check=True, timeout=30)
    return json.loads(result.stdout)["streams"][0]


def validate_upscale_source(path, factor):
    info = video_info(path)
    frames = info.get("nb_frames") or video_info(path, count=True).get("nb_read_frames")
    if not frames or int(frames) < 1:
        raise ValueError("Il video non contiene fotogrammi")
    width, height = (round(info[key] * factor) for key in ("width", "height"))
    if max(width, height) > 4096 or width * height * int(frames) > MAX_UPSCALE_BATCH_PIXELS:
        raise ValueError("Video troppo grande per l'upscale: riduci il fattore o usa un clip piu corto")


def fit(width, height):
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def extension_context(source, width, height):
    with TemporaryDirectory(dir=DATA) as temporary:
        context = Path(temporary) / "context.mp4"
        ffmpeg(*MP4_INPUT, "-sseof", "-2", "-i", str(source), "-map", "0:v:0", "-an", "-vf",
               f"{fit(width, height)},reverse,fps={EXTEND_FPS},trim=end_frame={EXTEND_CONTEXT},reverse",
               *MP4_OUTPUT, str(context), timeout=30)
        if int(video_info(context, count=True)["nb_read_frames"]) != EXTEND_CONTEXT:
            raise ValueError("Video troppo breve per estrarre il contesto")
        return context.read_bytes()


def join_extension(source, data):
    with TemporaryDirectory(dir=DATA) as temporary:
        segment = Path(temporary) / "segment.mp4"
        output = Path(temporary) / "extended.mp4"
        segment.write_bytes(data)
        if int(video_info(segment, count=True)["nb_read_frames"]) < EXTEND_CONTEXT + EXTEND_FRAMES:
            raise ValueError("ComfyUI ha restituito una continuazione troppo breve")
        info = video_info(source)
        width, height = (info[key] + info[key] % 2 for key in ("width", "height"))
        fps = min(Fraction(info["avg_frame_rate"]), Fraction(60))
        filters = (f"[0:v:0]{fit(width, height)},fps={fps},setpts=PTS-STARTPTS[original];"
                   f"[1:v:0]trim=start_frame={EXTEND_CONTEXT}:end_frame={EXTEND_CONTEXT + EXTEND_FRAMES},"
                   f"setpts=N/({EXTEND_FPS}*TB),{fit(width, height)},fps={fps}[extension];"
                   "[original][extension]concat=n=2:v=1:a=0[video]")
        ffmpeg(*MP4_INPUT, "-i", str(source), *MP4_INPUT, "-i", str(segment), "-filter_complex", filters,
               "-map", "[video]", "-map", "0:a:0?", "-af", "apad", "-c:a", "aac", "-shortest",
               *MP4_OUTPUT, "-fs", str(MAX_VIDEO_BYTES + 1), str(output), timeout=300)
        if output.stat().st_size >= MAX_VIDEO_BYTES:
            raise ValueError("Video esteso troppo grande")
        return output.read_bytes()