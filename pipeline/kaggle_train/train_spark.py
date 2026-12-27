"""Runs on Kaggle: trains the Random Forest with Spark MLlib on the prepared table and saves it as model.zip.

Same settings as part 11 of chicago_crime_hotspots_spark.ipynb. Started by pipeline/worker.py after an administrator approved it.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import time

if shutil.which("java") is None:
    subprocess.run("apt-get -qq update && apt-get -qq install -y openjdk-17-jre-headless", shell=True, check=True)
try:
    import pyspark
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pyspark==4.0.1"], check=True)

from pyspark.ml.feature import VectorAssembler
from pyspark.ml.regression import RandomForestRegressor
from pyspark.sql import SparkSession

folder = os.path.dirname(glob.glob("/kaggle/input/**/train_info.json", recursive=True)[0])
with open(os.path.join(folder, "train_info.json")) as f:
    info = json.load(f)
p = info["params"]

spark = SparkSession.builder.master("local[*]").config("spark.driver.memory", "16g").config("spark.ui.enabled", "false").getOrCreate()
spark.sparkContext.setCheckpointDir("/tmp/checkpoints")
rows = spark.read.parquet(os.path.join(folder, "train.parquet"))
train = VectorAssembler(inputCols=info["features"], outputCol="features").transform(rows).cache()
n = train.count()
assert n == info["rows"], f"{n} rows, expected {info['rows']}"

t = time.time()
model = RandomForestRegressor(featuresCol="features", labelCol="count", predictionCol="rf_raw", numTrees=p["n_estimators"], maxDepth=p["max_depth"],
                              minInstancesPerNode=p["min_samples_leaf"], featureSubsetStrategy=str(p["max_features"]), maxBins=64,
                              cacheNodeIds=True, checkpointInterval=10, seed=42).fit(train)
info["seconds"] = round(time.time() - t)
info["spark"] = spark.version
out = "/kaggle/working/model"
model.write().overwrite().save(out)
with open(os.path.join(out, "model_info.json"), "w") as f:
    json.dump(info, f, indent=2)
# Spark's own answers for 500 rows, to check that app/backend/forest.py reads the trees exactly like Spark
check = model.transform(train.orderBy("sum_90", "sum_30", "sum_7", "lag_1", "lag_7", "day_of_year").limit(250).union(train.sample(0.01, seed=1).limit(250))).select("features", "rf_raw").collect()
with open(os.path.join(out, "spark_check.json"), "w") as f:
    json.dump({"X": [list(map(float, r["features"].toArray())) for r in check], "prediction": [r["rf_raw"] for r in check]}, f)
shutil.make_archive("/kaggle/working/model", "zip", out)
shutil.rmtree(out)
print(f"trained on {n:,} rows in {info['seconds']} s")
