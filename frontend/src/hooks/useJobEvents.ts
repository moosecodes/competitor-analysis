import { useEffect, useReducer, useState } from "react";
import { api, ApiError, jobEventsUrl } from "../api/client";
import type { FailedEvent, ProgressEvent } from "../api/types";
import { initialProgress, progressReducer, type ProgressState } from "../lib/progress";

export type Connection = "connecting" | "open" | "reconnecting" | "closed";

/**
 * Follow a job's SSE stream. The server replays every event from the start, so a
 * reload rebuilds the whole timeline; EventSource resumes with Last-Event-ID after
 * a dropped connection. The stream is closed by us on done/failed, otherwise
 * EventSource would reconnect forever.
 */
export function useJobEvents(jobId: string): { progress: ProgressState; connection: Connection } {
  const [progress, dispatch] = useReducer(progressReducer, undefined, initialProgress);
  const [connection, setConnection] = useState<Connection>("connecting");

  useEffect(() => {
    const source = new EventSource(jobEventsUrl(jobId));
    let finished = false;

    const finish = () => {
      finished = true;
      source.close();
      setConnection("closed");
    };

    source.onopen = () => setConnection("open");
    source.addEventListener("progress", (e) => {
      dispatch({ type: "progress", event: JSON.parse((e as MessageEvent<string>).data) as ProgressEvent });
    });
    source.addEventListener("done", (e) => {
      const { slug } = JSON.parse((e as MessageEvent<string>).data) as { slug: string };
      dispatch({ type: "done", slug });
      finish();
    });
    source.addEventListener("failed", (e) => {
      dispatch({ type: "failed", error: JSON.parse((e as MessageEvent<string>).data) as FailedEvent });
      finish();
    });
    source.onerror = () => {
      if (finished) return;
      if (source.readyState === EventSource.CONNECTING) {
        setConnection("reconnecting");
        return;
      }
      // EventSource gave up (e.g. a 404): find out whether the job still exists.
      finish();
      const lost = (detail: string): FailedEvent => ({
        kind: "internal",
        message: "Lost the connection to the server while following this report.",
        hint: "The report may still be generating. Reload this page to reconnect, or search for the company again in a minute.",
        detail,
      });
      api.getJob(jobId).then(
        () => dispatch({ type: "failed", error: lost("The progress stream closed, but the job still exists.") }),
        (err: unknown) =>
          dispatch({
            type: "failed",
            error:
              err instanceof ApiError && err.status === 404
                ? {
                    kind: "expired",
                    message: "This job has expired or doesn't exist.",
                    hint: "Jobs are kept for an hour. Search for the company again: a finished report opens straight away.",
                  }
                : lost(err instanceof ApiError ? `Checking the job failed: ${err.message}` : "The server couldn't be reached."),
          }),
      );
    };

    return () => {
      finished = true;
      source.close();
    };
  }, [jobId]);

  return { progress, connection };
}
