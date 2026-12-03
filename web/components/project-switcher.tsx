"use client";

import { useQuery } from "@tanstack/react-query";

import { api, unwrap } from "@/lib/api/client";
import { useProject } from "@/lib/project-context";

export function useProjects() {
  return useQuery({
    queryKey: ["projects"],
    queryFn: async () => unwrap(await api.GET("/v1/projects")),
  });
}

export function ProjectSwitcher() {
  const { project, setProject } = useProject();
  const { data: projects } = useProjects();

  return (
    <label className="flex flex-col gap-1 px-3 text-xs text-muted-foreground">
      Project
      <select
        className="h-8 rounded-md border bg-background px-2 text-sm text-foreground"
        value={project}
        onChange={(e) => setProject(e.target.value)}
      >
        {(projects ?? [{ slug: project, name: project }]).map((p) => (
          <option key={p.slug} value={p.slug}>
            {p.name} ({p.slug})
          </option>
        ))}
      </select>
    </label>
  );
}
