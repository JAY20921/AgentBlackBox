export type NavItem = {
  href: string;
  label: string;
  description: string;
  milestone: string;
};

export const NAV_ITEMS: readonly NavItem[] = [
  {
    href: "/runs",
    label: "Runs",
    description: "Every recorded agent run, filterable by status, model, cost, cluster and date.",
    milestone: "M2",
  },
  {
    href: "/clusters",
    label: "Failure clusters",
    description: "Failed runs grouped by root cause, with sizes, trends and example runs.",
    milestone: "M5",
  },
  {
    href: "/calibration",
    label: "Judge calibration",
    description: "Agreement between the LLM judge and human labels (Cohen's kappa, P/R).",
    milestone: "M7",
  },
  {
    href: "/settings",
    label: "Settings",
    description: "Projects and API keys.",
    milestone: "M2",
  },
];

/** True when `pathname` is `href` or one of its sub-routes. */
export function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}
