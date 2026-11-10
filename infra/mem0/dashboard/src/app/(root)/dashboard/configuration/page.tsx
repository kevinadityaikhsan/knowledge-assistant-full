"use client";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/utils/api";
import { useApiQuery } from "@/hooks/use-api-query";

interface Configuration {
  llm: { config: { model: string; reasoning_effort: string } };
  embedder: { config: { model: string; dimensions: number } };
  vector_store: { config: { collection_name: string } };
  custom_instructions: string;
}

export default function ConfigurationPage() {
  const { data } = useApiQuery<Configuration>(async () => (await api.get("/configure")).data,
    { errorToast: "Failed to load configuration" });
  const fields = data ? [
    ["Model alias", data.llm.config.model],
    ["Reasoning effort", data.llm.config.reasoning_effort],
    ["Embedding model", data.embedder.config.model],
    ["Dimensions", String(data.embedder.config.dimensions)],
    ["Qdrant collection", data.vector_store.config.collection_name],
  ] : [];
  return <div className="space-y-4 p-6">
    <h1 className="text-xl font-semibold">Configuration</h1>
    <p className="text-sm text-muted-foreground">The application services manage memory providers and extraction rules. Service configuration applies when Mem0 starts.</p>
    <Card><CardHeader><CardTitle>Memory runtime</CardTitle></CardHeader><CardContent>
      <dl className="divide-y">{fields.map(([name, value]) => <div key={name} className="grid gap-2 py-3 sm:grid-cols-2">
        <dt className="text-sm text-muted-foreground">{name}</dt><dd className="break-words text-sm font-medium">{value}</dd>
      </div>)}</dl>
    </CardContent></Card>
    {data && <Card><CardHeader><CardTitle>Extraction rules</CardTitle></CardHeader>
      <CardContent><p className="whitespace-pre-wrap text-sm leading-relaxed">{data.custom_instructions}</p></CardContent></Card>}
  </div>;
}
