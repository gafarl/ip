"use client";

import { useEffect, useState } from "react";

import { ApiError, api } from "@/lib/api";
import { batchBlock, formatQty, inventoryTone, type Availability, type Batch, type Facility } from "@/lib/inventory";
import type { Paged, Product, Variant } from "@/lib/sales";

export function Badge({ status, label }: { status: string; label: string }) {
  return <span className={`badge ${inventoryTone(status)}`}>{label}</span>;
}

/** Active facilities the user can reach (the API applies facility scope). */
export function useFacilities(includeInactive = false): { facilities: Facility[]; error: ApiError | null } {
  const [facilities, setFacilities] = useState<Facility[]>([]);
  const [error, setError] = useState<ApiError | null>(null);
  useEffect(() => {
    api<{ items: Facility[] }>("/facilities")
      .then(({ data }) => setFacilities(includeInactive ? data.items : data.items.filter((f) => f.active)))
      .catch((err) => {
        if (err instanceof ApiError) setError(err);
        else throw err;
      });
  }, [includeInactive]);
  return { facilities, error };
}

export type VariantOption = Variant & { product_name: string; batch_tracked: boolean };

/** All active variants of active products, for stock forms. */
export function useVariants(): VariantOption[] {
  const [variants, setVariants] = useState<VariantOption[]>([]);
  useEffect(() => {
    api<Paged<Product>>("/products", { query: { page_size: 100, active: true } })
      .then(({ data }) =>
        setVariants(
          data.items.flatMap((p) =>
            p.variants.filter((v) => v.active).map((v) => ({ ...v, product_name: p.name, batch_tracked: p.batch_tracked })),
          ),
        ),
      )
      .catch(() => setVariants([]));
  }, []);
  return variants;
}

export function FacilitySelect({
  label,
  value,
  onChange,
  facilities,
  required = true,
  allLabel,
}: {
  label: string;
  value: string;
  onChange: (id: string) => void;
  facilities: Facility[];
  required?: boolean;
  allLabel?: string;
}) {
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)} required={required}>
        <option value="">{allLabel ?? "Choose a facility"}</option>
        {facilities.map((f) => (
          <option key={f.id} value={f.id}>
            {f.name} ({f.code})
          </option>
        ))}
      </select>
    </label>
  );
}

export function VariantSelect({ value, onChange, variants }: { value: string; onChange: (id: string) => void; variants: VariantOption[] }) {
  return (
    <label>
      Product
      <select value={value} onChange={(e) => onChange(e.target.value)} required>
        <option value="">Choose a product</option>
        {variants.map((v) => (
          <option key={v.id} value={v.id}>
            {v.sku} — {v.product_name}, {v.name} (per {v.sales_unit})
          </option>
        ))}
      </select>
    </label>
  );
}

/** Batches of a product. For receipts any batch except rejected; pass `stock` to show what is available. */
export function BatchSelect({
  productId,
  value,
  onChange,
  stock,
  usableOnly = false,
  label = "Batch",
}: {
  productId: string;
  value: string;
  onChange: (id: string) => void;
  stock?: Availability | null;
  usableOnly?: boolean;
  label?: string;
}) {
  const [batches, setBatches] = useState<Batch[]>([]);
  useEffect(() => {
    if (!productId) return;
    api<Paged<Batch>>("/batches", { query: { product_id: productId, page_size: 100, status: ["pending", "released", "quarantined"] } })
      .then(({ data }) => setBatches(data.items))
      .catch(() => setBatches([]));
  }, [productId]);
  const options = batches.filter((b) => !usableOnly || !batchBlock(b));
  return (
    <label>
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value)} required>
        <option value="">Choose a batch</option>
        {options.map((b) => {
          const s = stock?.batches.find((x) => x.batch_id === b.id);
          const block = batchBlock(b);
          return (
            <option key={b.id} value={b.id}>
              {b.batch_number}
              {b.expiry_date ? ` · exp ${b.expiry_date}` : ""}
              {block ? ` · ${block}` : ""}
              {stock ? ` · ${s ? formatQty(s.available) : "none"} available` : ""}
            </option>
          );
        })}
      </select>
    </label>
  );
}
