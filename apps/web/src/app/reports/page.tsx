"use client";

import { ReportsList } from "@/components/CommandCentre";
import { NoAccess } from "@/components/States";
import { useSession } from "@/lib/session";

export default function ReportsPage() {
  const { can } = useSession();
  if (!can("reports.view")) return <NoAccess what="Reports" />;
  return <ReportsList />;
}
