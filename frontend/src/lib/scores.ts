import type { CompanyProfile } from "../api/types";

export interface Dot {
  company: string;
  score: number;
  rationale: string;
  role: "target" | "rival" | "other";
}

export const ROLE_ORDER: Record<Dot["role"], number> = { target: 0, rival: 1, other: 2 };
const STACK_STEP_PX = 8;

/**
 * Vertical offsets (px, positive = down) for dots sharing a score. The most important
 * dot stays on the centre line; the rest stack away from the score label at that
 * position: the target's label sits above its dot, the rival's below. When target and
 * rival tie, only the target's label is drawn, so the stack goes down.
 */
export function stackOffsets(dots: Dot[]): Map<string, number> {
  const offsets = new Map<string, number>();
  const byScore = new Map<number, Dot[]>();
  for (const dot of dots) byScore.set(dot.score, [...(byScore.get(dot.score) ?? []), dot]);
  for (const group of byScore.values()) {
    group.sort((a, b) => ROLE_ORDER[a.role] - ROLE_ORDER[b.role]);
    const hasTarget = group.some((d) => d.role === "target");
    const hasRival = group.some((d) => d.role === "rival");
    const direction = hasRival && !hasTarget ? -1 : 1;
    group.forEach((dot, i) => offsets.set(dot.company, i === 0 ? 0 : direction * i * STACK_STEP_PX));
  }
  return offsets;
}

export function averageScore(company: CompanyProfile): number {
  if (company.scores.length === 0) return 0;
  return company.scores.reduce((sum, s) => sum + s.score, 0) / company.scores.length;
}

export function strongestRival(companies: CompanyProfile[]): string | null {
  const rivals = companies.filter((c) => !c.is_target);
  rivals.sort((a, b) => averageScore(b) - averageScore(a));
  return rivals[0]?.name ?? null;
}
