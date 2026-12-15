# Databricks notebook source
# MAGIC %md
# MAGIC # ReviewLens: SQL Server load and quality gate
# MAGIC Install pymssql==2.4.8 on the cluster (ADF declares this task library).
# MAGIC The database must already exist; use a principal scoped to that database.
# MAGIC Secrets are retrieved from a Databricks secret scope, never notebook parameters.

# COMMAND ----------
import json
import sys
from pathlib import Path

names = ['repo_root', 'artifact_root', 'sqlserver_host', 'sqlserver_database',
         'secret_scope', 'username_secret', 'password_secret']
for name in names:
    dbutils.widgets.text(name, '')
values = {name: dbutils.widgets.get(name).strip() for name in names}
if not all(values.values()):
    raise ValueError('All notebook parameters are required.')
if not values['artifact_root'].startswith('/Volumes/'):
    raise ValueError('Artifact must be in a shared Unity Catalog Volume.')

sys.path.insert(0, values['repo_root'].rstrip('/') + '/scripts')
from spark_training import read_artifact, verify_training
from sqlserver_warehouse import connect, migrate, load

artifact = Path(values['artifact_root'])
reviews, labels, manifest = read_artifact(artifact)
verify_training(spark, artifact, reviews, labels)
with connect(database=values['sqlserver_database'], server=values['sqlserver_host'], port=1433,
             user=dbutils.secrets.get(values['secret_scope'], values['username_secret']),
             password=dbutils.secrets.get(values['secret_scope'], values['password_secret'])) as conn:
    migrate(conn)
    result = load(conn, artifact)
dbutils.notebook.exit(json.dumps(result))
