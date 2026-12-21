import { useEffect, useState } from "react";
import { Moon, Sun, Sunset } from "./icons";

export type Theme = "light" | "dark" | "sunset";

/** The order the toggle steps through: the two everyday themes, then the opt-in one. */
const NEXT: Record<Theme, Theme> = { light: "dark", dark: "sunset", sunset: "light" };
const ICON = { light: Sun, dark: Moon, sunset: Sunset } as const;

/** The saved choice, or (before one is made) whichever of light and dark the device is set to. */
function readTheme(): Theme {
  try {
    const saved = localStorage.getItem("theme");
    if (saved === "light" || saved === "dark" || saved === "sunset") return saved;
  } catch {
    // storage unavailable (private mode): fall back to the device setting
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** Steps through light, dark and sunset: each click moves to the next, and the choice is
 *  remembered. The icon shows the theme a click switches to. */
export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(readTheme);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const next = NEXT[theme];
  const Icon = ICON[next];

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
