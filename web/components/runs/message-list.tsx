import { JsonBlock } from "@/components/json-block";
import { Badge } from "@/components/ui/badge";

/** OTel GenAI message: `{role, parts: [...], finish_reason?}` (see the SDK's messages.py). */
type Part = {
  type?: string;
  content?: unknown;
  id?: string | null;
  name?: string;
  arguments?: unknown;
  response?: unknown;
};
type Message = { role?: string; parts?: Part[]; finish_reason?: string | null };

function isMessageList(value: unknown): value is Message[] {
  return (
    Array.isArray(value) &&
    value.every((m) => typeof m === "object" && m !== null && Array.isArray((m as Message).parts))
  );
}

function PartView({ part }: { part: Part }) {
  if (part.type === "text") {
    return <p className="text-sm whitespace-pre-wrap">{String(part.content ?? "")}</p>;
  }
  if (part.type === "tool_call") {
    return (
      <div className="flex flex-col gap-1 rounded-md border border-amber-500/40 p-2">
        <div className="text-xs font-medium">
          Tool call <span className="font-mono">{part.name}</span>
          {part.id && <span className="ml-2 text-muted-foreground">{part.id}</span>}
        </div>
        <JsonBlock value={part.arguments} />
      </div>
    );
  }
  if (part.type === "tool_call_response") {
    return (
      <div className="flex flex-col gap-1">
        {part.id && <div className="text-xs text-muted-foreground">result for {part.id}</div>}
        <JsonBlock value={part.response} />
      </div>
    );
  }
  return <JsonBlock value={part} />;
}

/** Renders chat messages; falls back to raw JSON for anything else. */
export function MessageList({ value }: { value: unknown }) {
  if (!isMessageList(value)) return <JsonBlock value={value} />;
  return (
    <div className="flex flex-col gap-2">
      {value.map((message, i) => (
        <div key={i} className="flex flex-col gap-1.5 rounded-md bg-muted/40 p-2.5">
          <div className="flex items-center gap-2">
            <Badge variant="outline" className="font-mono">
              {message.role ?? "?"}
            </Badge>
            {message.finish_reason && (
              <span className="text-xs text-muted-foreground">
                finish: {message.finish_reason}
              </span>
            )}
          </div>
          {(message.parts ?? []).map((part, j) => (
            <PartView key={j} part={part} />
          ))}
        </div>
      ))}
    </div>
  );
}
