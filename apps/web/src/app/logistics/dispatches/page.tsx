"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { Badge, FacilitySelect, useFacilities } from "@/components/Inventory";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { DISPATCH_STATUS_LABELS, type Dispatch, type DispatchStatus } from "@/lib/inventory";
import { formatDate, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Dispatch> };

const FILTERS: { label: string; statuses: DispatchStatus[] }[] = [
  { label: "Open", statuses: ["planned", "picking", "packed", "ready"] },
  { label: "Dispatched", statuses: ["dispatched"] },
  { label: "Cancelled", statuses: ["cancelled"] },
  { label: "All", statuses: [] },
];

export default function DispatchesPage() {
  const { can } = useSession();
  const canRead = can("logistics.dispatches.read");
  const { facilities } = useFacilities(true);
  const [filter, setFilter] = useState(0);
  const [facility, setFacility] = useState("");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Dispatch>>("/dispatches", {
        query: { status: FILTERS[filter]?.statuses, facility_id: facility, q: applied, page, page_size: 25 },
      });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [filter, facility, applied, page]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="dispatches" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Dispatches</h1>
          <p className="muted">Planning a dispatch reserves its stock; marking it dispatched issues the stock and updates the order.</p>
        </div>
        {can("logistics.dispatches.manage") ? (
          <Link className="btn btn-primary" href="/logistics/queue">
            Plan a dispatch
          </Link>
        ) : null}
      </div>
      <div className="row" style={{ marginBottom: 12, alignItems: "flex-end" }}>
        <div className="segmented" role="group" aria-label="Filter dispatches">
          {FILTERS.map((f, i) => (
            <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => { setPage(1); setFilter(i); }}>
              {f.label}
            </button>
          ))}
        </div>
        <div style={{ flex: "0 1 260px" }}>
          <FacilitySelect label="Facility" value={facility} facilities={facilities} required={false} allLabel="All facilities" onChange={(id) => { setPage(1); setFacility(id); }} />
        </div>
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
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Dispatch, order, invoice or customer" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No dispatches here." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Dispatch</th>
                  <th>Status</th>
                  <th>Facility</th>
                  <th>Date</th>
                  <th>Created</th>
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((d) => (
                  <tr key={d.id}>
                    <td>
                      <Link className="row-link" href={`/logistics/dispatches/${d.id}`}>
                        <strong>{d.dispatch_number}</strong>
                      </Link>
                      <span className="muted small"> · {d.order_number}</span>
                      <div className="muted small">{d.organisation_name}</div>
                    </td>
                    <td>
                      <Badge status={d.status} label={DISPATCH_STATUS_LABELS[d.status]} />
                    </td>
                    <td className="small">{d.facility_name}</td>
                    <td className="small">{formatDate(d.dispatch_date)}</td>
                    <td className="small" style={{ whiteSpace: "nowrap" }}>
                      {formatDateTime(d.created_at)}
                      <div className="muted">{d.created_by?.full_name}</div>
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
              Page {load.data.meta.page} · {load.data.meta.total} dispatches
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
