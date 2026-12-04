"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { DBadge, FileLink, FilePicker } from "@/components/Delivery";
import { ReasonButton } from "@/components/Sales";
import { ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import {
  CLAIM_STATUS_LABELS,
  CLAIM_TYPE_LABELS,
  RESOLUTION_LABELS,
  claimActions,
  uploadFile,
  type Claim,
  type Resolution,
} from "@/lib/delivery";
import { formatDateTime } from "@/lib/format";
import { formatMoney, type StatusChange } from "@/lib/sales";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; claim: Claim };

export default function ClaimPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useSession();
  const canRead = can("logistics.shipments.read");
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [tick, setTick] = useState(0);

  const refresh = useCallback(async () => {
    try {
      const { data } = await api<Claim>(`/claims/${id}`);
      setLoad({ status: "ok", claim: data });
      setTick((t) => t + 1);
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [id]);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="claims" />;
  if (load.status === "loading") return <Loading />;
  if (load.status === "error") {
    return load.error.status === 404 ? (
      <div className="notice notice-warn" role="alert">
        <strong>Claim not found.</strong>
        <p>
          It may not exist, or it is outside your facilities. <Link href="/logistics/claims">Back to claims</Link>
        </p>
      </div>
    ) : (
      <ErrorNotice error={load.error} onRetry={() => void refresh()} />
    );
  }
  return <ClaimView key={load.claim.version} claim={load.claim} tick={tick} refresh={refresh} />;
}

function ClaimView({ claim: c, tick, refresh }: { claim: Claim; tick: number; refresh: () => Promise<void> }) {
  const { can, state } = useSession();
  const me = state.status === "signed-in" ? state.me.employee_id : undefined;
  const canDecide = can("logistics.claims.decide");
  const actions = claimActions(c.status);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [deciding, setDeciding] = useState(false);

  async function act(path: string, body: unknown) {
    setBusy(true);
    setError(null);
    try {
      await api(`/claims/${c.id}${path}`, { method: "POST", body, ifMatch: `"${c.version}"` });
      await refresh();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
      if (err.status === 412) await refresh();
    } finally {
      setBusy(false);
    }
  }

  const ownClaim = c.raised_by?.id === me;
  return (
    <>
      <div className="page-header">
        <div>
          <p className="small">
            <Link href="/logistics/claims">Claims</Link>
          </p>
          <h1>{c.claim_number}</h1>
          <p className="muted">
            <Link href={`/logistics/shipments/${c.shipment_id}`}>{c.shipment_number}</Link> · {c.order_number} · {c.organisation_name} ·{" "}
            <DBadge status={c.status} label={CLAIM_STATUS_LABELS[c.status]} />
          </p>
        </div>
      </div>
      <div className="split">
        <div className="stack">
          <section className="card stack-sm">
            <h2 className="section">{CLAIM_TYPE_LABELS[c.claim_type]}</h2>
            <p style={{ whiteSpace: "pre-wrap" }}>{c.description}</p>
            <dl className="kv">
              <dt>Claimed</dt>
              <dd>{formatMoney(c.claimed_amount)}</dd>
              <dt>Raised</dt>
              <dd>
                {formatDateTime(c.created_at)} · {c.raised_by?.full_name ?? "—"}
              </dd>
              {c.decided_at ? (
                <>
                  <dt>Decision</dt>
                  <dd>
                    {c.status === "rejected" ? "Rejected" : `Approved · ${c.resolution_type ? RESOLUTION_LABELS[c.resolution_type] : ""}`}
                    {c.approved_amount ? ` · ${formatMoney(c.approved_amount)}` : ""} · {c.decided_by?.full_name ?? "—"}, {formatDateTime(c.decided_at)}
                    {c.decision_note ? <div className="small">{c.decision_note}</div> : null}
                  </dd>
                </>
              ) : null}
              {c.settled_at ? (
                <>
                  <dt>Settled</dt>
                  <dd>
                    {c.settlement_reference} · {c.settled_by?.full_name ?? "—"}, {formatDateTime(c.settled_at)}
                  </dd>
                </>
              ) : null}
              {c.closed_at ? (
                <>
                  <dt>Closed</dt>
                  <dd>
                    {formatDateTime(c.closed_at)}
                    {c.close_note ? ` · ${c.close_note}` : ""}
                  </dd>
                </>
              ) : null}
            </dl>
          </section>
          <Evidence claim={c} refresh={refresh} />
          <History claimId={c.id} tick={tick} />
        </div>
        <div className="stack">
          {canDecide && actions.length > 0 ? (
            <section className="card stack-sm no-print">
              <h2 className="section">Next step</h2>
              {ownClaim && actions.includes("decide") ? <p className="muted small">You raised this claim, so someone else decides it.</p> : null}
              {deciding ? (
                <DecideForm busy={busy} onCancel={() => setDeciding(false)} onSubmit={async (body) => { await act("/decide", body); setDeciding(false); }} />
              ) : (
                <div className="row">
                  {actions.includes("review") ? (
                    <button className="btn btn-secondary" type="button" disabled={busy} onClick={() => void act("/review", {})}>
                      Start review
                    </button>
                  ) : null}
                  {actions.includes("decide") && !ownClaim ? (
                    <button className="btn btn-primary" type="button" disabled={busy} onClick={() => setDeciding(true)}>
                      Decide
                    </button>
                  ) : null}
                  {actions.includes("settle") ? (
                    <ReasonButton
                      label="Record settlement"
                      prompt="Tally reference for the credit note, replacement or refund"
                      onConfirm={(ref) => act("/settle", { settlement_reference: ref })}
                    />
                  ) : null}
                  {actions.includes("close") ? <ReasonButton label="Close claim" prompt="Why is the claim closed?" onConfirm={(reason) => act("/close", { reason })} /> : null}
                </div>
              )}
              {c.status === "approved" ? <p className="muted small">Raise the credit note or refund in Tally first, then record its reference here.</p> : null}
              {error ? <ErrorNotice error={error} /> : null}
            </section>
          ) : null}
        </div>
      </div>
    </>
  );
}

function DecideForm({ busy, onSubmit, onCancel }: { busy: boolean; onSubmit: (body: Record<string, unknown>) => Promise<void>; onCancel: () => void }) {
  const [decision, setDecision] = useState<"approved" | "rejected">("approved");
  const [resolution, setResolution] = useState<Resolution>("credit_note");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const amountOk = !amount.trim() || /^\d+(\.\d{1,2})?$/.test(amount.trim());
  return (
    <form
      className="stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        const body: Record<string, unknown> = { decision, note: note.trim() };
        if (decision === "approved") {
          body.resolution_type = resolution;
          if (amount.trim()) body.approved_amount = { amount: amount.trim(), currency: "INR" };
        }
        await onSubmit(body);
      }}
    >
      <div className="segmented" role="group" aria-label="Decision">
        <button type="button" aria-pressed={decision === "approved"} onClick={() => setDecision("approved")}>
          Approve
        </button>
        <button type="button" aria-pressed={decision === "rejected"} onClick={() => setDecision("rejected")}>
          Reject
        </button>
      </div>
      {decision === "approved" ? (
        <>
          <label>
            Resolution
            <select value={resolution} onChange={(e) => setResolution(e.target.value as Resolution)}>
              {(Object.keys(RESOLUTION_LABELS) as Resolution[]).map((r) => (
                <option key={r} value={r}>
                  {RESOLUTION_LABELS[r]}
                </option>
              ))}
            </select>
          </label>
          <label>
            Approved amount (₹) <span className="muted">(optional)</span>
            <input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </label>
          {!amountOk ? <p className="small" style={{ color: "var(--error-text)" }}>Enter the amount in rupees, e.g. 1250.50.</p> : null}
        </>
      ) : null}
      <label>
        Reason
        <textarea rows={2} maxLength={1000} required value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !note.trim() || !amountOk}>
          {decision === "approved" ? "Approve claim" : "Reject claim"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function Evidence({ claim: c, refresh }: { claim: Claim; refresh: () => Promise<void> }) {
  const { can } = useSession();
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [pickerKey, setPickerKey] = useState(0);
  const canAdd = can("logistics.claims.raise") && !["settled", "closed"].includes(c.status);
  return (
    <section className="card stack-sm">
      <h2 className="section">Evidence</h2>
      {c.evidence.length === 0 ? <p className="muted">No files attached.</p> : null}
      <ul style={{ margin: 0, paddingLeft: 18 }}>
        {c.evidence.map((f) => (
          <li key={f.id}>
            <FileLink file={f} />{" "}
            <span className="muted small">
              · {f.uploaded_by?.full_name ?? "—"}, {formatDateTime(f.uploaded_at)}
            </span>
          </li>
        ))}
      </ul>
      {canAdd ? (
        <form
          className="stack-sm no-print"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!file) return;
            setBusy(true);
            setError(null);
            try {
              const fileId = await uploadFile(file, "claim_evidence", { type: "claim", id: c.id });
              await api(`/claims/${c.id}/evidence`, { method: "POST", body: { file_ids: [fileId] } });
              setFile(null);
              setPickerKey((k) => k + 1);
              await refresh();
            } catch (err) {
              if (!(err instanceof ApiError)) throw err;
              setError(err);
            } finally {
              setBusy(false);
            }
          }}
        >
          <FilePicker key={pickerKey} label="Add a file" onChange={(f, p) => { setFile(f); setProblem(p); }} />
          {problem ? <p className="small" style={{ color: "var(--error-text)" }}>{problem}</p> : null}
          <div>
            <button className="btn btn-secondary" type="submit" disabled={busy || !file}>
              {busy ? "Uploading…" : "Attach"}
            </button>
          </div>
          {error ? <ErrorNotice error={error} /> : null}
        </form>
      ) : null}
    </section>
  );
}

function History({ claimId, tick }: { claimId: string; tick: number }) {
  const [items, setItems] = useState<StatusChange[]>([]);
  useEffect(() => {
    api<{ items: StatusChange[] }>(`/claims/${claimId}/status-history`)
      .then(({ data }) => setItems(data.items))
      .catch(() => setItems([]));
  }, [claimId, tick]);
  if (items.length === 0) return null;
  return (
    <section className="card">
      <h2 className="section">History</h2>
      <ol className="timeline">
        {items.map((h, i) => (
          <li key={i}>
            <strong>{CLAIM_STATUS_LABELS[h.new_status as keyof typeof CLAIM_STATUS_LABELS] ?? h.new_status}</strong>
            <span className="muted small">
              {" "}
              · {formatDateTime(h.changed_at)} · {h.changed_by?.full_name ?? "—"}
            </span>
            {h.reason ? <div className="small">{h.reason}</div> : null}
          </li>
        ))}
      </ol>
    </section>
  );
}
