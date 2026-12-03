import { JsonBlock } from "@/components/json-block";
import { MessageList } from "@/components/runs/message-list";
import type { Step } from "@/lib/api/client";
import { formatCost, formatDuration, formatTimestamp } from "@/lib/format";

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-mono text-xs break-all">{children}</dd>
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col gap-1.5">
      <h4 className="text-xs font-semibold tracking-wide text-muted-foreground uppercase">
        {title}
      </h4>
      {children}
    </section>
  );
}

const IO_LABELS: Record<string, [string, string]> = {
  chat: ["Input messages", "Output messages"],
  execute_tool: ["Arguments", "Result"],
  mcp_call: ["Arguments", "Result"],
};

export function StepDetail({ step }: { step: Step }) {
  const [inputLabel, outputLabel] = IO_LABELS[step.kind] ?? ["Input", "Output"];
  const isChat = step.kind === "chat";
  return (
    <div className="flex flex-col gap-4 border-t bg-background p-4">
      {step.error && (
        <div className="rounded-md border border-destructive/40 bg-destructive/5 p-3">
          <p className="text-sm font-medium text-destructive">
            {String(step.error.type ?? "Error")}: {String(step.error.message ?? "")}
          </p>
          {typeof step.error.stacktrace === "string" && (
            <JsonBlock value={step.error.stacktrace} className="mt-2 max-h-48" />
          )}
        </div>
      )}
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Field label="Span">{step.span_id}</Field>
        <Field label="Started">{formatTimestamp(step.started_at)}</Field>
        <Field label="Latency">{formatDuration(step.latency_ms)}</Field>
        <Field label="Cost">{formatCost(step.cost_usd)}</Field>
        {step.model && <Field label="Model">{step.model}</Field>}
        {step.provider && <Field label="Provider">{step.provider}</Field>}
        {step.tool_call_id && <Field label="Tool call id">{step.tool_call_id}</Field>}
        {step.params && <Field label="Params">{JSON.stringify(step.params)}</Field>}
      </dl>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title={inputLabel}>
          {isChat ? <MessageList value={step.input} /> : <JsonBlock value={step.input} />}
        </Section>
        <Section title={outputLabel}>
          {isChat ? <MessageList value={step.output} /> : <JsonBlock value={step.output} />}
        </Section>
      </div>
      {Object.keys(step.attributes).length > 0 && (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground">
            Attributes ({Object.keys(step.attributes).length})
          </summary>
          <JsonBlock value={step.attributes} className="mt-2" />
        </details>
      )}
    </div>
  );
}
