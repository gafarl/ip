"use client";

import { useCallback, useEffect, useState } from "react";

import { Badge } from "@/components/Inventory";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import { ApiError, api } from "@/lib/api";
import { FACILITY_TYPES, type Facility } from "@/lib/inventory";
import { useSession } from "@/lib/session";

type Load = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; items: Facility[] };

function typeLabel(value: string): string {
  return FACILITY_TYPES.find((t) => t.value === value)?.label ?? value;
}

export default function FacilitiesPage() {
  const { can } = useSession();
  const canRead = can("inventory.read");
  const canManage = can("inventory.facilities.manage");
  const [creating, setCreating] = useState(false);
  const [load, setLoad] = useState<Load>({ status: "loading" });

  const refresh = useCallback(async () => {
    try {
      const { data } = await api<{ items: Facility[] }>("/facilities");
      setLoad({ status: "ok", items: data.items });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, []);

  useEffect(() => {
    if (!canRead) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, canRead]);

  if (!canRead) return <NoAccess what="facilities" />;

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Facilities</h1>
          <p className="muted">Warehouses and plants that hold stock. Deactivated facilities keep their history but take no new stock.</p>
        </div>
        {canManage ? (
          <button className="btn btn-primary" type="button" onClick={() => setCreating(!creating)}>
            Add facility
          </button>
        ) : null}
      </div>
      {creating ? (
        <FacilityForm
          onDone={() => {
            setCreating(false);
            void refresh();
          }}
          onCancel={() => setCreating(false)}
        />
      ) : null}
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.items.length === 0 ? <Empty title="No facilities yet." /> : null}
      {load.status === "ok" && load.items.length > 0 ? (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Code</th>
                <th>Name</th>
                <th>Type</th>
                <th>Status</th>
                {canManage ? <th /> : null}
              </tr>
            </thead>
            <tbody>
              {load.items.map((f) => (
                <FacilityRow key={`${f.id}:${f.version}`} facility={f} canManage={canManage} onChange={() => void refresh()} />
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </>
  );
}

function FacilityRow({ facility: f, canManage, onChange }: { facility: Facility; canManage: boolean; onChange: () => void }) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(f.name);
  const [type, setType] = useState(f.facility_type);
  const [error, setError] = useState<ApiError | null>(null);

  async function patch(body: Record<string, unknown>) {
    setError(null);
    try {
      await api(`/facilities/${f.id}`, { method: "PATCH", body, ifMatch: `"${f.version}"` });
      onChange();
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      setError(err);
    }
  }

  return (
    <tr>
      <td>
        <strong>{f.code}</strong>
      </td>
      <td>{editing ? <input aria-label="Name" value={name} maxLength={200} onChange={(e) => setName(e.target.value)} /> : f.name}</td>
      <td>
        {editing ? (
          <select aria-label="Type" value={type} onChange={(e) => setType(e.target.value)}>
            {FACILITY_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        ) : (
          typeLabel(f.facility_type)
        )}
      </td>
      <td>
        <Badge status={f.active ? "released" : "cancelled"} label={f.active ? "Active" : "Inactive"} />
      </td>
      {canManage ? (
        <td>
          <div className="row">
            {editing ? (
              <>
                <button className="btn btn-primary" type="button" disabled={!name.trim()} onClick={() => void patch({ name: name.trim(), facility_type: type })}>
                  Save
                </button>
                <button className="btn btn-secondary" type="button" onClick={() => setEditing(false)}>
                  Cancel
                </button>
              </>
            ) : (
              <>
                <button className="btn btn-secondary" type="button" onClick={() => setEditing(true)}>
                  Edit
                </button>
                <button className="btn btn-secondary" type="button" onClick={() => void patch({ active: !f.active })}>
                  {f.active ? "Deactivate" : "Reactivate"}
                </button>
              </>
            )}
          </div>
          {error ? <ErrorNotice error={error} /> : null}
        </td>
      ) : null}
    </tr>
  );
}

function FacilityForm({ onDone, onCancel }: { onDone: () => void; onCancel: () => void }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [type, setType] = useState("warehouse");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const codeOk = /^[A-Za-z0-9._-]{1,30}$/.test(code);
  return (
    <form
      className="card stack-sm"
      style={{ marginBottom: 16 }}
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError(null);
        try {
          await api("/facilities", { method: "POST", body: { code, name: name.trim(), facility_type: type } });
          onDone();
        } catch (err) {
          if (!(err instanceof ApiError)) throw err;
          setError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <h2 className="section">Add a facility</h2>
      <div className="grid">
        <label>
          Code
          <input value={code} maxLength={30} onChange={(e) => setCode(e.target.value)} placeholder="Letters, digits, . _ -" required />
        </label>
        <label>
          Name
          <input value={name} maxLength={200} onChange={(e) => setName(e.target.value)} required />
        </label>
        <label>
          Type
          <select value={type} onChange={(e) => setType(e.target.value)}>
            {FACILITY_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {error ? <ErrorNotice error={error} /> : null}
      <div className="row">
        <button className="btn btn-primary" type="submit" disabled={busy || !codeOk || !name.trim()}>
          {busy ? "Saving…" : "Add facility"}
        </button>
        <button className="btn btn-secondary" type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
