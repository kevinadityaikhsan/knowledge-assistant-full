import type { SpaceId } from "@/lib/types";

export type ExploreView = "search" | "map" | "facts";

/** An Explore page with its search parameters, such as the space and the topic a map opens on. */
export function exploreHref(view: ExploreView, params: URLSearchParams | Record<string, string | null | undefined> = {}): string {
  const query = new URLSearchParams(params instanceof URLSearchParams ? params
    : Object.entries(params).filter((entry): entry is [string, string] => !!entry[1]));
  return `/explore/${view}${query.size ? `?${query}` : ""}`;
}

/** Where a topic is explored: its neighbours on the map and what each document says about it. */
export function topicHref(spaceId: SpaceId, entityId: string): string {
  return exploreHref("map", { space: spaceId, entity: entityId });
}
