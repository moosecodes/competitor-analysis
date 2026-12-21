import { useEffect, useState } from "react";
import { Moon, Sun, Sunset } from "./icons";

export type Theme = "light" | "dark" | "sunset";

/** The order the toggle steps through, from the default. */
const NEXT: Record<Theme, Theme> = { sunset: "light", light: "dark", dark: "sunset" };
const ICON = { light: Sun, dark: Moon, sunset: Sunset } as const;

/** The saved choice, or sunset, the default, before one is made. */
function readTheme(): Theme {
  try {
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "dark" || saved === "sunset") return saved;
  } catch {
    // storage unavailable (private mode): the default
  }
  return "sunset";
}

/** Steps through sunset, light and dark: each click moves to the next, and the choice is
 *  remembered. The icon shows the theme in use; the label says what a click switches to. */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(readTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const next = NEXT[theme];
  const Icon = ICON[theme];

  function step() {
    setTheme(next);
    try {
      localStorage.setItem("theme", next);
    } catch {
      // storage unavailable (private mode); the choice just won't persist
    }
  }

  return (
    <button
      type="button"
      onClick={step}
      className="inline-flex size-9 items-center justify-center rounded-full text-ink-2 transition hover:bg-surface-2 hover:text-ink"
      aria-label={`Switch to ${next} theme`}
      title={`Switch to ${next} theme`}
    >
      <Icon />
    </button>
  );
}
