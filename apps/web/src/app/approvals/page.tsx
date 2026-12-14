"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";

import { Frame } from "@/components/frame";
import { Button } from "@/components/ui/button";
import { useAccount } from "@/components/use-account";
import { actionLabel, fetchApprovals, postDecision, type Approval } from "@/lib/workspace";

export default function ApprovalsPage() {
  const account = useAccount();
  const client = useQueryClient();
  const approvals = useQuery({
    queryKey: ["approvals"],
    queryFn: fetchApprovals,
    enabled: Boolean(account.data),
    retry: false,
  });
  const decide = useMutation({
    mutationFn: ({ id, approved }: { id: string; approved: boolean }) => postDecision(id, approved),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["approvals"] });
    },
  });

  return (
    <Frame title="Approvals">
      <p className="max-w-xl text-muted-foreground">
        Approving posts the text already stored for that comment or issue.
      </p>
      {account.data === null ? (
        <p className="text-muted-foreground">
          <Link href="/login" className="font-medium text-foreground">
            Sign in
          </Link>{" "}
          to review pending posts.
        </p>
      ) : null}
      {account.isError || approvals.isError ? (
        <p className="text-destructive" role="alert">
          Approvals could not be loaded.
        </p>
      ) : null}
      {account.data && approvals.isPending ? (
        <p className="text-muted-foreground">Loading approvals…</p>
      ) : null}
      {approvals.data && approvals.data.length === 0 ? (
        <p className="text-muted-foreground">Nothing is waiting for approval.</p>
      ) : null}
      {approvals.data && approvals.data.length > 0 ? (
        <ul className="flex flex-col gap-6">
          {approvals.data.map((item) => (
            <ApprovalCard
              key={item.id}
              item={item}
              pending={decide.isPending}
              onDecide={(approved) => decide.mutate({ id: item.id, approved })}
            />
          ))}
        </ul>
      ) : null}
      {decide.isError ? (
        <p className="text-sm text-destructive" role="alert">
          {decide.error instanceof Error
            ? decide.error.message
            : "The approval could not be saved."}
        </p>
      ) : null}
      {decide.data ? <p className="text-sm text-muted-foreground">Saved as {decide.data.status}.</p> : null}
    </Frame>
  );
}

function ApprovalCard({
  item,
  pending,
  onDecide,
}: {
  item: Approval;
  pending: boolean;
  onDecide: (approved: boolean) => void;
}) {
  return (
    <li className="flex flex-col gap-3 rounded-lg border border-border p-4">
      <div>
        <p className="font-medium">{actionLabel(item.type)}</p>
        <p className="text-sm text-muted-foreground">{item.target}</p>
      </div>
      <p className="whitespace-pre-wrap text-sm">
        {item.summary || "This action has no text to review."}
      </p>
      <div className="flex gap-2">
        <Button type="button" disabled={pending} onClick={() => onDecide(true)}>
          Approve
        </Button>
        <Button type="button" variant="outline" disabled={pending} onClick={() => onDecide(false)}>
          Reject
        </Button>
      </div>
    </li>
  );
}
