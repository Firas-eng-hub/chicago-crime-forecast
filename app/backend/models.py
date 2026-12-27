"""Finds a model version: in the database (online), as the compact copy, or in the Spark folder."""
import glob
import io
import os

from forest import SparkForest
from store import Store

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(HERE)                  # model paths in the database are relative to this folder
MODEL_DIR = os.environ.get("MODEL_DIR", os.path.join(APP_DIR, "model"))
BASE_MODEL = "rf-2021-2025"                      # the week 3 Spark model in app/model


def load(store: Store, version: str) -> SparkForest:
    """KeyError when the version is unknown."""
    row = store.one("SELECT path FROM models WHERE version = ?", (version,))
    if not row:
        raise KeyError(version)
    folder = MODEL_DIR if version == BASE_MODEL else os.path.join(APP_DIR, row["path"])
    if glob.glob(os.path.join(folder, "data", "*.parquet")):
        return SparkForest(folder)
    compact = os.path.join(folder, "forest.npz")
    if os.path.exists(compact):
        return SparkForest.from_npz(compact)
    data = store.get_file("model/" + version)
    if not data:
        raise KeyError(version)
    return SparkForest.from_npz(io.BytesIO(data))


def upload(store: Store, version: str, model: SparkForest) -> int:
    """Online: keeps a retrained model in the database. Returns the size."""
    buffer = io.BytesIO()
    model.save_npz(buffer)
    store.put_file("model/" + version, buffer.getvalue())
    return buffer.tell()
