import { describe, expect, it } from "vitest";
import { ingestFunctionUrl } from "../lib/ingestUrl";

describe("ingestFunctionUrl", () => {
  it("builds the hosted URL", () => {
    expect(ingestFunctionUrl("https://abc.supabase.co")).toBe(
      "https://abc.supabase.co/functions/v1/ingest-job",
    );
  });

  it("works for local Supabase and custom domains, ignoring a trailing slash", () => {
    expect(ingestFunctionUrl("http://127.0.0.1:54321/")).toBe(
      "http://127.0.0.1:54321/functions/v1/ingest-job",
    );
    expect(ingestFunctionUrl("https://db.example.com")).toBe(
      "https://db.example.com/functions/v1/ingest-job",
    );
  });

  it("is empty when no base URL is configured", () => {
    expect(ingestFunctionUrl("")).toBe("");
  });
});
