from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from threading import Lock

from PIL import Image

from app.core.screenshots import MissingVideoError, black_border_crop, capture_occurrence


def preview_data_url(image):
    image.thumbnail((1280, 720), Image.Resampling.LANCZOS)
    with BytesIO() as output:
        image.save(output, format="PNG")
        return "data:image/png;base64," + b64encode(output.getvalue()).decode("ascii")


class ScreenshotPreview:
    def __init__(self, paths):
        self._paths = paths
        self._lock = Lock()
        self._key = None
        self._frames = ()
        self._variants = {}

    def candidates(self, occurrence, crop):
        video = self._paths.program_dir / occurrence["path"]
        with self._lock:
            if not video.is_file():
                raise MissingVideoError(video)
            version = video.stat()
            key = (video, version.st_size, version.st_mtime_ns, occurrence["start"], occurrence["end"],
                   occurrence.get("source_type"), occurrence.get("ass_track"))
            if ass_path := occurrence.get("ass_path"):
                sidecar = self._paths.program_dir / ass_path
                if not sidecar.is_file():
                    raise ValueError(f"找不到外挂 ASS：{sidecar}。请恢复该文件后重试。")
                subtitle = sidecar.stat()
                key += (sidecar, subtitle.st_size, subtitle.st_mtime_ns)
            if self._key != key:
                with capture_occurrence(self._paths, occurrence) as frames:
                    self._frames = tuple((timestamp, frame.read_bytes()) for timestamp, frame in frames)
                self._key = key
                self._variants.clear()
            if crop not in self._variants:
                self._variants[crop] = [
                    {"time": timestamp, **self._image(payload, crop), "frame_sha256": sha256(payload).hexdigest()} for timestamp, payload in self._frames
                ]
            return self._variants[crop]

    @staticmethod
    def _image(payload, crop):
        with Image.open(BytesIO(payload)) as source:
            preview = source.crop(black_border_crop(source)) if crop else source
            return {"size": preview.size, "image": preview_data_url(preview)}
