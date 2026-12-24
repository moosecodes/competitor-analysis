import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// jsdom doesn't scroll: a quiet stand-in, so the test output shows only what matters (pages
// call window.scrollTo on navigation). Tests that need to see a scroll can spy on it.
window.scrollTo = (() => {}) as typeof window.scrollTo;

afterEach(() => cleanup());
