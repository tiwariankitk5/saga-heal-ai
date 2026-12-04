"""Provision two actual Keycloak users, a tenant, sample stock and the project's runbooks."""
import argparse
import base64
import hashlib
import json
import os
import secrets
import subprocess
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import httpx

ROOT = Path(__file__).resolve().parents[1]
ISSUER = "http://localhost:8080/realms/saga-heal"


def run(project):
    env = dict(line.split("=",1) for line in (ROOT/".env").read_text().splitlines() if "=" in line)
    private = ROOT/".local"
    private.mkdir(exist_ok=True)
    path = private/("accounts-"+project+".json")
    if not path.exists():
        tid = uuid4()
        with path.open("x",encoding="utf-8") as output:
            json.dump({"tenant":str(tid),"accounts":[{"role":role,"username":f"showcase-{role}-{tid.hex[:8]}",
                 "password":secrets.token_urlsafe(24)} for role in ("operator","approver")]},output,indent=2)
        os.chmod(path,0o600)
    data = json.loads(path.read_text())
    tenant = UUID(data["tenant"])
    def sql(db, statements):
        subprocess.run(["docker","compose","-p",project,"exec","-T","postgres","psql","-Xq","-v","ON_ERROR_STOP=1",
                        "-U","postgres","-d",db],input=statements,text=True,check=True,stdout=subprocess.DEVNULL)
    sql("svc_control",f"INSERT INTO tenants VALUES('{tenant}','Showcase workspace') ON CONFLICT DO NOTHING;")
    sql("svc_inventory",f"INSERT INTO stock VALUES('{tenant}','DEMO-BOOK',1000) ON CONFLICT DO NOTHING;")
    with httpx.Client(timeout=15) as api:
        auth = api.post("http://localhost:8080/realms/master/protocol/openid-connect/token",data={"grant_type":"password",
            "client_id":"admin-cli","username":"admin","password":env["KEYCLOAK_PASSWORD"]})
        auth.raise_for_status()
        api.headers["Authorization"]="Bearer "+auth.json()["access_token"]
        url="http://localhost:8080/admin/realms/saga-heal/users"
        for account in data["accounts"]:
            role = account["role"]
            assert role in {"operator","approver"}
            username = account["username"]
            assert username == f"showcase-{role}-{tenant.hex[:8]}"
            users = api.get(url,params={"username":username,"exact":"true"})
            users.raise_for_status()
            if not users.json():
                response=api.post(url,json={"username":username,"enabled":True,"firstName":"Showcase","lastName":role,
                    "email":username+"@example.invalid","emailVerified":True,"attributes":{"showcaseTenant":[str(tenant)]},
                    "credentials":[{"type":"password","value":account["password"],"temporary":False}]})
                response.raise_for_status()
                subject=UUID(response.headers["location"].split("/")[-1])
            else:
                user=users.json()[0]
                if user.get("attributes",{}).get("showcaseTenant") != [str(tenant)]:
                    # Some realms suppress unmanaged attributes; bind retries to the persisted subject.
                    if account.get("subject") != user["id"]:
                        raise RuntimeError("pre-existing username cannot be claimed")
                subject=UUID(user["id"])
            account["subject"]=str(subject)
            path.write_text(json.dumps(data,indent=2))
            sql("svc_control",f"INSERT INTO memberships VALUES('{tenant}','{ISSUER}','{subject}','{role}') ON CONFLICT DO NOTHING;")
    for book in sorted((ROOT/"runbooks").glob("*.md")):
        raw=book.read_bytes()
        meta={"extension":".md","name":book.name,"sha256":hashlib.sha256(raw).hexdigest(),"raw":base64.b64encode(raw).decode()}
        document=uuid5(tenant,book.name+meta["sha256"]+"/gemini-embedding-2")
        encoded=base64.b64encode(json.dumps(meta).encode()).decode()
        sql("svc_control",f"INSERT INTO documents(id,tenant_id,state,data) VALUES('{document}','{tenant}','queued',"
            f"convert_from(decode('{encoded}','base64'),'UTF8')::jsonb) ON CONFLICT(id) DO UPDATE SET state='queued' "
            "WHERE documents.state='deferred';")
    print("Local sign-in details saved in",path)
    print("Tenant",tenant)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--project",default="saga-heal")
    run(parser.parse_args().project)
