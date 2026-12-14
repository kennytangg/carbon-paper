"use client";

import { useEffect, useState } from "react";

type Mode = "dark" | "light";

/** Dark (Carbon Gray 100) by default, light (Carbon White) on request; the choice is kept in localStorage. */
export function ThemeToggle() {
  const [mode, setMode] = useState<Mode>("dark");
  useEffect(() => {
    setMode(document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark");
  }, []);
  const flip = () => {
    const m: Mode = mode === "dark" ? "light" : "dark";
    setMode(m);
    if (m === "light") document.documentElement.setAttribute("data-theme", "light");
    else document.documentElement.removeAttribute("data-theme");
    try {
      if (m === "light") localStorage.setItem("nc-theme", "light");
      else localStorage.removeItem("nc-theme");
    } catch {
      /* storage unavailable */
    }
  };
  const label = mode === "dark" ? "Switch to light theme" : "Switch to dark theme";
  return (
    <button type="button" className="icon-btn" onClick={flip} aria-label={label} title={label}>
      {mode === "dark" ? (
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
          <circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" strokeWidth="1.25" />
          <path d="M8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.4 1.4M11.6 11.6L13 13M3 13l1.4-1.4M11.6 4.4L13 3" stroke="currentColor" strokeWidth="1.25" />
        </svg>
      ) : (
        <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
          <path d="M13.5 9.6A5.5 5.5 0 0 1 6.4 2.5a5.5 5.5 0 1 0 7.1 7.1z" fill="none" stroke="currentColor" strokeWidth="1.25" />
        </svg>
      )}
    </button>
  );
}
