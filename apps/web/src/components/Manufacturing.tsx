"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api";
import { manufacturingTone } from "@/lib/manufacturing";
import type { Paged } from "@/lib/sales";

export function MBadge({ status, label }: { status: string; label: string }) {
  return <span className={`badge ${manufacturingTone(status)}`}>{label}</span>;
}

export type PagedLoad<T> = { status: "loading" } | { status: "error"; error: ApiError } | { status: "ok"; data: Paged<T> };

/** A paged list that reloads when its query changes; `enabled` guards people without access. */
export function usePaged<T>(path: string, query: Record<string, string | number | boolean | readonly string[] | undefined>, enabled: boolean) {
  const [load, setLoad] = useState<PagedLoad<T>>({ status: "loading" });
  const key = JSON.stringify(query);
  const refresh = useCallback(async () => {
    setLoad({ status: "loading" });
    try {
      const { data } = await api<Paged<T>>(path, { query: JSON.parse(key) as typeof query });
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
