import { describe, expect, it } from "vitest";
import { maskEmails, startErrorTracking } from "../lib/errorTracking";

describe("error tracking", () => {
  it("stays off when the server has no DSN", async () => {
    expect(await startErrorTracking(null)).toBe(false);
    expect(await startErrorTracking({ version: "dev", model: "m", sentry: null })).toBe(false);
  });

  it("masks email addresses anywhere in an event", () => {
    const event = { message: "no account for jane@example.com", extra: { to: ["bob@corp.io"] } };
    expect(maskEmails(event)).toEqual({ message: "no account for [email]", extra: { to: ["[email]"] } });
  });
});
