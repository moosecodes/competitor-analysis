import { useEffect } from "react";
import { Link } from "react-router";
import { ArrowLeft } from "../components/icons";

export function NotFoundPage() {
  useEffect(() => {
    document.title = "Page not found · Compete";
  }, []);
  return (
    <div className="mx-auto max-w-xl px-4 py-24 text-center sm:px-6">
      <p className="eyebrow">404</p>
      <h1 className="mt-3 font-serif text-3xl font-semibold text-ink">This page doesn't exist</h1>
      <Link to="/" className="mt-8 inline-flex items-center gap-1.5 text-sm font-medium text-ink-2 hover:text-ink">
        <ArrowLeft /> Back to home
      </Link>
    </div>
  );
}
