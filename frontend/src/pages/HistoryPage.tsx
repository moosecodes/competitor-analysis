import { useEffect } from "react";
import { MY_HISTORY } from "../lib/history";
import { ReportHistory } from "./admin/ReportHistory";

/** Your report history: every version of the reports you ran or opened, in order. */
export function HistoryPage() {
  useEffect(() => {
    document.title = "Report history · Compete";
  }, []);
  return (
    <div className="mx-auto max-w-6xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14">
      <p className="eyebrow">Your reports</p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">Report history</h1>
      <div className="mt-6">
        <ReportHistory source={MY_HISTORY} />
      </div>
    </div>
  );
}
