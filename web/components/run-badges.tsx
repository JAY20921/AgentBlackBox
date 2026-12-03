import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const STATUS_STYLES: Record<string, string> = {
  ok: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400",
  error: "bg-red-500/15 text-red-700 dark:text-red-400",
  running: "bg-sky-500/15 text-sky-700 dark:text-sky-400",
};

const OUTCOME_STYLES: Record<string, string> = {
  pass: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400",
  fail: "bg-red-500/15 text-red-700 dark:text-red-400",
  unknown: "bg-muted text-muted-foreground",
};

const KIND_STYLES: Record<string, string> = {
  invoke_agent: "bg-violet-500/15 text-violet-700 dark:text-violet-400",
  chat: "bg-sky-500/15 text-sky-700 dark:text-sky-400",
  execute_tool: "bg-amber-500/15 text-amber-700 dark:text-amber-400",
  mcp_call: "bg-orange-500/15 text-orange-700 dark:text-orange-400",
  custom: "bg-muted text-muted-foreground",
};

export const KIND_LABELS: Record<string, string> = {
  invoke_agent: "agent",
  chat: "llm",
  execute_tool: "tool",
  mcp_call: "mcp",
  custom: "step",
};

export const KIND_BAR_COLORS: Record<string, string> = {
  invoke_agent: "bg-violet-500/60",
  chat: "bg-sky-500/70",
  execute_tool: "bg-amber-500/70",
  mcp_call: "bg-orange-500/70",
  custom: "bg-muted-foreground/40",
};

export function StatusBadge({ status }: { status: string }) {
  return <Badge className={cn("border-transparent", STATUS_STYLES[status])}>{status}</Badge>;
}

export function OutcomeBadge({ outcome }: { outcome: string }) {
  return <Badge className={cn("border-transparent", OUTCOME_STYLES[outcome])}>{outcome}</Badge>;
}

export function KindBadge({ kind }: { kind: string }) {
  return (
    <Badge className={cn("w-12 justify-center border-transparent", KIND_STYLES[kind])}>
      {KIND_LABELS[kind] ?? kind}
    </Badge>
  );
}
