"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { JsonBlock } from "@/components/json-block";
import { OutcomeBadge, StatusBadge } from "@/components/run-badges";
import { DivergencePanel } from "@/components/runs/divergence-panel";
import { ReplayPanel } from "@/components/runs/replay-panel";
import { RunTimeline } from "@/components/runs/run-timeline";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api, unwrap, type RunDetail } from "@/lib/api/client";
import { formatCost, formatDuration, formatTimestamp, formatTokens } from "@/lib/format";

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs text-muted-foreground">{label}</span>
      <span className="text-sm font-medium tabular-nums">{value}</span>
    </div>
  );
}

function TokenSplit({ run }: { run: RunDetail }) {
  const total = run.input_tokens + run.output_tokens;
  if (total === 0) return null;
  const inputPct = (run.input_tokens / total) * 100;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex h-2 overflow-hidden rounded-full bg-muted" aria-hidden>
        <span className="bg-sky-500/70" style={{ width: `${inputPct}%` }} />
        <span className="bg-violet-500/70" style={{ width: `${100 - inputPct}%` }} />
      </div>
      <div className="flex justify-between text-xs text-muted-foreground">
        <span>input {formatTokens(run.input_tokens)}</span>
        <span>output {formatTokens(run.output_tokens)}</span>
      </div>
    </div>
  );
}

export function RunDetailView({ id }: { id: string }) {
  const { data: run, error, isPending } = useQuery({
    queryKey: ["run", id],
    queryFn: async () =>
      unwrap(await api.GET("/v1/runs/{run_id}", { params: { path: { run_id: id } } })),
  });

  if (isPending) return <Skeleton className="h-96 w-full" />;
  if (error) {
    const notFound = error instanceof ApiError && (error.status === 404 || error.status === 422);
    return (
      <div className="flex flex-col gap-2">
        <Link href="/runs" className="text-sm text-muted-foreground hover:underline">
          ← Runs
        </Link>
        <p className="text-sm text-destructive">
          {notFound ? "Run not found." : `Could not load run: ${error.message}`}
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <Link href="/runs" className="text-sm text-muted-foreground hover:underline">
          ← Runs
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{run.name ?? "unnamed run"}</h1>
          <StatusBadge status={run.status} />
          <OutcomeBadge outcome={run.outcome} />
          {run.tags.map((t) => (
            <Badge key={t} variant="outline">
              {t}
            </Badge>
          ))}
        </div>
        {run.outcome_reason && (
          <p className="text-sm text-muted-foreground">
            {run.outcome_source ?? "label"}: {run.outcome_reason}
          </p>
        )}
        <p className="font-mono text-xs text-muted-foreground">trace {run.trace_id}</p>
      </div>

      {run.replay_of && <DivergencePanel runId={run.id} originalId={run.replay_of} />}

      <Card>
        <CardContent className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Started" value={formatTimestamp(run.started_at)} />
          <Stat label="Latency" value={formatDuration(run.latency_ms)} />
          <Stat label="Steps" value={run.step_count} />
          <Stat label="Model" value={<span className="font-mono text-xs">{run.model_primary ?? "—"}</span>} />
          <Stat label="Cost" value={formatCost(run.cost_usd)} />
          <div className="flex flex-col gap-1">
            <span className="text-xs text-muted-foreground">Tokens</span>
            <TokenSplit run={run} />
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Input</CardTitle>
          </CardHeader>
          <CardContent>
            <JsonBlock value={run.input} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Output</CardTitle>
          </CardHeader>
          <CardContent>
            <JsonBlock value={run.output} />
          </CardContent>
        </Card>
      </div>

      <section className="flex flex-col gap-2">
        <h2 className="text-lg font-semibold tracking-tight">Timeline</h2>
        <RunTimeline steps={run.steps} />
      </section>

      <ReplayPanel runId={run.id} />

      {Object.keys(run.meta).length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm text-muted-foreground">Metadata</summary>
          <JsonBlock value={run.meta} className="mt-2" />
        </details>
      )}
    </div>
  );
}
