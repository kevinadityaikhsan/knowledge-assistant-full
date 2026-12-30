"use client";

import { Compass } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTitle, PopoverTrigger } from "@/components/ui/popover";
import { topicHref } from "@/features/graph/routes";
import { TypeDot } from "@/features/graph/type-dot";
import type { Topic } from "@/lib/types";

/** The topics an answer's cited passages name, each opening in Explore. */
export function ExploreTopics({ topics }: { topics: Topic[] }) {
  return (
    <Popover>
      <PopoverTrigger openOnHover delay={150} render={<Button variant="ghost" />}>
        <Compass /> Explore
      </PopoverTrigger>
      <PopoverContent side="top" align="start" className="w-72 gap-1.5 p-2">
        <PopoverTitle className="px-1 text-xs font-medium text-muted-foreground">Topics in the cited passages</PopoverTitle>
        <ul className="grid gap-0.5">
          {topics.map((topic) => (
            <li key={`${topic.space_id}:${topic.id}`}>
              <Link href={topicHref(topic.space_id, topic.id)}
                className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm transition-colors hover:bg-muted pointer-coarse:min-h-11">
                <TypeDot type={topic.type} />
                <span className="min-w-0 flex-1 truncate">{topic.name}</span>
                <span className="shrink-0 text-xs text-muted-foreground">{topic.type}</span>
              </Link>
            </li>
          ))}
        </ul>
      </PopoverContent>
    </Popover>
  );
}
