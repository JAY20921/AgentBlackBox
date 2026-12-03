import { Badge } from "@/components/ui/badge";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import type { NavItem } from "@/lib/nav";

/** Placeholder for pages whose milestone has not landed yet. */
export function ComingSoon({ item }: { item: NavItem }) {
  return (
    <div className="flex max-w-3xl flex-col gap-6">
      <h1 className="text-2xl font-semibold tracking-tight">{item.label}</h1>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            Not built yet <Badge variant="outline">{item.milestone}</Badge>
          </CardTitle>
          <CardDescription>{item.description}</CardDescription>
        </CardHeader>
      </Card>
    </div>
  );
}
