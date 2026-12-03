"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { OutcomeBadge, StatusBadge } from "@/components/run-badges";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, unwrap } from "@/lib/api/client";
import { formatCost, formatDuration, formatTimestamp, formatTokens } from "@/lib/format";
import { useProject } from "@/lib/project-context";
import {
  EMPTY_FILTERS,
  PAGE_SIZE,
  filtersToQuery,
  filtersToSearch,
  parseFilters,
  type RunFilters,
  type SortKey,
} from "@/lib/run-filters";

const SELECT_CLASS = "h-8 rounded-md border bg-background px-2 text-sm";

function FilterSelect({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: readonly string[];
  onChange: (value: string) => void;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs text-muted-foreground">
      {label}
      <select className={SELECT_CLASS} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">any</option>
        {options.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    </label>
  );
}

function FilterInput({
  label,
  value,
  onCommit,
  type = "text",
  placeholder,
  className,
}: {
  label: string;
  value: string;
  onCommit: (value: string) => void;
  type?: string;
  placeholder?: string;
  className?: string;
}) {
  // Local draft so typing doesn't refetch on every keystroke; commit on blur / Enter.
  const [draft, setDraft] = useState(value);
  const [synced, setSynced] = useState(value);
  if (value !== synced) {
    // The URL changed underneath us (e.g. "Clear"): adopt the new value.
    setSynced(value);
    setDraft(value);
  }
  return (
    <label className="flex flex-col gap-1 text-xs text-muted-foreground">
      {label}
      <Input
        type={type}
        value={draft}
        placeholder={placeholder}
        className={className ?? "h-8 w-32"}
        onChange={(e) => {
          setDraft(e.target.value);
          if (type === "date") onCommit(e.target.value);
        }}
        onBlur={() => draft !== value && onCommit(draft)}
        onKeyDown={(e) => e.key === "Enter" && onCommit(draft)}
      />
    </label>
  );
}

const SORTABLE: { key: SortKey; label: string }[] = [
  { key: "started_at", label: "Started" },
  { key: "step_count", label: "Steps" },
  { key: "latency_ms", label: "Latency" },
  { key: "cost_usd", label: "Cost" },
];

export function RunsView() {
  const { project } = useProject();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const filters = parseFilters(searchParams);

  const update = (patch: Partial<RunFilters>) => {
    const next = { ...filters, page: 1, ...patch };
    const search = filtersToSearch(next);
    router.replace(search ? `${pathname}?${search}` : pathname, { scroll: false });
  };

  const facets = useQuery({
    queryKey: ["facets", project],
    queryFn: async () =>
      unwrap(await api.GET("/v1/runs/facets", { params: { query: { project } } })),
  });

  const query = filtersToQuery(filters, project);
  const runs = useQuery({
    queryKey: ["runs", query],
    queryFn: async () => unwrap(await api.GET("/v1/runs", { params: { query } })),
    placeholderData: keepPreviousData,
  });

  const total = runs.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const sortBy = (key: SortKey) =>
    update({
      sort: key,
      order: filters.sort === key && filters.order === "desc" ? "asc" : "desc",
    });
  const isFiltered = filtersToSearch({ ...filters, page: 1 }) !== "";

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Runs</h1>
          <p className="text-sm text-muted-foreground">
            {runs.data ? `${total} run${total === 1 ? "" : "s"}` : "Loading…"} in{" "}
            <span className="font-mono">{project}</span>
          </p>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-3 rounded-lg border p-3">
        <FilterInput
          label="Search"
          value={filters.q}
          placeholder="name or trace id"
          className="h-8 w-52"
          onCommit={(q) => update({ q })}
        />
        <FilterSelect
          label="Status"
          value={filters.status}
          options={["ok", "error", "running"]}
          onChange={(status) => update({ status })}
        />
        <FilterSelect
          label="Outcome"
          value={filters.outcome}
          options={["pass", "fail", "unknown"]}
          onChange={(outcome) => update({ outcome })}
        />
        <FilterSelect
          label="Model"
          value={filters.model}
          options={facets.data?.models ?? []}
          onChange={(model) => update({ model })}
        />
        <FilterSelect
          label="Tag"
          value={filters.tag}
          options={facets.data?.tags ?? []}
          onChange={(tag) => update({ tag })}
        />
        <FilterInput
          label="Min cost ($)"
          value={filters.minCost}
          type="number"
          onCommit={(minCost) => update({ minCost })}
        />
        <FilterInput
          label="Max cost ($)"
          value={filters.maxCost}
          type="number"
          onCommit={(maxCost) => update({ maxCost })}
        />
        <FilterInput
          label="From"
          value={filters.since}
          type="date"
          className="h-8 w-36"
          onCommit={(since) => update({ since })}
        />
        <FilterInput
          label="To"
          value={filters.until}
          type="date"
          className="h-8 w-36"
          onCommit={(until) => update({ until })}
        />
        {isFiltered && (
          <Button variant="ghost" size="sm" onClick={() => update(EMPTY_FILTERS)}>
            Clear
          </Button>
        )}
      </div>

      {runs.error ? (
        <p className="rounded-md border border-destructive/40 p-4 text-sm text-destructive">
          Could not load runs: {runs.error.message}
        </p>
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Run</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Outcome</TableHead>
                <TableHead>Model</TableHead>
                {SORTABLE.map(({ key, label }) => (
                  <TableHead key={key} className={key === "started_at" ? "" : "text-right"}>
                    <button
                      type="button"
                      className="hover:text-foreground"
                      onClick={() => sortBy(key)}
                    >
                      {label}
                      {filters.sort === key ? (filters.order === "desc" ? " ↓" : " ↑") : ""}
                    </button>
                  </TableHead>
                ))}
                <TableHead className="text-right">Tokens</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.isPending
                ? Array.from({ length: 6 }, (_, i) => (
                    <TableRow key={i}>
                      <TableCell colSpan={9}>
                        <Skeleton className="h-5 w-full" />
                      </TableCell>
                    </TableRow>
                  ))
                : runs.data?.items.map((run) => (
                    <TableRow key={run.id} className="cursor-pointer">
                      <TableCell className="max-w-72">
                        <Link href={`/runs/${run.id}`} className="font-medium hover:underline">
                          {run.name ?? <span className="italic text-muted-foreground">unnamed</span>}
                        </Link>
                        {run.tags.length > 0 && (
                          <div className="truncate text-xs text-muted-foreground">
                            {run.tags.join(", ")}
                          </div>
                        )}
                      </TableCell>
                      <TableCell>
                        <StatusBadge status={run.status} />
                      </TableCell>
                      <TableCell>
                        <OutcomeBadge outcome={run.outcome} />
                      </TableCell>
                      <TableCell className="max-w-48 truncate font-mono text-xs">
                        {run.model_primary ?? "—"}
                      </TableCell>
                      <TableCell className="text-xs whitespace-nowrap">
                        {formatTimestamp(run.started_at)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{run.step_count}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatDuration(run.latency_ms)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatCost(run.cost_usd)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatTokens(run.input_tokens + run.output_tokens)}
                      </TableCell>
                    </TableRow>
                  ))}
              {runs.data?.items.length === 0 && (
                <TableRow>
                  <TableCell colSpan={9} className="py-10 text-center text-muted-foreground">
                    {isFiltered
                      ? "No runs match these filters."
                      : "No runs yet. Instrument an agent with the SDK to record one."}
                  </TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </div>
      )}

      {pages > 1 && (
        <div className="flex items-center justify-end gap-2 text-sm">
          <Button
            variant="outline"
            size="sm"
            disabled={filters.page <= 1}
            onClick={() => update({ page: filters.page - 1 })}
          >
            Previous
          </Button>
          <span className="tabular-nums text-muted-foreground">
            Page {filters.page} of {pages}
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={filters.page >= pages}
            onClick={() => update({ page: filters.page + 1 })}
          >
            Next
          </Button>
        </div>
      )}
    </div>
  );
}
