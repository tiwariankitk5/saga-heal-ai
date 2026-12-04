import json
import csv
from pathlib import Path


def precision_at_k(retrieved, relevant, k):
    if k<=0: raise ValueError('k must be positive')
    return len(set(retrieved[:k]) & set(relevant))/k


def recall_at_k(retrieved,relevant,k):
    return len(set(retrieved[:k]) & set(relevant))/len(set(relevant)) if relevant else 0.0


def export(rows, path):
    path=Path(path); path.mkdir(parents=True,exist_ok=True)
    (path/'results.json').write_text(json.dumps(rows,indent=2,default=str))
    if rows:
        with (path/'results.csv').open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
