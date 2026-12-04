"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Badge } from "@/components/Inventory";
import { TRANSPORT_LABELS, deliveryTone } from "@/lib/delivery";
import { ApiError, api } from "@/lib/api";
import { DISPATCH_STATUS_LABELS, formatQty, isZero, type Dispatch, type Fulfilment } from "@/lib/inventory";
import { formatDate, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

/** Fulfilment and dispatches on the order page. Shown once an order is confirmed. */
export function OrderDispatches({ orderId, refreshKey }: { orderId: string; refreshKey: number }) {
  const { can } = useSession();
  const canSeeDispatches = can("logistics.dispatches.read");
  const canPlan = can("logistics.dispatches.manage");
  const [fulfilment, setFulfilment] = useState<Fulfilment | null>(null);
  const [dispatches, setDispatches] = useState<Dispatch[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Fulfilment>(`/sales-orders/${orderId}/fulfilment`)
      .then(({ data }) => setFulfilment(data))
      .catch((err) => setError(err instanceof ApiError ? err.message : "Could not load fulfilment."));
    if (canSeeDispatches) {
      api<Paged<Dispatch>>("/dispatches", { query: { order_id: orderId, page_size: 100 } })
        .then(({ data }) => setDispatches(data.items))
        .catch(() => setDispatches([]));
    }
  }, [orderId, refreshKey, canSeeDispatches]);

  if (error) return null;
  if (!fulfilment) return null;
  const anyLeft = fulfilment.lines.some((l) => !isZero(l.remaining));

  return (
    <section className="card">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
        <h2 className="section">Fulfilment</h2>
        {canPlan && fulfilment.dispatchable && anyLeft ? (
          <Link className="btn btn-primary no-print" href={`/logistics/dispatches/new?order=${orderId}`}>
            Plan dispatch
          </Link>
        ) : null}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th style={{ textAlign: "right" }}>Ordered</th>
              <th style={{ textAlign: "right" }}>Planned</th>
              <th style={{ textAlign: "right" }}>Dispatched</th>
              <th style={{ textAlign: "right" }}>Left</th>
            </tr>
          </thead>
          <tbody>
            {fulfilment.lines.map((l) => (
              <tr key={l.order_item_id}>
                <td>{l.sku}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatQty(l.ordered)}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{isZero(l.in_open_dispatches) ? "—" : formatQty(l.in_open_dispatches)}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{isZero(l.dispatched) ? "—" : formatQty(l.dispatched)}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                  <strong>{isZero(l.remaining) ? "—" : formatQty(l.remaining)}</strong>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {dispatches.length > 0 ? (
        <>
          <h3 className="small muted" style={{ marginTop: 12 }}>
            Dispatches
          </h3>
          <ul className="stack-sm" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {dispatches.map((d) => (
              <li key={d.id}>
                <Link href={`/logistics/dispatches/${d.id}`}>{d.dispatch_number}</Link> <Badge status={d.status} label={DISPATCH_STATUS_LABELS[d.status]} />
                <span className="muted small">
                  {" "}
                  · {d.facility_name}
                  {d.dispatch_date ? ` · ${formatDate(d.dispatch_date)}` : ""}
                </span>
                {d.shipment_id ? (
                  <span className="small">
                    {" "}
                    · <Link href={`/logistics/shipments/${d.shipment_id}`}>{d.shipment_number}</Link>{" "}
                    {d.shipment_status ? <span className={`badge ${deliveryTone(d.shipment_status)}`}>{TRANSPORT_LABELS[d.shipment_status]}</span> : null}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </section>
  );
}
