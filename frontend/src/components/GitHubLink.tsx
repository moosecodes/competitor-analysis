import { GitHub } from "./icons";

/** The source on GitHub, as an icon at the far right of the app's and the public pages' headers.
 * Shown when the build names the repo: VITE_REPO_URL=https://github.com/... npm run build
 * (production sets it, deploy/compose.production.yaml). Hidden on the narrowest phones. */
export function GitHubLink() {
  const repoUrl = import.meta.env.VITE_REPO_URL as string | undefined;
  if (!repoUrl) return null;
  return (
    <a
      href={repoUrl}
      rel="noreferrer"
      aria-label="Source on GitHub"
      title="Source on GitHub"
      className="hidden size-9 shrink-0 items-center justify-center rounded-full text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:inline-flex"
    >
      <GitHub />
    </a>
  );
}
