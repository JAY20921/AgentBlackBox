"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { KindBadge } from "@/components/run-badges";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { ApiError, api, unwrap, type AlignmentRow, type Divergence } from "@/lib/api/client";
import { formatCost, formatDuration, formatTokens } from "@/lib/format";
import {
  ROW_LABELS,
  ROW_STYLES,
  describeDivergence,
  divergenceLabel,
  formatDelta,
  formatSimilarity,
} from "@/lib/replay";
import { cn } from "@/lib/utils";

const POLL_MS = 2000;

function StepCell({ seq, name }: { seq: number | null; name: string | null }) {
  if (seq === null) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex min-w-0 items-baseline gap-2">
      <span className="font-mono text-xs text-muted-foreground tabular-nums">#{seq}</span>
      <span className="truncate font-mono text-xs">{name}</span>
    </span>
  );
}

function Row({ row, first }: { row: AlignmentRow; first: boolean }) {
  return (
    <div
      className={cn(
        "grid grid-cols-[3.5rem_minmax(0,1fr)_5.5rem_minmax(0,1fr)_minmax(0,1.5fr)] items-center gap-3 border-t px-3 py-2 text-sm",
        ROW_STYLES[row.status],
        first && "ring-2 ring-amber-500/60 ring-inset",
      )}
    >
      <KindBadge kind={row.step_kind} />
      <StepCell seq={row.original_seq} name={row.name} />
      <span className="text-xs font-medium">{ROW_LABELS[row.status]}</span>
      <StepCell seq={row.replay_seq} name={row.replay_name} />
      <span className="text-xs text-muted-foreground">
        {row.kind ? divergenceLabel(row.kind) : ""}
        {row.detail && row.kind ? ` · ${row.detail}` : ""}
        {row.similarity !== null ? ` · ${formatSimilarity(row.similarity)} similar` : ""}
      </span>
    </div>
  );
}

function Totals({ report }: { report: Divergence }) {
  const { original, replay } = report.summary;
  const items = [
    ["Steps", original.step_count, replay.step_count, String(original.step_count), String(replay.step_count), 0],
    [
      "Tokens",
      original.input_tokens + original.output_tokens,
      replay.input_tokens + replay.output_tokens,
      formatTokens(original.input_tokens + original.output_tokens),
      formatTokens(replay.input_tokens + replay.output_tokens),
      0,
    ],
    ["Cost", original.cost_usd, replay.cost_usd, formatCost(original.cost_usd), formatCost(replay.cost_usd), 4],
    [
      "Latency",
      original.latency_ms ?? 0,
      replay.latency_ms ?? 0,
      formatDuration(original.latency_ms),
      formatDuration(replay.latency_ms),
      0,
    ],
  ] as const;
  return (
    <dl className="grid grid-cols-2 gap-4 sm:grid-cols-5">
      {items.map(([label, before, after, a, b, digits]) => (
        <div key={label} className="flex flex-col gap-0.5">
          <dt className="text-xs text-muted-foreground">{label}</dt>
          <dd className="text-sm tabular-nums">
            {a} → {b}{" "}
            <span className="text-xs text-muted-foreground">({formatDelta(before, after, digits)})</span>
          </dd>
        </div>
      ))}
      <div className="flex flex-col gap-0.5">
        <dt className="text-xs text-muted-foreground">Output</dt>
        <dd className="text-sm">
          {report.summary.output_match
            ? "identical"
            : `${formatSimilarity(report.summary.output_similarity)} similar`}
        </dd>
      </div>
    </dl>
  );
}

export function DivergencePanel({ runId, originalId }: { runId: string; originalId: string }) {
  const { data: report, error, isPending } = useQuery({
    queryKey: ["divergence", runId],
    queryFn: async () =>
      unwrap(await api.GET("/v1/runs/{run_id}/divergence", { params: { path: { run_id: runId } } })),
    retry: (count, err) => err instanceof ApiError && err.status === 409 && count < 30,
    retryDelay: POLL_MS,
  });

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
        <CardTitle className="text-sm">Divergence from the original</CardTitle>
        <Link href={`/runs/${originalId}`} className="text-sm text-muted-foreground hover:underline">
          Open the original run →
        </Link>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {isPending && <Skeleton className="h-24 w-full" />}
        {error && (
          <p className="text-sm text-muted-foreground">
            {error instanceof ApiError && error.status === 409
              ? "The replay is still running."
              : `Could not compare: ${error.message}`}
          </p>
        )}
        {report && (
          <>
            <p
              className={cn(
                "text-base font-medium",
                report.diverged ? "text-amber-700 dark:text-amber-400" : "text-emerald-700 dark:text-emerald-400",
              )}
            >
              {describeDivergence(report)}
              <span className="ml-2 text-sm font-normal text-muted-foreground">({report.mode} mode)</span>
            </p>
            <p className="text-xs text-muted-foreground">
              {report.summary.matched} same · {report.summary.different} different ·{" "}
              {report.summary.missing} missing · {report.summary.extra} extra
            </p>
            <Totals report={report} />
            {report.alignment.length > 0 && (
              <div className="overflow-hidden rounded-lg border">
                <div className="grid grid-cols-[3.5rem_minmax(0,1fr)_5.5rem_minmax(0,1fr)_minmax(0,1.5fr)] gap-3 bg-muted/40 px-3 py-2 text-xs font-medium text-muted-foreground">
                  <span>Kind</span>
                  <span>Original step</span>
                  <span>Status</span>
                  <span>Replay step</span>
                  <span>Difference</span>
                </div>
                {report.alignment.map((row, i) => (
                  <Row
                    key={`${row.original_seq}-${row.replay_seq}-${i}`}
                    row={row}
                    first={i === report.summary.first_divergence_index}
                  />
                ))}
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
