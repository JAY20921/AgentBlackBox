import type { Metadata } from "next";

import { ComingSoon } from "@/components/coming-soon";
import { NAV_ITEMS } from "@/lib/nav";

const item = NAV_ITEMS[2];

export const metadata: Metadata = { title: item.label };

export default function CalibrationPage() {
  return <ComingSoon item={item} />;
}
