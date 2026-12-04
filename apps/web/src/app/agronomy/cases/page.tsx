"use client";

import { useCallback, useEffect, useState } from "react";

import { ABadge, AttributeEditor, NewRecommendation, RecommendationCard, useAction } from "@/components/Agronomy";
import { usePaged } from "@/components/Manufacturing";
import { CustomerPicker } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api, newIdempotencyKey } from "@/lib/api";
import {
  CASE_STATUS_LABELS,
  NEXT_STATUSES,
  attributeProblem,
  attributesBody,
  splitLines,
  type AgronomyCase,
  type AttributeDraft,
  type CaseStatus,
} from "@/lib/agronomy";
import type { Organisation } from "@/lib/crm";
import { formatDateTime } from "@/lib/format";
import { useSession } from "@/lib/session";

const FILTERS: { label: string; statuses: CaseStatus[] }[] = [
  { label: "Active", statuses: ["open", "assigned", "investigating", "recommendation_given", "follow_up"] },
  { label: "Finished", statuses: ["resolved", "closed"] },
  { label: "All", statuses: [] },
];

export default function CasesPage() {
  const { can } = useSession();
  const canRead = can("agronomy.read");
  const [filter, setFilter] = useState(0);
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const { load, refresh } = usePaged<AgronomyCase>("/agronomy/cases", { status: FILTERS[filter]?.statuses, page_size: 50 }, canRead);
  if (!canRead) return <NoAccess what="farmer cases" />;
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Farmer cases</h1>
          <p className="muted">Recommendations are reviewed by a second person before use. This screen never contacts farmers.</p>
        </div>
        {can("agronomy.cases.manage") ? (
          <button className="btn btn-primary no-print" type="button" onClick={() => setCreating(!creating)}>
            New case
          </button>
        ) : null}
      </div>
      {creating ? (
        <NewCase
          onDone={() => {
            setCreating(false);
            setFilter(0);
            void refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      <div className="segmented" role="group" aria-label="Filter cases" style={{ marginBottom: 12 }}>
        {FILTERS.map((f, i) => (
          <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => setFilter(i)}>
            {f.label}
          </button>
        ))}
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No cases here." /> : null}
      {load.status === "ok" ? (
        <div className="stack">
          {load.data.items.map((c) => (
            <CaseCard key={c.id} item={c} expanded={open === c.id} onToggle={() => setOpen(open === c.id ? null : c.id)} onChange={() => void refresh()} />
          ))}
        </div>
      ) : null}
    </>
  );
}

function CaseCard({ item, expanded, onToggle, onChange }: { item: AgronomyCase; expanded: boolean; onToggle: () => void; onChange: () => void }) {
  return (
    <section className="card stack-sm">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
        <h2 className="section" style={{ margin: 0 }}>
          {item.case_number} · {item.crop} — {item.organisation_name}
        </h2>
        <ABadge status={item.status} label={CASE_STATUS_LABELS[item.status]} />
      </div>
      <p>{item.problem_summary}</p>
      <p className="muted small">
        {item.assigned_to ? `Assigned to ${item.assigned_to.full_name}` : "Unassigned"} · opened {formatDateTime(item.opened_at)} · {item.recommendation_count} recommendation(s)
        {item.pending_review_count > 0 ? `, ${item.pending_review_count} pending review` : ""}
      </p>
      <div className="row no-print">
        <button className="btn btn-secondary" type="button" onClick={onToggle}>
          {expanded ? "Hide" : "Open"}
        </button>
      </div>
      {expanded ? <CaseDetail id={item.id} onChange={onChange} /> : null}
    </section>
  );
}

function CaseDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const { can, state } = useSession();
  const me = state.status === "signed-in" ? state.me.employee_id : null;
  const [detail, setDetail] = useState<AgronomyCase | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [adding, setAdding] = useState(false);
  const { error, run } = useAction();
  const reload = useCallback(async () => {
    try {
      const { data } = await api<AgronomyCase>(`/agronomy/cases/${id}`);
      setDetail(data);
      setLoadError(null);
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setLoadError(err);
    }
  }, [id]);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload();
  }, [reload]);
  if (loadError) return <ErrorNotice error={loadError} onRetry={() => void reload()} />;
  if (!detail) return <Loading />;
  const refreshAll = () => {
    void reload();
    onChange();
  };
  const patch = (body: unknown) => run(async () => {
    await api(`/agronomy/cases/${id}`, { method: "PATCH", body, ifMatch: `"${detail.version}"` });
    refreshAll();
  });
  const manage = can("agronomy.cases.manage");
  return (
    <div className="stack-sm">
      {detail.symptoms.length > 0 ? <p className="muted small">Symptoms: {detail.symptoms.join("; ")}</p> : null}
      {Object.keys(detail.attributes).length > 0 ? (
        <p className="muted small">{Object.entries(detail.attributes).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</p>
      ) : null}
      <div className="row no-print">
        {manage && me && detail.assigned_to?.id !== me && detail.status !== "closed" ? (
          <button className="btn btn-secondary" type="button" onClick={() => void patch({ assigned_to: me })}>
            Assign to me
          </button>
        ) : null}
        {manage
          ? NEXT_STATUSES[detail.status].map((s) => (
              <button key={s} className="btn btn-secondary" type="button" onClick={() => void patch({ status: s })}>
                Move to {CASE_STATUS_LABELS[s].toLowerCase()}
              </button>
            ))
          : null}
        {can("agronomy.recommendations.write") && detail.status !== "resolved" && detail.status !== "closed" ? (
          <button className="btn btn-primary" type="button" onClick={() => setAdding(!adding)}>
            Add recommendation
          </button>
        ) : null}
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      {adding ? (
        <NewRecommendation
          caseId={id}
          onDone={() => {
            setAdding(false);
            refreshAll();
          }}
        />
      ) : null}
      {(detail.recommendations ?? []).length === 0 ? <p className="muted small">No recommendations yet.</p> : null}
      {(detail.recommendations ?? []).map((r) => (
        <RecommendationCard key={`${r.id}:${r.version}`} rec={r} onChange={refreshAll} />
      ))}
    </div>
  );
}

function NewCase({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [org, setOrg] = useState<Organisation | null>(null);
  const [crop, setCrop] = useState("");
  const [variety, setVariety] = useState("");
  const [stage, setStage] = useState("");
  const [problem, setProblem] = useState("");
  const [symptoms, setSymptoms] = useState("");
  const [severity, setSeverity] = useState("");
  const [rows, setRows] = useState<AttributeDraft[]>([]);
  const { error, run } = useAction();
  const valid = org !== null && crop.trim() !== "" && problem.trim() !== "" && attributeProblem(rows) === null;
  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!org || !valid) return;
        const ok = await run(() =>
          api("/agronomy/cases", {
            method: "POST",
            idempotencyKey: newIdempotencyKey(),
            body: {
              organisation_id: org.id,
              crop: crop.trim(),
              problem_summary: problem.trim(),
              symptoms: splitLines(symptoms),
              attributes: attributesBody(rows),
              ...(variety.trim() ? { variety: variety.trim() } : {}),
              ...(stage.trim() ? { growth_stage: stage.trim() } : {}),
              ...(severity ? { severity } : {}),
            },
          }),
        );
        if (ok) onDone();
      }}
    >
      <h2 className="section">New farmer case</h2>
      <CustomerPicker value={org} onChange={setOrg} />
      <div className="grid">
        <label>
          Crop
          <input value={crop} onChange={(e) => setCrop(e.target.value)} required />
        </label>
        <label>
          Variety
          <input value={variety} onChange={(e) => setVariety(e.target.value)} />
        </label>
        <label>
          Growth stage
          <input value={stage} onChange={(e) => setStage(e.target.value)} />
        </label>
        <label>
          Severity
          <select value={severity} onChange={(e) => setSeverity(e.target.value)}>
            <option value="">Not set</option>
            {["low", "medium", "high", "critical"].map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label>
        Problem
        <textarea value={problem} onChange={(e) => setProblem(e.target.value)} rows={3} required />
      </label>
      <label>
        Symptoms (one per line)
        <textarea value={symptoms} onChange={(e) => setSymptoms(e.target.value)} rows={2} />
      </label>
      <AttributeEditor rows={rows} onChange={setRows} />
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid}>
          Open case
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
