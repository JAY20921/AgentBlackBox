import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import Link from "next/link";
import { Suspense } from "react";

import { ApiStatus } from "@/components/api-status";
import { ProjectSwitcher } from "@/components/project-switcher";
import { Providers } from "@/components/providers";
import { SidebarNav, SidebarNavFallback } from "@/components/sidebar-nav";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: { default: "AgentBlackBox", template: "%s · AgentBlackBox" },
  description: "Flight recorder and debugger for LLM agents.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="en"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="flex min-h-full">
        <Providers>
          <aside className="flex w-60 shrink-0 flex-col gap-6 border-r bg-background p-4">
            <Link href="/" className="px-3 text-base font-semibold tracking-tight">
              AgentBlackBox
            </Link>
            <ProjectSwitcher />
            <Suspense fallback={<SidebarNavFallback />}>
              <SidebarNav />
            </Suspense>
            <div className="mt-auto px-3">
              <ApiStatus />
            </div>
          </aside>
          <main className="flex-1 overflow-x-hidden p-8">{children}</main>
        </Providers>
      </body>
    </html>
  );
}
