"use client";

import { Download, LoaderCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api";

export function OriginalFile({ documentId, filename }: { documentId: string; filename: string }) {
  const [busy, setBusy] = useState(false);
  async function download() {
    setBusy(true);
    try {
      const response = await apiFetch(`/documents/${documentId}/source`);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30_000);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "The source file could not be downloaded.");
    } finally {
      setBusy(false);
    }
  }
  return <Button variant="outline" size="sm" disabled={busy} onClick={() => void download()}>
    {busy ? <LoaderCircle aria-hidden className="animate-spin" /> : <Download aria-hidden />}
    Original spreadsheet
  </Button>;
}
