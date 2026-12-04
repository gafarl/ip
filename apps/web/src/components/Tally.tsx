"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, api, type ApiOptions } from "@/lib/api";
import { tallyTone } from "@/lib/tally";

export function TBadge({ status, label }: { status: string; label: string }) {
  return <span className={`badge ${tallyTone(status)}`}>{label}</span>;
}

/** The standing reminder on every page that shows imported Tally data. */
export function ProvisionalNote() {
  return (
    <div className="notice notice-warn">
      <strong>Provisional.</strong> These are read-only snapshots of TallyPrime, which stays the book of record. The import has only been
      tested with made-up data; it will be checked against GBO&apos;s real Tally installation before anyone relies on it.
    </div>
  );
}

export type Load<T> = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: T };

/** GET a path whenever it or its query changes; `enabled` false skips the request. */
export function useGet<T>(path: string | null, query?: ApiOptions["query"], enabled = true) {
  const [load, setLoad] = useState<Load<T>>({ status: "loading" });
  const key = JSON.stringify(query ?? {});
  const refresh = useCallback(async () => {
    if (!path) return;
    setLoad((prev) => (prev.status === "ok" ? prev : { status: "loading" }));
    try {
      const { data } = await api<T>(path, { query: JSON.parse(key) as ApiOptions["query"] });
      setLoad({ status: "ok", data });
    } catch (error) {
      if (error instanceof ApiError) setLoad({ status: "error", error });
      else throw error;
    }
  }, [path, key]);
  useEffect(() => {
    if (!enabled) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh, enabled]);
  return { load, refresh };
}

/** Run a change, then reload; keeps the error to show next to the button. */
export function useAction(refresh: () => Promise<void>) {
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const run = useCallback(
    async (fn: () => Promise<unknown>): Promise<boolean> => {
      setBusy(true);
      setError(null);
      try {
        await fn();
        await refresh();
        return true;
      } catch (err) {
        if (!(err instanceof ApiError)) throw err;
        setError(err);
        if (err.status === 412) await refresh();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [refresh],
  );
  return { error, busy, run, clear: () => setError(null) };
}

export function Pager({
  page,
  total,
  hasMore,
  noun,
  onPage,
}: {
  page: number;
  total: number;
  hasMore: boolean;
  noun: string;
  onPage: (page: number) => void;
}) {
  return (
    <div className="row" style={{ marginTop: 12, alignItems: "center" }}>
      <button className="btn btn-secondary" disabled={page <= 1} onClick={() => onPage(page - 1)}>
        Previous
      </button>
      <span className="muted small">
        Page {page} · {total} {noun}
      </span>
      <button className="btn btn-secondary" disabled={!hasMore} onClick={() => onPage(page + 1)}>
        Next
      </button>
    </div>
  );
}
