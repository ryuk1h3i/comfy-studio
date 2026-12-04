import json
import subprocess
from fractions import Fraction
from pathlib import Path
from statistics import mean, pstdev
from tempfile import TemporaryDirectory

from .config import DATA
from .storage import MAX_VIDEO_BYTES
from .workflows import EXTEND_CONTEXT, EXTEND_FPS, EXTEND_FRAMES

MP4_INPUT = ["-protocol_whitelist", "file", "-f", "mov", "-threads", "1"]
MP4_OUTPUT = ["-c:v", "libx264", "-threads", "2", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
MAX_UPSCALE_BATCH_PIXELS = 250_000_000
COLOR_OUTPUT = "out_color_matrix=bt709:out_range=tv"
COLOR_TAGS = ["-colorspace", "bt709", "-color_range", "tv"]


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
    return (f"scale={width}:{height}:flags=lanczos:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")


def tail_filter(context_frames):
    return f"reverse,fps={EXTEND_FPS},trim=end_frame={context_frames},reverse"


def extension_context(source, width, height, context_frames=EXTEND_CONTEXT):
    with TemporaryDirectory(dir=DATA) as temporary:
        context = Path(temporary) / "context.mp4"
        ffmpeg(*MP4_INPUT, "-sseof", "-2", "-i", str(source), "-map", "0:v:0", "-an", "-vf",
                   f"{tail_filter(context_frames)},scale=iw:ih:{COLOR_OUTPUT},{fit(width, height)}",
                   *MP4_OUTPUT, *COLOR_TAGS, str(context), timeout=30)
        if int(video_info(context, count=True)["nb_read_frames"]) != context_frames:
            raise ValueError("Video troppo breve per estrarre il contesto")
        return context.read_bytes()


def color_sample(path, filters, context_frames, tail=False):
    seek = ("-sseof", "-2") if tail else ()
    data = ffmpeg(*MP4_INPUT, *seek, "-i", str(path), "-map", "0:v:0", "-an", "-vf",
                  f"{filters},scale=64:64:{COLOR_OUTPUT},format=yuv444p",
                  "-frames:v", str(context_frames), "-f", "rawvideo", "pipe:1", timeout=30)
    plane = 64 * 64
    stride = 3 * plane
    return [b"".join(data[start + offset:start + offset + plane] for start in range(0, len(data), stride))
            for offset in range(0, stride, plane)]


def extension_color_filter(source, segment, width, height, segment_fps, context_frames):
    reference = color_sample(source, f"{tail_filter(context_frames)},scale=iw:ih:{COLOR_OUTPUT},{fit(width, height)}", context_frames, tail=True)
    generated = color_sample(segment, f"fps={EXTEND_FPS}:round=up" if segment_fps != EXTEND_FPS else "null", context_frames)
    if not all(reference + generated):
        return "null"
    expressions = []
    for channel, target, sample, limit in zip("yuv", reference, generated, (48, 32, 32)):
        center = mean(sample)
        gain = min(1.25, max(0.8, pstdev(target) / max(pstdev(sample), 1))) if channel == "y" else 1
        offset = min(limit, max(-limit, mean(target) - center))
        expressions.append(f"{channel}='clip((val-{center:.4f})*{gain:.4f}+{center + offset:.4f},16,{235 if channel == 'y' else 240})'")
    return "lutyuv=" + ":".join(expressions)


def join_extension(source, data, context_frames=EXTEND_CONTEXT):
    with TemporaryDirectory(dir=DATA) as temporary:
        segment = Path(temporary) / "segment.mp4"
        output = Path(temporary) / "extended.mp4"
        segment.write_bytes(data)
        generated = video_info(segment, count=True)
        segment_fps = Fraction(generated["avg_frame_rate"])
        if segment_fps not in (EXTEND_FPS, 2 * EXTEND_FPS):
            raise ValueError("FPS della continuazione non supportati")
        multiplier = int(segment_fps / EXTEND_FPS)
        start, end = context_frames * multiplier, (context_frames + EXTEND_FRAMES) * multiplier
        if int(generated["nb_read_frames"]) < end:
            raise ValueError("ComfyUI ha restituito una continuazione troppo breve")
        info = video_info(source)
        width, height = (info[key] + info[key] % 2 for key in ("width", "height"))
        fps = min(Fraction(info["avg_frame_rate"]), Fraction(60))
        generated_width, generated_height = generated["width"], generated["height"]
        color_filter = extension_color_filter(source, segment, generated_width, generated_height, segment_fps, context_frames)
        scale = min(generated_width / info["width"], generated_height / info["height"])
        crop_width, crop_height = (max(2, int(info[key] * scale + 1e-6) // 2 * 2) for key in ("width", "height"))
        normalize = f"scale=iw:ih:{COLOR_OUTPUT},format=yuv444p"
        filters = (f"[0:v:0]scale=iw:ih:{COLOR_OUTPUT},{fit(width, height)},format=yuv420p,fps={fps},setpts=PTS-STARTPTS[original];"
               f"[1:v:0]trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS,"
               f"{normalize},{color_filter},crop={crop_width}:{crop_height},scale={width}:{height}:flags=lanczos,"
               f"setsar=1,format=yuv420p,fps={fps}[extension];"
                   "[original][extension]concat=n=2:v=1:a=0[video]")
        ffmpeg(*MP4_INPUT, "-i", str(source), *MP4_INPUT, "-i", str(segment), "-filter_complex", filters,
               "-map", "[video]", "-map", "0:a:0?", "-af", "apad", "-c:a", "aac", "-shortest",
               *MP4_OUTPUT, *COLOR_TAGS, "-fs", str(MAX_VIDEO_BYTES + 1), str(output), timeout=300)
        if output.stat().st_size >= MAX_VIDEO_BYTES:
            raise ValueError("Video esteso troppo grande")
        return output.read_bytes()