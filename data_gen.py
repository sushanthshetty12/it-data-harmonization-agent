import csv
import os
from faker import Faker

OUT_DIR = "data"
os.makedirs(OUT_DIR, exist_ok=True)

fake = Faker()

def write_csv(path, headers, rows):
    with open(path, "w", newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=headers)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)

def generate_vmware():
    headers = ["VM Name", "NumCpu", "MemoryGB", "Guest.IPAddress", "UUID", "PowerState"]
    rows = []
    # create 8 VMs
    for i in range(1,9):
        name = f"PROD-WEB-01.local" if i==1 else f"vm-{i:02d}.local"
        ip = "10.0.1.10" if i==2 else fake.ipv4_private()
        rows.append({
            "VM Name": name,
            "NumCpu": 4 if i!=3 else 2,
            "MemoryGB": 16,
            "Guest.IPAddress": ip,
            "UUID": fake.uuid4(),
            "PowerState": "poweredOn" if i!=4 else "poweredOff"
        })
    # Lifecycle discrepancy: VM 1 active here but will be retired in SNOW
    return headers, rows

def generate_aws():
    headers = ["resource_id", "hostname", "ip_address", "cpu_count", "instance_type", "status"]
    rows = []
    for i in range(1,9):
        hostname = "prod-web-01" if i==1 else f"aws-{i:02d}"
        ip = "203.0.113.5" if i==2 else fake.ipv4_public()
        cpu = 8 if i==1 else 2
        rows.append({
            "resource_id": fake.uuid4(),
            "hostname": hostname,
            "ip_address": ip,
            "cpu_count": cpu,
            "instance_type": "m5.large",
            "status": "running"
        })
    # Add one that deliberately shares IP with an on-prem machine
    rows.append({
        "resource_id": fake.uuid4(),
        "hostname": "cloud-dup-ip",
        "ip_address": "10.0.1.10",
        "cpu_count": 4,
        "instance_type": "t3.medium",
        "status": "running"
    })
    return headers, rows

def generate_cisco():
    headers = ["Device Name", "Management IP Address", "Mac Address", "vlan_id", "switch_port"]
    rows = []
    # create network devices including one that shows the MAC for the on-prem VM with shared IP
    for i in range(1,7):
        rows.append({
            "Device Name": f"switch-{i:02d}",
            "Management IP Address": fake.ipv4_private(network=True),
            "Mac Address": fake.mac_address(),
            "vlan_id": str(10 + i),
            "switch_port": f"Gi1/0/{i}"
        })
    # Add an entry linking a MAC to the duplicated IP for network overlap case
    rows.append({
        "Device Name": "edge-switch-1",
        "Management IP Address": "10.0.1.10",
        "Mac Address": "00:11:22:33:44:55",
        "vlan_id": "100",
        "switch_port": "Gi1/0/24"
    })
    return headers, rows

def generate_snow():
    headers = ["asset_tag", "name", "ip_address", "owner_team", "operational_status", "cpu_count"]
    rows = []
    for i in range(1,9):
        name = "Prod-Web-01" if i==1 else f"snow-{i:02d}"
        ip = "203.0.113.5" if i==2 else fake.ipv4_private()
        rows.append({
            "asset_tag": f"ASSET-{1000+i}",
            "name": name,
            "ip_address": ip,
            "owner_team": "PlatformOps",
            "operational_status": "Active" if i!=1 else "Retired",
            "cpu_count": 4 if i!=1 else 4
        })
    # Data conflict case: AWS says 8 CPUs but ServiceNow says 4 (we already have prod-web-01)
    return headers, rows

def main():
    # VMware
    headers, rows = generate_vmware()
    write_csv(os.path.join(OUT_DIR, "vmware.csv"), headers, rows)

    # AWS
    headers, rows = generate_aws()
    write_csv(os.path.join(OUT_DIR, "aws.csv"), headers, rows)

    # Cisco
    headers, rows = generate_cisco()
    write_csv(os.path.join(OUT_DIR, "cisco.csv"), headers, rows)

    # ServiceNow
    headers, rows = generate_snow()
    write_csv(os.path.join(OUT_DIR, "servicenow.csv"), headers, rows)

    print(f"Generated CSV files in {OUT_DIR}/")

if __name__ == '__main__':
    main()
