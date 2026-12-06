"""Reads the language model's weights from its .gguf file and summarises them for mission control's neural view.

    pip install gguf numpy
    python tools\\weights.py tools\\models\\qwen2.5-1.5b-instruct-q4_k_m.gguf      quick text summary (checks the file reads)

The weights are stored 4-bit (Q4_K_M) in blocks. Only the rows that are needed are decoded back to numbers, so a whole
28-layer overview takes seconds, not minutes. Everything shown is an estimate from a sample of rows unless the page
says "raw values" (that one is a real block of individual weights).
"""
import math
import sys
import threading
from pathlib import Path

import numpy as np

KINDS = [("attn_q", "attention Q"), ("attn_k", "attention K"), ("attn_v", "attention V"), ("attn_output", "attention out"),
         ("ffn_gate", "MLP gate"), ("ffn_up", "MLP up"), ("ffn_down", "MLP down")]
HEAT = 48          # the heat map is HEAT x HEAT cells
HIST_BINS = 41


class WeightsError(Exception):
    pass


def _spread(n, k):
    """k row numbers spread evenly over 0..n-1."""
    return np.unique(np.linspace(0, n - 1, min(n, k)).astype(np.int64))


def _pool(a, rows, cols):
    """RMS of an array, pooled into rows x cols cells."""
    out = np.zeros((rows, cols), dtype=np.float64)
    for i, rr in enumerate(np.array_split(np.arange(a.shape[0]), rows)):
        for j, cc in enumerate(np.array_split(np.arange(a.shape[1]), cols)):
            block = a[np.ix_(rr, cc)] if len(rr) and len(cc) else np.zeros((1, 1))
            out[i, j] = math.sqrt(float(np.mean(block.astype(np.float64) ** 2)))
    return out


class Weights:
    def __init__(self, path):
        try:
            from gguf import GGUFReader, quants
        except ImportError:
            raise WeightsError("The gguf package is missing: pip install gguf numpy")
        self.path = Path(path)
        if not self.path.exists():
            raise WeightsError(f"model file not found: {path}")
        self._quants = quants
        self.reader = GGUFReader(str(self.path))
        self.tensors = {t.name: t for t in self.reader.tensors}
        self.lock = threading.Lock()
        self._cache = {}
        self.meta = self._read_meta()
        arch = self.meta.get("general.architecture", "")
        get = lambda key, default=None: self.meta.get(f"{arch}.{key}", default)
        self.arch = arch
        self.n_layer = int(get("block_count", 0)) or 1 + max([int(n.split(".")[1]) for n in self.tensors if n.startswith("blk.")] or [0])
        self.n_head = int(get("attention.head_count", 0))
        self.n_head_kv = int(get("attention.head_count_kv", self.n_head))
        self.n_embd = int(get("embedding_length", 0))
        self.n_ff = int(get("feed_forward_length", 0))

    def _read_meta(self):
        meta = {}
        for key, field in self.reader.fields.items():
            try:
                value = field.contents()
            except Exception:
                continue
            if isinstance(value, (str, int, float, bool)) and (not isinstance(value, str) or len(value) < 120):
                meta[key] = value
        return meta

    # ------------------------------------------------------------------ reading rows
    def _rows(self, t, idx):
        """Decoded float32 rows `idx` of tensor t (2-D view: rows x elements-per-row)."""
        d = t.data
        d2 = d.reshape(-1, d.shape[-1]) if d.ndim > 1 else d.reshape(1, -1)
        sel = np.ascontiguousarray(d2[idx])
        try:
            out = self._quants.dequantize(sel, t.tensor_type)
        except Exception as exc:
            raise WeightsError(f"cannot decode {t.name} ({t.tensor_type.name}): {exc}")
        return np.asarray(out, dtype=np.float32)

    def _shape(self, t):
        cols = int(t.shape[0])
        return int(t.n_elements) // cols, cols

    # ------------------------------------------------------------------ what the page asks for
    def info(self):
        counts = {}
        for t in self.tensors.values():
            counts[t.tensor_type.name] = counts.get(t.tensor_type.name, 0) + int(t.n_elements)
        return {"file": self.path.name, "size_mb": round(self.path.stat().st_size / 1e6), "arch": self.arch,
                "name": self.meta.get("general.name", ""), "layers": self.n_layer, "heads": self.n_head,
                "kv_heads": self.n_head_kv, "embd": self.n_embd, "ff": self.n_ff,
                "params": sum(int(t.n_elements) for t in self.tensors.values()), "tensors": len(self.tensors),
                "types": counts}

    def overview(self):
        """Layers x tensor kinds: RMS size of the weights (sampled rows), plus per-head sizes for Q, K and V."""
        with self.lock:
            if "overview" in self._cache:
                return self._cache["overview"]
        rms = []
        heads = {"q": [], "k": [], "v": []}
        for layer in range(self.n_layer):
            row = []
            for kind, _ in KINDS:
                t = self.tensors.get(f"blk.{layer}.{kind}.weight")
                if t is None:
                    row.append(None)
                    continue
                rows, _ = self._shape(t)
                vals = self._rows(t, _spread(rows, 24))
                row.append(round(float(np.sqrt(np.mean(vals.astype(np.float64) ** 2))), 5))
            rms.append(row)
            for key, kind, n_heads in (("q", "attn_q", self.n_head), ("k", "attn_k", self.n_head_kv), ("v", "attn_v", self.n_head_kv)):
                t = self.tensors.get(f"blk.{layer}.{kind}.weight")
                if t is None or not n_heads:
                    heads[key].append(None)
                    continue
                rows, _ = self._shape(t)
                per = max(1, rows // n_heads)
                heads[key].append([round(float(np.sqrt(np.mean(self._rows(
                    t, np.arange(h * per, h * per + per, max(1, per // 8))).astype(np.float64) ** 2))), 5) for h in range(n_heads)])
        out = {"layers": self.n_layer, "kinds": [k for k, _ in KINDS], "labels": [l for _, l in KINDS], "rms": rms,
               "heads": heads, "extras": [n for n in self.tensors if not n.startswith("blk.")]}
        with self.lock:
            self._cache["overview"] = out
        return out

    def tensor(self, name):
        """Detail for one tensor: shape, type, statistics, histogram and a 48x48 magnitude map (all from sampled rows)."""
        with self.lock:
            if name in self._cache:
                return self._cache[name]
        t = self.tensors.get(name)
        if t is None:
            raise WeightsError(f"no tensor called {name}")
        rows, cols = self._shape(t)
        idx = _spread(rows, 192)
        vals = self._rows(t, idx)
        flat = vals.reshape(-1).astype(np.float64)
        std = float(flat.std()) or 1e-9
        lim = 4 * std
        counts, edges = np.histogram(np.clip(flat, -lim, lim), bins=HIST_BINS, range=(-lim, lim))
        if rows == 1 or vals.shape[0] == 1:          # a vector (norm weights): lay it out as a small grid
            v = vals.reshape(-1)
            width = HEAT
            pad = (-len(v)) % width
            grid = np.concatenate([v, np.zeros(pad, dtype=v.dtype)]).reshape(-1, width)
            heat = np.abs(grid) if grid.shape[0] <= HEAT else _pool(grid, HEAT, width)
            row_of_cell = [0] * heat.shape[0]
        else:
            heat = _pool(vals, min(HEAT, vals.shape[0]), min(HEAT, vals.shape[1]))
            groups = np.array_split(idx, heat.shape[0])
            row_of_cell = [int(g[0]) for g in groups]
        out = {"name": name, "type": t.tensor_type.name, "rows": rows, "cols": cols, "params": int(t.n_elements),
               "mb": round(int(t.n_bytes) / 1e6, 2), "sampled_rows": int(vals.shape[0]),
               "stats": {"mean": float(flat.mean()), "std": std, "rms": float(math.sqrt(float(np.mean(flat ** 2)))),
                         "min": float(flat.min()), "max": float(flat.max()),
                         "near_zero": float(np.mean(np.abs(flat) < 0.1 * std)),
                         "outliers": float(np.mean(np.abs(flat) > 4 * std))},
               "hist": {"lo": -lim, "hi": lim, "counts": [int(c) for c in counts]},
               "heat": {"cells": [[round(float(x), 5) for x in r] for r in heat], "row_of_cell": row_of_cell,
                        "cols_per_cell": max(1, cols // heat.shape[1])}}
        with self.lock:
            self._cache[name] = out
        return out

    def zoom(self, name, row, col, n=24):
        """A block of n x n individual weights (decoded values) starting at row, col."""
        t = self.tensors.get(name)
        if t is None:
            raise WeightsError(f"no tensor called {name}")
        rows, cols = self._shape(t)
        n = max(4, min(32, int(n)))
        r0 = max(0, min(rows - min(n, rows), int(row)))
        c0 = max(0, min(cols - min(n, cols), int(col)))
        vals = self._rows(t, np.arange(r0, min(rows, r0 + n)))[:, c0:c0 + n]
        return {"name": name, "row": r0, "col": c0, "values": [[round(float(x), 5) for x in r] for r in vals]}


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    w = Weights(sys.argv[1])
    info = w.info()
    print(f"{info['name'] or info['file']}: {info['arch']}, {info['layers']} layers, {info['heads']} heads ({info['kv_heads']} key/value), "
          f"width {info['embd']}, MLP {info['ff']}, {info['params'] / 1e9:.2f} billion weights in {info['size_mb']} MB")
    print("stored as:", {k: f"{v / 1e6:.0f}M" for k, v in info["types"].items()})
    o = w.overview()
    print("layer 0 RMS by kind:", dict(zip(o["labels"], o["rms"][0])))
    print("layer 0 query-head RMS:", o["heads"]["q"][0])
    d = w.tensor("blk.0.ffn_gate.weight")
    print("blk.0.ffn_gate.weight:", d["type"], d["rows"], "x", d["cols"], d["stats"])


if __name__ == "__main__":
    main()
