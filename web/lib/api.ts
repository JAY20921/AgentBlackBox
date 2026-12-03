/** Base URL of the AgentBlackBox API, as seen from the browser. */
export const API_URL: string =
  process.env.NEXT_PUBLIC_ABB_API_URL?.replace(/\/+$/, "") ?? "http://localhost:8000";

export type Readiness = {
  status: "ok" | "unavailable";
  database: boolean;
  pgvector: boolean;
};

export async function fetchReadiness(
  baseUrl: string = API_URL,
  fetchImpl: typeof fetch = fetch,
): Promise<Readiness | null> {
  try {
    const resp = await fetchImpl(`${baseUrl}/readyz`, { cache: "no-store" });
    // /readyz returns 503 with a body when the database is down.
    if (resp.status !== 200 && resp.status !== 503) return null;
    return (await resp.json()) as Readiness;
  } catch {
    return null;
  }
}
