"""Offline sentence embeddings shared by the importer and chapter search."""

from functools import lru_cache
import numpy as np
from textbooks import STATE, connect, build


@lru_cache
def model():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    folder = STATE / "encoder"
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    enc = ort.InferenceSession(
        str(folder / "model_quantized.onnx"), opts, providers=["CPUExecutionProvider"]
    )
    tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
    tok.truncation = None
    tok.padding = None
    return tok.compile(), enc


def encode(batch):
    tok, enc = model()
    tokens = tok.encode_batch(batch)
    ids = np.zeros((len(tokens), min(256, max(len(t.ids) for t in tokens))), np.int64)
    for i, t in enumerate(tokens):
        seq = t.ids[:255] + [102] if len(t.ids) > 256 else t.ids
        ids[i, : len(seq)] = seq
    mask = (ids != 0).astype(np.int64)
    out = enc.run(
        None,
        dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids)),
    )[0]
    summed = (out * mask[:, :, None]).sum(axis=1)
    return (summed / np.linalg.norm(summed, axis=1, keepdims=True)).astype("float32")


if __name__ == "__main__":
    db = connect()
    while rows := db.execute(
        "select rowid,body from passages where vector is null limit 12"
    ).fetchall():
        vectors = encode([r[1] for r in rows])
        with db:
            db.executemany(
                "update passages set vector=? where rowid=? and body=?",
                [(v.tobytes(), r[0], r[1]) for v, r in zip(vectors, rows)],
            )
        if rows[0][0] % 240 == 1:
            print(rows[0][0], flush=True)
    build(db)
