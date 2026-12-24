import { useEffect, useState } from "react";
import { ApiError, api } from "../api/client";
import type { TaskRun } from "../api/types";

const EVERY_MS = 1000;
const BACKOFF_MAX_MS = 15_000;

/**
 * Watches one run until it finishes, polling every second. The run returned is always the one
 * asked for: a cleared or different id never returns the previous run. A permanent error (the
 * run is gone or expired, or the session lost access) stops polling and calls onFinished, so
 * the page reloads its list; a transient one (the network, a 5xx) is retried, less often each
 * time, up to every 15 seconds.
 */
export function useTaskRun(id: string | null, onFinished: () => void): TaskRun | null {
  const [run, setRun] = useState<{ id: string; run: TaskRun } | null>(null);
  useEffect(() => {
    if (!id) return;
    let live = true;
    let timer = 0;
    let delay = EVERY_MS;
    const tick = async () => {
      try {
        const latest = await api.getTask(id);
        if (!live) return;
        setRun({ id, run: latest });
        delay = EVERY_MS;
        if (latest.status === "done" || latest.status === "failed") return onFinished();
      } catch (err) {
        if (!live) return;
        if (err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 429) {
          return onFinished(); // gone, expired or not allowed: polling won't change that
        }
        delay = Math.min(delay * 2, BACKOFF_MAX_MS); // a missed poll: try again, later
      }
      if (live) timer = window.setTimeout(() => void tick(), delay);
    };
    void tick();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [id, onFinished]);
  return id && run?.id === id ? run.run : null;
}
