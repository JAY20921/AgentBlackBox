/** Replay and divergence display logic. Pure functions, unit-tested. */

import type { AlignmentRow, DivergenceBrief, Job, ReplayItem } from "@/lib/api/client";

export const REPLAY_MODES = [
  { value: "tools", label: "tools: live LLM, recorded tool results" },
  { value: "full", label: "full: recorded LLM and tool results" },
] as const;

export const MISS_POLICIES = [
  { value: "strict", label: "strict: stop at the first unrecorded call" },
  { value: "live", label: "live: run unrecorded calls for real" },
  { value: "error", label: "error: raise an error the agent can handle" },
] as const;

export const DIVERGENCE_LABELS: Record<string, string> = {
  different_response: "different LLM response",
  cassette_miss: "call not in the recording",
  different_tool: "different tool",
  different_step: "different step",
  different_args: "different tool arguments",
  different_result: "different tool result",
  different_status: "different success/failure",
  missing_step: "step missing in the replay",
  extra_step: "extra step in the replay",
  different_final_output: "different final output",
};

export function divergenceLabel(kind: string | null | undefined): string {
  if (!kind) return "no divergence";
  return DIVERGENCE_LABELS[kind] ?? kind.replaceAll("_", " ");
}

/** One line verdict, e.g. "Diverged at step 3: different tool arguments". */
export function describeDivergence(report: Pick<DivergenceBrief, "diverged" | "kind" | "first_divergence_seq">): string {
  if (!report.diverged) return "Identical to the original";
  const where = report.first_divergence_seq === null ? "" : ` at step ${report.first_divergence_seq}`;
  return `Diverged${where}: ${divergenceLabel(report.kind)}`;
}

export function isJobActive(job: Pick<Job, "status">): boolean {
  return job.status === "queued" || job.status === "running";
}

/** Jobs to show next to the replay list: active ones, and failures not followed by a replay. */
export function visibleJobs(jobs: Job[], items: ReplayItem[]): Job[] {
  const replayed = new Set(
    jobs
      .filter((j) => j.status === "done" && typeof j.result?.replay_run_id === "string")
      .map((j) => j.id),
  );
  const newestReplay = items.reduce(
    (latest, i) => (i.run.started_at > latest ? i.run.started_at : latest),
    "",
  );
  return jobs.filter(
    (j) =>
      isJobActive(j) ||
      (j.status === "failed" && j.updated_at > newestReplay) ||
      (j.status === "done" && !replayed.has(j.id) && j.updated_at > newestReplay),
  );
}

export const ROW_STYLES: Record<AlignmentRow["status"], string> = {
  match: "",
  different: "bg-amber-500/10",
  missing: "bg-red-500/10",
  extra: "bg-sky-500/10",
};

export const ROW_LABELS: Record<AlignmentRow["status"], string> = {
  match: "same",
  different: "differs",
  missing: "missing",
  extra: "extra",
};

export function formatSimilarity(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return `${Math.round(value * 100)}%`;
}

/** Signed change from `before` to `after`, for side-by-side totals ("+12", "−0.0010"). */
export function formatDelta(before: number, after: number, digits = 0): string {
  const delta = after - before;
  if (Math.abs(delta) < 10 ** -Math.max(digits, 0) / 2) return "±0";
  const sign = delta > 0 ? "+" : "−";
  return `${sign}${Math.abs(delta).toFixed(digits)}`;
}
