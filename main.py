import os
import json
import argparse
import pandas as pd
from datetime import datetime

import tools

DATA_DIR = "data"
OUTPUT_MASTER = "master_infrastructure.json"
AUDIT_LOG = "steward_audit.log"

def normalize_name(n: str) -> str:
    if pd.isna(n):
        return ""
    n = str(n).lower()
    # strip domain suffixes
    return n.replace('.local','').replace('.domain','').strip()

def dry_run_merge():
    # Simple rule-based merging when no LLM/API key is available.
    audit = []
    dfs = {
        'vmware': tools.read_csv('vmware.csv'),
        'aws': tools.read_csv('aws.csv'),
        'cisco': tools.read_csv('cisco.csv'),
        'servicenow': tools.read_csv('servicenow.csv')
    }

    # Build index by normalized hostname and IPs
    index = {}

    # ingest VMware
    for _, r in dfs['vmware'].iterrows():
        name = normalize_name(r.get('VM Name',''))
        ip = r.get('Guest.IPAddress','')
        key = name if name else ip
        entry = index.setdefault(key, {})
        entry.setdefault('sources',[]).append({'system':'vmware','row':r.to_dict()})
        audit.append(f"Discovery: VMware record {r.get('VM Name')} -> indexed under '{key}'")

    # ingest AWS
    for _, r in dfs['aws'].iterrows():
        name = normalize_name(r.get('hostname',''))
        ip = r.get('ip_address','')
        key = name if name else ip
        entry = index.setdefault(key, {})
        entry.setdefault('sources',[]).append({'system':'aws','row':r.to_dict()})
        audit.append(f"Discovery: AWS record {r.get('hostname')} -> indexed under '{key}'")

    # ingest ServiceNow
    for _, r in dfs['servicenow'].iterrows():
        name = normalize_name(r.get('name',''))
        ip = r.get('ip_address','')
        key = name if name else ip
        entry = index.setdefault(key, {})
        entry.setdefault('sources',[]).append({'system':'servicenow','row':r.to_dict()})
        audit.append(f"Discovery: ServiceNow record {r.get('name')} -> indexed under '{key}'")

    # ingest Cisco (network) by management IP
    for _, r in dfs['cisco'].iterrows():
        ip = r.get('Management IP Address','')
        mac = r.get('Mac Address','')
        key = ip
        entry = index.setdefault(key, {})
        entry.setdefault('sources',[]).append({'system':'cisco','row':r.to_dict()})
        audit.append(f"Discovery: Cisco record {r.get('Device Name')} -> indexed under IP '{key}'")

    # Attempt to merge similar keys (fuzzy hostname grouping)
    import difflib
    from tools import normalize_hostname, fuzzy_group_keys

    all_keys = list(index.keys())
    # only consider non-empty non-IP keys for fuzzy grouping
    name_keys = [k for k in all_keys if k and not k.replace('.', '').replace('-', '').isdigit() and not k.replace('.', '').isdigit()]
    groups = fuzzy_group_keys(name_keys, cutoff=0.8)
    # merge grouped keys
    for grp in groups:
        if len(grp) <= 1:
            continue
        primary = grp[0]
        for other in grp[1:]:
            if other in index:
                index[primary]['sources'].extend(index[other].get('sources', []))
                del index[other]

    # Resolve conflicts with simple precedence rules:
    # runtime infra (aws, vmware) > network(cisco) > serviceNow for CPU counts and power state
    master = []
    for k, v in index.items():
        resolved = {'key': k, 'sources': v.get('sources',[])}
        # pick canonical hostname
        names = []
        for s in v.get('sources',[]):
            row = s['row']
            for col in ['hostname','VM Name','name']:
                if col in row and row[col] and str(row[col]).strip():
                    names.append(str(row[col]))
        resolved['canonical_name'] = names[0] if names else ''

        # CPU resolution
        chosen_cpu = None
        chosen_source = None
        for pref in ['aws','vmware','cisco','servicenow']:
            for s in v.get('sources',[]):
                if s['system'] == pref:
                    row = s['row']
                    # map possible cpu fields
                    for cpu_field in ['cpu_count','NumCpu','cpu_count']:
                        if cpu_field in row and pd.notna(row[cpu_field]):
                            chosen_cpu = int(row[cpu_field])
                            chosen_source = pref
                            break
                if chosen_cpu is not None:
                    break
            if chosen_cpu is not None:
                break
        resolved['cpu_count'] = chosen_cpu
        resolved['cpu_source'] = chosen_source

        # lifecycle/state
        state = None
        for s in v.get('sources',[]):
            row = s['row']
            if s['system']=='vmware' and 'PowerState' in row:
                state = row['PowerState']
                resolved['state_source'] = 'vmware'
                break
        if not state:
            for s in v.get('sources',[]):
                row = s['row']
                if 'operational_status' in row:
                    state = row['operational_status']
                    resolved['state_source'] = 'servicenow'
                    break
        resolved['state'] = state

        # network identity: collect IPs and MACs
        ips = set()
        macs = set()
        for s in v.get('sources',[]):
            row = s['row']
            for col in ['Guest.IPAddress','ip_address','Management IP Address','ip_address']:
                if col in row and pd.notna(row[col]):
                    ips.add(str(row[col]))
            for col in ['Mac Address','mac']:
                if col in row and pd.notna(row[col]):
                    macs.add(str(row[col]))
        resolved['ips'] = list(ips)
        resolved['macs'] = list(macs)

        master.append(resolved)

    # export CSV as well
    try:
        from tools import export_master_csv
        export_master_csv(master, 'master_infrastructure.csv')
    except Exception:
        pass

    # write outputs
    with open(OUTPUT_MASTER, 'w', encoding='utf-8') as f:
        json.dump(master, f, indent=2)

    with open(AUDIT_LOG, 'w', encoding='utf-8') as f:
        f.write(f"Audit run at {datetime.utcnow().isoformat()}Z\n\n")
        for a in audit:
            f.write(a + "\n")

    print(f"Wrote {OUTPUT_MASTER} and {AUDIT_LOG}")

def main():
    # If user has OPENAI_API_KEY, run the LangGraph-driven agentic flow; otherwise run deterministic dry-run.
    if os.environ.get('OPENAI_API_KEY'):
        try:
            from langgraph_orchestrator import run_langgraph_orchestration
            print('OPENAI_API_KEY detected — running LangGraph multi-agent orchestration with ReAct reasoning')
            run_langgraph_orchestration(output_log=AUDIT_LOG, output_master=OUTPUT_MASTER)
            return
        except Exception as e:
            print('LangGraph orchestration failed, falling back to dry-run:', e)
    dry_run_merge()

if __name__ == '__main__':
    main()
