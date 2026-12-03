import { describe, expect, it } from "vitest";

import { formatCost, formatDuration, formatTokens, shortId } from "@/lib/format";
import {
  EMPTY_FILTERS,
  PAGE_SIZE,
  filtersToQuery,
  filtersToSearch,
  parseFilters,
} from "@/lib/run-filters";
import { MIN_BAR_PCT, buildTimeline, type TimelineStep } from "@/lib/timeline";

describe("format", () => {
  it("formats costs", () => {
    expect(formatCost(null)).toBe("—");
    expect(formatCost(0)).toBe("$0");
    expect(formatCost(0.00001)).toBe("<$0.0001");
    expect(formatCost(0.01234)).toBe("$0.0123");
    expect(formatCost(12.5)).toBe("$12.50");
  });

  it("formats durations", () => {
    expect(formatDuration(undefined)).toBe("—");
    expect(formatDuration(250)).toBe("250ms");
    expect(formatDuration(1500)).toBe("1.50s");
    expect(formatDuration(42_000)).toBe("42.0s");
    expect(formatDuration(125_000)).toBe("2m 5s");
  });

  it("formats tokens and ids", () => {
    expect(formatTokens(999)).toBe("999");
    expect(formatTokens(1500)).toBe("1.5k");
    expect(formatTokens(25_000)).toBe("25k");
    expect(formatTokens(3_200_000)).toBe("3.2M");
    expect(shortId("0123456789abcdef")).toBe("01234567");
  });
});

describe("run filters", () => {
  it("round-trips through the URL and omits defaults", () => {
    const f = { ...EMPTY_FILTERS, q: "math", status: "error", sort: "cost_usd" as const, page: 3 };
    const search = filtersToSearch(f);
    expect(search).toBe("q=math&status=error&sort=cost_usd&page=3");
    expect(parseFilters(new URLSearchParams(search))).toEqual(f);
    expect(filtersToSearch(EMPTY_FILTERS)).toBe("");
  });

  it("sanitizes bad URL values", () => {
    const f = parseFilters(new URLSearchParams("sort=evil&order=sideways&page=-2"));
    expect(f.sort).toBe("started_at");
    expect(f.order).toBe("desc");
    expect(f.page).toBe(1);
  });

  it("builds the API query", () => {
    const query = filtersToQuery(
      { ...EMPTY_FILTERS, status: "ok", model: "gpt-4o", minCost: "0.5", maxCost: "abc", page: 2, since: "2026-01-02" },
      "default",
    );
    expect(query).toMatchObject({
      project: "default",
      status: ["ok"],
      model: ["gpt-4o"],
      min_cost: 0.5,
      limit: PAGE_SIZE,
      offset: PAGE_SIZE,
    });
    expect(query.max_cost).toBeUndefined();
    expect(query.outcome).toBeUndefined();
    expect(new Date(query.since ?? "").getDate()).toBe(2);
  });
});

function step(
  id: string,
  parent: string | null,
  seq: number,
  startS: number,
  endS: number | null,
  tokens = 0,
): TimelineStep {
  const t = (s: number) => new Date(Date.UTC(2026, 0, 1, 0, 0, s)).toISOString();
  return {
    span_id: id,
    parent_span_id: parent,
    seq,
    started_at: t(startS),
    ended_at: endS === null ? null : t(endS),
    input_tokens: tokens,
    output_tokens: 0,
  };
}

describe("buildTimeline", () => {
  it("orders depth-first by seq and computes bar geometry", () => {
    const rows = buildTimeline([
      step("b", "root", 2, 5, 10),
      step("a", "root", 1, 0, 5, 100),
      step("a1", "a", 3, 1, 2, 50),
      step("root", null, 0, 0, 10),
    ]);
    expect(rows.map((r) => [r.step.span_id, r.depth])).toEqual([
      ["root", 0],
      ["a", 1],
      ["a1", 2],
      ["b", 1],
    ]);
    const b = rows[3];
    expect(b.offsetPct).toBeCloseTo(50);
    expect(b.widthPct).toBeCloseTo(50);
    expect(rows[1].tokenPct).toBe(100);
    expect(rows[2].tokenPct).toBe(50);
  });

  it("keeps instant and unfinished steps visible and treats orphans as roots", () => {
    const rows = buildTimeline([step("x", "missing", 0, 0, null), step("y", null, 1, 0, 0)]);
    expect(rows).toHaveLength(2);
    expect(rows.every((r) => r.depth === 0)).toBe(true);
    expect(rows.every((r) => r.widthPct >= MIN_BAR_PCT)).toBe(true);
  });

  it("does not loop on cyclic parents", () => {
    const rows = buildTimeline([step("p", "q", 0, 0, 1), step("q", "p", 1, 0, 1)]);
    expect(rows.map((r) => r.step.span_id).sort()).toEqual(["p", "q"]);
  });

  it("handles no steps", () => {
    expect(buildTimeline([])).toEqual([]);
  });
});
