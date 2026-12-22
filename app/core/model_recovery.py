import hashlib
from http.client import HTTPException
import json
import logging
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


LOGGER = logging.getLogger(__name__)
MANIFEST_NAME = "model-recovery.json"
ARCHIVE_NAME = "SubtitleTool-Models.zip"
E5_DIR = "models/multilingual-e5-small"
OCR_DIR = "rapidocr_onnxruntime/models"
MODEL_FILES = (
    *(f"{E5_DIR}/{name}" for name in ("model.onnx", "tokenizer.json", "revision.txt")),
    *(f"{OCR_DIR}/{name}" for name in (
        "ch_PP-OCRv4_det_infer.onnx",
        "ch_PP-OCRv4_rec_infer.onnx",
        "ch_ppocr_mobile_v2.0_cls_infer.onnx",
    )),
)
_BLOCK_SIZE = 1 << 20


class ModelRecoveryError(RuntimeError):
    pass


def _usable_file(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except FileNotFoundError:
        return False


def missing_model_files(program_dir):
    return [name for name in MODEL_FILES if not _usable_file(program_dir / name)]


def file_sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _read_manifest(path):
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        url, size, digest = (manifest[key] for key in ("url", "size", "sha256"))
        parsed = urlsplit(url)
        web_url = parsed.scheme == "https" or (
            parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1")
        )
        if (not web_url or not parsed.hostname or type(size) is not int or size <= 0
                or len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest)):
            raise ValueError("下载地址或校验信息无效")
        return url, size, digest
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as error:
        raise ModelRecoveryError(f"无法读取模型恢复信息 {path}：{error}。请按离线说明恢复。") from error


def _download(url, size, digest, archive):
    LOGGER.info("开始下载模型恢复包 %s，预期 %s 字节", url, size)
    try:
        remaining = size
        with urlopen(url, timeout=30) as response, archive.open("wb") as output:
            while block := response.read(min(_BLOCK_SIZE, remaining + 1)):
                remaining -= len(block)
                if remaining < 0:
                    raise ModelRecoveryError("模型恢复包大小不符。请重试下载或按离线说明恢复。")
                output.write(block)
    except (OSError, HTTPException) as error:
        raise ModelRecoveryError(
            f"下载或暂存模型恢复包 {url} 失败：{error}。请检查网络和磁盘空间后重试。"
        ) from error
    if remaining or file_sha256(archive) != digest:
        raise ModelRecoveryError("模型恢复包校验失败。请重试下载或按离线说明恢复。")


def restore_missing_models(program_dir):
    missing = missing_model_files(program_dir)
    if not missing:
        return 0
    url, size, digest = _read_manifest(program_dir / MANIFEST_NAME)
    try:
        with TemporaryDirectory(prefix=".model-recovery-", dir=program_dir) as directory:
            staging = Path(directory)
            archive = staging / ARCHIVE_NAME
            _download(url, size, digest, archive)
            with ZipFile(archive) as bundle:
                for name in missing:
                    staged = staging / name
                    staged.parent.mkdir(parents=True, exist_ok=True)
                    if bundle.getinfo(name).file_size <= 0:
                        raise ModelRecoveryError("恢复包内含空模型文件，请使用与当前版本匹配的恢复包。")
                    with bundle.open(name) as source, staged.open("wb") as output:
                        copyfileobj(source, output, _BLOCK_SIZE)
            restored = 0
            for name in missing:
                target = program_dir / name
                if _usable_file(target):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_file():
                    # Replace an empty placeholder only after all archive members are staged.
                    (staging / name).replace(target)
                else:
                    (staging / name).rename(target)
                restored += 1
                LOGGER.info("已恢复模型文件 %s", target)
    except (OSError, BadZipFile, KeyError) as error:
        raise ModelRecoveryError(
            f"无法安装模型到 {program_dir}：{error}。请检查磁盘空间和目录写入权限后重试。"
        ) from error
    LOGGER.info("模型恢复完成，补回 %s 份文件", restored)
    return restored
