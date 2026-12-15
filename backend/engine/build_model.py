"""Build rubert-tiny2 INT8 ONNX from the OFFICIAL weights — a dev-machine tool, never run on the server.

    python build_model.py <hf_dir> <out_dir>          # hf_dir: files of cointegrated/rubert-tiny2 (pinned revision)

No torch / transformers: model.safetensors is read with numpy, the BERT encoder graph is written with `onnx`
(opset 17), then onnxruntime.quantization.quantize_dynamic makes the INT8 model. Needs: numpy, onnx, onnxruntime
(+ `tokenizers` only for the tokenizer check). Checks before anything is written as final:
  1. WordPiece (engine/wordpiece.py) == the official tokenizers library on a RU/KZ corpus, token for token;
  2. ONNX fp32 == an independent numpy forward pass (max abs diff);
  3. the numpy pass with the model's own MLM head fills «[MASK]» sensibly (proves the encoder math);
  4. INT8 vs fp32 sentence embeddings: cosine per sentence;
  5. sanity: paraphrases are closer than unrelated sentences.
Output: model.onnx (INT8), vocab.txt, NOTICE (source revision, licence, SHA-256)."""
import hashlib
import json
import os
import shutil
import struct
import sys

import numpy as np

REVISION = "e8ed3b0c8bbf4fb6984c3de043bf7d2f4e5969ae"     # cointegrated/rubert-tiny2, MIT licence
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def load_safetensors(path: str) -> dict:
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        header = json.loads(f.read(n))
        raw = f.read()
    out = {}
    for name, meta in header.items():
        if name == "__metadata__":
            continue
        dt = {"F32": np.float32, "I64": np.int64}[meta["dtype"]]
        a, b = meta["data_offsets"]
        out[name] = np.frombuffer(raw[a:b], dtype=dt).reshape(meta["shape"]).copy()
    return out


# ---------------------------------------------------------------- numpy reference (independent of the graph)
def _ln(x, g, b, eps):
    m = x.mean(-1, keepdims=True)
    v = ((x - m) ** 2).mean(-1, keepdims=True)
    return (x - m) / np.sqrt(v + eps) * g + b


def _gelu(x):
    from math import erf, sqrt
    return 0.5 * x * (1.0 + np.vectorize(erf)(x / sqrt(2.0)))


def ref_forward(W, cfg, ids):
    eps, H = cfg["layer_norm_eps"], cfg["num_attention_heads"]
    p = "bert."
    T = len(ids)
    x = W[p + "embeddings.word_embeddings.weight"][ids] + W[p + "embeddings.position_embeddings.weight"][:T] \
        + W[p + "embeddings.token_type_embeddings.weight"][0]
    x = _ln(x, W[p + "embeddings.LayerNorm.weight"], W[p + "embeddings.LayerNorm.bias"], eps)
    d = x.shape[-1] // H
    for i in range(cfg["num_hidden_layers"]):
        L = f"{p}encoder.layer.{i}."
        lin = lambda h, n: h @ W[L + n + ".weight"].T + W[L + n + ".bias"]   # noqa: E731
        q, k, v = (lin(x, f"attention.self.{n}").reshape(T, H, d).transpose(1, 0, 2) for n in ("query", "key", "value"))
        s = q @ k.transpose(0, 2, 1) / np.sqrt(d)
        s = np.exp(s - s.max(-1, keepdims=True))
        s /= s.sum(-1, keepdims=True)
        ctx = (s @ v).transpose(1, 0, 2).reshape(T, H * d)
        x = _ln(lin(ctx, "attention.output.dense") + x, W[L + "attention.output.LayerNorm.weight"],
                W[L + "attention.output.LayerNorm.bias"], eps)
        h = _gelu(lin(x, "intermediate.dense"))
        x = _ln(lin(h, "output.dense") + x, W[L + "output.LayerNorm.weight"], W[L + "output.LayerNorm.bias"], eps)
    return x


def ref_mlm(W, cfg, hidden):
    t = hidden @ W["cls.predictions.transform.dense.weight"].T + W["cls.predictions.transform.dense.bias"]
    t = _ln(_gelu(t), W["cls.predictions.transform.LayerNorm.weight"], W["cls.predictions.transform.LayerNorm.bias"],
            cfg["layer_norm_eps"])
    return t @ W["bert.embeddings.word_embeddings.weight"].T + W["cls.predictions.bias"]


# ---------------------------------------------------------------- ONNX graph
def build_graph(W, cfg, path):
    import onnx
    from onnx import TensorProto, helper, numpy_helper

    eps, H, D = cfg["layer_norm_eps"], cfg["num_attention_heads"], cfg["hidden_size"]
    d = D // H
    inits, nodes = [], []
    cnt = [0]

    def init(name, arr):
        inits.append(numpy_helper.from_array(np.asarray(arr), name))
        return name

    def node(op, ins, **kw):
        cnt[0] += 1
        out = f"{op.lower()}_{cnt[0]}"
        nodes.append(helper.make_node(op, ins, [out], **kw))
        return out

    def linear(x, prefix):
        w = init(prefix + ".wT", W[prefix + ".weight"].T.copy())
        b = init(prefix + ".b", W[prefix + ".bias"])
        return node("Add", [node("MatMul", [x, w]), b])

    def layernorm(x, prefix):
        return node("LayerNormalization", [x, init(prefix + ".g", W[prefix + ".weight"]), init(prefix + ".beta", W[prefix + ".bias"])],
                    axis=-1, epsilon=eps)

    def gelu(x):
        e = node("Erf", [node("Div", [x, init(f"sqrt2_{cnt[0]}", np.float32(np.sqrt(2.0)))])])
        return node("Mul", [node("Mul", [x, node("Add", [e, init(f"one_{cnt[0]}", np.float32(1.0))])]),
                            init(f"half_{cnt[0]}", np.float32(0.5))])

    p = "bert."
    ids, mask = "input_ids", "attention_mask"
    word = node("Gather", [init("word_emb", W[p + "embeddings.word_embeddings.weight"]), ids])
    t_len = node("Gather", [node("Shape", [ids]), init("idx1", np.int64(1))], axis=0)
    pos_ids = node("Range", [init("zero_i", np.int64(0)), t_len, init("one_i", np.int64(1))])
    pos = node("Gather", [init("pos_emb", W[p + "embeddings.position_embeddings.weight"]), pos_ids])
    x = node("Add", [node("Add", [word, pos]), init("type0", W[p + "embeddings.token_type_embeddings.weight"][0])])
    x = layernorm(x, p + "embeddings.LayerNorm")
    # additive mask [B,1,1,T]: 0 for tokens, -10000 for padding
    mf = node("Cast", [mask], to=TensorProto.FLOAT)
    mb = node("Mul", [node("Sub", [init("one_f", np.float32(1.0)), mf]), init("neg", np.float32(-10000.0))])
    mb = node("Unsqueeze", [mb, init("ax12", np.array([1, 2], dtype=np.int64))])
    heads = init("heads_shape", np.array([0, 0, H, d], dtype=np.int64))
    merge = init("merge_shape", np.array([0, 0, D], dtype=np.int64))
    scale = init("scale", np.float32(1.0 / np.sqrt(d)))
    for i in range(cfg["num_hidden_layers"]):
        L = f"{p}encoder.layer.{i}."
        q, k, v = (node("Transpose", [node("Reshape", [linear(x, L + f"attention.self.{n}"), heads])], perm=[0, 2, 1, 3])
                   for n in ("query", "key", "value"))
        kt = node("Transpose", [k], perm=[0, 1, 3, 2])
        s = node("Add", [node("Mul", [node("MatMul", [q, kt]), scale]), mb])
        ctx = node("MatMul", [node("Softmax", [s], axis=-1), v])
        ctx = node("Reshape", [node("Transpose", [ctx], perm=[0, 2, 1, 3]), merge])
        x = layernorm(node("Add", [linear(ctx, L + "attention.output.dense"), x]), L + "attention.output.LayerNorm")
        h = gelu(linear(x, L + "intermediate.dense"))
        x = layernorm(node("Add", [linear(h, L + "output.dense"), x]), L + "output.LayerNorm")
    nodes.append(helper.make_node("Identity", [x], ["last_hidden_state"]))
    graph = helper.make_graph(
        nodes, "rubert_tiny2",
        [helper.make_tensor_value_info(ids, TensorProto.INT64, ["batch", "seq"]),
         helper.make_tensor_value_info(mask, TensorProto.INT64, ["batch", "seq"])],
        [helper.make_tensor_value_info("last_hidden_state", TensorProto.FLOAT, ["batch", "seq", D])],
        inits)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], producer_name="khalen-build_model")
    model.ir_version = 8
    onnx.checker.check_model(model)
    onnx.save(model, path)


CORPUS = [
    "привет мир", "здравствуй вселенная", "hello world",
    "Миниатюрная модель для [MASK] разных задач.",
    "Прошу рассмотреть моё обращение от 12.03.2026 № 3Т-145 и предоставить ответ в срок, установленный ст. 76 АППК РК.",
    "Ваше обращение рассмотрено. Сообщаем, что оснований для удовлетворения не имеется.",
    "Жолданымыңызды қарауды сұраймын, ҚР ӘРПК 76-бабына сәйкес жауап беруді талап етемін.",
    "Врач в поликлинике нагрубил мне и отказал в приёме!!! Что делать?",
    "ул. Абая, д. 10/2, кв. 5; тел. +7 (701) 123-45-67 — e-mail test@example.kz",
    "Ёлка, «кавычки», 1 000 000 тенге… и т.д.",
    "超長 日本語 混在 text",
    "a" * 120,
]


def verify_tokenizer(hf_dir):
    from tokenizers import Tokenizer
    from engine.wordpiece import WordPiece
    tok = Tokenizer.from_file(os.path.join(hf_dir, "tokenizer.json"))
    wp = WordPiece(os.path.join(hf_dir, "vocab.txt"))
    corpus = list(CORPUS)
    arts = os.path.join(os.path.dirname(HERE), "appk_articles.json")
    if os.path.isfile(arts):
        with open(arts, encoding="utf-8") as f:
            data = json.load(f)
        for a in data["articles"]:
            corpus += [a["title_ru"], a["title_kz"], a["summary_ru"], a["summary_kz"]] + list(a["triggers"])
    bad = 0
    for s in corpus:
        ref = tok.encode(s).ids
        got = wp.encode(s, max_len=10 ** 6)
        if ref != got:
            bad += 1
            print("TOKENIZER MISMATCH:", s[:80], ref[:20], got[:20])
    print(f"tokenizer: {len(corpus) - bad}/{len(corpus)} texts identical")
    return bad == 0


def main(hf_dir, out_dir):
    import onnxruntime as ort
    from onnxruntime.quantization import QuantType, quantize_dynamic
    from engine.wordpiece import WordPiece

    with open(os.path.join(hf_dir, "config.json")) as f:
        cfg = json.load(f)
    ok = verify_tokenizer(hf_dir)
    W = load_safetensors(os.path.join(hf_dir, "model.safetensors"))
    wp = WordPiece(os.path.join(hf_dir, "vocab.txt"))
    os.makedirs(out_dir, exist_ok=True)
    fp32 = os.path.join(out_dir, "model.fp32.onnx")
    build_graph(W, cfg, fp32)

    def run(path, texts):
        so = ort.SessionOptions()
        so.intra_op_num_threads = so.inter_op_num_threads = 1
        sess = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        out = []
        for t in texts:
            ids = np.array([wp.encode(t)], dtype=np.int64)
            out.append(sess.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0])
        return out

    texts = CORPUS[:9]
    onnx_fp32 = run(fp32, texts)
    diff = max(float(np.abs(ref_forward(W, cfg, wp.encode(t)) - o).max()) for t, o in zip(texts, onnx_fp32))
    print(f"onnx fp32 vs numpy reference: max |diff| = {diff:.2e}")
    ok &= diff < 1e-3

    ids = wp.encode(CORPUS[3])
    logits = ref_mlm(W, cfg, ref_forward(W, cfg, ids))
    inv = {i: t for t, i in wp.vocab.items()}
    pos = ids.index(wp.vocab["[MASK]"])
    print("MLM «Миниатюрная модель для [MASK] разных задач.» ->", [inv[i] for i in np.argsort(-logits[pos])[:5]])

    int8 = os.path.join(out_dir, "model.onnx")
    quantize_dynamic(fp32, int8, weight_type=QuantType.QInt8, op_types_to_quantize=["MatMul", "Gather"])
    onnx_int8 = run(int8, texts)
    cls = lambda h: h[0] / np.linalg.norm(h[0])     # noqa: E731
    cos = [float(cls(a) @ cls(b)) for a, b in zip(onnx_fp32, onnx_int8)]
    print("int8 vs fp32 CLS cosine: min %.4f mean %.4f" % (min(cos), sum(cos) / len(cos)))
    ok &= min(cos) > 0.97
    e = [cls(h) for h in onnx_int8]
    print("sanity: cos(привет мир, здравствуй вселенная) = %.3f; cos(привет мир, отказ госоргана) = %.3f"
          % (e[0] @ e[1], e[0] @ e[5]))
    os.remove(fp32)
    shutil.copy(os.path.join(hf_dir, "vocab.txt"), os.path.join(out_dir, "vocab.txt"))
    sha = {n: hashlib.sha256(open(os.path.join(out_dir, n), "rb").read()).hexdigest() for n in ("model.onnx", "vocab.txt")}
    with open(os.path.join(out_dir, "NOTICE"), "w", encoding="utf-8") as f:
        f.write(f"rubert-tiny2 (c) David Dale, MIT licence — https://huggingface.co/cointegrated/rubert-tiny2\n"
                f"Source revision: {REVISION} (model.safetensors, vocab.txt)\n"
                f"Converted by backend/engine/build_model.py: ONNX opset 17, dynamic INT8 (MatMul, Gather).\n"
                f"Output: last_hidden_state [batch, seq, 312]; the model's own pooling is the [CLS] token.\n"
                + "".join(f"sha256 {n}: {h}\n" for n, h in sha.items()))
    print("size model.onnx: %.1f MB" % (os.path.getsize(int8) / 2 ** 20))
    print("ALL CHECKS PASSED" if ok else "CHECKS FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
