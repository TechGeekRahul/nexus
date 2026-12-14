import { describe, expect, it } from "vitest";

import { actionLabel, readAccount, readApprovals, readAsk } from "./workspace";

describe("readAccount", () => {
  it("keeps the visible fields and drops a password", () => {
    expect(
      readAccount({
        email: "ada@example.com",
        display_name: "Ada",
        principals: ["github:repo:acme/billing"],
        password: "secret",
      }),
    ).toEqual({
      email: "ada@example.com",
      display_name: "Ada",
      principals: ["github:repo:acme/billing"],
    });
  });

  it("rejects a payload that is not an account", () => {
    expect(() => readAccount({ email: "ada@example.com" })).toThrow(
      "The account could not be loaded.",
    );
  });
});

describe("readAsk", () => {
  it("reads the answer and its quotes", () => {
    expect(
      readAsk({
        answer: "Retry three times.",
        citations: [{ quote: "We will retry.", url: "https://example.com/pr/4" }],
      }),
    ).toEqual({
      answer: "Retry three times.",
      citations: [{ quote: "We will retry.", url: "https://example.com/pr/4" }],
    });
  });
});

describe("readApprovals", () => {
  it("reads the stored summary", () => {
    expect(
      readApprovals([
        {
          id: "1",
          type: "github_pr_comment",
          target: "github:pr:acme/billing#4",
          status: "pending_approval",
          summary: "Related decision: retry billing.",
        },
      ]),
    ).toEqual([
      {
        id: "1",
        type: "github_pr_comment",
        target: "github:pr:acme/billing#4",
        status: "pending_approval",
        summary: "Related decision: retry billing.",
      },
    ]);
  });
});

describe("actionLabel", () => {
  it("names the two actions a person can approve", () => {
    expect(actionLabel("github_pr_comment")).toBe("Pull request comment");
    expect(actionLabel("github_issue")).toBe("GitHub issue");
    expect(actionLabel("other")).toBe("Pending action");
  });
});
