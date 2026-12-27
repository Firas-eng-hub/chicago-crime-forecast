"""Runs the Spark MLlib RandomForestRegressionModel saved in app/model without Spark.

Spark stores the forest as Parquet: one row per node with treeID, nodeData.{id, prediction,
leftChild, rightChild, split.{featureIndex, leftCategoriesOrThreshold, numCategories}}.
A leaf has leftChild == -1. For a continuous feature Spark goes left when value <= threshold.
"""
from __future__ import annotations

import glob
import json
import os

import numpy as np


class SparkForest:
    def __init__(self, model_dir: str):
        import pyarrow.compute as pc         # not installed online: there the compact copy is used (from_npz)
        import pyarrow.parquet as pq
        with open(os.path.join(model_dir, "model_info.json")) as f:
            self.info = json.load(f)
        meta_file = glob.glob(os.path.join(model_dir, "metadata", "part-*"))[0]
        with open(meta_file) as f:
            self.metadata = json.loads(f.readline())
        self.features: list[str] = self.info["features"]
        if self.metadata["numFeatures"] != len(self.features):
            raise ValueError("model_info.json and the Spark metadata disagree on the number of features")

        table = pq.read_table(glob.glob(os.path.join(model_dir, "data", "*.parquet")))
        node = table.column("nodeData").combine_chunks()
        split = node.field("split")
        tree = table.column("treeID").to_numpy().astype(np.int64)
        node_id = node.field("id").to_numpy().astype(np.int64)
        thresholds = split.field("leftCategoriesOrThreshold")
        if pc.max(split.field("numCategories")).as_py() != -1:
            raise ValueError("categorical splits are not supported (this model has none)")

        # Global index of each node = offset of its tree + its id inside the tree.
        self.n_trees = int(tree.max()) + 1
        sizes = np.bincount(tree, minlength=self.n_trees)
        offsets = np.concatenate([[0], np.cumsum(sizes)[:-1]])
        total = int(sizes.sum())
        gidx = offsets[tree] + node_id

        left = node.field("leftChild").to_numpy().astype(np.int64)
        right = node.field("rightChild").to_numpy().astype(np.int64)
        is_leaf = left < 0
        thr = np.zeros(len(node_id))
        flat = thresholds.flatten().to_numpy()
        starts = thresholds.offsets.to_numpy()[:-1]
        lengths = np.diff(thresholds.offsets.to_numpy())
        thr[lengths > 0] = flat[starts[lengths > 0]]

        self.feature = np.full(total, -1, dtype=np.int64)
        self.threshold = np.zeros(total)
        self.left = np.zeros(total, dtype=np.int64)
        self.right = np.zeros(total, dtype=np.int64)
        self.value = np.zeros(total)
        self.leaf = np.zeros(total, dtype=bool)
        self.feature[gidx] = np.where(is_leaf, -1, node.field("split").field("featureIndex").to_numpy())
        self.threshold[gidx] = thr
        self.left[gidx] = np.where(is_leaf, gidx, offsets[tree] + left)     # a leaf points to itself
        self.right[gidx] = np.where(is_leaf, gidx, offsets[tree] + right)
        self.value[gidx] = node.field("prediction").to_numpy()
        self.leaf[gidx] = is_leaf
        self.roots = offsets
        self.max_depth = int(self.metadata["paramMap"].get("maxDepth", 30))
        self.n_nodes = total

    # ---- compact copy: the same numbers in one numpy file, without pyarrow
    ARRAYS = {"feature": "i1", "threshold": "f8", "left": "i4", "right": "i4", "value": "f8", "leaf": "?", "roots": "i4"}

    def save_npz(self, file) -> None:
        text = json.dumps({"info": self.info, "metadata": self.metadata})
        np.savez_compressed(file, about=np.array(text), **{k: getattr(self, k).astype(t) for k, t in self.ARRAYS.items()})

    @classmethod
    def from_npz(cls, file) -> "SparkForest":
        self = cls.__new__(cls)
        with np.load(file, allow_pickle=False) as z:
            about = json.loads(str(z["about"]))
            for k in cls.ARRAYS:
                setattr(self, k, z[k])
        self.info, self.metadata = about["info"], about["metadata"]
        self.features = self.info["features"]
        self.n_trees, self.n_nodes = len(self.roots), len(self.value)
        self.max_depth = int(self.metadata["paramMap"].get("maxDepth", 30))
        return self

    def predict_raw(self, X: np.ndarray) -> np.ndarray:
        """Mean of the tree outputs, like Spark's RandomForestRegressionModel (not clipped)."""
        X = np.asarray(X, dtype=np.float64)
        if X.ndim == 1:
            X = X[None, :]
        if X.shape[1] != len(self.features):
            raise ValueError(f"expected {len(self.features)} features, got {X.shape[1]}")
        n = X.shape[0]
        pos = np.broadcast_to(self.roots, (n, self.n_trees)).copy()
        rows = np.arange(n)[:, None]
        for _ in range(self.max_depth + 1):
            f = self.feature[pos]
            if (f < 0).all():
                break
            x = X[rows, np.maximum(f, 0)]
            go_left = x <= self.threshold[pos]
            pos = np.where(go_left, self.left[pos], self.right[pos])
        if not self.leaf[pos].all():
            raise RuntimeError("tree walk did not reach a leaf")
        return self.value[pos].mean(axis=1)

    def predict(self, X: np.ndarray) -> np.ndarray:
        """The notebook clips predictions at 0 (a count cannot be negative)."""
        return np.maximum(self.predict_raw(X), 0.0)
