"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { KeyRound } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import { patch, post } from "@/lib/api";
import type { AdminUser } from "@/lib/types";
import { queryKeys } from "@/lib/query-keys";

export interface UserProps {
  user: AdminUser;
  isSelf: boolean;
  onPassword: (password: string) => void;
}

export function useUserActions({ user, onPassword }: UserProps) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (changes: Partial<Pick<AdminUser, "group_id" | "role" | "is_active" | "daily_cost_limit_usd">>) =>
      patch(`/users/${user.id}`, changes),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: queryKeys.users.all }),
    onError: (error) => toast.error(error.message),
  });
  const reset = useMutation({
    mutationFn: () => post<{ temporary_password: string }>(`/users/${user.id}/reset-password`),
    onSuccess: ({ temporary_password }) => {
      onPassword(temporary_password);
      return queryClient.invalidateQueries({ queryKey: queryKeys.users.all });
    },
    onError: (error) => toast.error(error.message),
  });
  return { update, reset };
}

/** Resets another account's password after a confirmation; admins change their own on the account page. */
export function ResetPassword({ user, isSelf, reset, className, variant }: Pick<UserProps, "user" | "isSelf"> & Pick<ReturnType<typeof useUserActions>, "reset"> & {
  className?: string;
  variant: "ghost" | "outline";
}) {
  const [confirming, setConfirming] = useState(false);
  return (
    <>
      <Button size="icon" variant={variant} className={className} aria-label={`Reset password for ${user.name}`}
        title={isSelf ? "Change your own password on your account page" : "Reset password"}
        disabled={isSelf || reset.isPending} onClick={() => setConfirming(true)}>
        <KeyRound aria-hidden />
      </Button>
      <ConfirmDialog open={confirming} onOpenChange={setConfirming} title={`Reset ${user.name}'s password?`}
        description="Their sessions end, and they sign in with a temporary password that you share with them."
        confirmLabel="Reset password" pending={reset.isPending}
        onConfirm={() => reset.mutate(undefined, { onSettled: () => setConfirming(false) })} />
    </>
  );
}
