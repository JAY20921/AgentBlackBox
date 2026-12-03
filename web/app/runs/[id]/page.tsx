import type { Metadata } from "next";
import { Suspense } from "react";

import { RunDetailView } from "@/components/runs/run-detail-view";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Run" };

export default function RunPage({ params }: PageProps<"/runs/[id]">) {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      {params.then(({ id }) => (
        <RunDetailView id={id} />
      ))}
    </Suspense>
  );
}
