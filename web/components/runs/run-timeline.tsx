"use client";

import { ChevronRight } from "lucide-react";
import { useState } from "react";

import { KIND_BAR_COLORS, KindBadge } from "@/components/run-badges";
import { StepDetail } from "@/components/runs/step-detail";
import type { Step } from "@/lib/api/client";
import { formatCost, formatDuration, formatTokens } from "@/lib/format";
import { buildTimeline } from "@/lib/timeline";
import { cn } from "@/lib/utils";

const INDENT_PX = 16;

export function RunTimeline({ steps }: { steps: Step[] }) {
  const rows = buildTimeline(steps);
  const [open, setOpen] = useState<ReadonlySet<string>>(() => new Set());
  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground">This run has no steps.</p>;
  }

  return (
    <div className="overflow-hidden rounded-lg border">
      <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)_5rem_6rem_5rem] gap-3 border-b bg-muted/40 px-3 py-2 text-xs font-medium text-muted-foreground">
        <span>Step</span>
        <span>Timeline</span>
        <span className="text-right">Latency</span>
        <span className="text-right">Tokens</span>
        <span className="text-right">Cost</span>
      </div>
      {rows.map(({ step, depth, offsetPct, widthPct, tokenPct }) => {
        const isOpen = open.has(step.span_id);
        const tokens = (step.input_tokens ?? 0) + (step.output_tokens ?? 0);
        return (
          <div key={step.span_id} className="border-b last:border-b-0">
            <button
              type="button"
              aria-expanded={isOpen}
              onClick={() => toggle(step.span_id)}
              className={cn(
                "grid w-full grid-cols-[minmax(0,2fr)_minmax(0,3fr)_5rem_6rem_5rem] items-center gap-3 px-3 py-1.5 text-left text-sm hover:bg-muted/50",
                step.error && "bg-destructive/5",
              )}
            >
              <span
                className="flex min-w-0 items-center gap-2"
                style={{ paddingLeft: depth * INDENT_PX }}
              >
                <ChevronRight
                  className={cn("size-3.5 shrink-0 transition-transform", isOpen && "rotate-90")}
                />
                <KindBadge kind={step.kind} />
                <span className={cn("truncate", step.error && "text-destructive")}>
                  {step.name}
                </span>
              </span>
              <span className="relative h-3 rounded-sm bg-muted/50" aria-hidden>
                <span
                  className={cn(
                    "absolute inset-y-0 rounded-sm",
                    step.error ? "bg-destructive/70" : KIND_BAR_COLORS[step.kind],
                  )}
                  style={{ left: `${offsetPct}%`, width: `${widthPct}%` }}
                />
              </span>
              <span className="text-right text-xs tabular-nums">
                {formatDuration(step.latency_ms)}
              </span>
              <span className="flex flex-col items-end gap-0.5">
                <span className="text-xs tabular-nums">{tokens ? formatTokens(tokens) : "—"}</span>
                {tokens > 0 && (
                  <span className="h-1 w-full rounded-full bg-muted" aria-hidden>
                    <span
                      className="block h-1 rounded-full bg-sky-500/70"
                      style={{ width: `${tokenPct}%` }}
                    />
                  </span>
                )}
              </span>
              <span className="text-right text-xs tabular-nums">
                {step.cost_usd ? formatCost(step.cost_usd) : "—"}
              </span>
            </button>
            {isOpen && <StepDetail step={step} />}
          </div>
        );
      })}
    </div>
  );
}
