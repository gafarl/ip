"use client";

import { CommandCentre } from "@/components/CommandCentre";
import { NoAccess } from "@/components/States";
import { useSession } from "@/lib/session";

export default function CommandCentrePage() {
  const { can } = useSession();
  if (!can("command_centre.view")) return <NoAccess what="the Command Centre" />;
  return <CommandCentre />;
}
