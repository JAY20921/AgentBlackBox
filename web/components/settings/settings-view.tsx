"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useProjects } from "@/components/project-switcher";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { API_URL } from "@/lib/api";
import { api, unwrap, type ApiKeyCreated } from "@/lib/api/client";
import { formatTimestamp } from "@/lib/format";
import { useProject } from "@/lib/project-context";

function ProjectsCard() {
  const queryClient = useQueryClient();
  const { project, setProject } = useProject();
  const projects = useProjects();
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: async (projectName: string) =>
      unwrap(await api.POST("/v1/projects", { body: { name: projectName } })),
    onSuccess: async (created) => {
      setName("");
      await queryClient.invalidateQueries({ queryKey: ["projects"] });
      setProject(created.slug);
    },
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Projects</CardTitle>
        <CardDescription>Each project has its own runs and API keys.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Slug</TableHead>
              <TableHead className="text-right">Runs</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {projects.data?.map((p) => (
              <TableRow key={p.id}>
                <TableCell>{p.name}</TableCell>
                <TableCell className="font-mono text-xs">{p.slug}</TableCell>
                <TableCell className="text-right tabular-nums">{p.run_count}</TableCell>
                <TableCell className="text-right">
                  {p.slug === project ? (
                    <Badge variant="secondary">selected</Badge>
                  ) : (
                    <Button variant="ghost" size="sm" onClick={() => setProject(p.slug)}>
                      Select
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) create.mutate(name.trim());
          }}
        >
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="project-name">New project</Label>
            <Input
              id="project-name"
              value={name}
              placeholder="My agent"
              onChange={(e) => setName(e.target.value)}
              className="w-64"
            />
          </div>
          <Button type="submit" disabled={!name.trim() || create.isPending}>
            Create
          </Button>
        </form>
        {create.error && <p className="text-sm text-destructive">{create.error.message}</p>}
      </CardContent>
    </Card>
  );
}

function NewKeyNotice({ created }: { created: ApiKeyCreated }) {
  const [copied, setCopied] = useState(false);
  const snippet = `export ABB_API_URL=${API_URL}\nexport ABB_API_KEY=${created.key}`;
  return (
    <div className="flex flex-col gap-2 rounded-md border border-emerald-500/40 bg-emerald-500/5 p-3">
      <p className="text-sm font-medium">
        Key “{created.name}” created. Copy it now: it will not be shown again.
      </p>
      <div className="flex items-center gap-2">
        <code className="flex-1 rounded bg-muted px-2 py-1 font-mono text-xs break-all">
          {created.key}
        </code>
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            void navigator.clipboard.writeText(created.key).then(() => setCopied(true));
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre className="rounded bg-muted p-2 font-mono text-xs">{snippet}</pre>
    </div>
  );
}

function ApiKeysCard() {
  const queryClient = useQueryClient();
  const { project } = useProject();
  const [name, setName] = useState("");
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);
  const keysKey = ["api-keys", project];
  const keys = useQuery({
    queryKey: keysKey,
    queryFn: async () =>
      unwrap(
        await api.GET("/v1/projects/{project_ref}/api-keys", {
          params: { path: { project_ref: project } },
        }),
      ),
  });
  const create = useMutation({
    mutationFn: async (keyName: string) =>
      unwrap(
        await api.POST("/v1/projects/{project_ref}/api-keys", {
          params: { path: { project_ref: project } },
          body: { name: keyName },
        }),
      ),
    onSuccess: async (key) => {
      setCreated(key);
      setName("");
      await queryClient.invalidateQueries({ queryKey: keysKey });
    },
  });
  const revoke = useMutation({
    mutationFn: async (keyId: string) =>
      unwrap(await api.POST("/v1/api-keys/{key_id}/revoke", { params: { path: { key_id: keyId } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keysKey }),
  });

  return (
    <Card>
      <CardHeader>
        <CardTitle>API keys</CardTitle>
        <CardDescription>
          SDK keys for project <span className="font-mono">{project}</span>. Only a hash is
          stored.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {created && <NewKeyNotice created={created} />}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Prefix</TableHead>
              <TableHead>Created</TableHead>
              <TableHead>Last used</TableHead>
              <TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {keys.data?.map((k) => (
              <TableRow key={k.id} className={k.revoked_at ? "opacity-50" : ""}>
                <TableCell>{k.name}</TableCell>
                <TableCell className="font-mono text-xs">{k.prefix}…</TableCell>
                <TableCell className="text-xs">{formatTimestamp(k.created_at)}</TableCell>
                <TableCell className="text-xs">{formatTimestamp(k.last_used_at)}</TableCell>
                <TableCell className="text-right">
                  {k.revoked_at ? (
                    <Badge variant="outline">revoked</Badge>
                  ) : (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-destructive"
                      disabled={revoke.isPending}
                      onClick={() => {
                        if (window.confirm(`Revoke key “${k.name}”? SDKs using it will stop sending traces.`)) {
                          revoke.mutate(k.id);
                        }
                      }}
                    >
                      Revoke
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            ))}
            {keys.data?.length === 0 && (
              <TableRow>
                <TableCell colSpan={5} className="text-center text-muted-foreground">
                  No keys yet.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) create.mutate(name.trim());
          }}
        >
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="key-name">New key</Label>
            <Input
              id="key-name"
              value={name}
              placeholder="laptop, ci, …"
              onChange={(e) => setName(e.target.value)}
              className="w-64"
            />
          </div>
          <Button type="submit" disabled={!name.trim() || create.isPending}>
            Create key
          </Button>
        </form>
        {(create.error ?? revoke.error ?? keys.error) && (
          <p className="text-sm text-destructive">
            {(create.error ?? revoke.error ?? keys.error)?.message}
          </p>
        )}
      </CardContent>
    </Card>
  );
}

export function SettingsView() {
  return (
    <div className="flex max-w-4xl flex-col gap-6">
      <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>
      <ProjectsCard />
      <ApiKeysCard />
    </div>
  );
}
