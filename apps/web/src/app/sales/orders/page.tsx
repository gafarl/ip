"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { StatusBadge } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { ORDER_STATUS_LABELS, formatDate, formatMoney, type OrderStatus, type Paged, type SalesOrder } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<SalesOrder> };

const FILTERS: { label: string; statuses: OrderStatus[] }[] = [
  { label: "Open", statuses: ["draft", "pending_approval", "confirmed", "partially_fulfilled", "on_hold"] },
  { label: "Confirmed", statuses: ["confirmed", "partially_fulfilled"] },
  { label: "Fulfilled", statuses: ["fulfilled"] },
  { label: "On hold", statuses: ["on_hold"] },
  { label: "Cancelled", statuses: ["cancelled"] },
  { label: "All", statuses: [] },
];

export default function OrdersPage() {
  const { can } = useSession();
  const canRead = can("sales.orders.read");
  const [filter, setFilter] = useState(0);
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<SalesOrder>>("/sales-orders", {
        query: { status: FILTERS[filter]?.statuses, q: applied, page, page_size: 25 },
      });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [filter, applied, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="sales orders" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Sales orders</h1>
          <p className="muted">Orders from accepted quotations or entered directly. Dispatches are planned from Dispatch &amp; Logistics; invoicing stays in Tally.</p>
        </div>
        {can("sales.orders.manage") ? (
          <Link className="btn btn-primary" href="/sales/orders/new">
            New order
          </Link>
        ) : null}
      </div>
      <div className="row" style={{ marginBottom: 12 }}>
        <div className="segmented" role="group" aria-label="Filter orders">
          {FILTERS.map((f, i) => (
            <button
              key={f.label}
              type="button"
              aria-pressed={filter === i}
              onClick={() => {
                setPage(1);
                setFilter(i);
              }}
            >
              {f.label}
            </button>
          ))}
        </div>
        <form
          className="row"
          style={{ flex: "1 1 260px" }}
          onSubmit={(e) => {
            e.preventDefault();
            setPage(1);
            setApplied(query.trim());
          }}
        >
          <label style={{ flex: "1 1 200px" }}>
            <span className="sr-only">Search</span>
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Order, PO number or customer" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No orders here." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Status</th>
                  <th style={{ textAlign: "right" }}>Total</th>
                  <th>Order date</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((q) => (
                  <tr key={q.id}>
                    <td>
                      <Link className="row-link" href={`/sales/orders/${q.id}`}>
                        <strong>{q.order_number}</strong>
                      </Link>
                      {q.customer_po_number ? <span className="muted small"> · PO {q.customer_po_number}</span> : null}
                      <div className="muted small">{q.organisation_name}</div>
                    </td>
                    <td>
                      <StatusBadge status={q.status} label={ORDER_STATUS_LABELS[q.status]} />
                    </td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatMoney(q.total)}</td>
                    <td className="small">{formatDate(q.order_date)}</td>
                    <td className="small" style={{ whiteSpace: "nowrap" }}>
                      {formatDateTime(q.created_at)}
                      <div className="muted">{q.created_by?.full_name}</div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="row" style={{ marginTop: 12, alignItems: "center" }}>
            <button className="btn btn-secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span className="muted small">
              Page {load.data.meta.page} · {load.data.meta.total} orders
            </span>
            <button className="btn btn-secondary" disabled={!load.data.meta.has_more} onClick={() => setPage(page + 1)}>
              Next
            </button>
          </div>
        </>
      ) : null}
    </>
  );
}
