"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Frame, fieldClass } from "@/components/frame";
import { Button } from "@/components/ui/button";
import { signIn } from "@/lib/workspace";

export default function LoginPage() {
  const router = useRouter();
  const client = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const login = useMutation({
    mutationFn: () => signIn(email, password),
    onSuccess: (account) => {
      client.setQueryData(["account"], account);
      router.push("/ask");
    },
  });

  return (
    <Frame title="Sign in">
      <p className="max-w-xl text-muted-foreground">
        Use the administrator account for this deployment. Questions, decisions, and approvals stay
        inside that account&apos;s permissions.
      </p>
      <form
        className="flex max-w-md flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault();
          login.mutate();
        }}
      >
        <label className="flex flex-col gap-2 text-sm" htmlFor="login-email">
          Email
          <input
            id="login-email"
            type="email"
            autoComplete="username"
            className={fieldClass}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
          />
        </label>
        <label className="flex flex-col gap-2 text-sm" htmlFor="login-password">
          Password
          <input
            id="login-password"
            type="password"
            autoComplete="current-password"
            className={fieldClass}
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
        {login.isError ? (
          <p className="text-sm text-destructive" role="alert">
            {login.error instanceof Error ? login.error.message : "The API could not sign you in."}
          </p>
        ) : null}
        <Button type="submit" className="w-fit" disabled={login.isPending}>
          {login.isPending ? "Signing in…" : "Sign in"}
        </Button>
      </form>
    </Frame>
  );
}
