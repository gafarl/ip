"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { StatusBadge } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatQty, isZero, type Fulfilment } from "@/lib/inventory";
import { ORDER_STATUS_LABELS, type OrderStatus, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Fulfilment> };

export default function DispatchQueuePage() {
  const { can } = useSession();
  const canManage = can("logistics.dispatches.manage");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Fulfilment>>("/dispatch-queue", { query: { q: applied, page, page_size: 25 } });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [applied, page]);

  useEffect(() => {
    if (!canManage) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canManage]);

  if (!canManage) return <NoAccess what="the dispatch queue" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Ready to dispatch</h1>
          <p className="muted">Confirmed and part-fulfilled orders, soonest requested delivery first. Orders on hold are shown but cannot be dispatched.</p>
        </div>
      </div>
      <form
        className="row"
        style={{ marginBottom: 12 }}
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
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="Nothing waiting for dispatch." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Order</th>
                  <th>Lines left to dispatch</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((f) => {
                  const open = f.lines.filter((l) => !isZero(l.remaining));
                  return (
                    <tr key={f.order_id}>
                      <td>
                        <Link className="row-link" href={`/sales/orders/${f.order_id}`}>
                          <strong>{f.order_number}</strong>
                        </Link>{" "}
                        <StatusBadge status={f.status} label={ORDER_STATUS_LABELS[f.status as OrderStatus] ?? f.status} />
                        <div className="muted small">{f.organisation_name}</div>
                      </td>
                      <td className="small">
                        {open.length === 0 ? (
                          <span className="muted">All lines are in open dispatches.</span>
                        ) : (
                          open.map((l) => (
                            <div key={l.order_item_id}>
                              {l.sku}: <strong>{formatQty(l.remaining)}</strong>
                              {!isZero(l.in_open_dispatches) ? <span className="muted"> ({formatQty(l.in_open_dispatches)} planned)</span> : null}
                            </div>
                          ))
                        )}
                      </td>
                      <td>
                        {f.dispatchable && open.length > 0 ? (
                          <Link className="btn btn-primary" href={`/logistics/dispatches/new?order=${f.order_id}`}>
                            Plan dispatch
                          </Link>
                        ) : null}
                      </td>
                    </tr>
                  );
                })}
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
