"use client";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

export function QueryError({ error, retry }: { error: Error; retry: () => void }) {
  return (
    <Alert variant="destructive">
      <AlertTitle>This information couldn&apos;t be loaded.</AlertTitle>
      <AlertDescription>{error.message}</AlertDescription>
      <Button variant="outline" size="sm" className="mt-2 w-fit" onClick={retry}>Try again</Button>
    </Alert>
  );
}
