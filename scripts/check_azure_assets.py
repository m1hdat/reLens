"""Offline structural checks only; not ARM validation or an ADF execution."""
import ast
import json
import re

from audit_dataset import ROOT


def check_assets():
    template = json.loads((ROOT / 'infra/azure/adf/template.json').read_text(encoding='utf-8'))
    pipeline = next(r for r in template['resources'] if r['type'].endswith('/pipelines'))
    activities = {a['name']: a for a in pipeline['properties']['activities']}
    if set(activities) != {'TransformTraining', 'LoadSqlServer'}:
        raise ValueError('Unexpected ADF activity contract.')
    if activities['LoadSqlServer']['dependsOn'] != [
        {'activity': 'TransformTraining', 'dependencyConditions': ['Succeeded']}
    ]:
        raise ValueError('SQL Server load must depend on successful transformation.')
    notebook_names = {'TransformTraining': '01_training.py', 'LoadSqlServer': '02_sqlserver.py'}
    for name, activity in activities.items():
        raw = (ROOT / 'infra/azure/databricks' / notebook_names[name]).read_text(encoding='utf-8')
        ast.parse(raw)
        tree = ast.parse(raw)
        assignment = next(node for node in ast.walk(tree)
                          if isinstance(node, ast.List) and all(isinstance(e, ast.Constant) for e in node.elts)
                          and any(e.value == 'repo_root' for e in node.elts))
        notebook_params = {e.value for e in assignment.elts}
        supplied = set(activity['typeProperties']['baseParameters'])
        if notebook_params != supplied:
            raise ValueError('ADF/notebook parameters differ: ' + name)
    referenced = set(re.findall(r"parameters\('([^']+)'\)", json.dumps(template)))
    if not referenced <= set(template['parameters']):
        raise ValueError('ARM references an undeclared template parameter.')
    example = json.loads((ROOT / 'infra/azure/adf/parameters.example.json').read_text(encoding='utf-8'))
    supplied = set(example['parameters'])
    required = {name for name, value in template['parameters'].items() if 'defaultValue' not in value}
    if not required <= supplied or not supplied <= set(template['parameters']):
        raise ValueError('Example parameters do not cover the template contract.')
    return {'status': 'PASSED', 'scope': 'Offline JSON/Python structure and parameter wiring only',
            'arm_deployment_validated': False, 'azure_execution': False}


if __name__ == '__main__':
    print(json.dumps(check_assets(), indent=2))
