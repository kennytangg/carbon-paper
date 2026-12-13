import Link from "next/link";
import { ThemeToggle } from "@/components/ThemeToggle";

const PAGES = [
  ["results", "/", "Results"],
  ["systems", "/systems/", "Systems"],
  ["lab", "/lab/", "Live lab"],
] as const;

export type SitePage = (typeof PAGES)[number][0];

/** Top row on every page: the three pages of the site and the theme switch. */
export function SiteNav({ active }: { active: SitePage }) {
  return (
    <div className="site-row">
      <nav className="site-nav" aria-label="Pages">
        {PAGES.map(([key, href, label]) => (
          <Link key={key} href={href} aria-current={active === key ? "page" : undefined}>
            {label}
          </Link>
        ))}
      </nav>
      <ThemeToggle />
    </div>
  );
}
