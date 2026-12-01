import type { Money } from "../api/types";

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

/** "1993-04-05" -> "5 April 1993"; "2025-01" -> "January 2025"; "2025" -> "2025". */
export function partialDate(value: string | null): string {
  if (!value) return "";
  const [year, month, day] = value.split("-");
  const name = month ? MONTHS[Number(month) - 1] : undefined;
  if (day && name) return `${Number(day)} ${name} ${year}`;
  if (name) return `${name} ${year}`;
  return year ?? value;
}

/** $3.63 trillion, ¥11.26 trillion; a currency without an ISO code is written after the number. */
export function money(m: Money): string {
  const scaled = (n: number): [number, string] =>
    n >= 1e12
      ? [n / 1e12, " trillion"]
      : n >= 1e9
        ? [n / 1e9, " billion"]
        : n >= 1e6
          ? [n / 1e6, " million"]
          : [n, ""];
  const [value, word] = scaled(Math.abs(m.amount));
  const digits = value >= 100 ? 0 : value >= 10 ? 1 : 2;
  if (/^[A-Z]{3}$/.test(m.currency)) {
    try {
      const text = new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: m.currency,
        maximumFractionDigits: digits,
        minimumFractionDigits: 0,
      }).format(value);
      return `${m.amount < 0 ? "−" : ""}${text}${word}`;
    } catch {
      // an unknown code: fall through to the plain form
    }
  }
  return `${m.amount < 0 ? "−" : ""}${value.toLocaleString("en-US", { maximumFractionDigits: digits })}${word}${m.currency ? ` ${m.currency}` : ""}`;
}
