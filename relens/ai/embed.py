"""Sentence embeddings with ONNX Runtime: multilingual-e5-small, int8, CPU only.

About 118 MB on disk and no PyTorch in the serving image. The Hugging Face revision is
pinned, so the same text always maps to the same vector space.
"""
import numpy as np

MODEL_REPO = "intfloat/multilingual-e5-small"
MODEL_REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
MODEL_FILE = "onnx/model_qint8_avx512_vnni.onnx"
DIMENSION = 384


class Embedder:
    """E5 models need a 'query: ' or 'passage: ' prefix; the two methods add it."""
    name = f"{MODEL_REPO}@{MODEL_REVISION[:12]}/int8"

    def __init__(self, threads=4, max_tokens=256):
        import onnxruntime
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer
        path = hf_hub_download(MODEL_REPO, MODEL_FILE, revision=MODEL_REVISION)
        self.tokenizer = Tokenizer.from_file(hf_hub_download(MODEL_REPO, "tokenizer.json", revision=MODEL_REVISION))
        self.tokenizer.enable_truncation(max_tokens)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        self.session = onnxruntime.InferenceSession(path, options, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def _encode(self, texts, batch_size=32):
        vectors = np.zeros((len(texts), DIMENSION), dtype=np.float32)
        # Similar lengths together keep padding, and therefore CPU time, low.
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        for start in range(0, len(order), batch_size):
            index = order[start:start + batch_size]
            encoded = self.tokenizer.encode_batch([texts[i] for i in index])
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            hidden = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            pooled = (hidden * mask[..., None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
            vectors[index] = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
        return vectors

    def queries(self, texts):
        return self._encode(["query: " + t for t in texts])

    def passages(self, texts):
        return self._encode(["passage: " + t for t in texts])
