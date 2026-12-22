from dataclasses import dataclass
import hashlib
import logging
from threading import Lock
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from .paths import get_paths


LOGGER = logging.getLogger(__name__)
MODEL_NAME = "multilingual-e5-small"
DIMENSIONS = 384
_INPUTS = ("input_ids", "attention_mask", "token_type_ids")
_OUTPUT = "last_hidden_state"
_BATCH_SIZE = 32


_IDENTITY_FILES = ("model.onnx", "tokenizer.json")


def model_fingerprint(folder):
    checksums = []
    for name in _IDENTITY_FILES:
        with (folder / name).open("rb") as source:
            checksums.append(hashlib.file_digest(source, "sha256").hexdigest())
    return hashlib.sha256("".join(checksums).encode("ascii")).hexdigest()


def _model_file_state(folder):
    state = []
    for name in ("revision.txt", *_IDENTITY_FILES):
        info = (folder / name).stat()
        state.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    return tuple(state)


@dataclass(frozen=True)
class E5Config:
    revision: str
    model: str = MODEL_NAME
    prefix: str = "query: "
    max_tokens: int = 512
    pooling: str = "attention_mask_mean"
    normalization: str = "l2"


class E5Encoder:
    def __init__(self, model_dir: Path):
        self.model_dir = model_dir
        self._inference_lock = Lock()
        try:
            self._file_state = _model_file_state(model_dir)
            self.fingerprint = model_fingerprint(model_dir)
            revision = (model_dir / "revision.txt").read_text(encoding="utf-8-sig").strip()
            if not revision:
                raise ValueError("revision.txt 缺少模型版本")
            self.config = E5Config(revision)
            self._tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
            pad_id = self._tokenizer.token_to_id("<pad>")
            if pad_id is None:
                raise ValueError("分词器缺少 <pad> 标记")
            self._tokenizer.enable_truncation(max_length=self.config.max_tokens)
            self._tokenizer.enable_padding(pad_id=pad_id, pad_token="<pad>")
            self._session = ort.InferenceSession(
                str(model_dir / "model.onnx"), providers=["CPUExecutionProvider"],
            )
            if {node.name for node in self._session.get_inputs()} != set(_INPUTS):
                raise ValueError("模型输入与项目的 E5 ONNX 格式不符")
            outputs = {node.name: node for node in self._session.get_outputs()}
            output = outputs[_OUTPUT]
            if len(output.shape) != 3 or output.shape[-1] != DIMENSIONS:
                raise ValueError(f"模型输出维度不符：{output.shape}")
            if not self.is_current():
                raise ValueError("模型文件在加载时发生变化。请重试。")
        except Exception as error:
            raise RuntimeError(f"无法加载本地 E5 模型 {model_dir}：{error}") from error
        LOGGER.info("已加载本地 E5 模型 %s，版本 %s", self.config.model, self.config.revision)

    def is_current(self):
        try:
            return _model_file_state(self.model_dir) == self._file_state
        except OSError:
            return False

    def encode(self, texts):
        """将查询和台词编码为同一空间中的 float32 单位向量。"""
        if isinstance(texts, str) or not isinstance(texts, (list, tuple)):
            raise ValueError("请提供由文字组成的列表或元组。")
        if not texts:
            raise ValueError("请至少提供一条文字。")
        for index, text in enumerate(texts, 1):
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"第 {index} 条文字为空或格式无效。")
        with self._inference_lock:
            batches = [
                self._encode_batch(texts[start:start + _BATCH_SIZE], start)
                for start in range(0, len(texts), _BATCH_SIZE)
            ]
        LOGGER.info("已编码 %s 条文本", len(texts))
        return np.concatenate(batches, axis=0)

    def _encode_batch(self, texts, offset):
        try:
            encoded = self._tokenizer.encode_batch([self.config.prefix + text for text in texts])
            ids = np.asarray([item.ids for item in encoded], dtype=np.int64)
            mask = np.asarray([item.attention_mask for item in encoded], dtype=np.int64)
            (hidden,) = self._session.run([_OUTPUT], {
                "input_ids": ids,
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(ids),
            })
            active = mask[..., None].astype(bool)
            pooled = np.where(active, hidden, 0).sum(axis=1) / mask.sum(
                axis=1, keepdims=True, dtype=np.float32,
            )
            norms = np.linalg.norm(pooled, axis=1, keepdims=True)
            if not np.isfinite(norms).all() or np.any(norms == 0):
                raise ValueError("模型输出包含无效向量")
            return pooled / norms
        except Exception as error:
            raise RuntimeError(
                f"E5 编码失败（{self.model_dir}，第 {offset + 1} 至 {offset + len(texts)} 条）：{error}"
            ) from error


def load_e5_encoder():
    return E5Encoder(get_paths().models_dir / MODEL_NAME)
