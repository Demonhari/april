#!/usr/bin/env python3
"""Plan or provision one new, operator-owned AWS worker. Never run by the app."""
import argparse
import base64
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
BOOT = """#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3-venv git nodejs npm bubblewrap
loginctl enable-linger ubuntu
"""
ASSETS = {"phone.html","app.js","style.css","office.html","office.js","excel.js","preview.js"}


def template(vpc, subnet, key, address):
    for name, pattern in ((vpc,r"vpc-[a-f0-9]{8,17}"),(subnet,r"subnet-[a-f0-9]{8,17}"),
                          (key,r"[A-Za-z0-9_.-]{1,100}")):
        if not re.fullmatch(pattern,name):
            raise ValueError("Check the VPC, public subnet and SSH key pair name.")
    ip = ipaddress.IPv4Address(address)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("Supply one public administrator IPv4 address.")
    return {
        "Description":"APRIL private worker. Operator-owned and billed until removed.",
        "Parameters":{"Image":{"Type":"AWS::SSM::Parameter::Value<AWS::EC2::Image::Id>","Default":IMAGE}},
        "Resources":{
            "Access":{"Type":"AWS::EC2::SecurityGroup","Properties":{
                "GroupDescription":"APRIL owner SSH only","VpcId":vpc,
                "SecurityGroupIngress":[{"IpProtocol":"tcp","FromPort":22,"ToPort":22,"CidrIp":str(ip)+"/32"}]}},
            "Worker":{"Type":"AWS::EC2::Instance","Properties":{
                "InstanceType":"t3.medium","ImageId":{"Ref":"Image"},"KeyName":key,
                "MetadataOptions":{"HttpTokens":"required","HttpPutResponseHopLimit":1},
                "NetworkInterfaces":[{"DeviceIndex":"0","SubnetId":subnet,"AssociatePublicIpAddress":True,
                    "GroupSet":[{"Fn::GetAtt":["Access","GroupId"]}]}],
                "BlockDeviceMappings":[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":32,"VolumeType":"gp3",
                    "Encrypted":True,"DeleteOnTermination":True}}],
                "UserData":base64.b64encode(BOOT.encode()).decode()}}},
        "Outputs":{"Address":{"Value":{"Fn::GetAtt":["Worker","PublicIp"]}},
                   "Instance":{"Value":{"Ref":"Worker"}}}}


def tracked(rev):
    listing = subprocess.check_output(["git","ls-tree","-r","-z",rev], cwd=ROOT)
    paths = []
    for row in listing.decode().split("\0"):
        if not row:
            continue
        info, name = row.split("\t",1)
        if (name in {"requirements.txt","scripts/setup_worker.py","services/__init__.py"} or
                re.fullmatch(r"(?:april_common/|services/tri_triag/)?[A-Za-z0-9_]+\.py",name) or
                name in {"deploy/remote-worker/"+x for x in ASSETS}):
            if info.split()[0] not in {"100644","100755"}:
                raise ValueError("Use a source checkout with regular files.")
            paths.append(name)
    if not {"remote_worker.py","scripts/setup_worker.py","requirements.txt"} <= set(paths):
        raise ValueError("Use the APRIL Git checkout.")
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stack","region","vpc","subnet","key","address","codex-version"):
        parser.add_argument("--"+name,required=True)
    parser.add_argument("--create",action="store_true",help="Review account, cost and source before creating a NEW stack.")
    args = parser.parse_args()
    if (not re.fullmatch("[a-zA-Z][a-zA-Z0-9-]{1,79}",args.stack)
            or not re.fullmatch("[a-z]{2}-[a-z0-9-]+-[0-9]+",args.region)
            or not re.fullmatch(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}",args.codex_version)):
        raise ValueError("Check stack name, region and exact Codex version.")
    body = template(args.vpc,args.subnet,args.key,args.address)
    print(json.dumps(body,indent=2))
    print("Cloud initialization\n"+BOOT)
    rev = subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    files = tracked(rev)
    print("Source at",rev,"\n",", ".join(files))
    print("On the host install the Python requirements and @openai/codex@"+args.codex_version+
          " under the Ubuntu user. SSH authentication uses your local agent or default identity.")
    if not args.create:
        print("Plan only. No network calls made.")
        return
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise ValueError("Use a private interactive terminal.")
    aws = ["aws","--no-cli-pager","--region",args.region]
    account = subprocess.check_output(aws+["sts","get-caller-identity","--query","Account","--output","text"],text=True).strip()
    print("AWS account",account,"region",args.region,"stack",args.stack)
    print("Compute, storage, IPv4 and network charges may continue even if setup fails.")
    print("Keep the stack name. Back up data and remove the stack in CloudFormation when done.")
    if input("Type CREATE followed by a space and the stack name to accept charges > ")!="CREATE "+args.stack:
        return
    archive = subprocess.check_output(["git","archive","--format=tar",rev,"--",*files],cwd=ROOT)
    cf=aws+["cloudformation"]
    stack=["--stack-name",args.stack]
    subprocess.run(cf+["create-stack",*stack,"--template-body",json.dumps(body)],check=True)
    subprocess.run(cf+["wait","stack-create-complete",*stack],check=True)
    details=json.loads(subprocess.check_output(cf+["describe-stacks",*stack,"--output","json"]))
    outputs={row["OutputKey"]:row["OutputValue"] for row in details["Stacks"][0]["Outputs"]}
    host="ubuntu@"+str(ipaddress.IPv4Address(outputs["Address"]))
    print("Review the SSH fingerprint for",outputs["Instance"],"in EC2 system logs before trusting",host)
    print("Wait for initialization. Do not accept an unknown fingerprint.")
    if input("Type CONNECT to verify SSH and install the reviewed source > ")!="CONNECT":
        return
    ssh=["ssh","-F","/dev/null","-a","-x","-o","UpdateHostKeys=no","-o","ConnectTimeout=15"]
    subprocess.run([*ssh,"-o","StrictHostKeyChecking=ask",host,"cloud-init status --wait"],check=True)
    ssh += ["-o","StrictHostKeyChecking=yes","-o","BatchMode=yes"]
    subprocess.run([*ssh,"-T",host,"umask 077 && mkdir april && tar -xf - -C april"],input=archive,check=True)
    # The sole variable in this fixed remote command is a validated numeric package version.
    setup=("cd april && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt && "
           "npm install --prefix $HOME/.local --global --no-audit --no-fund --registry=https://registry.npmjs.org "
           "@openai/codex@"+args.codex_version+" && export PATH=$HOME/.local/bin:$PATH && "
           "codex --version && .venv/bin/python scripts/setup_worker.py --start")
    subprocess.run([*ssh,"-t",host,setup],check=True)
    print("Worker address for APRIL after successful SETUP: ssh://"+host)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,subprocess.CalledProcessError,KeyboardInterrupt):
        raise SystemExit("Setup stopped. Check CloudFormation for billed resources before retrying.") from None
