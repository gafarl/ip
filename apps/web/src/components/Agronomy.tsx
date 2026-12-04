"use client";

import { useState } from "react";

import { ReasonButton } from "@/components/Sales";
import { ErrorNotice } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import {
  OUTCOME_LABELS,
  REVIEW_LABELS,
  agronomyTone,
  attributeProblem,
  canReviewHere,
  itemSummary,
  reviewBlocker,
  splitLines,
  type AttributeDraft,
  type Outcome,
  type Recommendation,
} from "@/lib/agronomy";
import { formatDateTime } from "@/lib/format";
import { useSession } from "@/lib/session";

export function ABadge({ status, label }: { status: string; label: string }) {
  return <span className={`badge ${agronomyTone(status)}`}>{label}</span>;
}

/** Runs an API action, turning API errors into a notice instead of throwing. */
export function useAction(): { error: ApiError | null; run: (fn: () => Promise<unknown>) => Promise<boolean> } {
  const [error, setError] = useState<ApiError | null>(null);
  return {
    error,
    run: async (fn) => {
      setError(null);
      try {
        await fn();
        return true;
      } catch (err) {
        if (!(err instanceof ApiError)) throw err;
        setError(err);
        return false;
      }
    },
  };
}

export function AttributeEditor({ rows, onChange }: { rows: AttributeDraft[]; onChange: (rows: AttributeDraft[]) => void }) {
  const problem = attributeProblem(rows);
  const set = (i: number, patch: Partial<AttributeDraft>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <fieldset className="stack-sm">
      <legend className="muted small">Crop details (name and value, for facts that only matter for this crop)</legend>
      {rows.map((r, i) => (
        <div className="grid" key={i}>
          <label>
            Name
            <input value={r.key} placeholder="e.g. soil_note" onChange={(e) => set(i, { key: e.target.value })} />
          </label>
          <label>
            Value
            <input value={r.value} onChange={(e) => set(i, { value: e.target.value })} />
          </label>
        </div>
      ))}
      <div className="row">
        <button className="btn btn-secondary" type="button" onClick={() => onChange([...rows, { key: "", value: "" }])}>
          Add detail
        </button>
      </div>
      {problem ? <p className="muted small" role="alert">{problem}</p> : null}
    </fieldset>
  );
}

export function RecommendationCard({ rec, onChange }: { rec: Recommendation; onChange: () => void }) {
  const { can, state } = useSession();
  const me = state.status === "signed-in" ? state.me.employee_id : null;
  const { error, run } = useAction();
  const ifMatch = `"${rec.version}"`;
  const canReview = canReviewHere(rec, me, can("agronomy.recommendations.review"));
  const blocker = reviewBlocker(rec, me, can("agronomy.recommendations.review"));
  const act = (path: string, body?: unknown) => run(async () => {
    await api(`/agronomy/recommendations/${rec.id}/${path}`, { method: "POST", body, ifMatch });
    onChange();
  });
  return (
    <section className="card stack-sm">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
        <h3 className="section" style={{ margin: 0 }}>
          {rec.case_number}
          {rec.ai_generated ? " · AI-generated draft" : ""}
        </h3>
        <ABadge status={rec.review_status} label={REVIEW_LABELS[rec.review_status]} />
      </div>
      {rec.review_status !== "approved" ? (
        <p className="muted small">
          {rec.review_status === "pending_review" ? "Not approved: do not pass this to the farmer." : "Rejected: do not pass this to the farmer."}
        </p>
      ) : null}
      <p style={{ whiteSpace: "pre-wrap" }}>{rec.recommendation_text}</p>
      {rec.items.length > 0 ? (
        <ul>
          {rec.items.map((item, i) => (
            <li key={i}>{itemSummary(item)}</li>
          ))}
        </ul>
      ) : null}
      {rec.safety_notes ? <p><strong>Safety:</strong> {rec.safety_notes}</p> : null}
      {rec.source_references.length > 0 ? <p className="muted small">Sources: {rec.source_references.join("; ")}</p> : null}
      <p className="muted small">
        Written by {rec.author?.full_name ?? "—"} · {formatDateTime(rec.created_at)}
        {rec.reviewed_at ? ` · ${rec.review_status === "approved" ? "approved" : "rejected"} by ${rec.reviewed_by?.full_name ?? "—"} ${formatDateTime(rec.reviewed_at)}` : ""}
        {rec.review_note ? ` — ${rec.review_note}` : ""}
        {rec.follow_up_date ? ` · follow-up ${rec.follow_up_date}` : ""}
      </p>
      {rec.outcome ? (
        <p>
          <strong>Outcome:</strong> {OUTCOME_LABELS[rec.outcome]}
          {rec.outcome_notes ? ` — ${rec.outcome_notes}` : ""}
        </p>
      ) : null}
      <div className="row no-print">
        {canReview ? (
          <>
            <button className="btn btn-primary" type="button" onClick={() => void act("approve")}>
              Approve
            </button>
            <ReasonButton label="Reject" danger prompt="Why is this rejected?" onConfirm={async (reason) => void (await act("reject", { reason }))} />
          </>
        ) : null}
        {blocker ? <span className="muted small">{blocker}</span> : null}
        {rec.review_status === "approved" && can("agronomy.cases.manage") ? <OutcomeForm onSave={(body) => act("outcome", body)} /> : null}
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

function OutcomeForm({ onSave }: { onSave: (body: { outcome: Outcome; notes?: string }) => Promise<boolean> }) {
  const [open, setOpen] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>("unknown");
  const [notes, setNotes] = useState("");
  if (!open) {
    return (
      <button className="btn btn-secondary" type="button" onClick={() => setOpen(true)}>
        Record outcome
      </button>
    );
  }
  return (
    <form
      className="stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        if (await onSave({ outcome, ...(notes.trim() ? { notes: notes.trim() } : {}) })) setOpen(false);
      }}
    >
      <label>
        Outcome
        <select value={outcome} onChange={(e) => setOutcome(e.target.value as Outcome)}>
          {(Object.keys(OUTCOME_LABELS) as Outcome[]).map((o) => (
            <option key={o} value={o}>
              {OUTCOME_LABELS[o]}
            </option>
          ))}
        </select>
      </label>
      <label>
        Notes
        <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
      </label>
      <div className="row">
        <button className="btn btn-primary" type="submit">
          Save outcome
        </button>
        <button className="btn btn-secondary" type="button" onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
    </form>
  );
}

export function NewRecommendation({ caseId, onDone }: { caseId: string; onDone: () => void }) {
  const [text, setText] = useState("");
  const [productName, setProductName] = useState("");
  const [dose, setDose] = useState("");
  const [method, setMethod] = useState("");
  const [timing, setTiming] = useState("");
  const [safety, setSafety] = useState("");
  const [sources, setSources] = useState("");
  const [followUp, setFollowUp] = useState("");
  const [ai, setAi] = useState(false);
  const [busy, setBusy] = useState(false);
  const { error, run } = useAction();
  const hasItem = [productName, dose, method, timing].some((v) => v.trim());
  return (
    <form
      className="card stack-sm"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!text.trim()) return;
        setBusy(true);
        const ok = await run(async () => {
          await api(`/agronomy/cases/${caseId}/recommendations`, {
            method: "POST",
            idempotencyKey: newIdempotencyKey(),
            body: {
              recommendation_text: text.trim(),
              ai_generated: ai,
              ...(hasItem
                ? {
                    items: [
                      {
                        ...(productName.trim() ? { product_name: productName.trim() } : {}),
                        ...(dose.trim() ? { dose: dose.trim() } : {}),
                        ...(method.trim() ? { application_method: method.trim() } : {}),
                        ...(timing.trim() ? { timing: timing.trim() } : {}),
                      },
                    ],
                  }
                : {}),
              ...(safety.trim() ? { safety_notes: safety.trim() } : {}),
              source_references: splitLines(sources),
              ...(followUp ? { follow_up_date: followUp } : {}),
            },
          });
        });
        setBusy(false);
        if (ok) onDone();
      }}
    >
      <h3 className="section">New recommendation</h3>
      <p className="muted small">It will be pending review. Someone else must approve it before it can be used. Your name is recorded automatically.</p>
      <label>
        Recommendation
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} required />
      </label>
      <div className="grid">
        <label>
          Product
          <input value={productName} onChange={(e) => setProductName(e.target.value)} />
        </label>
        <label>
          Dose
          <input value={dose} onChange={(e) => setDose(e.target.value)} />
        </label>
        <label>
          Method
          <input value={method} onChange={(e) => setMethod(e.target.value)} />
        </label>
        <label>
          Timing
          <input value={timing} onChange={(e) => setTiming(e.target.value)} />
        </label>
      </div>
      <label>
        Safety notes
        <textarea value={safety} onChange={(e) => setSafety(e.target.value)} rows={2} />
      </label>
      <label>
        Sources (one per line)
        <textarea value={sources} onChange={(e) => setSources(e.target.value)} rows={2} />
      </label>
      <div className="grid">
        <label>
          Follow-up date
          <input type="date" value={followUp} onChange={(e) => setFollowUp(e.target.value)} />
        </label>
        <label className="row">
          <input type="checkbox" checked={ai} onChange={(e) => setAi(e.target.checked)} /> Drafted by AI
        </label>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !text.trim()}>
          {busy ? "Saving…" : "Submit for review"}
        </button>
      </div>
    </form>
  );
}
