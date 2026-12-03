import type { Metadata } from "next";
import { Suspense } from "react";

import { RunsView } from "@/components/runs/runs-view";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Runs" };

export default function RunsPage() {
  return (
    // RunsView reads search params, so it renders inside Suspense (Cache Components).
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <RunsView />
    </Suspense>
  );
}
