"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Frame } from "@/components/frame";
import { useAccount } from "@/components/use-account";
import { fetchDecisions } from "@/lib/workspace";

export default function DecisionsPage() {
  const account = useAccount();
  const decisions = useQuery({
    queryKey: ["decisions"],
    queryFn: fetchDecisions,
    enabled: Boolean(account.data),
    retry: false,
  });

  return (
    <Frame title="Decisions">
      <Status
        loading={account.isPending || decisions.isPending}
        signedOut={account.data === null}
        error={account.isError || decisions.isError}
      />
      {decisions.data && decisions.data.length === 0 ? (
        <p className="text-muted-foreground">No decisions are visible to this account.</p>
      ) : null}
      {decisions.data && decisions.data.length > 0 ? (
        <ul className="flex flex-col gap-6">
          {decisions.data.map((decision) => (
            <li key={decision.id} className="flex flex-col gap-2">
              <p className="font-medium">{decision.statement}</p>
              <p className="text-sm text-muted-foreground">{decision.status}</p>
              <blockquote className="border-l-2 border-border pl-3 text-sm text-muted-foreground">
                {decision.quote}
              </blockquote>
              {decision.url ? (
                <a href={decision.url} className="text-sm underline">
                  {decision.title ?? decision.url}
                </a>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </Frame>
  );
}

function Status({
  loading,
  signedOut,
  error,
}: {
  loading: boolean;
  signedOut: boolean;
  error: boolean;
}) {
  if (signedOut) {
    return (
      <p className="text-muted-foreground">
        <Link href="/login" className="font-medium text-foreground">
          Sign in
        </Link>{" "}
        to read decisions.
      </p>
    );
  }
  if (error) {
    return (
      <p className="text-destructive" role="alert">
        Decisions could not be loaded.
      </p>
    );
  }
  if (loading) {
    return <p className="text-muted-foreground">Loading decisions…</p>;
  }
  return null;
}
