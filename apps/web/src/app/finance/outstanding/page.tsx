"use client";

import Link from "next/link";
import { useState } from "react";

import { Pager, ProvisionalNote, useGet } from "@/components/Tally";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { formatDate, formatMoney } from "@/lib/sales";
import { useSession } from "@/lib/session";
import type { OutstandingPage } from "@/lib/tally";

export default function OutstandingBillsPage() {
  const { can } = useSession();
  const canRead = can("tally.read");
  const [overdue, setOverdue] = useState(false);
  const [page, setPage] = useState(1);
  const list = useGet<OutstandingPage>("/tally/outstanding", { overdue_only: overdue, page, page_size: 50 }, canRead);

  if (!canRead) return <NoAccess what="outstanding bills" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Outstanding bills</h1>
          <p className="muted">
            Bills still unpaid, as TallyPrime reported them in the latest sync. Use it to follow up, not as the ledger: Tally is the book of
            record.
          </p>
        </div>
      </div>
      <ProvisionalNote />
      <div className="row" style={{ margin: "12px 0", alignItems: "center" }}>
        <label className="choice">
          <input type="checkbox" checked={overdue} onChange={(e) => { setPage(1); setOverdue(e.target.checked); }} /> Overdue only
        </label>
        {list.load.status === "ok" && list.load.data.as_of_date ? (
          <span className="muted small">
            As of {formatDate(list.load.data.as_of_date)} ·{" "}
            {list.load.data.sync_run_id ? <Link href={`/finance/tally/runs/${list.load.data.sync_run_id}`}>from this sync</Link> : null} · total
            pending <strong>{formatMoney(list.load.data.total_pending)}</strong>
          </span>
        ) : null}
      </div>
      {list.load.status === "loading" ? <Loading /> : null}
      {list.load.status === "error" ? <ErrorNotice error={list.load.error} onRetry={() => void list.refresh()} /> : null}
      {list.load.status === "ok" && !list.load.data.sync_run_id ? (
        <Empty title="No outstanding bills imported yet.">Request a sync that includes outstanding bills.</Empty>
      ) : null}
      {list.load.status === "ok" && list.load.data.sync_run_id && list.load.data.items.length === 0 ? <Empty title="Nothing outstanding here." /> : null}
      {list.load.status === "ok" && list.load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Customer / ledger</th>
                  <th>Bill</th>
                  <th>Due</th>
                  <th style={{ textAlign: "right" }}>Bill amount</th>
                  <th style={{ textAlign: "right" }}>Pending</th>
                </tr>
              </thead>
              <tbody>
                {list.load.data.items.map((b) => (
                  <tr key={`${b.party_ledger_name}/${b.bill_reference}`}>
                    <td className="small">
                      <strong>{b.organisation?.name ?? b.party_ledger_name}</strong>
                      {b.organisation ? null : <div className="muted">Ledger not mapped</div>}
                    </td>
                    <td className="small">
                      {b.bill_reference}
                      <div className="muted">{formatDate(b.bill_date)}</div>
                    </td>
                    <td className="small" style={{ whiteSpace: "nowrap" }}>
                      {formatDate(b.due_date)}
                      {b.days_overdue ? <div><span className="badge badge-danger">{b.days_overdue} {b.days_overdue === 1 ? "day" : "days"} overdue</span></div> : null}
                    </td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatMoney(b.original_amount)}</td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                      <strong>{formatMoney(b.pending_amount)}</strong>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager page={page} total={list.load.data.meta.total} hasMore={list.load.data.meta.has_more} noun="bills" onPage={setPage} />
        </>
      ) : null}
    </>
  );
}
