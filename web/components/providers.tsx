"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { ProjectProvider } from "@/lib/project-context";

let browserQueryClient: QueryClient | undefined;

function getQueryClient(): QueryClient {
  const make = () =>
    new QueryClient({ defaultOptions: { queries: { staleTime: 10_000, retry: 1 } } });
  // Fresh client per server render; one shared client in the browser.
  if (typeof window === "undefined") return make();
  browserQueryClient ??= make();
  return browserQueryClient;
}

export function Providers({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={getQueryClient()}>
      <ProjectProvider>{children}</ProjectProvider>
    </QueryClientProvider>
  );
}
