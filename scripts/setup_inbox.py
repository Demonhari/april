"""Create an APRIL mailbox plan offline. Explicit stages provision new SES and SNS resources."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import sys

ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))

from remote_email import TOPIC,mailbox
from remote_worker import validate_accounts


def prepare(config,namespace,domain,sender,origin,region,account,rules,replies=False):
    accounts,_=validate_accounts(config)
    if (namespace not in accounts or not re.fullmatch(r"[a-z]{2}-[a-z]+-\d",region)
            or not re.fullmatch(r"\d{12}",account) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}",rules)
            or not re.fullmatch(r"https://(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}",origin)
            or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}",domain)):
        raise ValueError("Check your namespace, verified domain, region, AWS account, rules and HTTPS origin.")
    ident="april-"+secrets.token_hex(10)
    route=json.loads((ROOT/"deploy/remote-worker/email-route.example.json").read_text())
    route.update(id=ident,owner_namespace=namespace,topic_arn=f"arn:aws:sns:{region}:{account}:{ident}",
                 senders=[mailbox(sender)],recipient=mailbox(ident+"@"+domain),enabled=True,owner_replies=replies)
    route["job"]["model"]=accounts[namespace]["models"][0]
    validate_accounts(config|{"email_routes":[*config.get("email_routes",[]),route]})
    return dict(route=route,origin=origin,rules=rules)


def check_installed(plan,config):
    validate_accounts(config)
    route=plan["route"]
    if (route not in config.get("email_routes",[]) or not route["enabled"] or
            not re.fullmatch(r"april-[a-f0-9]{20}",route["id"]) or
            route["recipient"].split("@")[0]!=route["id"] or
            not route["topic_arn"].endswith(":"+route["id"]) or
            not re.fullmatch(r"https://(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}",plan["origin"])):
        raise ValueError("Install the exact reviewed route and restart the worker before provisioning.")


def deploy(plan,phase,aws,approve):
    route=plan["route"]
    arn=route["topic_arn"]
    region,account,name=TOPIC.fullmatch(arn).groups()
    endpoint=plan["origin"]+"/v1/email/"+route["id"]
    rules=plan["rules"]
    domain=route["recipient"].split("@")[1]
    if aws("sts").get_caller_identity()["Account"]!=account:
        raise ValueError("Wrong AWS account.")
    ses,sns=aws("ses"),aws("sns")
    status=ses.get_identity_verification_attributes(Identities=[domain])["VerificationAttributes"]
    if status.get(domain,{}).get("VerificationStatus")!="Success":
        raise ValueError("Verify the intended receiving domain first.")
    state=ses.describe_active_receipt_rule_set()
    if state.get("Metadata",{}).get("Name")!=rules:
        raise ValueError("The intended SES rules must already be active.")
    if any(r["Name"]==name or route["recipient"] in r.get("Recipients",[]) for r in state["Rules"]):
        raise ValueError("The name or recipient is already in use. Inspect the rule set.")
    if phase=="subscribe":
        for page in sns.get_paginator("list_topics").paginate():
            if any(t["TopicArn"]==arn for t in page["Topics"]):
                raise ValueError("This topic already exists. Inspect the previous attempt.")
        policy={"Version":"2012-10-17","Statement":[{
            "Sid":"AllowInboundSES","Effect":"Allow","Principal":{"Service":"ses.amazonaws.com"},
            "Action":"sns:Publish","Resource":arn,"Condition":{"StringEquals":{"AWS:SourceAccount":account},
            "ArnEquals":{"AWS:SourceArn":f"arn:aws:ses:{region}:{account}:receipt-rule-set/{rules}:receipt-rule/{name}"}}}]}
        approve(f"Create {arn} and request HTTPS delivery to {endpoint}. AWS charges can apply.")
        topic=sns.create_topic(Name=name,Attributes={"Policy":json.dumps(policy)})
        if topic["TopicArn"]!=arn:
            raise ValueError("Check the newly created topic.")
        sns.set_topic_attributes(TopicArn=arn,AttributeName="SignatureVersion",AttributeValue="2")
        if sns.get_topic_attributes(TopicArn=arn)["Attributes"]["SignatureVersion"]!="2":
            raise ValueError("Check the new topic and signature version.")
        sns.subscribe(TopicArn=arn,Protocol="https",Endpoint=endpoint,Attributes={"RawMessageDelivery":"false"})
        return "Confirm the signed subscription on the worker, then run the activate stage."
    if phase!="activate":
        raise ValueError("Invalid provisioning step.")
    attrs=sns.get_topic_attributes(TopicArn=arn)["Attributes"]
    if attrs.get("SignatureVersion")!="2":
        raise ValueError("Check the SNS signature version.")
    response=sns.list_subscriptions_by_topic(TopicArn=arn)
    subscriptions=response["Subscriptions"]
    if (len(subscriptions)!=1 or response.get("NextToken") or subscriptions[0]["Endpoint"]!=endpoint
            or subscriptions[0]["Protocol"]!="https" or not subscriptions[0]["SubscriptionArn"].startswith(arn+":")):
        raise ValueError("Confirm exactly one reviewed HTTPS subscription before activating.")
    approve(f"Add one receipt rule for {route['recipient']} to {rules} in {account} ({region}). Deliver raw mail via {arn} to {endpoint}.")
    ses.create_receipt_rule(RuleSetName=rules,Rule={"Name":name,"Enabled":True,"ScanEnabled":True,
        "TlsPolicy":"Require","Recipients":[route["recipient"]],"Actions":[{"SNSAction":{"TopicArn":arn,"Encoding":"UTF-8"}}]})
    return "Receipt rule created. Check MX records and verify delivery with the allowed sender."


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("prepare","subscribe","activate"))
    parser.add_argument("config",type=Path)
    parser.add_argument("plan",type=Path)
    args=parser.parse_args()
    os.umask(0o077)
    if (not sys.stdin.isatty() or not sys.stdout.isatty() or args.plan.resolve().is_relative_to(ROOT)
            or args.config.is_symlink() or args.config.stat().st_mode&0o077):
        raise ValueError("Use a private terminal, a private worker configuration and a plan outside the repository.")
    config=json.loads(args.config.read_text())
    if args.stage=="prepare":
        fields=[input(label+" > ").strip() for label in ("Owner namespace","Verified receiving domain","Allowed sender",
            "Worker HTTPS origin","AWS region","AWS account ID","Active receipt rule set")]
        plan=prepare(config,*fields,replies=input("Opt in to separate owner-only reply queue? [y/N] ").lower()=="y")
        with args.plan.open("x") as out:
            json.dump(plan,out,indent=2)
        print("Review the plan, add its route to email_routes, and restart the worker. Address:",plan["route"]["recipient"])
        return
    plan=json.loads(args.plan.read_text())
    check_installed(plan,config)
    import boto3
    from botocore.config import Config
    region=TOPIC.fullmatch(plan["route"]["topic_arn"]).group(1)
    session=boto3.Session(region_name=region)
    def client(service):
        return session.client(service,config=Config(retries={"total_max_attempts":1},ignore_configured_endpoint_urls=True))
    def approve(message):
        print(message)
        if input("Type "+args.stage.upper()+" to proceed > ")!=args.stage.upper():
            raise SystemExit("Cancelled.")
        # A crash or lost acknowledgement must never cause automatic replay.
        with args.plan.with_suffix("."+args.stage+".attempt").open("x") as receipt:
            receipt.write(plan["route"]["id"])
    print(deploy(plan,args.stage,client,approve))


if __name__=="__main__":
    try:
        main()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        raise SystemExit("Check local configuration, boto3, attempt receipts and AWS resource state. Do not replay unconfirmed changes.") from None
