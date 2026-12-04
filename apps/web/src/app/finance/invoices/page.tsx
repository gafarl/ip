"use client";

import { useState } from "react";

import { Pager, ProvisionalNote, useGet } from "@/components/Tally";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { formatMoney, formatDate, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";
import type { CreditNote, Invoice, Receipt } from "@/lib/tally";

type Tab = "invoices" | "receipts" | "credit-notes";
const TABS: { key: Tab; label: string }[] = [
  { key: "invoices", label: "Sales invoices" },
  { key: "receipts", label: "Receipts" },
  { key: "credit-notes", label: "Credit notes" },
];

export default function TallyDocumentsPage() {
  const { can } = useSession();
  const canRead = can("tally.read");
  const [tab, setTab] = useState<Tab>("invoices");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [cancelled, setCancelled] = useState(false);
  const [page, setPage] = useState(1);
  const list = useGet<Paged<Invoice | Receipt | CreditNote>>(
    `/tally/${tab}`,
    { q: applied, include_cancelled: cancelled, page, page_size: 25 },
    canRead,
  );

  if (!canRead) return <NoAccess what="Tally data" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Invoices &amp; receipts</h1>
          <p className="muted">What the last syncs brought from TallyPrime: the current version of each voucher, keyed on Tally&apos;s own ID.</p>
        </div>
      </div>
      <ProvisionalNote />
      <div className="row" style={{ margin: "12px 0", alignItems: "flex-end" }}>
        <div className="segmented" role="group" aria-label="Choose document type">
          {TABS.map((t) => (
            <button key={t.key} type="button" aria-pressed={tab === t.key} onClick={() => { setPage(1); setTab(t.key); }}>
              {t.label}
            </button>
          ))}
        </div>
        <label className="choice">
          <input type="checkbox" checked={cancelled} onChange={(e) => { setPage(1); setCancelled(e.target.checked); }} /> Include cancelled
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
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Voucher number or ledger" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {list.load.status === "loading" ? <Loading /> : null}
      {list.load.status === "error" ? <ErrorNotice error={list.load.error} onRetry={() => void list.refresh()} /> : null}
      {list.load.status === "ok" && list.load.data.items.length === 0 ? <Empty title="Nothing imported here yet." /> : null}
      {list.load.status === "ok" && list.load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Voucher</th>
                  <th>Date</th>
                  <th>Ledger / customer</th>
                  <th>{tab === "invoices" ? "Due" : tab === "receipts" ? "Against bills" : "Against bill"}</th>
                  <th style={{ textAlign: "right" }}>Amount</th>
                </tr>
              </thead>
              <tbody>
                {list.load.data.items.map((v) => {
                  const number = "invoice_number" in v ? v.invoice_number : v.voucher_number;
                  const date = "invoice_date" in v ? v.invoice_date : v.voucher_date;
                  return (
                    <tr key={v.id}>
                      <td>
                        <strong>{number}</strong>
                        <div className="muted small">
                          {v.voucher_type} · FY {v.financial_year}
                          {v.is_cancelled ? <span className="badge badge-danger" style={{ marginLeft: 6 }}>Cancelled</span> : null}
                        </div>
                      </td>
                      <td className="small" style={{ whiteSpace: "nowrap" }}>{formatDate(date)}</td>
                      <td className="small">
                        {v.party_ledger_name}
                        <div className="muted">{v.organisation ? v.organisation.name : "Ledger not mapped"}</div>
                      </td>
                      <td className="small">
                        {"due_date" in v ? formatDate(v.due_date) : null}
                        {"allocations" in v
                          ? v.allocations.map((a) => `${a.bill_reference} (${formatMoney(a.amount)})`).join(", ") || "—"
                          : null}
                        {"against_bill_reference" in v ? v.against_bill_reference ?? "—" : null}
                      </td>
                      <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatMoney(v.amount)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <Pager page={page} total={list.load.data.meta.total} hasMore={list.load.data.meta.has_more} noun="vouchers" onPage={setPage} />
        </>
      ) : null}
    </>
  );
}
