// Browser calls for the signed-in pages. Errors stay generic.

import { apiBaseUrl } from "./api-url";

export type Account = {
  email: string;
  display_name: string;
  principals: string[];
};

export type Citation = {
  url: string | null;
  quote: string;
};

export type AskResponse = {
  answer: string;
  citations: Citation[];
};

export type DecisionRow = {
  id: string;
  statement: string;
  status: string;
  quote: string;
  url: string | null;
  title: string | null;
};

export type Approval = {
  id: string;
  type: string;
  target: string;
  status: string;
  summary: string;
};

export function actionLabel(type: string): string {
  if (type === "github_pr_comment") return "Pull request comment";
  if (type === "github_issue") return "GitHub issue";
  return "Pending action";
}

export function readAccount(value: unknown): Account {
  if (!isRecord(value) || typeof value.email !== "string" || typeof value.display_name !== "string") {
    throw new Error("The account could not be loaded.");
  }
  if (!isStringList(value.principals)) {
    throw new Error("The account could not be loaded.");
  }
  return {
    email: value.email,
    display_name: value.display_name,
    principals: value.principals,
  };
}

export function readAsk(value: unknown): AskResponse {
  if (!isRecord(value) || typeof value.answer !== "string" || !Array.isArray(value.citations)) {
    throw new Error("The question could not be answered.");
  }
  return {
    answer: value.answer,
    citations: value.citations.map(readCitation),
  };
}

export function readDecisions(value: unknown): DecisionRow[] {
  if (!Array.isArray(value)) {
    throw new Error("Decisions could not be loaded.");
  }
  return value.map(readDecision);
}

export function readApprovals(value: unknown): Approval[] {
  if (!Array.isArray(value)) {
    throw new Error("Approvals could not be loaded.");
  }
  return value.map(readApproval);
}

export async function fetchAccount(): Promise<Account | null> {
  const response = await fetch(`${apiBaseUrl()}/auth/me`, {
    credentials: "include",
    headers: { accept: "application/json" },
  });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error("The account could not be loaded.");
  return readAccount(await readJson(response));
}

export async function signIn(email: string, password: string): Promise<Account> {
  const response = await postJson("/auth/login", { email, password });
  if (response.status === 401) {
    throw new Error("Those credentials were not accepted.");
  }
  if (!response.ok) throw new Error("The API could not sign you in.");
  return readAccount(await readJson(response));
}

export async function signOut(): Promise<void> {
  await fetch(`${apiBaseUrl()}/auth/logout`, {
    method: "POST",
    credentials: "include",
  });
}

export async function postAsk(question: string): Promise<AskResponse> {
  const response = await postJson("/ask", { question });
  if (response.status === 401) throw new Error("Sign in to continue.");
  if (!response.ok) throw new Error("The question could not be answered.");
  return readAsk(await readJson(response));
}

export async function fetchDecisions(): Promise<DecisionRow[]> {
  const response = await fetch(`${apiBaseUrl()}/decisions`, {
    credentials: "include",
    headers: { accept: "application/json" },
  });
  if (response.status === 401) throw new Error("Sign in to continue.");
  if (!response.ok) throw new Error("Decisions could not be loaded.");
  return readDecisions(await readJson(response));
}

export async function fetchApprovals(): Promise<Approval[]> {
  const response = await fetch(`${apiBaseUrl()}/actions`, {
    credentials: "include",
    headers: { accept: "application/json" },
  });
  if (response.status === 401) throw new Error("Sign in to continue.");
  if (!response.ok) throw new Error("Approvals could not be loaded.");
  return readApprovals(await readJson(response));
}

export async function postDecision(id: string, approved: boolean): Promise<Approval> {
  const response = await postJson(`/actions/${id}/decision`, { approved });
  if (response.status === 401) throw new Error("Sign in to continue.");
  if (!response.ok) throw new Error("The approval could not be saved.");
  return readApproval(await readJson(response));
}

async function postJson(path: string, body: unknown): Promise<Response> {
  return fetch(`${apiBaseUrl()}${path}`, {
    method: "POST",
    credentials: "include",
    headers: { accept: "application/json", "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return (await response.json()) as unknown;
  } catch {
    throw new Error("The response could not be read.");
  }
}

function readCitation(value: unknown): Citation {
  if (!isRecord(value) || typeof value.quote !== "string") {
    throw new Error("The question could not be answered.");
  }
  if (value.url !== null && typeof value.url !== "string") {
    throw new Error("The question could not be answered.");
  }
  return { quote: value.quote, url: value.url ?? null };
}

function readDecision(value: unknown): DecisionRow {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.statement !== "string" ||
    typeof value.status !== "string" ||
    typeof value.quote !== "string"
  ) {
    throw new Error("Decisions could not be loaded.");
  }
  return {
    id: value.id,
    statement: value.statement,
    status: value.status,
    quote: value.quote,
    url: typeof value.url === "string" ? value.url : null,
    title: typeof value.title === "string" ? value.title : null,
  };
}

function readApproval(value: unknown): Approval {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.type !== "string" ||
    typeof value.target !== "string" ||
    typeof value.status !== "string" ||
    typeof value.summary !== "string"
  ) {
    throw new Error("Approvals could not be loaded.");
  }
  return {
    id: value.id,
    type: value.type,
    target: value.target,
    status: value.status,
    summary: value.summary,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isStringList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}
