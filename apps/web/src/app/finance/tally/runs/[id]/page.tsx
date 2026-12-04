"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Pager, TBadge, useAction, useGet } from "@/components/Tally";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { formatDate, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";
import { RECON_LABELS, RUN_STATUS_LABELS, SCOPE_LABELS, canCancel, isActive, type SyncError, type SyncRun } from "@/lib/tally";

export default function SyncRunPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const canRead = can("tally.read");
  const run = useGet<SyncRun>(`/tally/sync-runs/${id}`, undefined, canRead);
  const [page, setPage] = useState(1);
  const errors = useGet<Paged<SyncError>>("/tally/sync-errors", { sync_run_id: id, page, page_size: 20 }, canRead);
  const refresh = async () => {
    await Promise.all([run.refresh(), errors.refresh()]);
  };
  const action = useAction(refresh);
  const active = run.load.status === "ok" && isActive(run.load.data);
  const reload = run.refresh;

  // While the connector is working, look again every few seconds.
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => void reload(), 5000);
    return () => window.clearInterval(timer);
  }, [active, reload]);

  if (!canRead) return <NoAccess what="the Tally integration" />;
  if (run.load.status === "loading") return <Loading />;
  if (run.load.status === "error") return <ErrorNotice error={run.load.error} onRetry={() => void run.refresh()} />;
  const r = run.load.data;

  return (
    <>
      <p className="small">
        <Link href="/finance/tally">← Tally sync</Link>
      </p>
      <div className="page-header">
        <div>
          <h1>
            {r.sync_type === "test_connection" ? "Connection test" : "Sync"} · {r.tally_company_name}
          </h1>
          <p className="muted">
            Requested {formatDateTime(r.requested_at)} by {r.requested_by?.full_name ?? "—"}
          </p>
        </div>
        <div className="row">
          <TBadge status={r.status} label={RUN_STATUS_LABELS[r.status]} />
          {can("tally.sync.request") && canCancel(r) ? (
            <button
              type="button"
              className="btn btn-danger"
              disabled={action.busy}
              onClick={() => {
                const reason = window.prompt("Why cancel this sync?");
                if (!reason?.trim()) return;
                void action.run(() => api(`/tally/sync-runs/${r.id}/cancel`, { method: "POST", body: { reason: reason.trim() } }));
              }}
            >
              Cancel sync
            </button>
          ) : null}
        </div>
      </div>
      {action.error ? <ErrorNotice error={action.error} /> : null}
      {r.status === "queued" ? (
        <div className="notice notice-warn">Waiting for the connector on the Tally PC to collect this request. It checks in about once a minute.</div>
      ) : null}
      {r.error_summary ? (
        <div className={`notice ${r.status === "failed" ? "notice-error" : "notice-warn"}`}>
          <strong>{r.status === "failed" ? "Failed" : "Needs a look"}:</strong> {r.error_summary}
        </div>
      ) : null}

      <section className="card">
        <dl className="kv">
          <dt>Data</dt>
          <dd>{r.sync_type === "test_connection" ? "None (connection test)" : r.data_scope.map((s) => SCOPE_LABELS[s]).join(", ")}</dd>
          <dt>Period</dt>
          <dd>{r.from_date || r.to_date ? `${formatDate(r.from_date)} – ${formatDate(r.to_date)}` : "Not limited"}</dd>
          <dt>Mode</dt>
          <dd>{r.mode === "incremental" ? "Changes since last time" : "Everything in the period"}</dd>
          <dt>Started</dt>
          <dd>{r.started_at ? formatDateTime(r.started_at) : "—"}</dd>
          <dt>Finished</dt>
          <dd>{r.completed_at ? formatDateTime(r.completed_at) : "—"}</dd>
          <dt>Records</dt>
          <dd>
            {r.records_read} read · {r.records_created} new · {r.records_updated} changed · {r.records_rejected} rejected
          </dd>
        </dl>
      </section>

      {r.reconciliation && r.reconciliation.length > 0 ? (
        <section className="card" aria-labelledby="recon-h">
          <h2 id="recon-h">Does it add up?</h2>
          <p className="muted small">
            The connector sends how many records (and what total) it read from Tally; this compares them with what was imported here.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Data</th>
                  <th style={{ textAlign: "right" }}>Tally count</th>
                  <th style={{ textAlign: "right" }}>Imported</th>
                  <th style={{ textAlign: "right" }}>Tally total</th>
                  <th style={{ textAlign: "right" }}>Imported total</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {r.reconciliation.map((x) => (
                  <tr key={x.record_type}>
                    <td>{SCOPE_LABELS[x.record_type] ?? x.record_type}</td>
                    <td style={{ textAlign: "right" }}>{x.expected_count ?? "—"}</td>
                    <td style={{ textAlign: "right" }}>{x.actual_count}</td>
                    <td style={{ textAlign: "right" }}>{x.expected_amount ?? "—"}</td>
                    <td style={{ textAlign: "right" }}>{x.actual_amount ?? "—"}</td>
                    <td>
                      <TBadge status={x.status} label={RECON_LABELS[x.status]} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}

      <section className="card" aria-labelledby="errors-h">
        <h2 id="errors-h">Errors</h2>
        {errors.load.status === "loading" ? <Loading /> : null}
        {errors.load.status === "error" ? <ErrorNotice error={errors.load.error} /> : null}
        {errors.load.status === "ok" && errors.load.data.items.length === 0 ? <Empty title="No errors." /> : null}
        {errors.load.status === "ok" && errors.load.data.items.length > 0 ? (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Record</th>
                    <th>Problem</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {errors.load.data.items.map((e) => (
                    <tr key={e.id}>
                      <td className="small">
                        {e.record_type ? SCOPE_LABELS[e.record_type] ?? e.record_type : "Run"}
                        {e.external_record_key ? <div className="muted"><code>{e.external_record_key}</code></div> : null}
                      </td>
                      <td className="small">
                        <code>{e.error_code}</code> {e.error_message}
                      </td>
                      <td className="small">
                        {e.resolved_at ? (
                          <>
                            Resolved by {e.resolved_by?.full_name} · {formatDateTime(e.resolved_at)}
                            <div className="muted">{e.resolution_note}</div>
                          </>
                        ) : can("tally.mapping.manage") ? (
                          <button
                            type="button"
                            className="btn btn-secondary"
                            disabled={action.busy}
                            onClick={() => {
                              const note = window.prompt("What was done about it? (e.g. corrected in Tally, will come in the next sync)");
                              if (!note?.trim()) return;
                              void action.run(() => api(`/tally/sync-errors/${e.id}/resolve`, { method: "POST", body: { note: note.trim() } }));
                            }}
                          >
                            Mark resolved
                          </button>
                        ) : (
                          "Open"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} total={errors.load.data.meta.total} hasMore={errors.load.data.meta.has_more} noun="errors" onPage={setPage} />
          </>
        ) : null}
      </section>

      {r.batches && r.batches.length > 0 ? (
        <section className="card" aria-labelledby="batches-h">
          <h2 id="batches-h">Uploaded batches</h2>
          <p className="muted small">Raw uploads are kept for 30 days for troubleshooting, then deleted; this list stays.</p>
          <ul className="small">
            {r.batches.map((b) => (
              <li key={b.batch_no}>
                #{b.batch_no} · {b.record_type ? SCOPE_LABELS[b.record_type] ?? b.record_type : "—"} · {b.record_count} records ·{" "}
                {formatDateTime(b.received_at)}
                {b.purged ? " · deleted" : ""}
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}
