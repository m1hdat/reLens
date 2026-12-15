# Databricks notebook source
# MAGIC %md
# MAGIC # ReviewLens: build training datasets
# MAGIC Uses the same PySpark module as the verified local runner. Input/output paths
# MAGIC must be readable/writable Unity Catalog Volume paths (not driver-local /tmp).

# COMMAND ----------
import json
import sys

for name in ['repo_root', 'input_root', 'output_root']:
    dbutils.widgets.text(name, '')
values = {name: dbutils.widgets.get(name).strip() for name in ['repo_root', 'input_root', 'output_root']}
if not all(values.values()):
    raise ValueError('All notebook parameters are required.')
for name in ['input_root', 'output_root']:
    if not values[name].startswith('/Volumes/'):
        raise ValueError('Use a shared Unity Catalog Volume for ' + name)

sys.path.insert(0, values['repo_root'].rstrip('/') + '/scripts')
from spark_training import run_transform

result = run_transform(spark, values['input_root'], values['output_root'])
dbutils.notebook.exit(json.dumps(result))
