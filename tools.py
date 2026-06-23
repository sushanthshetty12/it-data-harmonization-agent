import pandas as pd
import json
from typing import List, Dict, Any
import difflib
import re
import csv

DATA_DIR = "data"

def read_csv(name: str) -> pd.DataFrame:
    path = f"{DATA_DIR}/{name}"
    return pd.read_csv(path)

def list_columns(df: pd.DataFrame) -> List[str]:
    return list(df.columns)

def find_by_ip(df: pd.DataFrame, ip_col_candidates: List[str], ip: str) -> List[Dict[str, Any]]:
    results = []
    for col in ip_col_candidates:
        if col in df.columns:
            match = df[df[col].astype(str) == str(ip)]
            for _, row in match.iterrows():
                results.append(row.to_dict())
    return results

def to_json(records: List[Dict[str, Any]]) -> str:
    return json.dumps(records, indent=2, ensure_ascii=False)

def normalize_hostname(name: str) -> str:
    if name is None:
        return ""
    s = str(name).lower()
    s = s.replace('.local','').replace('.domain','').strip()
    s = re.sub(r"[^a-z0-9\-]", "", s)
    return s

def fuzzy_group_keys(keys: List[str], cutoff: float = 0.8) -> List[List[str]]:
    groups = []
    seen = set()
    for k in keys:
        if k in seen:
            continue
        matches = difflib.get_close_matches(k, keys, cutoff=cutoff)
        grp = set(matches)
        grp.add(k)
        groups.append(sorted(grp))
        seen.update(grp)
    return groups

def export_master_csv(master_records: List[Dict[str, Any]], path: str = 'master_infrastructure.csv') -> None:
    if not master_records:
        return
    # flatten keys
    keys = set()
    for r in master_records:
        keys.update(r.keys())
    keys = list(keys)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        for r in master_records:
            # convert lists to semicolon-joined strings
            out = {}
            for k in keys:
                v = r.get(k, '')
                if isinstance(v, list):
                    out[k] = ';'.join(map(str, v))
                else:
                    out[k] = v
            writer.writerow(out)
