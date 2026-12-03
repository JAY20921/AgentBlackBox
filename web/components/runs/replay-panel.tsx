"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RotateCcw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { StatusBadge } from "@/components/run-badges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api, unwrap, type Job, type ReplayRequest } from "@/lib/api/client";
import { formatTimestamp } from "@/lib/format";
import { MISS_POLICIES, REPLAY_MODES, describeDivergence, isJobActive, visibleJobs } from "@/lib/replay";
import { cn } from "@/lib/utils";

const SELECT_CLASS = "h-8 rounded-md border bg-background px-2 text-sm";
const POLL_MS = 2000;

function JobLine({ job }: { job: Job }) {
  if (job.status === "failed") {
    return (
      <p className="text-sm text-destructive">
        Replay failed: {job.error ?? "unknown error"}
      </p>
    );
  }
  if (job.status === "done") {
    return (
      <p className="text-sm text-muted-foreground">
        The replay finished, but its spans have not arrived yet.
      </p>
    );
  }
  const waiting = job.status === "queued";
  return (
    <div className="flex flex-col gap-1 rounded-md border border-dashed p-3 text-sm">
      <p>
        {waiting ? "Queued: waiting for a runner." : `Running on ${job.locked_by ?? "a runner"}…`}{" "}
        <span className="text-muted-foreground">({String(job.payload.mode)} mode)</span>
      </p>
      {waiting && (
        <p className="text-xs text-muted-foreground">
          Replays run next to your agent code. Start a runner with your agent&apos;s entrypoint:{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono">
            abb runner --entrypoint my_pkg.agent:run
          </code>
        </p>
      )}
    </div>
  );
}

export function ReplayPanel({ runId }: { runId: string }) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<ReplayRequest["mode"]>("tools");
  const [onMiss, setOnMiss] = useState<ReplayRequest["on_miss"]>("strict");

  const replays = useQuery({
    queryKey: ["replays", runId],
    queryFn: async () =>
      unwrap(await api.GET("/v1/runs/{run_id}/replays", { params: { path: { run_id: runId } } })),
    refetchInterval: (query) => (query.state.data?.jobs.some(isJobActive) ? POLL_MS : false),
  });

  const request = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/v1/runs/{run_id}/replay", {
          params: { path: { run_id: runId } },
          body: { mode, on_miss: onMiss },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["replays", runId] }),
  });

  const items = replays.data?.items ?? [];
  const jobs = visibleJobs(replays.data?.jobs ?? [], items);
  const busy = request.isPending || jobs.some(isJobActive);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm">Replay</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Mode
            <select
              className={SELECT_CLASS}
              value={mode}
              onChange={(e) => setMode(e.target.value as ReplayRequest["mode"])}
            >
              {REPLAY_MODES.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted-foreground">
            Unrecorded calls
            <select
              className={SELECT_CLASS}
              value={onMiss}
              onChange={(e) => setOnMiss(e.target.value as ReplayRequest["on_miss"])}
            >
              {MISS_POLICIES.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <Button onClick={() => request.mutate()} disabled={busy}>
            <RotateCcw data-icon="inline-start" />
            Replay run
          </Button>
        </div>
        {request.error && (
          <p className="text-sm text-destructive">Could not queue the replay: {request.error.message}</p>
        )}
        {jobs.map((job) => (
          <JobLine key={job.id} job={job} />
        ))}
        {items.length > 0 && (
          <ul className="flex flex-col divide-y rounded-md border">
            {items.map(({ run, report }) => (
              <li key={run.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                <Link href={`/runs/${run.id}`} className="font-medium hover:underline">
                  {formatTimestamp(run.started_at)}
                </Link>
                <StatusBadge status={run.status} />
                {report ? (
                  <>
                    <Badge variant="outline">{report.mode}</Badge>
                    <span
                      className={cn(
                        report.diverged
                          ? "text-amber-700 dark:text-amber-400"
                          : "text-emerald-700 dark:text-emerald-400",
                      )}
                    >
                      {describeDivergence(report)}
                    </span>
                  </>
                ) : (
                  <span className="text-muted-foreground">not compared yet</span>
                )}
              </li>
            ))}
          </ul>
        )}
        {replays.isSuccess && items.length === 0 && jobs.length === 0 && (
          <p className="text-sm text-muted-foreground">
            Re-run this agent with its recorded tool results (tools mode) or with everything recorded
            (full mode), then compare step by step.
          </p>
        )}
      </CardContent>
    </Card>
  );
}
