/** Runs-list filter state <-> URL search params <-> API query. */

export type SortKey = "started_at" | "cost_usd" | "latency_ms" | "step_count";

export type RunFilters = {
  q: string;
  status: string;
  outcome: string;
  model: string;
  tag: string;
  minCost: string;
  maxCost: string;
  since: string; // yyyy-mm-dd
  until: string; // yyyy-mm-dd
  sort: SortKey;
  order: "asc" | "desc";
  page: number;
};

export const PAGE_SIZE = 50;

export const EMPTY_FILTERS: RunFilters = {
  q: "",
  status: "",
  outcome: "",
  model: "",
  tag: "",
  minCost: "",
  maxCost: "",
  since: "",
  until: "",
  sort: "started_at",
  order: "desc",
  page: 1,
};

const SORT_KEYS: readonly SortKey[] = ["started_at", "cost_usd", "latency_ms", "step_count"];

type ParamsLike = { get(name: string): string | null };

export function parseFilters(params: ParamsLike): RunFilters {
  const str = (key: string) => params.get(key) ?? "";
  const sort = str("sort") as SortKey;
  const page = Number.parseInt(str("page"), 10);
  return {
    q: str("q"),
    status: str("status"),
    outcome: str("outcome"),
    model: str("model"),
    tag: str("tag"),
    minCost: str("min_cost"),
    maxCost: str("max_cost"),
    since: str("since"),
    until: str("until"),
    sort: SORT_KEYS.includes(sort) ? sort : "started_at",
    order: str("order") === "asc" ? "asc" : "desc",
    page: Number.isFinite(page) && page > 0 ? page : 1,
  };
}

/** URL search string for the filters, omitting defaults (so URLs stay short). */
export function filtersToSearch(f: RunFilters): string {
  const p = new URLSearchParams();
  const set = (key: string, value: string) => {
    if (value) p.set(key, value);
  };
  set("q", f.q);
  set("status", f.status);
  set("outcome", f.outcome);
  set("model", f.model);
  set("tag", f.tag);
  set("min_cost", f.minCost);
  set("max_cost", f.maxCost);
  set("since", f.since);
  set("until", f.until);
  if (f.sort !== "started_at") p.set("sort", f.sort);
  if (f.order !== "desc") p.set("order", f.order);
  if (f.page > 1) p.set("page", String(f.page));
  return p.toString();
}

function toNumber(value: string): number | undefined {
  if (value.trim() === "") return undefined;
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? n : undefined;
}

export type RunsQuery = {
  project: string;
  q?: string;
  status?: string[];
  outcome?: string[];
  model?: string[];
  tag?: string;
  min_cost?: number;
  max_cost?: number;
  since?: string;
  until?: string;
  sort: SortKey;
  order: "asc" | "desc";
  limit: number;
  offset: number;
};

/** Query parameters for `GET /v1/runs`. Dates are whole days in the browser's timezone. */
export function filtersToQuery(f: RunFilters, project: string): RunsQuery {
  const query: RunsQuery = {
    project,
    sort: f.sort,
    order: f.order,
    limit: PAGE_SIZE,
    offset: (f.page - 1) * PAGE_SIZE,
  };
  if (f.q) query.q = f.q;
  if (f.status) query.status = [f.status];
  if (f.outcome) query.outcome = [f.outcome];
  if (f.model) query.model = [f.model];
  if (f.tag) query.tag = f.tag;
  const minCost = toNumber(f.minCost);
  const maxCost = toNumber(f.maxCost);
  if (minCost !== undefined) query.min_cost = minCost;
  if (maxCost !== undefined) query.max_cost = maxCost;
  if (f.since) query.since = new Date(`${f.since}T00:00:00`).toISOString();
  if (f.until) query.until = new Date(`${f.until}T23:59:59.999`).toISOString();
  return query;
}
