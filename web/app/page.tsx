"use client";
import {FormEvent,useEffect,useState} from "react";

type Tenant = {id:string;name:string;role:string};
type Entry = {id:string;state:string;created_at:string};
type Fact = {id:string;data:{service:string;snapshot:{status:string;response?:{state:string;amount_minor:number;currency:string;version:number}}}};
type Plan = {id:string;data:{hash:string;proposal:{proposed_action:string;amount_minor:number;entity_id:string;expected_version:number;reasoning_summary:string}}};
type Timeline = {state:string;role:string;indexed:number;events:{event_id:string;event_type:string;occurred_at:string;payload?:{state?:string;amount_minor?:number;currency?:string;version?:number;sku?:string;quantity?:number;journey?:string}}[];
  incidents:{id:string;state:string;data:{description:string}}[];evidence:Fact[];plans:Plan[];approvals?:{id:string;state:string;created_at:string;data:{hash:string;approver:{issuer:string;subject:string};expires_at:string}}[];
  investigations:{id:string;state:string;data:{diagnosis?:{root_cause_hypothesis:string;evidence_ids:string[];runbook_ids:string[]};error?:string;
    runbooks:{id:string;content:string}[]}}[]};
const sections:Record<string,string>={journey:"Order journey",overview:"Overview",sagas:"Sagas",incidents:"Incidents",investigations:"Investigations",
  approvals:"Approvals",documents:"Runbooks",evaluations:"Evaluations",observability:"Service health",audit:"Audit log"};
const pretty=(s:string)=>s.replaceAll("_"," ").replace(/([a-z])([A-Z])/g,"$1 $2");
async function api(url:string,body?:object) {
  const r=await fetch(url,{cache:"no-store",signal:AbortSignal.timeout(20000),...(body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{})});
  if(!r.ok){const detail=(await r.json().catch(()=>({}))).detail;throw Error(r.status===401?"Session expired. Sign in again.":typeof detail==="string"?detail:"Request failed ("+r.status+")");}
  return r.json();
}
export default function Home(){
  const [user,setUser]=useState<{name:string;tenants:Tenant[]}|null>(null),[tenant,setTenant]=useState(""),[page,setPage]=useState("journey");
  const [saga,setSaga]=useState(""),[timeline,setTimeline]=useState<Timeline|null>(null),[rows,setRows]=useState<Entry[]|Record<string,number>|null>(null);
  const [notice,setNotice]=useState(""),[busy,setBusy]=useState(false),[consent,setConsent]=useState(""),[pending,setPending]=useState("");
  const base="/session/tenants/"+tenant,role=user?.tenants.find(t=>t.id===tenant)?.role;
  const [connection,setConnection]=useState<"connecting"|"ready"|"offline">("connecting"),[retry,setRetry]=useState(0);
  useEffect(()=>{let active=true,timer:ReturnType<typeof setTimeout>,attempt=0;const controller=new AbortController();
    setConnection("connecting");
    async function connect(){try{
      const r=await fetch("/session/user",{cache:"no-store",signal:AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])});
      if(!active)return;
      if(r.status===401){setConnection("ready");return;}
      if(!r.ok)throw Error("Session service unavailable");
      const account=await r.json();if(!active)return;
      setUser(account);const tid=account.tenants[0]?.id||"";setTenant(tid);setSaga(localStorage.getItem("journey:"+tid)||"");setConnection("ready");
    }catch{if(!active)return;if(++attempt>=5){setConnection("offline");return;}timer=setTimeout(connect,Math.min(16000,1000*2**attempt));}}
    connect();return()=>{active=false;controller.abort();clearTimeout(timer);};
  },[retry]);
  useEffect(()=>{if(!tenant)return;let active=true,timer:ReturnType<typeof setTimeout>,failures=0;
    async function refresh(){if(!active)return;if(document.hidden){timer=setTimeout(refresh,15000);return;}
      try{if(page==="journey"&&saga){const value=await api(base+"/timeline/"+saga);if(active)setTimeline(value);}
      else if(page!=="journey"){const value=await api(base+"/"+page);if(active)setRows(value);}
      failures=0;if(active)setConnection("ready");
    }catch{failures++;if(active)setConnection("offline");}
    finally{if(active)timer=setTimeout(refresh,failures?Math.min(60000,3500*2**Math.min(failures,5)):3500);}}
    refresh();return()=>{active=false;clearTimeout(timer);};},[tenant,page,saga,base]);
  function open(id:string){setTimeline(null);setConsent("");setSaga(id);setPage("journey");localStorage.setItem("journey:"+tenant,id);}
  async function submitOrder(e:FormEvent<HTMLFormElement>){e.preventDefault();const fields=new FormData(e.currentTarget);
    const id=pending||crypto.randomUUID();setPending(id);setBusy(true);setNotice("");
    try{await api(base+"/journeys",{saga_id:id,sku:fields.get("sku"),amount_minor:Number(fields.get("amount")),
       quantity:Number(fields.get("quantity")),journey:fields.get("scenario")});open(id);setPending("");}
    catch(e){setNotice((e as Error).message);}finally{setBusy(false);}}
  async function act(path:string,body:object,done:string){setBusy(true);setNotice("");try{await api(base+path,body);setTimeline(await api(base+"/timeline/"+saga));setNotice(done);}
    catch(e){setNotice((e as Error).message);}finally{setBusy(false);}}
  const incident=timeline?.incidents[0],study=timeline?.investigations[0],plan=timeline?.plans[0];
  const events=timeline?.events||[], has=(name:string)=>events.some(e=>e.event_type===name);
  const submittedOrder=events.find(e=>e.event_type==="OrderCreated")?.payload;
  const verified=events.find(e=>e.event_type==="RecoveryVerified"||e.event_type==="InventoryRefundVerified");
  const cancelled=has("InventoryCancellationVerified"), inventoryFailure=has("InventoryRejected");
  const capture=timeline?.evidence.find(f=>f.data.service==="payment"&&f.data.snapshot.response?.state==="captured")?.data.snapshot.response;
  const planVerified=plan?.data.proposal.proposed_action==="CANCEL_ORDER"?cancelled:!!verified;
  const money=(amount:number,currency="INR")=>new Intl.NumberFormat("en-IN",{style:"currency",currency}).format(amount/100);
  const stages=[{name:"Order",detail:cancelled?"Cancellation verified":has("OrderCreated")?"Created":"Awaiting event",kind:has("OrderCreated")?"done":"idle"},
    {name:"Payment",detail:verified?"Refund verified":has("PaymentOutcomeUnknown")?"Acknowledgement lost":has("PaymentCaptured")?"Captured":"Awaiting event",kind:verified?"done":has("PaymentOutcomeUnknown")?"warn":has("PaymentCaptured")?"done":"idle"},
    {name:"Inventory",detail:inventoryFailure?"Reservation rejected":has("InventoryReserved")?"Reserved":has("PaymentOutcomeUnknown")?"Not advanced":"Awaiting event",kind:inventoryFailure?"warn":has("InventoryReserved")?"done":"idle"},
    {name:"Shipping",detail:has("ShipmentCreated")?"Shipment created":has("PaymentOutcomeUnknown")||inventoryFailure?"Not advanced":"Awaiting event",kind:has("ShipmentCreated")?"done":"idle"}];
  return <main><aside><div className="brand"><i>∿</i><span>SAGA-HEAL<small>RESILIENCE PLATFORM</small></span></div><div className="nav-label">OPERATIONS</div><nav aria-label="Workspace">{Object.entries(sections).map(([key,title])=>
    <button key={key} aria-current={page===key?"page":undefined} disabled={!user} onClick={()=>{setPage(key);setRows(null);setNotice("");}}>{title}</button>)}</nav>
    <footer><span className="environment-dot"/> Recovery workspace<br/>Simulated business transactions</footer></aside><article><header><span>Operations workspace</span>{user?<form method="post" action="/session/logout">
      <span>{user.name}</span> <button>Sign out</button></form>:<a href="/session/login">Sign in</a>}</header>
    <div className="heading"><h1>{sections[page]}</h1>{user&&<label>Tenant <select value={tenant} onChange={e=>{setTenant(e.target.value);setSaga(localStorage.getItem("journey:"+e.target.value)||"");setRows(null);setTimeline(null);setNotice("");}}>
      {user.tenants.map(t=><option key={t.id} value={t.id}>{t.name} · {t.role}</option>)}</select></label>}</div>
    {connection!=="ready"&&<section role="status" aria-live="polite"><h2>{connection==="connecting"?"Initializing SAGA-HEAL":"Connection interrupted"}</h2><p>{connection==="connecting"?"Connecting to the recovery platform. A sleeping backend may take a moment to wake.":"The backend may be sleeping or temporarily unavailable. Previously displayed records may be stale."}</p>{!user&&connection==="offline"&&<button onClick={()=>setRetry(n=>n+1)}>Retry connection</button>}</section>}
    {notice&&<p className="notice" role="status">{notice}</p>}
    {!user?<section className="welcome"><h2>Investigate and recover distributed orders</h2><p>Sign in to follow order events, inspect authoritative evidence and review a proposed recovery.</p>
      <a className="primary" href="/session/login">Sign in securely</a></section>:!tenant?<p>No tenant membership is assigned to this account.</p>:page==="journey"?<>
      {role==="operator"&&<section><h2>Create an order</h2><form className="order" onSubmit={submitOrder}>
        <label>Stock item<input name="sku" required defaultValue="DEMO-BOOK"/></label><label>Amount in paise<input name="amount" type="number" min="1" max="100000000" required defaultValue="12500"/></label>
        <label>Quantity<input name="quantity" type="number" min="1" max="10000" required defaultValue="1"/></label><label>Execution scenario<select name="scenario" defaultValue="payment_timeout">
          <option value="payment_timeout">Lose payment acknowledgement</option><option value="normal">Fulfill normally</option><option value="inventory_failure">Simulate insufficient inventory</option></select></label><button className="primary" disabled={connection!=="ready"||busy}>Create order</button></form></section>}
      {saga?<>{timeline&&<section className="journey-summary"><div className="eyebrow">TRANSACTION INTELLIGENCE / SIMULATED ENVIRONMENT</div><div className="heading"><h2>{verified?"Recovery verified":timeline.state==="fulfilled"?"Order fulfilled":"Distributed transaction"}</h2><span className={"status "+(timeline.state==="incident"?"warning":"")}>{pretty(timeline.state)}</span></div>
          <p className="muted">Service progression derived from committed events, not estimated health.</p>
          {submittedOrder&&<p>Stock item: <code>{submittedOrder.sku}</code> · Quantity: {submittedOrder.quantity} · Amount: {submittedOrder.amount_minor!==undefined?money(submittedOrder.amount_minor,submittedOrder.currency):"Unknown"} · Scenario: {pretty(submittedOrder.journey||"unspecified")}</p>}
          <div className="service-flow">{stages.map((s,i)=><div key={s.name} className={"service-step "+s.kind}><span className="step-number">0{i+1}</span><b>{s.name}</b><small>{s.detail}</small></div>)}</div>
          {verified&&capture&&<div className="recovery-result"><div><span className="eyebrow">HISTORICAL CAPTURE</span><h3>{money(capture.amount_minor,capture.currency)}</h3><p>Captured · v{capture.version}</p></div><span className="result-arrow">→</span><div><span className="eyebrow">VERIFIED RECOVERY EVENT</span><h3>{verified.payload?.amount_minor!==undefined?money(verified.payload.amount_minor,verified.payload.currency):"Refund confirmed"}</h3><p>{pretty(verified.payload?.state||"recovered")} {verified.payload?.version!==undefined?"· v"+verified.payload.version:""}</p></div></div>}
        </section>}<section><div className="heading"><div><h2>Execution timeline</h2><code>{saga}</code></div><span className="status">{timeline?.state||"Loading"}</span></div>
        <ol>{timeline?.events.map(e=><li key={e.event_id}><time>{new Date(e.occurred_at).toLocaleTimeString()}</time>{pretty(e.event_type)}</li>)}</ol>
        {timeline&&!timeline.events.length&&<p>Waiting for the first committed event.</p>}</section>
        {incident&&<section><div className="eyebrow">HISTORICAL INCIDENT EVIDENCE</div><div className="heading"><h2>{incident.data.description}</h2><span className={"status "+(incident.state==="open"?"warning":"")}>{pretty(incident.state)}</span></div><p className="muted">Original evidence retained for audit. This snapshot is not the current payment state.</p>{timeline?.evidence.map(f=><div className="fact" key={f.id}><b>{f.data.service} · {f.data.snapshot.response?.state||f.data.snapshot.status}</b>
          <code>{f.id}</code>{f.data.snapshot.response&&<span>{f.data.snapshot.response.currency} {(f.data.snapshot.response.amount_minor/100).toFixed(2)} · version {f.data.snapshot.response.version}</span>}</div>)}
          {role==="operator"&&incident.state==="open"&&<button disabled={connection!=="ready"||busy||!timeline?.evidence.length||!timeline.indexed} className="primary" onClick={()=>act("/investigate/"+incident.id,{},"Investigation recorded.")}>Investigate with AI</button>}
          {!timeline?.indexed&&<p>Index tenant runbooks to enable investigation.</p>}</section>}
        {study&&<section><div className="eyebrow">GROUNDED AI / INVESTIGATION</div><div className="heading"><h2>Root cause analysis</h2><span className={"status "+(study.state==="manual_review"?"warning":"")}>{pretty(study.state)}</span></div><p>{study.data.diagnosis?.root_cause_hypothesis||study.data.error}</p><div className="citation-summary"><span>{study.data.diagnosis?.evidence_ids.length||0} evidence references</span><span>{study.data.diagnosis?.runbook_ids.length||0} cited runbook chunks</span></div>{study.data.diagnosis?.evidence_ids.map(id=><code className="citation" key={id}>Evidence: {id}</code>)}{study.data.runbooks?.map(r=><details key={r.id}><summary>{study.data.diagnosis?.runbook_ids.includes(r.id)?"Cited":"Retrieved"} runbook · {r.id.slice(0,8)}</summary><p>{r.content}</p><code>{r.id}</code></details>)}</section>}
        {inventoryFailure&&verified&&incident?.state==="open"&&<section><h2>Refund verified — cancellation required</h2><p>The incident stays open until the order cancellation is independently approved and verified.</p>{role==="operator"&&plan?.data.proposal.proposed_action!=="CANCEL_ORDER"&&<button disabled={busy||connection!=="ready"} onClick={()=>act("/cancellation/"+incident.id,{},"Cancellation plan validated.")}>Prepare cancellation plan</button>}</section>}
        {plan&&<section><div className="eyebrow">DETERMINISTIC SAFETY / HUMAN AUTHORIZATION</div><div className="heading"><h2>Validated recovery plan</h2><span className="status">{planVerified?"Executed & verified":"Validated"}</span></div><h3 className="refund-amount">{plan.data.proposal.proposed_action==="REFUND_CAPTURE"?money(plan.data.proposal.amount_minor):""} <small>{pretty(plan.data.proposal.proposed_action)}</small></h3>
          <p>{plan.data.proposal.reasoning_summary}</p><p>Entity <code>{plan.data.proposal.entity_id}</code> · version {plan.data.proposal.expected_version}</p>
          <details><summary>Approved content hash</summary><code>{plan.data.hash}</code></details>
          {timeline?.state!=="recovered"&&!planVerified&&(role==="approver"?<><label className="consent"><input type="checkbox" checked={consent===plan.id} onChange={e=>setConsent(e.target.checked?plan.id:"")}/>I approve {plan.data.proposal.proposed_action==="CANCEL_ORDER"?"cancellation of the displayed order":"this full refund for the displayed entity"}.</label>
            <button className="primary" disabled={connection!=="ready"||busy||consent!==plan.id} onClick={()=>act("/recover/"+plan.id,{plan_hash:plan.data.hash},"Recovery submitted for execution.")}>Approve and recover</button></>:<p>An independent approver must authorize this plan.</p>)}</section>}
        {!!timeline?.approvals?.length&&<section><div className="eyebrow">PERSISTED AUTHORIZATION RECORDS</div><h2>Approval history</h2>{timeline.approvals.map(a=><details key={a.id} open={a.id===plan?.id}><summary>{pretty(a.state)} · {new Date(a.created_at).toLocaleString()}</summary><p>Approver subject <code>{a.data.approver.subject}</code></p><p>Issuer <code>{a.data.approver.issuer}</code></p><p>Plan <code>{a.id}</code></p><p>Bound hash <code>{a.data.hash}</code></p><p>Execution authorization expiry: {new Date(a.data.expires_at).toLocaleString()}</p></details>)}</section>}</>
        :<section><h2>{role==="approver"?"Review a recovery plan":"Follow an existing order"}</h2><p>{role==="approver"?"Open a saga, review its validated plan and authorize recovery if appropriate.":"Open a saga to see its events and recovery history."}</p><button onClick={()=>{setRows(null);setPage("sagas");}}>{role==="approver"?"Browse sagas to review":"Browse sagas"}</button></section>}</>:
        rows===null?<p>Loading…</p>:Array.isArray(rows)?rows.length?<section><table><thead><tr><th>{page==="observability"?"Service":"Record"}</th><th>State</th><th>{page==="observability"?"Last checked":"Created"}</th></tr></thead><tbody>{rows.map(r=><tr key={r.id}><td>{page==="sagas"?<button onClick={()=>open(r.id)} aria-label={"Open saga "+r.id}>{r.id} · Open timeline</button>:<code>{r.id}</code>}</td><td>{r.state}</td><td>{new Date(r.created_at).toLocaleString()}</td></tr>)}</tbody></table></section>:<section>No records for this tenant.</section>:
        <div className="cards">{Object.entries(rows).map(([key,value])=><section key={key}>{pretty(key)}<strong>{value}</strong></section>)}</div>}
    </article></main>;
}
