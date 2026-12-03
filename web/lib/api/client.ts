import createClient from "openapi-fetch";

import { API_URL } from "@/lib/api";
import type { components, paths } from "@/lib/api/schema";

/** Typed client generated from the server's OpenAPI schema (`npm run gen:api`). */
export const api = createClient<paths>({ baseUrl: API_URL });

export type RunSummary = components["schemas"]["RunSummary"];
export type RunDetail = components["schemas"]["RunDetail"];
export type RunList = components["schemas"]["RunList"];
export type RunFacets = components["schemas"]["RunFacets"];
export type Step = components["schemas"]["StepOut"];
export type Project = components["schemas"]["ProjectOut"];
export type ApiKey = components["schemas"]["ApiKeyOut"];
export type ApiKeyCreated = components["schemas"]["ApiKeyCreated"];

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

/** Turn an openapi-fetch result into data or a thrown ApiError (for TanStack Query). */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || result.data === undefined) {
    const detail =
      typeof result.error === "object" && result.error !== null && "detail" in result.error
        ? String((result.error as { detail: unknown }).detail)
        : result.response.statusText;
    throw new ApiError(detail || `HTTP ${result.response.status}`, result.response.status);
  }
  return result.data;
}
