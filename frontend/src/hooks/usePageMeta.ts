import { useEffect } from "react";

/** The default description: what the site is (also in index.html, for crawlers that don't run JavaScript). */
export const SITE_DESCRIPTION =
  "Enter a company's website and a team of AI agents researches it and its rivals on the live web, scores every company on six dimensions, and fact-checks every cited claim. Free to start.";

export interface PageMeta {
  /** The page's title; " · Compete" is added unless it already names the site. */
  title: string;
  description?: string;
  /** The page's canonical path ("/pricing"); defaults to the current path, without a query. */
  path?: string;
  /** Keep the page out of search results: anything behind an account, or a page that isn't there. */
  noindex?: boolean;
}

function setMeta(attribute: "name" | "property", key: string, content: string | null) {
  let tag = document.head.querySelector<HTMLMetaElement>(`meta[${attribute}="${key}"]`);
  if (content === null) {
    tag?.remove();
    return;
  }
  if (!tag) {
    tag = document.createElement("meta");
    tag.setAttribute(attribute, key);
    document.head.append(tag);
  }
  tag.content = content;
}

/**
 * Sets what search engines and link previews read for this page: the title, the description,
 * the canonical URL, Open Graph and Twitter's copies of them, and `noindex` where wanted.
 * Every page calls it, so nothing carries over from the page before.
 */
export function usePageMeta({ title, description = SITE_DESCRIPTION, path, noindex = false }: PageMeta) {
  useEffect(() => {
    const fullTitle = title.startsWith("Compete") || title.endsWith("Compete") ? title : `${title} · Compete`;
    const url = `${window.location.origin}${path ?? window.location.pathname}`;
    document.title = fullTitle;
    setMeta("name", "description", description);
    setMeta("name", "robots", noindex ? "noindex, nofollow" : null);
    setMeta("property", "og:title", fullTitle);
    setMeta("property", "og:description", description);
    setMeta("property", "og:url", url);
    setMeta("name", "twitter:title", fullTitle);
    setMeta("name", "twitter:description", description);
    let canonical = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]');
    if (!canonical) {
      canonical = document.createElement("link");
      canonical.rel = "canonical";
      document.head.append(canonical);
    }
    canonical.href = url;
  }, [title, description, path, noindex]);
}
