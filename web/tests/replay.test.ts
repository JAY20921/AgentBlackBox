import { describe, expect, it } from "vitest";

import type { Job, ReplayItem } from "@/lib/api/client";
import {
  describeDivergence,
  divergenceLabel,
  formatDelta,
  formatSimilarity,
  isJobActive,
  visibleJobs,
} from "@/lib/replay";

function job(id: string, status: string, updated_at: string, result: Job["result"] = null): Job {
  return {
    id,
    status,
    updated_at,
    result,
    project_id: null,
    type: "replay",
    payload: {},
    attempts: 1,
    max_attempts: 3,
    locked_by: null,
    run_after: updated_at,
    error: null,
    created_at: updated_at,
  };
}

function item(started_at: string): ReplayItem {
  return { run: { started_at } as ReplayItem["run"], report: null };
}

describe("divergence text", () => {
  it("labels kinds", () => {
    expect(divergenceLabel("different_args")).toBe("different tool arguments");
    expect(divergenceLabel("brand_new_kind")).toBe("brand new kind");
    expect(divergenceLabel(null)).toBe("no divergence");
  });

  it("describes a verdict", () => {
    expect(describeDivergence({ diverged: false, kind: null, first_divergence_seq: null })).toBe(
      "Identical to the original",
    );
    expect(
      describeDivergence({ diverged: true, kind: "cassette_miss", first_divergence_seq: 1 }),
    ).toBe("Diverged at step 1: call not in the recording");
    expect(
      describeDivergence({ diverged: true, kind: "different_final_output", first_divergence_seq: null }),
    ).toBe("Diverged: different final output");
  });
});

describe("jobs", () => {
  it("knows active jobs", () => {
    expect(isJobActive({ status: "queued" })).toBe(true);
    expect(isJobActive({ status: "running" })).toBe(true);
    expect(isJobActive({ status: "done" })).toBe(false);
  });

  it("shows active jobs and failures newer than the latest replay", () => {
    const jobs = [
      job("q", "queued", "2026-01-01T00:00:05Z"),
      job("old-fail", "failed", "2026-01-01T00:00:01Z"),
      job("new-fail", "failed", "2026-01-01T00:00:09Z"),
      job("done", "done", "2026-01-01T00:00:03Z", { replay_run_id: "r1" }),
      job("lost", "done", "2026-01-01T00:00:08Z", {}),
    ];
    const ids = visibleJobs(jobs, [item("2026-01-01T00:00:02Z")]).map((j) => j.id);
    expect(ids).toEqual(["q", "new-fail", "lost"]);
  });
});

describe("number formatting", () => {
  it("formats similarity and deltas", () => {
    expect(formatSimilarity(0.876)).toBe("88%");
    expect(formatSimilarity(null)).toBe("—");
    expect(formatDelta(10, 12)).toBe("+2");
    expect(formatDelta(12, 10)).toBe("−2");
    expect(formatDelta(5, 5)).toBe("±0");
    expect(formatDelta(0.001, 0.0005, 4)).toBe("−0.0005");
  });
});
