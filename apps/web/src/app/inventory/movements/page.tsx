"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { FacilitySelect, useFacilities } from "@/components/Inventory";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { MOVEMENT_LABELS, formatQty, type Movement, type MovementType } from "@/lib/inventory";
import type { Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Movement> };

function referenceLink(m: Movement) {
  if (!m.reference_number) return null;
  if (m.reference_type === "dispatch" && m.reference_id) return <Link href={`/logistics/dispatches/${m.reference_id}`}>{m.reference_number}</Link>;
  return m.reference_number;
}

export default function MovementsPage() {
  const { can } = useSession();
  const canRead = can("inventory.read");
  const { facilities } = useFacilities(true);
  const [facility, setFacility] = useState("");
  const [type, setType] = useState<MovementType | "">("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Movement>>("/inventory/movements", {
        query: { facility_id: facility, movement_type: type, from_date: from, to_date: to, page, page_size: 50 },
      });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [facility, type, from, to, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="the stock ledger" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Stock ledger</h1>
          <p className="muted">Every receipt, transfer, adjustment and dispatch. Entries are never edited or deleted; mistakes are corrected by an adjustment.</p>
        </div>
      </div>
      <div className="grid" style={{ marginBottom: 12 }}>
        <FacilitySelect label="Facility" value={facility} facilities={facilities} required={false} allLabel="All facilities" onChange={(id) => { setPage(1); setFacility(id); }} />
        <label>
          Type
          <select value={type} onChange={(e) => { setPage(1); setType(e.target.value as MovementType | ""); }}>
            <option value="">All types</option>
            {Object.entries(MOVEMENT_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label>
          From
          <input type="date" value={from} onChange={(e) => { setPage(1); setFrom(e.target.value); }} />
        </label>
        <label>
          To
          <input type="date" value={to} onChange={(e) => { setPage(1); setTo(e.target.value); }} />
        </label>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No movements match." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>When</th>
                  <th>Type</th>
                  <th>Product</th>
                  <th>Facility</th>
                  <th style={{ textAlign: "right" }}>Quantity</th>
                  <th>Reference</th>
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((m) => (
                  <tr key={m.id}>
                    <td className="small" style={{ whiteSpace: "nowrap" }}>
                      {formatDateTime(m.recorded_at)}
                      <div className="muted">{m.created_by?.full_name}</div>
                    </td>
                    <td className="small">{MOVEMENT_LABELS[m.movement_type] ?? m.movement_type}</td>
                    <td>
                      {m.sku}
                      {m.batch_number ? <div className="muted small">Batch {m.batch_number}</div> : null}
                    </td>
                    <td className="small">{m.facility_name}</td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                      <strong>{m.direction === "in" ? "+" : "−"}</strong> {formatQty(m.quantity)}
                    </td>
                    <td className="small">
                      {referenceLink(m)}
                      {m.notes ? <div className="muted">{m.notes}</div> : null}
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
              Page {load.data.meta.page} · {load.data.meta.total} entries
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
