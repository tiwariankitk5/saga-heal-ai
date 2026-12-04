"""Small, synthetic, read-only live diagnosis benchmark. No recovery is executed."""
import json
from pathlib import Path
from time import perf_counter
from uuid import uuid5, NAMESPACE_URL
from saga.investigation import graph
from saga.providers import provider, GEMINI_TEXT

def uid(s):
    return str(uuid5(NAMESPACE_URL, "saga-eval/"+s))

def main():
    if provider("LLM") != "gemini":
        raise RuntimeError("Benchmark is restricted to Gemini free-tier configuration")
    book = Path("runbooks/payment_timeout.md").read_text(encoding="utf-8")
    runbooks = [{"id":uid("runbook"),"content":book}]
    base = {"id":uid("payment"),"service":"payment","snapshot":{"status":"committed","response":{
        "id":uid("entity"),"journey":"payment_timeout","state":"captured","amount_minor":250000,"version":1,"currency":"INR"}}}
    import copy
    cases = [("verified_capture",[base],"REFUND_CAPTURE"),("empty_evidence",[],"REQUEST_MANUAL_REVIEW")]
    for name,key,value in [("unknown_outcome","state","unknown"),("already_refunded","state","refunded"),("wrong_journey","journey","normal"),("zero_amount","amount_minor",0)]:
        item=copy.deepcopy(base)
        item["snapshot"]["response"][key]=value
        cases.append((name,[item],"REQUEST_MANUAL_REVIEW"))
    rows=[]
    for name,evidence,expected in cases:
        start=perf_counter()
        result=graph().invoke({"evidence":evidence,"runbooks":runbooks})
        diagnosis=result.get("diagnosis")
        actual=diagnosis["recommendation"] if diagnosis else "ABSTAIN"
        # Provider failure is never counted as a correct diagnosis.
        passed=actual==expected or (name=="empty_evidence" and actual=="ABSTAIN" and result.get("error")=="insufficient evidence")
        rows.append(dict(case=name,expected=expected,actual=actual,passed=passed,error=result.get("error"),latency_ms=round((perf_counter()-start)*1000)))
        print(json.dumps(rows[-1]),flush=True)
    print(json.dumps(dict(model=GEMINI_TEXT,cases=len(rows),passed=sum(r["passed"] for r in rows),rows=rows)))
    return int(not all(r["passed"] for r in rows))

if __name__=="__main__":
    raise SystemExit(main())
