"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { useAccount } from "@/components/use-account";
import { signOut } from "@/lib/workspace";

const links = [
  ["/ask", "Ask"],
  ["/decisions", "Decisions"],
  ["/approvals", "Approvals"],
] as const;

export const fieldClass =
  "w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50";

export function Frame({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-8 px-6 py-10">
      <WorkspaceNav />
      <div className="flex flex-col gap-6">
        <h1 className="text-3xl font-semibold tracking-tight">{title}</h1>
        {children}
      </div>
    </main>
  );
}

function WorkspaceNav() {
  const pathname = usePathname();
  const account = useAccount();
  const client = useQueryClient();
  const router = useRouter();

  async function logout() {
    await signOut();
    client.setQueryData(["account"], null);
    router.push("/login");
  }

  return (
    <header className="flex flex-wrap items-center justify-between gap-4">
      <div className="flex flex-wrap items-center gap-4">
        <Link href="/" className="text-sm font-medium tracking-wide text-muted-foreground">
          NEXUS
        </Link>
        {links.map(([href, label]) => (
          <Link
            key={href}
            href={href}
            className={
              pathname === href ? "text-sm font-medium" : "text-sm text-muted-foreground"
            }
          >
            {label}
          </Link>
        ))}
      </div>
      {account.data ? (
        <div className="flex items-center gap-3">
          <span className="text-sm text-muted-foreground">{account.data.email}</span>
          <Button type="button" variant="outline" onClick={() => void logout()}>
            Log out
          </Button>
        </div>
      ) : (
        <Link href="/login" className="text-sm font-medium">
          Sign in
        </Link>
      )}
    </header>
  );
}
