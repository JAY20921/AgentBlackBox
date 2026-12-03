"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

const STORAGE_KEY = "abb.project";
export const DEFAULT_PROJECT = "default";

type ProjectContextValue = { project: string; setProject: (slug: string) => void };

const ProjectContext = createContext<ProjectContextValue>({
  project: DEFAULT_PROJECT,
  setProject: () => {},
});

/** The selected project (slug), persisted in localStorage. */
export function ProjectProvider({ children }: { children: ReactNode }) {
  const [project, setProjectState] = useState(DEFAULT_PROJECT);

  useEffect(() => {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- sync from localStorage after hydration
    if (stored) setProjectState(stored);
  }, []);

  const setProject = useCallback((slug: string) => {
    window.localStorage.setItem(STORAGE_KEY, slug);
    setProjectState(slug);
  }, []);

  return <ProjectContext value={{ project, setProject }}>{children}</ProjectContext>;
}

export function useProject(): ProjectContextValue {
  return useContext(ProjectContext);
}
