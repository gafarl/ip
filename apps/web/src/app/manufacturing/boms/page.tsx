"use client";

import { useMemo, useState } from "react";

import { MBadge, usePaged } from "@/components/Manufacturing";
import { VariantSelect, useVariants } from "@/components/Inventory";
import { ReasonButton } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { formatQty } from "@/lib/inventory";
import { BOM_STATUS_LABELS, type Bom, type BomStatus } from "@/lib/manufacturing";
import { isDecimal } from "@/lib/sales";
import { useSession } from "@/lib/session";

const FILTERS: { label: string; statuses: BomStatus[] }[] = [
  { label: "Awaiting approval", statuses: ["draft"] },
  { label: "Approved", statuses: ["approved"] },
  { label: "Retired", statuses: ["retired"] },
  { label: "All", statuses: [] },
];

export default function BomsPage() {
  const { can } = useSession();
  const canRead = can("manufacturing.read");
  const [filter, setFilter] = useState(3);
  const [creating, setCreating] = useState(false);
  const { load, refresh } = usePaged<Bom>("/manufacturing/boms", { status: FILTERS[filter]?.statuses, page_size: 50 }, canRead);
  if (!canRead) return <NoAccess what="bills of materials" />;
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Bills of materials</h1>
          <p className="muted">A BOM must be approved by someone other than its author before production can use it. Quantities are in each product&apos;s sales unit.</p>
        </div>
        {can("manufacturing.boms.manage") ? (
          <button className="btn btn-primary no-print" type="button" onClick={() => setCreating(!creating)}>
            New BOM
          </button>
        ) : null}
      </div>
      {creating ? (
        <NewBom
          onDone={() => {
            setCreating(false);
            setFilter(0);
            refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      <div className="segmented" role="group" aria-label="Filter BOMs" style={{ marginBottom: 12 }}>
        {FILTERS.map((f, i) => (
          <button key={f.label} type="button" aria-pressed={filter === i} onClick={() => setFilter(i)}>
            {f.label}
          </button>
        ))}
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No BOMs here." /> : null}
      {load.status === "ok" ? (
        <div className="stack">
          {load.data.items.map((b) => (
            <BomCard key={`${b.id}:${b.version}`} bom={b} onChange={() => void refresh()} />
          ))}
        </div>
      ) : null}
    </>
  );
}

function BomCard({ bom: b, onChange }: { bom: Bom; onChange: () => void }) {
  const { can, state } = useSession();
  const me = state.status === "signed-in" ? state.me.employee_id : null;
  const own = me !== null && b.created_by?.id === me;
  const [error, setError] = useState<ApiError | null>(null);
  async function act(path: string, body?: unknown) {
    setError(null);
    try {
      await api(`/manufacturing/boms/${b.id}/${path}`, { method: "POST", body, ifMatch: `"${b.version}"` });
      onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }
  return (
    <section className="card stack-sm">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "baseline" }}>
        <h2 className="section" style={{ margin: 0 }}>
          {b.output_sku} · {b.bom_version} — makes {formatQty(b.output_quantity)}
        </h2>
        <MBadge status={b.status} label={BOM_STATUS_LABELS[b.status]} />
      </div>
      <p className="muted small">{b.output_name}</p>
      <table className="table">
        <thead>
          <tr>
            <th>#</th>
            <th>Input</th>
            <th>Quantity</th>
          </tr>
        </thead>
        <tbody>
          {b.items.map((i) => (
            <tr key={i.id}>
              <td>{i.line_no}</td>
              <td>
                {i.sku} — {i.name}
              </td>
              <td>{formatQty(i.quantity)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted small">
        Written by {b.created_by?.full_name ?? "—"} · {formatDateTime(b.created_at)}
        {b.approved_at ? ` · approved by ${b.approved_by?.full_name ?? "—"} ${formatDateTime(b.approved_at)}` : ""}
      </p>
      <div className="row no-print">
        {b.status === "draft" && can("manufacturing.boms.approve") && !own ? (
          <button className="btn btn-primary" type="button" onClick={() => void act("approve")}>
            Approve
          </button>
        ) : null}
        {b.status === "draft" && own ? <span className="muted small">Your BOM — someone else must approve it.</span> : null}
        {b.status === "approved" && can("manufacturing.boms.manage") ? (
          <ReasonButton label="Retire" danger prompt="Why is this BOM retired?" onConfirm={(reason) => act("retire", { reason })} />
        ) : null}
      </div>
      {error ? <ErrorNotice error={error} /> : null}
    </section>
  );
}

type Line = { variantId: string; quantity: string };

function NewBom({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const variants = useVariants();
  const [outputId, setOutputId] = useState("");
  const [outputQty, setOutputQty] = useState("");
  const [lines, setLines] = useState<Line[]>([{ variantId: "", quantity: "" }]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const output = useMemo(() => variants.find((v) => v.id === outputId), [variants, outputId]);
  const filled = lines.filter((l) => l.variantId || l.quantity);
  const valid =
    output && isDecimal(outputQty) && Number(outputQty) > 0 && filled.length > 0 && filled.every((l) => l.variantId && l.variantId !== outputId && isDecimal(l.quantity) && Number(l.quantity) > 0);
  const set = (i: number, patch: Partial<Line>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!valid) return;
        setBusy(true);
        setError(null);
        try {
          await api("/manufacturing/boms", {
            method: "POST",
            body: {
              output_variant_id: outputId,
              output_quantity: { value: outputQty.trim() },
              items: filled.map((l) => ({ input_variant_id: l.variantId, quantity: { value: l.quantity.trim() } })),
            },
          });
          onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <h2 className="section">New draft BOM</h2>
      <div className="grid">
        <VariantSelect value={outputId} variants={variants} onChange={setOutputId} />
        <label>
          Makes{output ? ` (${output.sales_unit})` : ""}
          <input inputMode="decimal" value={outputQty} onChange={(e) => setOutputQty(e.target.value)} required />
        </label>
      </div>
      <h3 className="section">Inputs for that quantity</h3>
      {lines.map((l, i) => {
        const v = variants.find((x) => x.id === l.variantId);
        return (
          <div className="grid" key={i}>
            <VariantSelect value={l.variantId} variants={variants} onChange={(id) => set(i, { variantId: id })} />
            <label>
              Quantity{v ? ` (${v.sales_unit})` : ""}
              <input inputMode="decimal" value={l.quantity} onChange={(e) => set(i, { quantity: e.target.value })} />
            </label>
          </div>
        );
      })}
      <div className="row">
        <button className="btn btn-secondary" type="button" onClick={() => setLines([...lines, { variantId: "", quantity: "" }])}>
          Add input
        </button>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid || busy}>
          {busy ? "Saving…" : "Save draft"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
