"use client";
import {FormEvent, useEffect, useState} from "react";

const sections: Record<string, string> = {
  overview: "Overview", sagas: "Sagas", incidents: "Incidents", investigations: "Investigations",
  evidence: "Evidence", plans: "Recovery plans", approvals: "Approvals",
  recovery_attempts: "Recovery attempts", documents: "Knowledge", evaluations: "Evaluations", audit: "Audit logs",
};
type Row = {id: string; state: string; created_at: string};
type Data = Row[] | Record<string, number>;

export default function Home() {
  const [user, setUser] = useState<string | null>(null);
  const [tenant, setTenant] = useState("");
  const [draft, setDraft] = useState("");
  const [section, setSection] = useState("overview");
  const [data, setData] = useState<Data | null>(null);
  const [message, setMessage] = useState("Checking session…");
  useEffect(() => {
    fetch("/session/user", {cache: "no-store"}).then(async r => {
      if (r.status === 401) {setMessage("Sign in to open your tenant workspace."); return;}
      if (!r.ok) throw Error();
      setUser((await r.json()).name);
      const id = sessionStorage.getItem("saga-tenant") || "";
      setDraft(id); setTenant(id); setMessage("");
    }).catch(() => setMessage("The session service is unavailable."));
  }, []);
  useEffect(() => {
    if (!tenant || !user) return;
    const controller = new AbortController();
    setData(null); setMessage("Loading…");
    fetch("/session/tenants/"+encodeURIComponent(tenant)+"/"+section, {cache:"no-store", signal:controller.signal})
      .then(async r => {
        if (r.status === 401) {setUser(null); throw Error("Session expired. Sign in again.");}
        if (r.status === 403) throw Error("Your account has no access to this tenant.");
        if (!r.ok) throw Error("Unable to read this workspace.");
        const result = await r.json();
        if (!controller.signal.aborted) {setData(result); setMessage("");}
      }).catch(e => {if (!controller.signal.aborted) setMessage(e.message);});
    return () => controller.abort();
  }, [tenant, section, user]);
  function selectTenant(e: FormEvent) {
    e.preventDefault(); setData(null); sessionStorage.setItem("saga-tenant",draft); setTenant(draft);
  }
  return <main><aside><h2>SAGA-HEAL</h2><nav aria-label="Workspace">{Object.entries(sections).map(([key, title]) =>
    <button key={key} aria-current={section === key ? "page" : undefined} disabled={!user}
      onClick={() => {if (section !== key) {setData(null); setSection(key);}}}>{title}</button>)}</nav></aside>
    <article><header>Operations workspace {user && <form method="post" action="/session/logout">
      <span>{user} </span><button>Sign out</button></form>}</header><h1>{sections[section]}</h1>
    {user ? <form onSubmit={selectTenant}><label>Tenant ID <input required value={draft}
      pattern="[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
      onChange={e=>setDraft(e.target.value)}/></label><button>Open tenant</button></form> : <a href="/session/login">Sign in</a>}
    <p role="status">{message}</p>
    {data && (Array.isArray(data) ? data.length ? <table><thead><tr><th>ID</th><th>State</th><th>Created</th></tr></thead>
      <tbody>{data.map(r=><tr key={r.id}><td>{r.id}</td><td>{r.state}</td><td>{new Date(r.created_at).toLocaleString()}</td></tr>)}</tbody></table>
      : <p>No {sections[section].toLowerCase()} recorded for this tenant.</p>
      : <div className="cards">{Object.entries(data).map(([key,count])=><section key={key}>{sections[key]}<strong>{count}</strong></section>)}</div>)}
    </article></main>;
}
