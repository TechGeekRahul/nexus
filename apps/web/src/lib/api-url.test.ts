import { describe, expect, it } from "vitest";

import { apiBaseUrl, healthUrl } from "./api-url";

describe("apiBaseUrl", () => {
  it("defaults to the local API", () => {
    expect(apiBaseUrl(undefined)).toBe("http://localhost:8000");
    expect(apiBaseUrl("  ")).toBe("http://localhost:8000");
  });

  it("drops a trailing slash", () => {
    expect(apiBaseUrl("http://localhost:8000/")).toBe("http://localhost:8000");
  });

  it("keeps an explicit origin", () => {
    expect(apiBaseUrl("https://nexus.example")).toBe("https://nexus.example");
  });
});

describe("healthUrl", () => {
  it("points at liveness", () => {
    expect(healthUrl("http://localhost:8000/")).toBe("http://localhost:8000/healthz");
  });
});
