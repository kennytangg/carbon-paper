import type { ReactNode } from "react";

export function Chevron() {
  return (
    <svg className="chev" width="12" height="12" viewBox="0 0 16 16" aria-hidden>
      <path d="M6 3.5L10.5 8 6 12.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
    </svg>
  );
}

/** Explanations stay out of sight until asked for: a closed disclosure that opens inline. */
export function Details({ children, label = "Details" }: { children: ReactNode; label?: string }) {
  return (
    <details className="dtl">
      <summary>
        <Chevron />
        {label}
      </summary>
      <div className="dtl-body">{children}</div>
    </details>
  );
}

/** The same disclosure when its button sits in a header row and the text opens below that row. */
export function DetailsToggle({ open, onToggle, label = "Details" }: { open: boolean; onToggle: () => void; label?: string }) {
  return (
    <button type="button" className={`dtl-btn${open ? " open" : ""}`} aria-expanded={open} onClick={onToggle}>
      <Chevron />
      {label}
    </button>
  );
}
