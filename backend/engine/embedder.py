"""rubert-tiny2 INT8 sentence embeddings on ONNX Runtime (CPU, one thread) — no torch, no network.

* Lazy: nothing heavy is imported until the first embed(); one InferenceSession per process (thread-safe init).
* One text per inference (see embed(): dynamic INT8 scales depend on the whole input tensor).
* SessionOptions: intra_op_num_threads = inter_op_num_threads = 1 (1 vCPU), the CPU memory arena OFF (RSS stays
  flat after a large batch instead of keeping the peak), full graph optimisation.
* Tokens: engine/wordpiece.py (checked token-for-token against the official tokenizer), ≤ 256 per text.
* Pooling: «cls» — the model's own pooling (1_Pooling/config.json of rubert-tiny2: pooling_mode_cls_token); «mean»
  (attention-masked mean) is available for experiments. Always L2-normalised: a dot product is the cosine.
* LRU cache of single-text embeddings (queries repeat: «what to do next», standard demands), 4096 entries ≈ 5 MB.
* Single-Flight for async callers: aembed() of the same text while it is being computed awaits the SAME future.
* Model files: $RUBERT_DIR, else backend/models/rubert-tiny2-int8 (development), else
  /opt/khalen-k/data/models/rubert-tiny2-int8 (the server: outside backend/, it survives deploys).
Texts must already be anonymised (scrub_pii) — nothing is logged or stored here."""

import asyncio
import os
import threading
from collections import OrderedDict

from engine.wordpiece import WordPiece

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")   # Zero-Knowledge: before onnxruntime is (lazily) imported

MODEL_NAME = "local-rubert-tiny2-int8"
DIM = 312
MAX_TOKENS = 256
CACHE_SIZE = 4096
_HERE = os.path.dirname(os.path.abspath(__file__))
CANDIDATES = [os.environ.get("RUBERT_DIR", ""),
              os.path.join(os.path.dirname(_HERE), "models", "rubert-tiny2-int8"),
              "/opt/khalen-k/data/models/rubert-tiny2-int8"]


def model_dir() -> str | None:
    for d in CANDIDATES:
        if d and os.path.isfile(os.path.join(d, "model.onnx")) and os.path.isfile(os.path.join(d, "vocab.txt")):
            return d
    return None


class Embedder:
    def __init__(self, path: str, pooling: str = "cls"):
        import numpy as np
        import onnxruntime as ort
        try:                                    # Zero-Knowledge: no ONNX Runtime telemetry events from the server
            ort.disable_telemetry_events()
        except AttributeError:
            pass
        self.np = np
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        so.enable_cpu_mem_arena = False
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(os.path.join(path, "model.onnx"), so, providers=["CPUExecutionProvider"])
        self.wp = WordPiece(os.path.join(path, "vocab.txt"))
        self.pooling = pooling
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()        # one inference at a time: 1 vCPU, predictable memory

    def _infer(self, texts: list[str]):
        np = self.np
        seqs = [self.wp.encode(t, MAX_TOKENS) for t in texts]
        width = max(len(s) for s in seqs)
        ids = np.zeros((len(seqs), width), dtype=np.int64)
        mask = np.zeros_like(ids)
        for i, s in enumerate(seqs):
            ids[i, :len(s)] = s
            mask[i, :len(s)] = 1
        with self._run_lock:
            hidden = self.sess.run(None, {"input_ids": ids, "attention_mask": mask})[0]
        if self.pooling == "mean":
            m = mask[..., None].astype(np.float32)
            vec = (hidden * m).sum(1) / np.maximum(m.sum(1), 1.0)
        else:
            vec = hidden[:, 0, :]
        return (vec / np.maximum(np.linalg.norm(vec, axis=1, keepdims=True), 1e-12)).astype(np.float32)

    def embed(self, texts: list[str], batch: int = 1):
        """[n, 312] L2-normalised float32, through the LRU cache. batch = 1 by default: the model is DYNAMICALLY
        quantized (activation scales are computed per input tensor), so a text batched with others gets a slightly
        different vector (≈1e-2); one text per run makes a vector depend on the text alone (deterministic, cacheable)."""
        np = self.np
        out = [None] * len(texts)
        todo = []
        with self._lock:
            for i, t in enumerate(texts):
                v = self._cache.get(t)
                if v is not None:
                    self._cache.move_to_end(t)
                    out[i] = v
                else:
                    todo.append(i)
        todo.sort(key=lambda i: len(texts[i]))           # less padding per batch
        for k in range(0, len(todo), batch):
            part = todo[k:k + batch]
            vecs = self._infer([texts[i] for i in part])
            with self._lock:
                for i, v in zip(part, vecs):
                    out[i] = v
                    self._cache[texts[i]] = v
                    if len(self._cache) > CACHE_SIZE:
                        self._cache.popitem(last=False)
        return np.stack(out) if out else np.zeros((0, DIM), dtype=np.float32)


_inst: Embedder | None = None
_inst_lock = threading.Lock()
_flight: dict = {}                    # text -> asyncio.Future (Single-Flight)


def available() -> bool:
    if model_dir() is None:
        return False
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


def get() -> Embedder:
    global _inst
    if _inst is None:
        with _inst_lock:
            if _inst is None:
                path = model_dir()
                if path is None:
                    raise RuntimeError("rubert-tiny2 model files not found")
                _inst = Embedder(path)
    return _inst


def embed(texts: list[str]):
    return get().embed(list(texts))


def cosine_matrix(a, b):
    return a @ b.T


async def aembed(text: str):
    """One text from async code: computed in a worker thread; concurrent calls for the same text share one future."""
    fut = _flight.get(text)
    if fut is not None:
        return await fut
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _flight[text] = fut
    try:
        vec = (await asyncio.to_thread(embed, [text]))[0]
        fut.set_result(vec)
        return vec
    except BaseException as e:
        fut.set_exception(e)
        fut.exception()                       # retrieved: no «exception was never retrieved» warning
        raise
    finally:
        _flight.pop(text, None)


def warm() -> None:
    embed(["прогрев модели"])
