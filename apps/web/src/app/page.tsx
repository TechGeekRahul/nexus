import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

import { apiBaseUrl, healthUrl } from "@/lib/api-url";

const services = [
  {
    name: "API",
    detail: "Liveness is /healthz. Readiness is /readyz.",
  },
  {
    name: "Worker",
    detail: "Background jobs run on arq. The health key is written to Redis.",
  },
  {
    name: "Database",
    detail: "Migrations create the pgvector extension and the relational tables.",
  },
];

export default function Home() {
  const base = apiBaseUrl();

  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col justify-center gap-8 px-6 py-16">
      <div className="flex flex-col gap-3">
        <p className="text-sm font-medium tracking-wide text-muted-foreground">NEXUS</p>
        <h1 className="text-4xl font-semibold tracking-tight">Decision and change memory</h1>
        <p className="max-w-xl text-lg text-muted-foreground">
          Your organization&apos;s memory. Your team&apos;s intelligence.
        </p>
      </div>
      <Card>
        <CardHeader>
          <CardTitle>Workspace</CardTitle>
          <CardDescription>
            Sign in, then ask a question, read decisions, or approve a comment. The API is at{" "}
            {base}.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-6">
          <div className="flex flex-wrap gap-2">
            <Button nativeButton={false} render={<a href="/login" />}>
              Sign in
            </Button>
            <Button nativeButton={false} variant="outline" render={<a href="/ask" />}>
              Ask
            </Button>
            <Button nativeButton={false} variant="outline" render={<a href="/decisions" />}>
              Decisions
            </Button>
            <Button nativeButton={false} variant="outline" render={<a href="/approvals" />}>
              Approvals
            </Button>
          </div>
          <ul className="flex flex-col gap-4">
            {services.map((service) => (
              <li key={service.name}>
                <p className="font-medium">{service.name}</p>
                <p className="text-muted-foreground">{service.detail}</p>
              </li>
            ))}
          </ul>
          <Button
            nativeButton={false}
            render={<a href={healthUrl()} />}
            className="w-fit"
          >
            Open API health
          </Button>
        </CardContent>
      </Card>
    </main>
  );
}
