"use client";

import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Frame, fieldClass } from "@/components/frame";
import { Button } from "@/components/ui/button";
import { useAccount } from "@/components/use-account";
import { postAsk } from "@/lib/workspace";

export default function AskPage() {
  const account = useAccount();
  const [question, setQuestion] = useState("");
  const ask = useMutation({ mutationFn: postAsk });

  return (
    <Frame title="Ask">
      {account.isPending ? <p className="text-muted-foreground">Loading account…</p> : null}
      {account.isError ? (
        <p className="text-destructive" role="alert">
          The account could not be loaded.
        </p>
      ) : null}
      {account.data === null ? (
        <p className="text-muted-foreground">
          <Link href="/login" className="font-medium text-foreground">
            Sign in
          </Link>{" "}
          to ask a question.
        </p>
      ) : null}
      {account.data ? (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            ask.mutate(question);
          }}
        >
          <label className="flex flex-col gap-2 text-sm" htmlFor="ask-question">
            Question
            <textarea
              id="ask-question"
              className={`${fieldClass} min-h-28`}
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
              required
            />
          </label>
          <Button type="submit" className="w-fit" disabled={ask.isPending}>
            {ask.isPending ? "Looking…" : "Ask"}
          </Button>
        </form>
      ) : null}
      {ask.isError ? (
        <p className="text-sm text-destructive" role="alert">
          {ask.error instanceof Error ? ask.error.message : "The question could not be answered."}
        </p>
      ) : null}
      {ask.data ? (
        <section className="flex flex-col gap-4">
          <p className="whitespace-pre-wrap">{ask.data.answer}</p>
          {ask.data.citations.length > 0 ? (
            <ul className="flex flex-col gap-3">
              {ask.data.citations.map((citation) => (
                <li key={`${citation.url ?? ""}:${citation.quote}`} className="text-sm">
                  <blockquote className="border-l-2 border-border pl-3 text-muted-foreground">
                    {citation.quote}
                  </blockquote>
                  {citation.url ? (
                    <a href={citation.url} className="mt-1 inline-block underline">
                      {citation.url}
                    </a>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}
    </Frame>
  );
}
