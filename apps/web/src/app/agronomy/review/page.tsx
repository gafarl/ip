"use client";

import { RecommendationCard } from "@/components/Agronomy";
import { usePaged } from "@/components/Manufacturing";
import { Empty, ErrorNotice, Loading, NoAccess } from "@/components/States";
import type { Recommendation } from "@/lib/agronomy";
import { useSession } from "@/lib/session";

export default function ReviewQueuePage() {
  const { can } = useSession();
  const canRead = can("agronomy.read");
  const { load, refresh } = usePaged<Recommendation>("/agronomy/recommendations", { review_status: ["pending_review"], page_size: 50 }, canRead);
  if (!canRead) return <NoAccess what="the recommendation review queue" />;
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Recommendations to review</h1>
          <p className="muted">Every recommendation needs approval from someone other than its author before it can be used. Nothing here is sent to farmers.</p>
        </div>
      </div>
      {load.status === "loading" ? <Loading /> : null}
      {load.status === "error" ? <ErrorNotice error={load.error} onRetry={() => void refresh()} /> : null}
      {load.status === "ok" && load.data.items.length === 0 ? <Empty title="Nothing waiting for review." /> : null}
      {load.status === "ok" ? (
        <div className="stack">
          {load.data.items.map((r) => (
            <RecommendationCard key={`${r.id}:${r.version}`} rec={r} onChange={() => void refresh()} />
          ))}
        </div>
      ) : null}
    </>
  );
}
