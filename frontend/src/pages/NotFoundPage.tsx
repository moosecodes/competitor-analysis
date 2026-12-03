import { Link } from "react-router";
import { ArrowLeft } from "../components/icons";
import { usePageMeta } from "../hooks/usePageMeta";

export function NotFoundPage() {
  usePageMeta({ title: "Page Not Found", noindex: true });
  return (
    <div className="mx-auto max-w-xl px-4 py-24 text-center sm:px-6">
      <p className="eyebrow">404</p>
      <h1 className="mt-3 font-serif text-3xl font-semibold text-ink">This Page Doesn't Exist</h1>
      <Link to="/" className="mt-8 inline-flex items-center gap-1.5 text-sm font-medium text-ink-2 hover:text-ink">
        <ArrowLeft /> Back to home
      </Link>
    </div>
  );
}
