import { useEffect, useReducer, useState } from "react";
import { api, ApiError, jobEventsUrl } from "../api/client";
import type { FailedEvent, ProgressEvent } from "../api/types";
import {
  initialProgress,
  progressReducer,
  type ProgressState,
  type StreamMessage,
} from "../lib/progress";

export type Connection = "connecting" | "open" | "reconnecting" | "closed";

/** Polling a job whose stream closed: from 2 s, doubling, at most 30 s apart, for 15 minutes. */
const POLL_FIRST_MS = 2000;
const POLL_MAX_MS = 30_000;
const POLL_FOR_MS = 15 * 60_000;

interface Keyed {
  jobId: string;
  progress: ProgressState;
}

/** Progress belongs to one job: a message for another job starts over from nothing. */
function keyedReducer(state: Keyed, action: { jobId: string; message: StreamMessage }): Keyed {
  const base = state.jobId === action.jobId ? state.progress : initialProgress();
  return { jobId: action.jobId, progress: progressReducer(base, action.message) };
}

const INITIAL = initialProgress();

const lost = (detail: string): FailedEvent => ({
  kind: "internal",
  message: "Lost the connection to the server while following this report.",
  hint: "The report may still be generating. Reload this page to reconnect, or search for the company again in a minute.",
  detail,
});

const expired: FailedEvent = {
  kind: "expired",
  message: "This job has expired or doesn't exist.",
  hint: "Jobs are kept for an hour. Search for the company again: a finished report opens straight away.",
};

/**
 * Follow a job's SSE stream. The server replays every event from the start, so a
 * reload rebuilds the whole timeline; EventSource resumes with Last-Event-ID after
 * a dropped connection. The stream is closed by us on done/failed, otherwise
 * EventSource would reconnect forever.
 *
 * If EventSource gives up, the job's status says what happened: a finished job opens its
 * report, a failed one shows its error, and one still queued or running is polled (with
 * backoff) until it ends. State is keyed by job: navigating to another job never shows the
 * last one's progress, and callbacks from an earlier job are ignored.
 */
export function useJobEvents(jobId: string): { progress: ProgressState; connection: Connection } {
  const [state, dispatch] = useReducer(keyedReducer, jobId, (id: string) => ({ jobId: id, progress: initialProgress() }));
  const [conn, setConn] = useState<{ jobId: string; connection: Connection }>({ jobId, connection: "connecting" });

  useEffect(() => {
    const source = new EventSource(jobEventsUrl(jobId));
    let finished = false;
    let stopped = false; // this effect was cleaned up: the page moved on to another job
    let timer: ReturnType<typeof setTimeout> | undefined;
    const send = (message: StreamMessage) => {
      if (!stopped) dispatch({ jobId, message });
    };
    const connect = (connection: Connection) => {
      if (!stopped) setConn({ jobId, connection });
    };

    const finish = () => {
      finished = true;
      source.close();
      connect("closed");
    };

    source.onopen = () => connect("open");
    source.addEventListener("progress", (e) => {
      send({ type: "progress", event: JSON.parse((e as MessageEvent<string>).data) as ProgressEvent });
    });
    source.addEventListener("done", (e) => {
      const { slug } = JSON.parse((e as MessageEvent<string>).data) as { slug: string };
      send({ type: "done", slug });
      finish();
    });
    source.addEventListener("failed", (e) => {
      send({ type: "failed", error: JSON.parse((e as MessageEvent<string>).data) as FailedEvent });
      finish();
    });

    const check = (delay: number, startedAt: number) => {
      api.getJob(jobId).then(
        (job) => {
          if (stopped) return;
          if (job.status === "done" && job.slug) {
            send({ type: "done", slug: job.slug });
            connect("closed");
          } else if (job.status === "failed") {
            send({
              type: "failed",
              error: {
                kind: "pipeline",
                message: job.error || "The report couldn't be generated.",
                hint: "Search for the company again to try once more.",
              },
            });
            connect("closed");
          } else if (Date.now() - startedAt > POLL_FOR_MS) {
            send({ type: "failed", error: lost("The job is still running, but its progress can't be followed.") });
            connect("closed");
          } else {
            // Queued or running: wait for it to end, polling less often as time goes on.
            connect("reconnecting");
            timer = setTimeout(() => check(Math.min(delay * 2, POLL_MAX_MS), startedAt), delay);
          }
        },
        (err: unknown) => {
          if (stopped) return;
          send({
            type: "failed",
            error:
              err instanceof ApiError && err.status === 404
                ? expired
                : lost(err instanceof ApiError ? `Checking the job failed: ${err.message}` : "The server couldn't be reached."),
          });
          connect("closed");
        },
      );
    };

    source.onerror = () => {
      if (finished) return;
      if (source.readyState === EventSource.CONNECTING) {
        connect("reconnecting");
        return;
      }
      // EventSource gave up (e.g. a 404): find out what became of the job.
      finished = true;
      source.close();
      check(POLL_FIRST_MS, Date.now());
    };

    return () => {
      finished = true;
      stopped = true;
      clearTimeout(timer);
      source.close();
    };
  }, [jobId]);

  return {
    progress: state.jobId === jobId ? state.progress : INITIAL,
    connection: conn.jobId === jobId ? conn.connection : "connecting",
  };
}
