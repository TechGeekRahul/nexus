const DEFAULT_API_URL = "http://localhost:8000";

export function apiBaseUrl(
  configured: string | undefined = process.env.NEXT_PUBLIC_API_URL,
): string {
  const trimmed = configured?.trim() ?? "";
  if (trimmed.length === 0) {
    return DEFAULT_API_URL;
  }
  return trimmed.replace(/\/+$/, "");
}

export function healthUrl(configured?: string): string {
  return `${apiBaseUrl(configured)}/healthz`;
}
