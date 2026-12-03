"use client";

import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { fetchReadiness, type Readiness } from "@/lib/api";

type State = { kind: "loading" } | { kind: "done"; readiness: Readiness | null };

export function ApiStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    void fetchReadiness().then((readiness) => {
      if (!cancelled) setState({ kind: "done", readiness });
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (state.kind === "loading") {
    return <Badge variant="outline">API: checking…</Badge>;
  }
  const { readiness } = state;
  if (readiness === null) {
    return <Badge variant="destructive">API: unreachable</Badge>;
  }
  if (readiness.status === "ok") {
    return <Badge variant="secondary">API: ready</Badge>;
  }
  return (
    <Badge variant="destructive">
      API: {readiness.database ? "pgvector missing" : "database down"}
    </Badge>
  );
}
