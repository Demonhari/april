"""Optional standalone delivery for explicitly configured owner-only inbox tasks."""
import hashlib
import json
import os
import re
import smtplib
import sqlite3
import ssl
import time
from email.message import EmailMessage

MESSAGE_ID=re.compile(r"<[A-Za-z0-9_.+%-]{1,160}@[A-Za-z0-9.-]{1,150}>")


def threading_headers(mail):
    if (str(mail.get("Auto-Submitted","no")).lower()!="no" or "List-Id" in mail or
            "Precedence" in mail or "X-Auto-Response-Suppress" in mail or
            str(mail.get("Return-Path",""))=="<>" or len(mail.get_all("Message-ID",[]))!=1):
        return None
    ident=str(mail["Message-ID"])
    parent=str(mail.get("In-Reply-To",""))
    if MESSAGE_ID.fullmatch(ident):
        return ident,parent if MESSAGE_ID.fullmatch(parent) else ""
    return None


def prior_answer(db,owner,route,source):
    parent=source.get("thread",("",""))[1]
    if not parent:
        return ""
    row=db.execute("""SELECT j.result FROM owner_mail m JOIN jobs j ON j.id=m.job AND j.owner=m.owner
        WHERE m.owner=? AND m.route=? AND m.sender=? AND m.recipient=? AND m.outgoing=?
        AND m.status='accepted' AND j.state='completed'""",
        (owner,route,source["sender"],source["recipient"],parent)).fetchone()
    return row[0][:2000] if row else ""


def enqueue(db,owner,route,job,source,now):
    if not source.get("thread"):
        return
    digest=hashlib.sha256((owner+":"+job).encode()).hexdigest()
    outgoing="<april."+digest+"@"+source["recipient"].split("@")[-1]+">"
    db.execute("""INSERT OR IGNORE INTO owner_mail VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (owner,route,job,source["sender"],source["recipient"],source["thread"][0],
         outgoing,source["subject"],now,"waiting"))


def deliver_one(db,owner,route,personal,address,send,now):
    # The configuration supplies both envelope addresses. Inbound Reply-To,
    # To, Cc, subject, prompt and model output cannot change delivery.
    if personal==address:
        raise ValueError("Set distinct addresses.")
    row=db.execute("""SELECT m.job,m.incoming,m.outgoing,m.subject,j.result,j.spec FROM owner_mail m
        JOIN jobs j ON m.job=j.id AND m.owner=j.owner
        WHERE m.owner=? AND m.route=? AND m.sender=? AND m.recipient=? AND m.status='waiting'
        AND j.source='email' AND j.state='completed' AND m.created BETWEEN ? AND ?
        ORDER BY m.created LIMIT 1""",(owner,route,personal,address,now-86400,now)).fetchone()
    if not row:
        return False
    job,incoming,outgoing,subject,result,spec=row
    scope=json.loads(spec)
    if (scope.get("providers")!=[] or scope.get("web") is not False or "code" in scope or
            not result.strip() or not MESSAGE_ID.fullmatch(incoming) or not MESSAGE_ID.fullmatch(outgoing)):
        raise ValueError("Delivery scope changed.")
    message=EmailMessage()
    message["From"]=address
    message["To"]=personal
    message["Message-ID"]=outgoing
    message["In-Reply-To"]=incoming
    message["References"]=incoming
    message["Auto-Submitted"]="auto-replied"
    message["X-Auto-Response-Suppress"]="All"
    message["Subject"]="Re: "+re.sub(r"^(re:\s*)+",""," ".join(subject.split()),flags=re.I)[:180]
    message.set_content("APRIL · Automated response to your verified email\n\n"+result[:32000]+
                        ("\n\nSee the full result in APRIL." if len(result)>32000 else ""))
    with db:
        changed=db.execute("UPDATE owner_mail SET status='uncertain' WHERE job=? AND owner=? AND status='waiting'",(job,owner))
        if changed.rowcount!=1:
            return False
    # Crash or ambiguous timeout leaves a terminal receipt. Never resend.
    send(message,address,personal)
    with db:
        db.execute("UPDATE owner_mail SET status='accepted' WHERE job=? AND owner=?",(job,owner))
    return True


def main():
    from remote_email import mailbox
    owner,route=os.environ["APRIL_REPLY_NAMESPACE"],os.environ["APRIL_REPLY_ROUTE"]
    personal=mailbox(os.environ["APRIL_REPLY_OWNER"])
    address=mailbox(os.environ["APRIL_REPLY_ADDRESS"])
    host,user,password=(os.environ["APRIL_SMTP_"+k] for k in ("HOST","USER","PASSWORD"))
    def send(message,address,personal):
        with smtplib.SMTP_SSL(host,465,context=ssl.create_default_context(),timeout=20) as smtp:
            smtp.login(user,password)
            if smtp.send_message(message,from_addr=address,to_addrs=[personal]):
                raise RuntimeError("Delivery unconfirmed.")
    db=sqlite3.connect(os.environ["APRIL_REMOTE_DB"])
    while True:
        try:
            deliver_one(db,owner,route,personal,address,send,time.time())
        except Exception:
            print("Check reply configuration and delivery receipts. Uncertain replies are never retried.",flush=True)
        time.sleep(30)


if __name__=="__main__":
    main()
