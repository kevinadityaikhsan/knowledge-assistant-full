import { useQuery } from "@tanstack/react-query";

import { post } from "@/lib/api";
import { queryKeys } from "@/lib/query-keys";
import type { Proof } from "@/lib/types";

/** An answer's proofs: those it already holds, or else asked for once and shared by every reader. */
export function useProofs(messageId: string | undefined, held: Proof[] | null | undefined, wanted: boolean) {
  const found = useQuery({
    queryKey: queryKeys.messages.proof(messageId ?? ""),
    queryFn: () => post<{ proofs: Proof[] }>(`/messages/${messageId}/proof`),
    enabled: wanted && !!messageId && !held,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  });
  return { proofs: held ?? found.data?.proofs ?? null, waiting: found.isLoading, failed: found.isError };
}
