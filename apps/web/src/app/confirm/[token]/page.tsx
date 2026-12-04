"use client";

// Public page opened from the customer's WhatsApp link. No staff session is used or shown;
// the link itself is the credential and works once. Opening it records nothing: only a
// submitted answer counts as confirmation.

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { parseError } from "@/lib/api";
import {
  RECEIPT_LABELS,
  confirmationBody,
  confirmationProblem,
  type ConfirmLine,
  type PublicView,
  type ReceiptStatus,
} from "@/lib/delivery";
import { formatQty } from "@/lib/inventory";
import { formatDate } from "@/lib/sales";

type Load =
  | { status: "loading" }
  | { status: "gone" }
  | { status: "error"; message: string }
  | { status: "ok"; view: PublicView }
  | { status: "done"; receipt: ReceiptStatus };

const CONDITIONS: [string, string][] = [
  ["", "Choose…"],
  ["good", "Good"],
  ["damaged", "Damaged"],
  ["wet", "Wet"],
  ["tampered", "Packing opened or tampered"],
  ["unknown", "Not sure"],
];

export default function ConfirmDeliveryPage() {
  const { token } = useParams<{ token: string }>();
  const [load, setLoad] = useState<Load>({ status: "loading" });

  useEffect(() => {
    fetch(`/api/v1/public/delivery-confirmations/${encodeURIComponent(token)}`, { cache: "no-store" })
      .then(async (response) => {
        if (response.status === 404) return setLoad({ status: "gone" });
        if (!response.ok) return setLoad({ status: "error", message: (await parseError(response)).message });
        setLoad({ status: "ok", view: (await response.json()) as PublicView });
      })
      .catch(() => setLoad({ status: "error", message: "Could not reach the server. Check your connection and try again." }));
  }, [token]);

  return (
    <main className="public-page">
      <div className="public-card stack">
        <p className="brand">GBO</p>
        {load.status === "loading" ? <p className="muted">Loading…</p> : null}
        {load.status === "gone" ? (
          <div className="notice notice-warn" role="alert">
            <strong>This link cannot be used.</strong>
            <p>It may have expired, been replaced by a newer link, or already been used. Please contact your GBO representative.</p>
          </div>
        ) : null}
        {load.status === "error" ? (
          <div className="notice notice-danger" role="alert">
            <strong>Something went wrong.</strong>
            <p>{load.message}</p>
          </div>
        ) : null}
        {load.status === "done" ? (
          <div className="notice notice-ok" role="status">
            <strong>Thank you. Your answer has been recorded.</strong>
            <p>
              {load.receipt === "received_complete"
                ? "You confirmed that everything arrived in good condition."
                : "GBO has your report and will contact you about the difference."}{" "}
              You can close this page.
            </p>
          </div>
        ) : null}
        {load.status === "ok" ? (
          <ConfirmForm token={token} view={load.view} onDone={(receipt) => setLoad({ status: "done", receipt })} onGone={() => setLoad({ status: "gone" })} />
        ) : null}
      </div>
    </main>
  );
}

function ConfirmForm({
  token,
  view,
  onDone,
  onGone,
}: {
  token: string;
  view: PublicView;
  onDone: (r: ReceiptStatus) => void;
  onGone: () => void;
}) {
  const [receipt, setReceipt] = useState<ReceiptStatus | "">("");
  const [lines, setLines] = useState<ConfirmLine[]>(
    view.items.map((i) => ({ lineRef: i.line_ref, dispatched: i.dispatched_quantity.value, received: i.dispatched_quantity.value, damaged: "", reason: "" })),
  );
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [condition, setCondition] = useState("");
  const [notes, setNotes] = useState("");
  const [agreed, setAgreed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const problem = receipt ? confirmationProblem(receipt, lines, condition) : null;
  const ready = receipt && name.trim() && agreed && !problem;
  const update = (i: number, patch: Partial<ConfirmLine>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));

  return (
    <form
      className="stack"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!ready || !receipt) return;
        setBusy(true);
        setError(null);
        try {
          const body = { ...confirmationBody(receipt, lines, { confirmer_name: name, confirmer_phone: phone, condition, notes }), acknowledgement: true };
          const response = await fetch(`/api/v1/public/delivery-confirmations/${encodeURIComponent(token)}/submit`, {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify(body),
          });
          if (response.status === 404) return onGone();
          if (!response.ok) {
            const err = await parseError(response);
            setError(err.status === 429 ? "Too many attempts. Please wait a few minutes and try again." : err.message);
            return;
          }
          onDone(receipt);
        } catch {
          setError("Could not reach the server. Check your connection and try again.");
        } finally {
          setBusy(false);
        }
      }}
    >
      <div>
        <h1>Confirm your delivery</h1>
        <p className="muted">
          Shipment <strong>{view.shipment_reference}</strong>
          {view.dispatch_date ? ` · sent ${formatDate(view.dispatch_date)}` : ""}
          {view.transporter_name ? ` · ${view.transporter_name}` : ""}
          {view.lr_number ? ` · LR ${view.lr_number}` : ""}
        </p>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th style={{ textAlign: "right" }}>Sent</th>
            </tr>
          </thead>
          <tbody>
            {view.items.map((i) => (
              <tr key={i.line_ref}>
                <td>{i.description}</td>
                <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>{formatQty(i.dispatched_quantity)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <fieldset className="stack-sm">
        <legend>What happened?</legend>
        {(Object.keys(RECEIPT_LABELS) as ReceiptStatus[]).map((r) => (
          <label key={r} className="choice">
            <input type="radio" name="receipt" value={r} checked={receipt === r} onChange={() => setReceipt(r)} /> {RECEIPT_LABELS[r]}
          </label>
        ))}
      </fieldset>

      {receipt === "received_with_discrepancy" ? (
        <div className="stack-sm">
          <label>
            Condition of the goods
            <select value={condition} onChange={(e) => setCondition(e.target.value)}>
              {CONDITIONS.map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
          {view.items.map((item, i) => (
            <fieldset key={item.line_ref} className="card stack-sm">
              <legend className="small">{item.description}</legend>
              <div className="grid">
                <label>
                  Received ({item.dispatched_quantity.unit})
                  <input inputMode="decimal" value={lines[i]?.received ?? ""} onChange={(e) => update(i, { received: e.target.value })} />
                </label>
                <label>
                  Of which damaged
                  <input inputMode="decimal" value={lines[i]?.damaged ?? ""} onChange={(e) => update(i, { damaged: e.target.value })} placeholder="0" />
                </label>
              </div>
              <label>
                What was wrong? <span className="muted">(optional)</span>
                <input value={lines[i]?.reason ?? ""} maxLength={500} onChange={(e) => update(i, { reason: e.target.value })} />
              </label>
            </fieldset>
          ))}
        </div>
      ) : null}

      {receipt ? (
        <div className="stack-sm">
          <label>
            Your name
            <input value={name} maxLength={120} autoComplete="name" onChange={(e) => setName(e.target.value)} required />
          </label>
          <label>
            Phone <span className="muted">(optional)</span>
            <input value={phone} inputMode="tel" maxLength={20} autoComplete="tel" onChange={(e) => setPhone(e.target.value)} />
          </label>
          <label>
            Anything else? <span className="muted">(optional)</span>
            <textarea rows={2} maxLength={2000} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </label>
          <label className="choice">
            <input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /> I confirm this information is correct. This link
            works only once.
          </label>
        </div>
      ) : null}

      {problem ? (
        <p className="small" role="alert" style={{ color: "var(--danger, #b42318)" }}>
          {problem}
        </p>
      ) : null}
      {error ? (
        <div className="notice notice-danger" role="alert">
          {error}
        </div>
      ) : null}
      <button className="btn btn-primary" type="submit" disabled={!ready || busy}>
        {busy ? "Sending…" : "Send"}
      </button>
      <p className="muted small">This link expires on {new Date(view.expires_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}.</p>
    </form>
  );
}
