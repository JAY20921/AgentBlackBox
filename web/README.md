# AgentBlackBox web UI

Next.js (App Router) + Tailwind + shadcn/ui. Talks to the API at `NEXT_PUBLIC_ABB_API_URL`
(default `http://localhost:8000`).

```bash
npm install
npm run dev        # http://localhost:3000
npm run lint
npm run typecheck  # runs `next typegen` first (route types such as LayoutProps)
npm test           # vitest
npm run build
```

This is Next.js 16 with Cache Components on. Read `AGENTS.md` and the bundled docs in
`node_modules/next/dist/docs/` before changing framework-level code.
