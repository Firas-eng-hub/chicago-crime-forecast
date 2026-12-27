import os

import numpy as np
import pyarrow.parquet as pq
import pytest
import glob

from forest import SparkForest

MODEL_DIR = os.path.join(os.path.dirname(__file__), "..", "model")
SPARK_FILES = glob.glob(os.path.join(MODEL_DIR, "data", "*.parquet"))       # not in the repository (47 MB)


@pytest.fixture(scope="module")
def forest():
    if SPARK_FILES:
        return SparkForest(MODEL_DIR)
    return SparkForest.from_npz(os.path.join(MODEL_DIR, "forest.npz"))


def test_structure(forest):
    assert forest.n_trees == 200
    assert forest.features[0] == "dow" and len(forest.features) == 18


def naive_predict(rows_by_tree, x):
    """Independent, slow reading of the Spark node table: walk each tree with dicts."""
    outs = []
    for nodes in rows_by_tree.values():
        n = nodes[0]
        while n["leftChild"] >= 0:
            s = n["split"]
            n = nodes[n["leftChild"]] if x[s["featureIndex"]] <= s["leftCategoriesOrThreshold"][0] else nodes[n["rightChild"]]
        outs.append(n["prediction"])
    return float(np.mean(outs))


@pytest.mark.skipif(not SPARK_FILES, reason="the Spark folder is not here")
def test_compact_copy_is_identical(forest):
    compact = SparkForest.from_npz(os.path.join(MODEL_DIR, "forest.npz"))
    for k in SparkForest.ARRAYS:
        np.testing.assert_array_equal(getattr(compact, k), getattr(forest, k))
    assert compact.info == forest.info and compact.max_depth == forest.max_depth


@pytest.mark.skipif(not SPARK_FILES, reason="the Spark folder is not here")
def test_matches_naive_walk(forest):
    table = pq.read_table(glob.glob(os.path.join(MODEL_DIR, "data", "*.parquet")), columns=["treeID", "nodeData"])
    trees = {}
    for t, nd in zip(table.column("treeID").to_pylist(), table.column("nodeData").to_pylist()):
        if t < 20:
            trees.setdefault(t, {})[nd["id"]] = nd
    rng = np.random.default_rng(0)
    X = np.column_stack([
        rng.integers(0, 7, 30), rng.integers(1, 13, 30), rng.integers(1, 366, 30), rng.integers(0, 2, 30), rng.integers(0, 2, 30),
        rng.integers(0, 40, 30), rng.integers(0, 40, 30), rng.integers(0, 250, 30), rng.integers(0, 1000, 30), rng.integers(0, 3000, 30),
        rng.uniform(0.5, 1.5, 30), *[rng.uniform(0, 0.3, 30) for _ in range(6)], np.zeros(30),
    ]).astype(float)
    small = SparkForest.__new__(SparkForest)
    small.__dict__.update(forest.__dict__)
    small.n_trees, small.roots = 20, forest.roots[:20]
    got = small.predict_raw(X)
    want = [naive_predict(trees, x) for x in X]
    np.testing.assert_allclose(got, want, rtol=1e-12)


def test_busy_area_higher_than_quiet_area(forest):
    base = dict(dow=2, month=3, day_of_year=70, is_weekend=0, is_holiday=0, share_theft=0.3, share_battery=0.18,
                share_criminal_damage=0.08, share_narcotics=0.02, share_assault=0.09, share_domestic=0.15, covid=0)
    busy = dict(base, lag_1=33, lag_7=31, sum_7=225, sum_30=970, sum_90=2900, trend_7_30=1.0)
    quiet = dict(base, lag_1=2, lag_7=3, sum_7=18, sum_30=80, sum_90=240, trend_7_30=1.0)
    p = forest.predict(np.array([[d[f] for f in forest.features] for d in (busy, quiet)]))
    assert 25 < p[0] < 40 and 0 <= p[1] < 6
