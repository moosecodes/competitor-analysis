import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { TaskRun } from "../api/types";

/** Watches one run until it finishes, polling every second. */
export function useTaskRun(id: string | null, onFinished: () => void): TaskRun | null {
  const [run, setRun] = useState<TaskRun | null>(null);
  useEffect(() => {
    if (!id) return;
    let live = true;
    let timer = 0;
    const tick = async () => {
      try {
        const latest = await api.getTask(id);
        if (!live) return;
        setRun(latest);
        if (latest.status === "done" || latest.status === "failed")
          return onFinished();
      } catch {
        // a missed poll: try again
      }
      if (live) timer = window.setTimeout(() => void tick(), 1000);
    };
    void tick();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [id, onFinished]);
  return run;
}
