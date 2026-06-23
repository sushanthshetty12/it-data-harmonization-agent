import os
import json
import pandas as pd
from typing import TypedDict, List, Dict, Any, Annotated
from datetime import datetime

from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, AIMessage
from langchain_core.tools import tool
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages

import tools

class AgentState(TypedDict):
    messages: Annotated[list, add_messages]
    discovery_output: str
    master_records: List[Dict[str, Any]]
    audit_trail: List[str]

# ============= TOOL DEFINITIONS =============
@tool
def list_csv_columns(filename: str) -> str:
    """List columns in a CSV file in the data/ directory."""
    try:
        df = tools.read_csv(filename)
        cols = tools.list_columns(df)
        return json.dumps({"file": filename, "columns": cols, "row_count": len(df)}, indent=2)
    except Exception as e:
        return f"error: {e}"

@tool
def read_csv_sample(filename: str, n: int = 5) -> str:
    """Read sample rows from a CSV file."""
    try:
        df = tools.read_csv(filename)
        sample = df.head(n).to_dict(orient='records')
        return tools.to_json(sample)
    except Exception as e:
        return f"error: {e}"

@tool
def find_records_by_ip(filename: str, ip: str) -> str:
    """Find all records in a CSV file matching a specific IP address."""
    try:
        df = tools.read_csv(filename)
        candidates = ['Guest.IPAddress', 'ip_address', 'Management IP Address']
        results = tools.find_by_ip(df, candidates, ip)
        if not results:
            return json.dumps({"ip": ip, "found": False})
        return json.dumps({"ip": ip, "found": True, "records": results}, indent=2)
    except Exception as e:
        return f"error: {e}"

@tool
def find_records_by_hostname(filename: str, hostname: str) -> str:
    """Find all records in a CSV file matching a hostname pattern."""
    try:
        df = tools.read_csv(filename)
        hostname_lower = hostname.lower()
        candidates = ['VM Name', 'hostname', 'name', 'Device Name']
        results = []
        for col in candidates:
            if col in df.columns:
                match = df[df[col].astype(str).str.lower().str.contains(hostname_lower, na=False)]
                for _, row in match.iterrows():
                    results.append(row.to_dict())
        if not results:
            return json.dumps({"hostname": hostname, "found": False})
        return json.dumps({"hostname": hostname, "found": True, "records": results}, indent=2)
    except Exception as e:
        return f"error: {e}"

# ============= AGENT NODES =============
def discovery_agent_node(state: AgentState) -> AgentState:
    """Discovery Agent inspects schemas and identifies matching keys across systems."""
    llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)
    tools_list = [list_csv_columns, read_csv_sample, find_records_by_hostname, find_records_by_ip]
    llm_with_tools = llm.bind_tools(tools_list)

    discovery_prompt = (
        "You are the Discovery & Schema Mapper Agent. Your mission: inspect the four CSV files (vmware.csv, aws.csv, cisco.csv, servicenow.csv) "
        "in the data/ directory and identify matching keys between systems. "
        "Specifically:\n"
        "1. List the columns in each file\n"
        "2. Read samples from each file\n"
        "3. Identify which columns likely correspond (e.g., 'VM Name' in VMware ≈ 'hostname' in AWS ≈ 'name' in ServiceNow)\n"
        "4. Search for records that appear in multiple systems (look for prod-web-01, PROD-WEB-01.local, Prod-Web-01)\n"
        "5. Identify the duplicate IP address 10.0.1.10 appearing in both on-prem and cloud systems.\n"
        "6. Output a JSON object with fields:\n"
        "   - field_mappings: dict of system -> {hostname_col, ip_col, cpu_col, state_col}\n"
        "   - duplicate_candidates: list of entities matched across 2+ systems\n"
        "   - network_overlaps: list of IP addresses appearing in multiple systems\n"
        "   - data_conflicts: list of conflicting values (e.g., different CPU counts for same asset)\n\n"
        "Use the tools to inspect the data. Be thorough and use tool calls to validate your findings."
    )

    messages = state.get("messages", [])
    messages.append(HumanMessage(content=discovery_prompt))

    # Agent loop
    max_iterations = 15
    for _ in range(max_iterations):
        response = llm_with_tools.invoke(messages)
        messages.append(response)

        # Check if tool calls are present
        if hasattr(response, 'tool_calls') and response.tool_calls:
            from langchain_core.messages import ToolMessage
            for tool_call in response.tool_calls:
                tool_name = tool_call['name']
                tool_input = tool_call['args']
                if tool_name == 'list_csv_columns':
                    result = list_csv_columns(tool_input['filename'])
                elif tool_name == 'read_csv_sample':
                    result = read_csv_sample(tool_input['filename'], tool_input.get('n', 5))
                elif tool_name == 'find_records_by_ip':
                    result = find_records_by_ip(tool_input['filename'], tool_input['ip'])
                elif tool_name == 'find_records_by_hostname':
                    result = find_records_by_hostname(tool_input['filename'], tool_input['hostname'])
                else:
                    result = f"unknown tool: {tool_name}"
                messages.append(ToolMessage(content=result, tool_call_id=tool_call['id']))
        else:
            # No more tool calls; LLM has finished
            break

    # Extract final discovery output
    discovery_output = response.content if hasattr(response, 'content') else str(response)

    return {
        "messages": messages,
        "discovery_output": discovery_output,
        "master_records": [],
        "audit_trail": [f"Discovery Agent: identified field mappings and duplicates"]
    }

def steward_agent_node(state: AgentState) -> AgentState:
    """Steward Agent resolves conflicts and builds the master record set."""
    llm = ChatOpenAI(model="gpt-4o-mini", temperature=0)
    tools_list = [read_csv_sample, find_records_by_ip, find_records_by_hostname]
    llm_with_tools = llm.bind_tools(tools_list)

    discovery_output = state.get("discovery_output", "")
    messages = state.get("messages", [])

    steward_prompt = (
        "You are the Master Data Steward Agent. Based on the discovery findings below, your mission is to:\n"
        "1. Review identified duplicates and conflicts\n"
        "2. Apply these authoritative source priorities:\n"
        "   - CPU count: AWS/VMware > Cisco > ServiceNow\n"
        "   - Lifecycle state: VMware > ServiceNow\n"
        "   - Hostname: normalize by case and strip domain suffixes (.local, .domain)\n"
        "3. For each merged entity, determine:\n"
        "   - canonical_name (normalized hostname)\n"
        "   - ips (list of all IPs from all sources)\n"
        "   - macs (list of MAC addresses from Cisco)\n"
        "   - cpu_count (authoritative count)\n"
        "   - cpu_source (which system provided the CPU count)\n"
        "   - state (PowerState or operational_status)\n"
        "   - state_source (which system provided the state)\n"
        "   - sources (list of {system: filename, row: record} for each contributing system)\n"
        "4. Resolve specific cases:\n"
        "   - prod-web-01 (AWS) vs PROD-WEB-01.local (VMware) vs Prod-Web-01 (ServiceNow): merge these as ONE asset, CPU priority to AWS (8)\n"
        "   - 10.0.1.10 appearing in VMware and AWS: distinguish by MAC address from Cisco network log\n"
        "   - ServiceNow marks Prod-Web-01 as 'Retired' but VMware shows 'poweredOn': ServiceNow is outdated, trust VMware\n"
        "5. Output a valid JSON array of master records (no markdown, pure JSON only).\n\n"
        "Discovery findings:\n" + discovery_output
    )

    messages.append(HumanMessage(content=steward_prompt))

    # Agent loop
    max_iterations = 15
    for _ in range(max_iterations):
        response = llm_with_tools.invoke(messages)
        messages.append(response)

        if hasattr(response, 'tool_calls') and response.tool_calls:
            from langchain_core.messages import ToolMessage
            for tool_call in response.tool_calls:
                tool_name = tool_call['name']
                tool_input = tool_call['args']
                if tool_name == 'read_csv_sample':
                    result = read_csv_sample(tool_input['filename'], tool_input.get('n', 5))
                elif tool_name == 'find_records_by_ip':
                    result = find_records_by_ip(tool_input['filename'], tool_input['ip'])
                elif tool_name == 'find_records_by_hostname':
                    result = find_records_by_hostname(tool_input['filename'], tool_input['hostname'])
                else:
                    result = f"unknown tool: {tool_name}"
                messages.append(ToolMessage(content=result, tool_call_id=tool_call['id']))
        else:
            break

    steward_output = response.content if hasattr(response, 'content') else str(response)

    # Try to parse JSON from steward output
    master_records = []
    try:
        # Extract JSON array from the response
        json_start = steward_output.find('[')
        json_end = steward_output.rfind(']') + 1
        if json_start != -1 and json_end > json_start:
            json_str = steward_output[json_start:json_end]
            master_records = json.loads(json_str)
    except Exception:
        pass

    return {
        "messages": messages,
        "discovery_output": state.get("discovery_output", ""),
        "master_records": master_records,
        "audit_trail": state.get("audit_trail", []) + [f"Steward Agent: resolved {len(master_records)} master records"]
    }

# ============= GRAPH CONSTRUCTION & EXECUTION =============
def run_langgraph_orchestration(output_log: str = 'steward_audit.log', output_master: str = 'master_infrastructure.json') -> None:
    """Build and execute the LangGraph-based multi-agent workflow."""
    api_key = os.environ.get('OPENAI_API_KEY')
    if not api_key:
        raise RuntimeError('OPENAI_API_KEY not set')

    # Build the graph
    graph = StateGraph(AgentState)
    graph.add_node("discovery", discovery_agent_node)
    graph.add_node("steward", steward_agent_node)
    graph.add_edge(START, "discovery")
    graph.add_edge("discovery", "steward")
    graph.add_edge("steward", END)

    app = graph.compile()

    # Initialize state
    initial_state = {
        "messages": [],
        "discovery_output": "",
        "master_records": [],
        "audit_trail": []
    }

    # Execute graph
    final_state = app.invoke(initial_state)

    # Write audit log
    with open(output_log, 'w', encoding='utf-8') as f:
        f.write(f"Multi-Agent Orchestration Audit Log\n")
        f.write(f"Run at: {datetime.now().isoformat()}\n")
        f.write(f"Framework: LangGraph (ReAct pattern)\n\n")

        # Write all messages
        f.write("=== Agent Message History ===\n\n")
        for i, msg in enumerate(final_state.get("messages", [])):
            f.write(f"[Message {i}] {msg.__class__.__name__}\n")
            if hasattr(msg, 'content'):
                content = msg.content[:500] if len(msg.content) > 500 else msg.content
                f.write(f"{content}\n")
            f.write("\n")

        f.write("\n=== Discovery Output ===\n")
        f.write(final_state.get("discovery_output", "") + "\n")

        f.write("\n=== Audit Trail ===\n")
        for entry in final_state.get("audit_trail", []):
            f.write(f"- {entry}\n")

    # Write master records
    master_records = final_state.get("master_records", [])
    if master_records:
        with open(output_master, 'w', encoding='utf-8') as f:
            json.dump(master_records, f, indent=2)
        print(f"LangGraph orchestration complete. {len(master_records)} master records written.")
    else:
        print("LangGraph orchestration complete. No valid JSON master records extracted (check audit log).")
