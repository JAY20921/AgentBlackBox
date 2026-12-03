import { describe, expect, it, vi } from "vitest";

import { fetchReadiness } from "@/lib/api";
import { NAV_ITEMS, isActive } from "@/lib/nav";

describe("isActive", () => {
  it("matches the exact route and its sub-routes only", () => {
    expect(isActive("/runs", "/runs")).toBe(true);
    expect(isActive("/runs/abc", "/runs")).toBe(true);
    expect(isActive("/runsx", "/runs")).toBe(false);
    expect(isActive("/", "/runs")).toBe(false);
  });

  it("has unique nav hrefs", () => {
    const hrefs = NAV_ITEMS.map((i) => i.href);
    expect(new Set(hrefs).size).toBe(hrefs.length);
  });
});

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status });
}

describe("fetchReadiness", () => {
  it("returns the body for a ready API", async () => {
    const body = { status: "ok", database: true, pgvector: true };
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(200, body));
    await expect(fetchReadiness("http://api", fetchImpl)).resolves.toEqual(body);
    expect(fetchImpl).toHaveBeenCalledWith("http://api/readyz", { cache: "no-store" });
  });

  it("returns the body for a 503 (database down)", async () => {
    const body = { status: "unavailable", database: false, pgvector: false };
    const fetchImpl = vi.fn().mockResolvedValue(jsonResponse(503, body));
    await expect(fetchReadiness("http://api", fetchImpl)).resolves.toEqual(body);
  });

  it("returns null on network errors and unexpected statuses", async () => {
    await expect(
      fetchReadiness("http://api", vi.fn().mockRejectedValue(new TypeError("fail"))),
    ).resolves.toBeNull();
    await expect(
      fetchReadiness("http://api", vi.fn().mockResolvedValue(jsonResponse(500, {}))),
    ).resolves.toBeNull();
  });
});
