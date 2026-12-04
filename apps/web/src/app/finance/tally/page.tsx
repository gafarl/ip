"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Pager, TBadge, useAction, useGet } from "@/components/Tally";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { formatDate, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";
import {
  HEALTH_LABELS,
  RUN_STATUS_LABELS,
  SCOPE_LABELS,
  freshness,
  type Company,
  type Connector,
  type ConnectorCredential,
  type RecordType,
  type RunStatus,
  type SyncRun,
} from "@/lib/tally";

const RUN_FILTERS: { label: string; statuses: RunStatus[] }[] = [
  { label: "All", statuses: [] },
  { label: "In progress", statuses: ["queued", "running"] },
  { label: "Problems", statuses: ["partial", "failed"] },
];

export default function TallyOverviewPage() {
  const { can } = useSession();
  const canRead = can("tally.read");
  const manage = can("tally.connectors.manage");
  const connectors = useGet<{ items: Connector[] }>("/tally/connectors", undefined, canRead);
  const companies = useGet<{ items: Company[] }>("/tally/companies", undefined, canRead);
  const [filter, setFilter] = useState(0);
  const [page, setPage] = useState(1);
  const runs = useGet<Paged<SyncRun>>("/tally/sync-runs", { status: RUN_FILTERS[filter]?.statuses, page, page_size: 15 }, canRead);

  if (!canRead) return <NoAccess what="the Tally integration" />;
  const refreshAll = async () => {
    await Promise.all([connectors.refresh(), companies.refresh(), runs.refresh()]);
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Tally sync</h1>
          <p className="muted">
            A small connector on the office PC next to TallyPrime collects sync requests from here and uploads what it reads. TallyPrime stays
            the book of record; nothing is ever written back to it, and its port is never opened to the internet.
          </p>
        </div>
        <button className="btn btn-secondary" type="button" onClick={() => void refreshAll()}>
          Refresh
        </button>
      </div>
      <div className="notice notice-warn">
        <strong>Not reading GBO&apos;s Tally yet.</strong> The connector can check that TallyPrime answers, but reading data from it is built
        only after GBO&apos;s installation has been inspected. Until then data can only come from made-up test files.
      </div>

      <section className="card" aria-labelledby="connectors-h">
        <h2 id="connectors-h">Connectors</h2>
        {connectors.load.status === "loading" ? <Loading /> : null}
        {connectors.load.status === "error" ? <ErrorNotice error={connectors.load.error} onRetry={() => void connectors.refresh()} /> : null}
        {connectors.load.status === "ok" ? (
          connectors.load.data.items.length === 0 ? (
            <Empty title="No connector registered yet.">{manage ? "Register one below, then install it on the Tally PC." : null}</Empty>
          ) : (
            <ConnectorTable items={connectors.load.data.items} manage={manage} refresh={refreshAll} />
          )
        ) : null}
        {manage ? <RegisterConnector refresh={refreshAll} /> : null}
      </section>

      <section className="card" aria-labelledby="companies-h">
        <h2 id="companies-h">Tally companies</h2>
        {companies.load.status === "loading" ? <Loading /> : null}
        {companies.load.status === "error" ? <ErrorNotice error={companies.load.error} onRetry={() => void companies.refresh()} /> : null}
        {companies.load.status === "ok" ? (
          companies.load.data.items.length === 0 ? (
            <Empty title="No Tally company registered yet." />
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Company</th>
                    <th>Connector</th>
                    <th>Financial year</th>
                    <th>Approved data</th>
                    <th>Data</th>
                  </tr>
                </thead>
                <tbody>
                  {companies.load.data.items.map((c) => {
                    const fresh = freshness(c.last_successful_sync_at);
                    return (
                      <tr key={c.id}>
                        <td>
                          <strong>{c.tally_company_name}</strong>
                          {c.is_primary ? <span className="badge" style={{ marginLeft: 6 }}>Primary</span> : null}
                          {!c.is_active ? <span className="badge badge-danger" style={{ marginLeft: 6 }}>Inactive</span> : null}
                        </td>
                        <td className="small">{c.connector_name ?? "—"}</td>
                        <td className="small">
                          {c.financial_year_start ? `${formatDate(c.financial_year_start)} – ${formatDate(c.financial_year_end)}` : "—"}
                        </td>
                        <td className="small">{c.allowed_scopes.map((s) => SCOPE_LABELS[s]).join(", ")}</td>
                        <td>
                          <span className={`badge ${fresh.tone}`}>{fresh.label}</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )
        ) : null}
        {manage && connectors.load.status === "ok" ? (
          <RegisterCompany connectors={connectors.load.data.items.filter((c) => c.status === "active")} refresh={refreshAll} />
        ) : null}
      </section>

      {can("tally.sync.request") && companies.load.status === "ok" ? (
        <RequestSync companies={companies.load.data.items.filter((c) => c.is_active && c.connector_id)} />
      ) : null}

      <section className="card" aria-labelledby="runs-h">
        <h2 id="runs-h">Sync runs</h2>
        <div className="segmented" role="group" aria-label="Filter sync runs" style={{ marginBottom: 12 }}>
          {RUN_FILTERS.map((f, i) => (
            <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => { setPage(1); setFilter(i); }}>
              {f.label}
            </button>
          ))}
        </div>
        {runs.load.status === "loading" ? <Loading /> : null}
        {runs.load.status === "error" ? <ErrorNotice error={runs.load.error} onRetry={() => void runs.refresh()} /> : null}
        {runs.load.status === "ok" && runs.load.data.items.length === 0 ? <Empty title="No sync runs here." /> : null}
        {runs.load.status === "ok" && runs.load.data.items.length > 0 ? (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Requested</th>
                    <th>Company</th>
                    <th>What</th>
                    <th>Status</th>
                    <th style={{ textAlign: "right" }}>Read</th>
                    <th style={{ textAlign: "right" }}>New / changed</th>
                    <th style={{ textAlign: "right" }}>Rejected</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.load.data.items.map((r) => (
                    <tr key={r.id}>
                      <td className="small" style={{ whiteSpace: "nowrap" }}>
                        <Link className="row-link" href={`/finance/tally/runs/${r.id}`}>
                          <strong>{formatDateTime(r.requested_at)}</strong>
                        </Link>
                        <div className="muted">{r.requested_by?.full_name}</div>
                      </td>
                      <td className="small">{r.tally_company_name}</td>
                      <td className="small">
                        {r.sync_type === "test_connection" ? "Connection test" : r.data_scope.map((s) => SCOPE_LABELS[s]).join(", ")}
                      </td>
                      <td>
                        <TBadge status={r.status} label={RUN_STATUS_LABELS[r.status]} />
                        {r.open_error_count ? <div className="muted small">{r.open_error_count} open error(s)</div> : null}
                      </td>
                      <td style={{ textAlign: "right" }}>{r.records_read}</td>
                      <td style={{ textAlign: "right" }}>
                        {r.records_created} / {r.records_updated}
                      </td>
                      <td style={{ textAlign: "right" }}>{r.records_rejected}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} total={runs.load.data.meta.total} hasMore={runs.load.data.meta.has_more} noun="runs" onPage={setPage} />
          </>
        ) : null}
      </section>
    </>
  );
}

function ConnectorTable({ items, manage, refresh }: { items: Connector[]; manage: boolean; refresh: () => Promise<void> }) {
  const action = useAction(refresh);
  const [issued, setIssued] = useState<ConnectorCredential | null>(null);
  return (
    <>
      {issued ? <CredentialNotice issued={issued} onDone={() => setIssued(null)} /> : null}
      {action.error ? <ErrorNotice error={action.error} /> : null}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Connector</th>
              <th>Health</th>
              <th>Last heard</th>
              <th>Companies it sees</th>
              {manage ? <th>Credential</th> : null}
            </tr>
          </thead>
          <tbody>
            {items.map((c) => (
              <tr key={c.id}>
                <td>
                  <strong>{c.connector_name}</strong>
                  <div className="muted small">{c.last_version ? `Version ${c.last_version}` : null}</div>
                </td>
                <td>
                  <TBadge status={c.health} label={HEALTH_LABELS[c.health]} />
                  {c.revoke_reason ? <div className="muted small">{c.revoke_reason}</div> : null}
                </td>
                <td className="small">{c.last_heartbeat_at ? formatDateTime(c.last_heartbeat_at) : "—"}</td>
                <td className="small">{c.reported_companies.join(", ") || "—"}</td>
                {manage ? (
                  <td className="small">
                    {c.status === "active" ? (
                      <div className="row">
                        <button
                          type="button"
                          className="btn btn-secondary"
                          disabled={action.busy}
                          onClick={() =>
                            void action.run(async () => {
                              const { data } = await api<ConnectorCredential>(`/tally/connectors/${c.id}/rotate-credential`, {
                                method: "POST",
                                ifMatch: `"${c.version}"`,
                              });
                              setIssued(data);
                            })
                          }
                        >
                          New credential
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger"
                          disabled={action.busy}
                          onClick={() => {
                            const reason = window.prompt(`Why revoke “${c.connector_name}”? It stops working at once and its queued syncs are cancelled.`);
                            if (!reason?.trim()) return;
                            void action.run(() =>
                              api(`/tally/connectors/${c.id}/revoke`, { method: "POST", body: { reason: reason.trim() }, ifMatch: `"${c.version}"` }),
                            );
                          }}
                        >
                          Revoke
                        </button>
                      </div>
                    ) : (
                      "Revoked"
                    )}
                    {c.previous_credential_valid_until ? (
                      <div className="muted">Old credential works until {formatDateTime(c.previous_credential_valid_until)}</div>
                    ) : null}
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function CredentialNotice({ issued, onDone }: { issued: ConnectorCredential; onDone: () => void }) {
  return (
    <div className="notice notice-ok" role="status">
      <strong>Credential for “{issued.connector.connector_name}”</strong>
      <p>{issued.notice}</p>
      <p>
        Connector ID <code>{issued.connector.id}</code>
      </p>
      <p>
        <code style={{ wordBreak: "break-all" }}>{issued.credential}</code>
      </p>
      <button type="button" className="btn btn-secondary" onClick={onDone}>
        I have copied it
      </button>
    </div>
  );
}

function RegisterConnector({ refresh }: { refresh: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [issued, setIssued] = useState<ConnectorCredential | null>(null);
  const action = useAction(refresh);
  return (
    <div style={{ marginTop: 12 }}>
      {issued ? <CredentialNotice issued={issued} onDone={() => setIssued(null)} /> : null}
      <form
        className="row"
        style={{ alignItems: "flex-end" }}
        onSubmit={(e) => {
          e.preventDefault();
          void action.run(async () => {
            const { data } = await api<ConnectorCredential>("/tally/connectors", { method: "POST", body: { connector_name: name.trim() } });
            setIssued(data);
            setName("");
          });
        }}
      >
        <label style={{ flex: "1 1 240px" }}>
          New connector name
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Accounts office PC" required maxLength={120} />
        </label>
        <button className="btn btn-primary" type="submit" disabled={action.busy || !name.trim()}>
          Register connector
        </button>
      </form>
      {action.error ? <ErrorNotice error={action.error} /> : null}
    </div>
  );
}

function RegisterCompany({ connectors, refresh }: { connectors: Connector[]; refresh: () => Promise<void> }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ connector_id: "", name: "", guid: "", fy_start: "", fy_end: "", primary: false });
  const action = useAction(refresh);
  if (connectors.length === 0) return null;
  if (!open)
    return (
      <button type="button" className="btn btn-secondary" style={{ marginTop: 12 }} onClick={() => setOpen(true)}>
        Register a Tally company
      </button>
    );
  return (
    <form
      className="stack-sm"
      style={{ marginTop: 12 }}
      onSubmit={(e) => {
        e.preventDefault();
        void action
          .run(() =>
            api("/tally/companies", {
              method: "POST",
              idempotencyKey: newIdempotencyKey(),
              body: {
                connector_id: form.connector_id || connectors[0]!.id,
                tally_company_name: form.name.trim(),
                tally_company_guid: form.guid.trim() || undefined,
                financial_year_start: form.fy_start || undefined,
                financial_year_end: form.fy_end || undefined,
                is_primary: form.primary,
              },
            }),
          )
          .then((done) => done && setOpen(false));
      }}
    >
      <div className="grid">
        <label>
          Connector
          <select value={form.connector_id} onChange={(e) => setForm({ ...form, connector_id: e.target.value })}>
            {connectors.map((c) => (
              <option key={c.id} value={c.id}>
                {c.connector_name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Company name exactly as in Tally
          <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required maxLength={200} />
        </label>
        <label>
          Tally company GUID (optional)
          <input value={form.guid} onChange={(e) => setForm({ ...form, guid: e.target.value })} maxLength={120} />
        </label>
        <label>
          Financial year from
          <input type="date" value={form.fy_start} onChange={(e) => setForm({ ...form, fy_start: e.target.value })} />
        </label>
        <label>
          Financial year to
          <input type="date" value={form.fy_end} onChange={(e) => setForm({ ...form, fy_end: e.target.value })} />
        </label>
      </div>
      <label className="choice">
        <input type="checkbox" checked={form.primary} onChange={(e) => setForm({ ...form, primary: e.target.checked })} /> Primary company
      </label>
      {action.error ? <ErrorNotice error={action.error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={action.busy || !form.name.trim()}>
          Register company
        </button>
        <button className="btn btn-secondary" type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function RequestSync({ companies }: { companies: Company[] }) {
  const router = useRouter();
  const [companyId, setCompanyId] = useState("");
  const company = companies.find((c) => c.id === companyId) ?? companies[0];
  const [kind, setKind] = useState<"export_tally_data" | "test_connection">("export_tally_data");
  const [scope, setScope] = useState<RecordType[] | null>(null);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [mode, setMode] = useState<"incremental" | "full_reconciliation">("incremental");
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  if (!company) return null;
  const chosen = scope ?? company.allowed_scopes;

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const { data } = await api<SyncRun>("/tally/sync-runs", {
        method: "POST",
        idempotencyKey: newIdempotencyKey(),
        body: {
          tally_company_id: company.id,
          sync_type: kind,
          data_scope: kind === "test_connection" ? [] : chosen,
          from_date: from || undefined,
          to_date: to || undefined,
          mode,
        },
      });
      router.push(`/finance/tally/runs/${data.id}`);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card" aria-labelledby="request-h">
      <h2 id="request-h">Request a sync</h2>
      <form
        className="stack-sm"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <div className="grid">
          <label>
            Company
            <select value={company.id} onChange={(e) => { setCompanyId(e.target.value); setScope(null); }}>
              {companies.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.tally_company_name}
                </option>
              ))}
            </select>
          </label>
          <label>
            What
            <select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
              <option value="export_tally_data">Read data</option>
              <option value="test_connection">Connection test only</option>
            </select>
          </label>
          {kind === "export_tally_data" ? (
            <>
              <label>
                From (optional)
                <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
              </label>
              <label>
                To (optional)
                <input type="date" value={to} onChange={(e) => setTo(e.target.value)} />
              </label>
              <label>
                Mode
                <select value={mode} onChange={(e) => setMode(e.target.value as typeof mode)}>
                  <option value="incremental">Changes since last time</option>
                  <option value="full_reconciliation">Everything in the period</option>
                </select>
              </label>
            </>
          ) : null}
        </div>
        {kind === "export_tally_data" ? (
          <fieldset>
            <legend>Data to read</legend>
            <div className="chips">
              {company.allowed_scopes.map((s) => (
                <label key={s} className="choice">
                  <input
                    type="checkbox"
                    checked={chosen.includes(s)}
                    onChange={(e) => setScope(e.target.checked ? [...chosen, s] : chosen.filter((x) => x !== s))}
                  />{" "}
                  {SCOPE_LABELS[s]}
                </label>
              ))}
            </div>
          </fieldset>
        ) : null}
        {error ? <ErrorNotice error={error} /> : null}
        <div>
          <button className="btn btn-primary" type="submit" disabled={busy || (kind === "export_tally_data" && chosen.length === 0)}>
            Request sync
          </button>
        </div>
      </form>
    </section>
  );
}
