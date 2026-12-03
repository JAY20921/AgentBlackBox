import { cn } from "@/lib/utils";

/** Pretty-printed JSON (or plain text for strings) in a scrollable block. */
export function JsonBlock({ value, className }: { value: unknown; className?: string }) {
  if (value === null || value === undefined) {
    return <p className="text-sm text-muted-foreground italic">empty</p>;
  }
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <pre
      className={cn(
        "max-h-80 overflow-auto rounded-md bg-muted/60 p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap break-words",
        className,
      )}
    >
      {text}
    </pre>
  );
}
