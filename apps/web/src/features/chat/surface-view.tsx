"use client";

import type { ActivityMessage } from "@ag-ui/core";
import { useRenderActivityMessage } from "@copilotkit/react-core/v2";
import { Maximize2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { FIGURE_WIDTH, FrameControls, useSnapshotDownload } from "@/features/chat/frame-controls";
import { cn } from "@/lib/utils";

export const SURFACE_TYPE = "generative-ui-surface";

/** One checked visual, drawn by CopilotKit's standard components, with its actions once saved. */
export function SurfaceView({ activity, title, onAdjust, onExpand }: {
  activity: ActivityMessage; title?: string; onAdjust?: () => void; onExpand?: () => void;
}) {
  const { renderActivityMessage } = useRenderActivityMessage();
  const { captured, busy, run } = useSnapshotDownload<HTMLDivElement>(title ?? "Visual");
  return <div data-activity-id={activity.id} className={cn("group/frame min-w-0", FIGURE_WIDTH)}>
    <div ref={captured}>{renderActivityMessage(activity)}</div>
    {title && <FrameControls label="Visual actions" reveal download={{ busy, run }} onAdjust={onAdjust}>
      {onExpand && <Button size="icon-xs" variant="ghost" aria-label="Expand visual" title="Expand visual" onClick={onExpand}><Maximize2 /></Button>}
    </FrameControls>}
  </div>;
}
