import os
import json
from typing import List
import tools

from langchain.llms import OpenAI
from langchain.tools import Tool
from langchain.agents import initialize_agent, AgentType

def _list_columns(filename: str) -> str:
    filename = filename.strip()
    if not filename:
        return "error: missing filename"
    df = tools.read_csv(filename)
    cols = tools.list_columns(df)
    return json.dumps({'file': filename, 'columns': cols}, indent=2)

def _read_sample(arg: str) -> str:
    parts = arg.split()
    if not parts:
        return "error: provide filename and optional n"
    filename = parts[0]
    n = int(parts[1]) if len(parts) > 1 else 5
    df = tools.read_csv(filename)
    return tools.to_json(df.head(n).to_dict(orient='records'))

def _find_by_ip(arg: str) -> str:
    # arg: "filename ip"
    parts = arg.split()
    if len(parts) < 2:
        return "error: provide filename and ip"
    filename, ip = parts[0], parts[1]
    df = tools.read_csv(filename)
    candidates = ['Guest.IPAddress', 'ip_address', 'Management IP Address', 'ip_address', 'ip_address']
    res = tools.find_by_ip(df, candidates, ip)
    return tools.to_json(res)

def run_llm_orchestration(output_log: str = 'steward_audit.log') -> None:
    api_key = os.environ.get('OPENAI_API_KEY')
    if not api_key:
        raise RuntimeError('OPENAI_API_KEY not set')

    llm = OpenAI(temperature=0)

    tools_list = [
        Tool.from_function(_list_columns, name='list_columns', description='List CSV columns. Input: filename'),
        Tool.from_function(_read_sample, name='read_sample', description='Read sample rows. Input: "filename n"'),
        Tool.from_function(_find_by_ip, name='find_by_ip', description='Find records by IP. Input: "filename ip"')
    ]

    agent = initialize_agent(tools_list, llm, agent=AgentType.ZERO_SHOT_REACT_DESCRIPTION, verbose=False)

    discovery_prompt = (
        "You are the Discovery Agent. You may call the tools to inspect CSV schemas and samples. "
        "Identify likely matching keys between VMware, AWS, Cisco, and ServiceNow files located in the data/ directory. "
        "Return a JSON object listing mapped fields between systems and any candidate duplicate entities (by hostname or IP). "
        "Use tools where needed. Files: vmware.csv, aws.csv, cisco.csv, servicenow.csv."
    )

    discovery_out = agent.run(discovery_prompt)

    with open(output_log, 'a', encoding='utf-8') as f:
        f.write('\n=== Discovery Agent Output ===\n')
        f.write(discovery_out + '\n')

    steward_prompt = (
        "You are the Master Data Steward Agent. Given the discovery findings, decide authoritative source for CPU count and lifecycle state. "
        "Priority: runtime infra (AWS, VMware) > Cisco > ServiceNow. For naming mismatches, normalize case and strip domain suffixes. "
        "Produce a JSON array of resolved master records with fields: canonical_name, ips, macs, cpu_count, cpu_source, state, state_source, sources. "
        "You may call the tools to pull samples for verification. Use the discovery output as context below:\n" + discovery_out
    )

    steward_out = agent.run(steward_prompt)

    with open(output_log, 'a', encoding='utf-8') as f:
        f.write('\n=== Steward Agent Output ===\n')
        f.write(steward_out + '\n')

    # try to parse steward_out as JSON and write master file if valid
    try:
        parsed = json.loads(steward_out)
        with open('master_infrastructure.json', 'w', encoding='utf-8') as mf:
            json.dump(parsed, mf, indent=2)
    except Exception:
        # not valid JSON — leave outputs in log
        pass
