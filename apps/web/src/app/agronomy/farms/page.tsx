"use client";

import { useState } from "react";

import { AttributeEditor, useAction } from "@/components/Agronomy";
import { usePaged } from "@/components/Manufacturing";
import { CustomerPicker } from "@/components/Sales";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { api } from "@/lib/api";
import { attributeProblem, attributesBody, type AttributeDraft, type Farm } from "@/lib/agronomy";
import type { Organisation } from "@/lib/crm";
import { useSession } from "@/lib/session";

export default function FarmsPage() {
  const { can } = useSession();
  const canRead = can("agronomy.read");
  const [creating, setCreating] = useState(false);
  const { load, refresh } = usePaged<Farm>("/agronomy/farms", { page_size: 50 }, canRead);
  if (!canRead) return <NoAccess what="farms" />;
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Farms</h1>
          <p className="muted">Farms and orchards of customer organisations. Crop-specific facts go in the crop details.</p>
        </div>
        {can("agronomy.farms.manage") ? (
          <button className="btn btn-primary no-print" type="button" onClick={() => setCreating(!creating)}>
            Register farm
          </button>
        ) : null}
      </div>
      {creating ? (
        <NewFarm
          onDone={() => {
            setCreating(false);
            void refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="No farms registered." /> : null}
      {load.status === "ok" ? (
        <div className="stack">
          {load.data.items.map((f) => (
            <section className="card stack-sm" key={f.id}>
              <h2 className="section" style={{ margin: 0 }}>
                {f.farm_name ?? "Unnamed farm"} — {f.organisation_name}
              </h2>
              <p className="muted small">
                {[f.primary_crop, f.variety, f.irrigation_source, f.location_text, f.area && `${f.area} ${f.area_uom ?? ""}`].filter(Boolean).join(" · ") || "No details yet"}
              </p>
              {Object.keys(f.attributes).length > 0 ? (
                <p className="muted small">{Object.entries(f.attributes).map(([k, v]) => `${k}: ${String(v)}`).join(" · ")}</p>
              ) : null}
            </section>
          ))}
        </div>
      ) : null}
    </>
  );
}

function NewFarm({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [org, setOrg] = useState<Organisation | null>(null);
  const [name, setName] = useState("");
  const [crop, setCrop] = useState("");
  const [variety, setVariety] = useState("");
  const [irrigation, setIrrigation] = useState("");
  const [location, setLocation] = useState("");
  const [rows, setRows] = useState<AttributeDraft[]>([]);
  const { error, run } = useAction();
  const valid = org !== null && attributeProblem(rows) === null;
  const opt = (k: string, v: string) => (v.trim() ? { [k]: v.trim() } : {});
  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        if (!org || !valid) return;
        const ok = await run(() =>
          api("/agronomy/farms", {
            method: "POST",
            body: { organisation_id: org.id, ...opt("farm_name", name), ...opt("primary_crop", crop), ...opt("variety", variety), ...opt("irrigation_source", irrigation), ...opt("location_text", location), attributes: attributesBody(rows) },
          }),
        );
        if (ok) onDone();
      }}
    >
      <h2 className="section">Register a farm</h2>
      <CustomerPicker value={org} onChange={setOrg} />
      <div className="grid">
        <label>
          Farm name
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label>
          Crop
          <input value={crop} onChange={(e) => setCrop(e.target.value)} />
        </label>
        <label>
          Variety
          <input value={variety} onChange={(e) => setVariety(e.target.value)} />
        </label>
        <label>
          Irrigation source
          <input value={irrigation} onChange={(e) => setIrrigation(e.target.value)} />
        </label>
      </div>
      <label>
        Location
        <input value={location} onChange={(e) => setLocation(e.target.value)} />
      </label>
      <AttributeEditor rows={rows} onChange={setRows} />
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={!valid}>
          Save farm
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
