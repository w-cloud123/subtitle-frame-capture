import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from app.core.e5_encoder import E5Encoder, load_e5_encoder


class E5EncoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoder = load_e5_encoder()

    def test_batch_padding_preserves_single_text_embedding(self):
        fixture = Path(__file__).parent / "fixtures" / "e5_texts.json"
        texts = json.loads(fixture.read_text(encoding="utf-8"))
        batch = self.encoder.encode(texts)
        single = np.concatenate([self.encoder.encode([text]) for text in texts])
        self.assertEqual(batch.shape, (3, 384))
        self.assertEqual(batch.dtype, np.float32)
        np.testing.assert_allclose(np.linalg.norm(batch, axis=1), 1, atol=1e-6)
        np.testing.assert_allclose(batch, single, rtol=0, atol=1e-5)

    def test_long_text_is_truncated_to_model_limit(self):
        vector = self.encoder.encode(["测试文本" * 600])
        self.assertEqual(vector.shape, (1, 384))
        np.testing.assert_allclose(np.linalg.norm(vector, axis=1), 1, atol=1e-6)

    def test_invalid_input_identifies_position(self):
        with self.assertRaisesRegex(ValueError, "第 2 条"):
            self.encoder.encode(["有效文字", "  "])
        with self.assertRaisesRegex(ValueError, "列表或元组"):
            self.encoder.encode("整串文字")

    def test_missing_model_reports_directory(self):
        with TemporaryDirectory(prefix="模型 样例 ") as directory:
            model = Path(directory)
            with self.assertRaises(RuntimeError) as error:
                E5Encoder(model)
            self.assertIn(str(model), str(error.exception))
            self.assertIn("revision.txt", str(error.exception))
