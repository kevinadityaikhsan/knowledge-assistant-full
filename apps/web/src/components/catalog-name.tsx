"use client";

import { useGroups, useSpaceNames } from "@/lib/catalogs";

export function SpaceName({ id }: { id: string }) {
  const names = useSpaceNames();
  const name = names[id] ?? id;
  return <span className="min-w-0 truncate" title={name}>{name}</span>;
}

export function GroupName({ id }: { id: string }) {
  const groups = useGroups();
  const name = groups.data?.find((entry) => entry.id === id)?.name ?? id;
  return <span className="inline-block max-w-40 truncate align-bottom" title={name}>{name}</span>;
}
