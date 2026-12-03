/** Layout for the run timeline: tree order, depth, and waterfall bar geometry. */

export type TimelineStep = {
  span_id: string;
  parent_span_id: string | null;
  seq: number;
  started_at: string;
  ended_at: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
};

export type TimelineRow<S extends TimelineStep> = {
  step: S;
  depth: number;
  /** Bar start, as % of the run's duration. */
  offsetPct: number;
  /** Bar width, as % of the run's duration (at least MIN_BAR_PCT so instant steps stay visible). */
  widthPct: number;
  /** Total tokens relative to the step with the most tokens (0..100). */
  tokenPct: number;
};

export const MIN_BAR_PCT = 0.5;

const ms = (iso: string) => new Date(iso).getTime();

/** Depth-first order (children sorted by seq). Steps whose parent is missing become roots. */
export function buildTimeline<S extends TimelineStep>(steps: readonly S[]): TimelineRow<S>[] {
  if (steps.length === 0) return [];
  const ids = new Set(steps.map((s) => s.span_id));
  const children = new Map<string | null, S[]>();
  for (const step of steps) {
    const parent =
      step.parent_span_id !== null && ids.has(step.parent_span_id) ? step.parent_span_id : null;
    const list = children.get(parent) ?? [];
    list.push(step);
    children.set(parent, list);
  }
  for (const list of children.values()) list.sort((a, b) => a.seq - b.seq);

  const start = Math.min(...steps.map((s) => ms(s.started_at)));
  const end = Math.max(...steps.map((s) => ms(s.ended_at ?? s.started_at)));
  const total = Math.max(end - start, 1);
  const tokens = (s: S) => (s.input_tokens ?? 0) + (s.output_tokens ?? 0);
  const maxTokens = Math.max(...steps.map(tokens), 0);

  const rows: TimelineRow<S>[] = [];
  const visited = new Set<string>();
  const visit = (step: S, depth: number) => {
    if (visited.has(step.span_id)) return; // guards against cycles in malformed traces
    visited.add(step.span_id);
    const s = ms(step.started_at);
    const e = ms(step.ended_at ?? step.started_at);
    const offsetPct = ((s - start) / total) * 100;
    const widthPct = Math.max(((e - s) / total) * 100, MIN_BAR_PCT);
    rows.push({
      step,
      depth,
      offsetPct,
      widthPct: Math.min(widthPct, 100 - offsetPct),
      tokenPct: maxTokens > 0 ? (tokens(step) / maxTokens) * 100 : 0,
    });
    for (const child of children.get(step.span_id) ?? []) visit(child, depth + 1);
  };
  for (const root of children.get(null) ?? []) visit(root, 0);
  // Anything unreachable (cycles) is appended flat so no step is ever hidden.
  for (const step of [...steps].sort((a, b) => a.seq - b.seq)) visit(step, 0);
  return rows;
}
