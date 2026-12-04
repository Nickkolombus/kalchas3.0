import { useEffect, useState } from "react";

/**
 * Day / night switch for the public pages.
 *
 * index.html sets <html data-theme> before the first paint (the visitor's
 * saved choice, else their device's light/dark setting), so nothing flashes.
 * This button flips it and remembers the choice; until someone picks, the
 * page keeps following the device. Admin is always night.
 */
export type Theme = "day" | "night";

const KEY = "kalchas-theme";
const META = { day: "#f7f5ef", night: "#071018" } as const;

function saved(): Theme | null {
  try {
    const value = localStorage.getItem(KEY);
    return value === "day" || value === "night" ? value : null;
  } catch {
    return null;
  }
}

function current(): Theme {
  return document.documentElement.dataset.theme === "day" ? "day" : "night";
}

function apply(theme: Theme) {
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", META[theme]);
}

export function ThemeToggle({ className = "" }: { className?: string }) {
  const [theme, setTheme] = useState<Theme>(current);

  useEffect(() => {
    const device = window.matchMedia("(prefers-color-scheme: light)");
    const follow = () => {
      if (saved()) return;
      const next: Theme = device.matches ? "day" : "night";
      apply(next);
      setTheme(next);
    };
    device.addEventListener("change", follow);
    return () => device.removeEventListener("change", follow);
  }, []);

  const next: Theme = theme === "day" ? "night" : "day";
  const label = `Switch to ${next} mode`;
  return (
    <button
      type="button"
      className={`theme-toggle ${className}`.trim()}
      aria-label={label}
      title={label}
      onClick={() => {
        apply(next);
        try {
          localStorage.setItem(KEY, next);
        } catch {
          /* private mode: the switch still works for this visit */
        }
        setTheme(next);
      }}
    >
      {theme === "day" ? <MoonIcon /> : <SunIcon />}
    </button>
  );
}

function SunIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
      <circle cx="12" cy="12" r="4.2" />
      <path d="M12 2.5v2.2M12 19.3v2.2M4.6 4.6l1.6 1.6M17.8 17.8l1.6 1.6M2.5 12h2.2M19.3 12h2.2M4.6 19.4l1.6-1.6M17.8 6.2l1.6-1.6" />
    </svg>
  );
}

function MoonIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden>
      <path d="M20.2 14.6A8.4 8.4 0 0 1 9.4 3.8a8.4 8.4 0 1 0 10.8 10.8Z" />
    </svg>
  );
}

/** Telegram's mark, shown at the end of the join button's second line in day mode. */
export function TelegramIcon() {
  return (
    <svg className="tg-icon" width="17" height="17" viewBox="0 0 24 24" aria-hidden>
      <circle cx="12" cy="12" r="12" fill="#229ED9" />
      <path
        fill="#fff"
        d="M5.4 11.8l11.9-4.6c.55-.2 1.03.13.85.97l-2 9.5c-.15.68-.55.84-1.12.52l-3.1-2.28-1.5 1.44c-.16.17-.3.3-.62.3l.22-3.15 5.73-5.18c.25-.22-.05-.34-.39-.13l-7.08 4.46-3.05-.95c-.66-.21-.68-.66.15-.98z"
      />
    </svg>
  );
}
