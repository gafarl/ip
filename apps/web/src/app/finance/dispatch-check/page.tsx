"use client";

import Link from "next/link";
import { useState } from "react";

import { Pager, ProvisionalNote, TBadge, useGet } from "@/components/Tally";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { formatDateTime } from "@/lib/format";
import { formatMoney } from "@/lib/sales";
import { useSession } from "@/lib/session";
import { MATCH_LABELS, type DispatchInvoicePage, type DispatchMatch } from "@/lib/tally";

const ORDER: DispatchMatch[] = ["not_in_tally", "customer_mismatch", "cancelled_in_tally", "no_invoice_reference", "matched"];

export default function DispatchCheckPage() {
  const { can } = useSession();
  const canRead = can("tally.read");
  const [match, setMatch] = useState<DispatchMatch | "">("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const list = useGet<DispatchInvoicePage>(
    "/tally/reconciliation/dispatch-invoices",
    { match: match || undefined, from_date: from || undefined, to_date: to || undefined, page, page_size: 25 },
    canRead,
  );

  if (!canRead) return <NoAccess what="the dispatch check" />;
  const counts = list.load.status === "ok" ? list.load.data.counts : {};

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Dispatch check</h1>
          <p className="muted">
            Every dispatched consignment against TallyPrime: is the invoice number on the dispatch an invoice in Tally, for the same customer,
            and not cancelled? Numbers are compared ignoring case and spaces.
          </p>
        </div>
      </div>
      <ProvisionalNote />
      <div className="row" style={{ margin: "12px 0", alignItems: "flex-end" }}>
        <div className="segmented" role="group" aria-label="Filter by result">
          <button type="button" aria-pressed={match === ""} onClick={() => { setPage(1); setMatch(""); }}>
            All
          </button>
          {ORDER.map((m) => (
            <button key={m} type="button" aria-pressed={match === m} onClick={() => { setPage(1); setMatch(m); }}>
              {MATCH_LABELS[m]} ({counts[m] ?? 0})
            </button>
          ))}
        </div>
        <label>
          Dispatched from
          <input type="date" value={from} onChange={(e) => { setPage(1); setFrom(e.target.value); }} />
        </label>
        <label>
          to
          <input type="date" value={to} onChange={(e) => { setPage(1); setTo(e.target.value); }} />
        </label>
      </div>
      {list.load.status === "loading" ? <Loading /> : null}
      {list.load.status === "error" ? <ErrorNotice error={list.load.error} onRetry={() => void list.refresh()} /> : null}
      {list.load.status === "ok" && list.load.data.items.length === 0 ? <Empty title="No dispatches here." /> : null}
      {list.load.status === "ok" && list.load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Dispatch</th>
                  <th>Customer</th>
                  <th>Invoice no. on dispatch</th>
                  <th>Result</th>
                  <th>Tally invoice</th>
                </tr>
              </thead>
              <tbody>
                {list.load.data.items.map((r) => (
                  <tr key={r.dispatch_id}>
                    <td className="small">
                      <Link className="row-link" href={`/logistics/dispatches/${r.dispatch_id}`}>
                        <strong>{r.dispatch_number}</strong>
                      </Link>
                      <div className="muted">
                        {r.order_number}
                        {r.dispatched_at ? ` · ${formatDateTime(r.dispatched_at)}` : ""}
                      </div>
                    </td>
                    <td className="small">{r.customer.name}</td>
                    <td className="small">{r.invoice_reference ?? "—"}</td>
                    <td>
                      <TBadge status={r.match} label={MATCH_LABELS[r.match]} />
                    </td>
                    <td className="small">
                      {r.invoice ? (
                        <>
                          {r.invoice.invoice_number} · {formatMoney(r.invoice.amount)}
                          <div className="muted">
                            {r.invoice.party_ledger_name}
                            {r.invoice.organisation ? ` → ${r.invoice.organisation.name}` : " (ledger not mapped)"}
                          </div>
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} total={list.load.data.meta.total} hasMore={list.load.data.meta.has_more} noun="dispatches" onPage={setPage} />
        </>
      ) : null}
    </>
  );
}
