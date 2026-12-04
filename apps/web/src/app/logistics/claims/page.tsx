"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { DBadge } from "@/components/Delivery";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { CLAIM_STATUS_LABELS, CLAIM_TYPE_LABELS, type Claim, type ClaimStatus } from "@/lib/delivery";
import { formatDateTime } from "@/lib/format";
import { formatMoney, type Paged } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<Claim> };

const FILTERS: { label: string; statuses: ClaimStatus[] }[] = [
  { label: "To decide", statuses: ["open", "under_review"] },
  { label: "To settle", statuses: ["approved"] },
  { label: "Done", statuses: ["rejected", "settled", "closed"] },
  { label: "All", statuses: [] },
];

export default function ClaimsPage() {
  const { can } = useSession();
  const canRead = can("logistics.shipments.read");
  const [filter, setFilter] = useState(0);
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [page, setPage] = useState(1);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<Claim>>("/claims", { query: { status: FILTERS[filter]?.statuses, q: applied, page, page_size: 25 } });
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

  if (!canRead) return <NoAccess what="claims" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Delivery claims</h1>
          <p className="muted">
            Shortage, damage and non-delivery claims. A claim records the decision; credit notes and refunds are made in Tally and their reference
            noted here. Raise a claim from its shipment.
          </p>
        </div>
      </div>
      <div className="row" style={{ marginBottom: 12, alignItems: "flex-end" }}>
        <div className="segmented" role="group" aria-label="Filter claims">
          {FILTERS.map((f, i) => (
            <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => { setPage(1); setFilter(i); }}>
              {f.label}
            </button>
          ))}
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
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Claim, shipment, order or customer" />
          </label>
          <button className="btn btn-secondary" type="submit">
            Search
          </button>
        </form>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No claims here." /> : null}
      {load.status === "ok" && load.data.items.length > 0 ? (
        <>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Claim</th>
                  <th>Type</th>
                  <th>Status</th>
                  <th style={{ textAlign: "right" }}>Claimed</th>
                  <th style={{ textAlign: "right" }}>Approved</th>
                  <th>Raised</th>
                </tr>
              </thead>
              <tbody>
                {load.data.items.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <Link className="row-link" href={`/logistics/claims/${c.id}`}>
                        <strong>{c.claim_number}</strong>
                      </Link>
                      <span className="muted small"> · {c.shipment_number}</span>
                      <div className="muted small">{c.organisation_name}</div>
                    </td>
                    <td className="small">{CLAIM_TYPE_LABELS[c.claim_type]}</td>
                    <td>
                      <DBadge status={c.status} label={CLAIM_STATUS_LABELS[c.status]} />
                    </td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatMoney(c.claimed_amount)}</td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatMoney(c.approved_amount)}</td>
                    <td className="small" style={{ whiteSpace: "nowrap" }}>
                      {formatDateTime(c.created_at)}
                      <div className="muted">{c.raised_by?.full_name}</div>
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
              Page {load.data.meta.page} · {load.data.meta.total} claims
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
