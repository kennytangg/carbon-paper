import Link from "next/link";
import type { ReactNode } from "react";
import { ThemeToggle } from "@/components/ThemeToggle";

const PAGES = [
  ["map", "/map/", "Map"],
  ["live", "/", "Live"],
  ["systems", "/systems/", "Benchmarks"],
  ["research", "/research/", "Research"],
] as const;

export type SitePage = (typeof PAGES)[number][0];

/** One 48px row on every page: wordmark, the three pages, and on the right a live readout, the theme and actions. */
export function TopBar({ active, readout, actions }: { active: SitePage; readout?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="topbar">
      <div className="tb-row">
        <Link href="/" className="wordmark">
          NusaCarbon <b>Lab</b>
        </Link>
        <nav className="tb-nav" aria-label="Pages">
          {PAGES.map(([key, href, label]) => (
            <Link key={key} href={href} aria-current={active === key ? "page" : undefined}>
              {label}
            </Link>
          ))}
        </nav>
        <div className="tb-right">
          {readout}
          <ThemeToggle />
          {actions}
        </div>
      </div>
    </header>
  );
}
