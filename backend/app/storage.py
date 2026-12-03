import hashlib
import io
import json
import math
import os
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path

from PIL import Image, ImageOps

from .config import DATA, DISK_RESERVE, MAX_OUTPUT_PIXELS, MAX_PIXELS, MAX_UPLOAD
from .db import Asset, identifier

Image.MAX_IMAGE_PIXELS = max(MAX_PIXELS, MAX_OUTPUT_PIXELS)
MAX_VIDEO_BYTES = 150 * 1024 * 1024


def location(asset, variant="original"):
    extension = asset.extension if variant == "original" else "png" if variant == "working" else "webp"
    return DATA / "assets" / asset.id / f"{variant}.{extension}"


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def store(database, data, name, kind="original", job=None, output_key=None):
    if len(data) > (MAX_UPLOAD if kind == "original" else 150 * 1024 * 1024):
        raise ValueError("File troppo grande")
    if shutil.disk_usage(DATA).free < DISK_RESERVE + len(data) * 4:
        raise ValueError("Spazio su disco insufficiente")
    checksum = hashlib.sha256(data).hexdigest()
    if kind == "original":
        existing = database.query(Asset).filter_by(kind="original", checksum=checksum, deleted=False).first()
        if existing:
            return existing
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            pixel_limit = MAX_PIXELS if kind == "original" else MAX_OUTPUT_PIXELS
            if image.format not in {"JPEG", "PNG", "WEBP"} or image.width * image.height > pixel_limit:
                raise ValueError("Usa JPEG, PNG o WebP entro il limite di pixel")
            extension = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}[image.format]
            mime = Image.MIME[image.format]
            image.verify()
        with Image.open(io.BytesIO(data)) as source:
            image = ImageOps.exif_transpose(source)
            image = image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB")
            image.info.clear()
            asset = Asset(id=identifier(), kind=kind, name=Path(name).name[:200] or "immagine",
                          checksum=checksum, width=image.width, height=image.height, mime=mime,
                          extension=extension, job_id=job.id if job else None, output_key=output_key,
                          input_id=job.input_id if job else None, root_id=job.root_id if job else None)
            atomic_write(location(asset), data)
            working = io.BytesIO()
            image.save(working, "PNG")
            atomic_write(location(asset, "working"), working.getvalue())
            for variant, edge in (("preview", 1920), ("thumb", 480)):
                resized = image.copy()
                resized.thumbnail((edge, edge))
                output = io.BytesIO()
                resized.save(output, "WEBP", quality=83)
                atomic_write(location(asset, variant), output.getvalue())
    database.add(asset)
    database.flush()
    return asset


def store_video(database, data, name, job, output_key):
    if not data or len(data) > MAX_VIDEO_BYTES:
        raise ValueError("Video vuoto o troppo grande")
    if shutil.disk_usage(DATA).free < DISK_RESERVE + len(data) * 2:
        raise ValueError("Spazio su disco insufficiente")
    with tempfile.TemporaryDirectory(dir=DATA) as temporary:
        source = Path(temporary) / "video.mp4"
        source.write_bytes(data)
        try:
            info = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
                                   "-select_streams", "v:0", "-show_entries", "stream=width,height,codec_name:format=duration",
                                   "-of", "json", str(source)], capture_output=True, check=True, timeout=15)
            metadata = json.loads(info.stdout)
            stream = metadata["streams"][0]
            width, height = stream["width"], stream["height"]
            duration = float(metadata["format"]["duration"])
            if not (stream["codec_name"] == "h264" and 0 < width <= 4096 and 0 < height <= 4096
                    and math.isfinite(duration) and 0 < duration <= 600):
                raise ValueError("Formato MP4/H.264 non supportato")
            frame = subprocess.run(["ffmpeg", "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-threads", "1",
                                    "-i", str(source), "-map", "0:v:0", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "pipe:1"],
                                   capture_output=True, check=True, timeout=20)
            with Image.open(io.BytesIO(frame.stdout)) as image:
                posters = {}
                for variant, edge in (("preview", 1920), ("thumb", 480)):
                    resized = image.copy()
                    resized.thumbnail((edge, edge))
                    output = io.BytesIO()
                    resized.save(output, "WEBP", quality=83)
                    posters[variant] = output.getvalue()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError) as error:
            raise ValueError("Impossibile leggere il video MP4/H.264") from error
    asset = Asset(id=identifier(), kind="edit", media_type="video", duration_seconds=duration,
                  name=Path(name).stem[:195] + ".mp4", checksum=hashlib.sha256(data).hexdigest(),
                  width=width, height=height, mime="video/mp4", extension="mp4", analysis="skipped",
                  job_id=job.id, output_key=output_key, input_id=job.input_id, root_id=job.root_id)
    atomic_write(location(asset), data)
    for variant, poster in posters.items():
        atomic_write(location(asset, variant), poster)
    database.add(asset)
    database.flush()
    return asset