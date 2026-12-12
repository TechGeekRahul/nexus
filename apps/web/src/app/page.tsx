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
    detail: "The first migration creates the pgvector extension. Tables come later.",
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
          <CardTitle>This deployment</CardTitle>
          <CardDescription>The interface is a placeholder. The API is at {base}.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-6">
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
