import { useEffect, useRef, useState, type RefObject } from "react";

const REDUCE = "(prefers-reduced-motion: reduce)";

function prefersReduced(): boolean {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(REDUCE).matches;
}

export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(prefersReduced);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const query = window.matchMedia(REDUCE);
    const update = () => setReduced(query.matches);
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);
  return reduced;
}

/** True once the element has scrolled into view (and stays true). Without
 * IntersectionObserver (old browsers, tests) everything counts as in view. */
export function useInView<T extends Element>(threshold = 0.3): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [inView, setInView] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const el = ref.current;
    if (!el || inView) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setInView(true);
          observer.disconnect();
        }
      },
      { threshold, rootMargin: "0px 0px -10% 0px" },
    );
    observer.observe(el);
    return () => observer.disconnect();
  }, [inView, threshold]);
  return [ref, inView];
}

const easeOut = (t: number) => 1 - (1 - t) ** 3;

/**
 * Animates a list of numbers towards `target` (from 0 the first time, then from wherever
 * they are, so a change of target morphs). Holds at 0 until `active`. With reduced motion,
 * or no requestAnimationFrame, it returns the target straight away.
 */
export function useTween(target: readonly number[], active: boolean, duration = 1000, delay = 0): number[] {
  const reduced = useReducedMotion();
  const key = target.join(",");
  const [values, setValues] = useState<number[]>(() => target.map(() => 0));
  const current = useRef(values);
  const animate = active && !reduced && typeof requestAnimationFrame === "function";

  useEffect(() => {
    if (!animate) return;
    const to = key.split(",").map(Number);
    const from = current.current;
    let frame = 0;
    let start: number | null = null;
    const step = (now: number) => {
      start ??= now;
      const t = Math.min(1, Math.max(0, (now - start - delay) / duration));
      const k = easeOut(t);
      const next = to.map((v, i) => (from[i] ?? 0) + (v - (from[i] ?? 0)) * k);
      current.current = next;
      setValues(next);
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [key, animate, duration, delay]);

  if (!active) return target.map(() => 0);
  if (!animate) return [...target];
  return values;
}
