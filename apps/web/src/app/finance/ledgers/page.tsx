"use client";

import { useState } from "react";

import { CustomerPicker } from "@/components/Sales";
import { Pager, TBadge, useAction, useGet } from "@/components/Tally";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { api } from "@/lib/api";
import type { Organisation } from "@/lib/crm";
import { formatDateTime } from "@/lib/format";
import type { Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";
import { MAPPING_LABELS, type LedgerMap, type MappingStatus } from "@/lib/tally";

const FILTERS: { label: string; statuses: MappingStatus[] }[] = [
  { label: "To check", statuses: ["suggested", "unmapped"] },
  { label: "Confirmed", statuses: ["confirmed"] },
  { label: "Not customers", statuses: ["ignored"] },
  { label: "All", statuses: [] },
];

export default function LedgerMappingPage() {
  const { can } = useSession();
  const canRead = can("tally.read");
  const canMap = can("tally.mapping.manage");
  const [filter, setFilter] = useState(0);
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [debtorsOnly, setDebtorsOnly] = useState(false);
  const [page, setPage] = useState(1);
  const list = useGet<Paged<LedgerMap>>(
    "/tally/ledger-maps",
    { status: FILTERS[filter]?.statuses, q: applied, parent_group: debtorsOnly ? "Sundry Debtors" : undefined, page, page_size: 25 },
    canRead,
  );
  const action = useAction(list.refresh);
  const [choosing, setChoosing] = useState<string | null>(null);

  if (!canRead) return <NoAccess what="ledger mapping" />;

  const confirm = (l: LedgerMap, organisationId: string) =>
    action.run(() =>
      api(`/tally/ledger-maps/${l.id}/confirm`, { method: "POST", body: { organisation_id: organisationId }, ifMatch: `"${l.version}"` }),
    );
  const unmap = (l: LedgerMap, ignore: boolean) => {
    const reason = window.prompt(ignore ? `Why is “${l.tally_ledger_name}” not a customer?` : `Why remove the mapping of “${l.tally_ledger_name}”?`);
    if (!reason?.trim()) return;
    void action.run(() =>
      api(`/tally/ledger-maps/${l.id}/unmap`, { method: "POST", body: { reason: reason.trim(), ignore }, ifMatch: `"${l.version}"` }),
    );
  };

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Ledger mapping</h1>
          <p className="muted">
            Which customer each Tally ledger belongs to. A match on GSTIN or exact name is only a suggestion: nothing is linked until someone
            confirms it. Invoices, receipts and outstanding bills show against a customer once their ledger is confirmed.
          </p>
        </div>
      </div>
      <div className="row" style={{ marginBottom: 12, alignItems: "flex-end" }}>
        <div className="segmented" role="group" aria-label="Filter ledgers">
          {FILTERS.map((f, i) => (
            <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => { setPage(1); setFilter(i); }}>
              {f.label}
            </button>
          ))}
        </div>
        <label className="choice">
          <input type="checkbox" checked={debtorsOnly} onChange={(e) => { setPage(1); setDebtorsOnly(e.target.checked); }} /> Sundry Debtors only
        </label>
        <form
          className="row"
          style={{ flex: "1 1 260px", alignItems: "flex-end" }}
          onSubmit={(e) => {
            e.preventDefault();
            setPage(1);
            setApplied(query.trim());
          }}
        >
          <label style={{ flex: "1 1 200px" }}>
            Search
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Ledger name or GSTIN" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {action.error ? <ErrorNotice error={action.error} /> : null}
      {list.load.status === "loading" ? <Loading /> : null}
      {list.load.status === "error" ? <ErrorNotice error={list.load.error} onRetry={() => void list.refresh()} /> : null}
      {list.load.status === "ok" && list.load.data.items.length === 0 ? (
        <Empty title="No ledgers here.">Ledgers appear after a sync that reads ledgers from Tally.</Empty>
      ) : null}
      {list.load.status === "ok" && list.load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Tally ledger</th>
                  <th>Status</th>
                  <th>Customer</th>
                  {canMap ? <th>Action</th> : null}
                </tr>
              </thead>
              <tbody>
                {list.load.data.items.map((l) => (
                  <tr key={l.id}>
                    <td>
                      <strong>{l.tally_ledger_name}</strong>
                      <div className="muted small">
                        {l.parent_group ?? "—"}
                        {l.gstin ? ` · GSTIN ${l.gstin}` : ""}
                      </div>
                    </td>
                    <td>
                      <TBadge status={l.mapping_status} label={MAPPING_LABELS[l.mapping_status]} />
                    </td>
                    <td className="small">
                      {l.organisation ? (
                        <>
                          <strong>{l.organisation.name}</strong>
                          <div className="muted">
                            {l.mapped_by?.full_name}
                            {l.mapped_at ? ` · ${formatDateTime(l.mapped_at)}` : ""}
                          </div>
                        </>
                      ) : l.suggested_organisation ? (
                        <>
                          {l.suggested_organisation.name} <span className="muted">({l.suggestion_reason})</span>
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    {canMap ? (
                      <td className="small" style={{ minWidth: 220 }}>
                        {choosing === l.id ? (
                          <div className="stack-sm">
                            <CustomerPicker
                              value={null}
                              onChange={(org: Organisation | null) => {
                                if (!org) return;
                                setChoosing(null);
                                void confirm(l, org.id);
                              }}
                            />
                            <button type="button" className="btn-link" onClick={() => setChoosing(null)}>
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <div className="row">
                            {l.mapping_status === "suggested" && l.suggested_organisation ? (
                              <button
                                type="button"
                                className="btn btn-primary"
                                disabled={action.busy}
                                onClick={() => void confirm(l, l.suggested_organisation!.id)}
                              >
                                Confirm
                              </button>
                            ) : null}
                            <button type="button" className="btn btn-secondary" disabled={action.busy} onClick={() => setChoosing(l.id)}>
                              {l.mapping_status === "confirmed" ? "Change" : "Choose customer"}
                            </button>
                            {l.mapping_status === "confirmed" ? (
                              <button type="button" className="btn btn-secondary" disabled={action.busy} onClick={() => unmap(l, false)}>
                                Remove
                              </button>
                            ) : null}
                            {l.mapping_status !== "ignored" ? (
                              <button type="button" className="btn-link" disabled={action.busy} onClick={() => unmap(l, true)}>
                                Not a customer
                              </button>
                            ) : null}
                          </div>
                        )}
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} total={list.load.data.meta.total} hasMore={list.load.data.meta.has_more} noun="ledgers" onPage={setPage} />
        </>
      ) : null}
    </>
  );
}
