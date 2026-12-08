import { createGenerativeUI, standardUI } from "@copilotkit/react-core/v2/generative-ui";
import type { GenerativeUITheme } from "@copilotkit/react-core/v2/generative-ui";

import { AppChart } from "./chart";
import { Flowchart, flowchartProps } from "./flowchart";

const standard = standardUI.omit([
  "Flow", "FlowItem", "Carousel", "CarouselItem", "CarouselMediaItem", "Spacer",
  "Underline", "Strikethrough", "Blockquote", "Code", "Markdown", "ShimmerText", "Link", "Tooltip",
  "Button", "Pressable", "Form", "TextArea", "CheckBox", "ChoicePicker", "DateTimeInput",
  "Map", "Image", "Icon", "Favicon", "Video", "AudioPlayer", "HtmlView",
  "PulseIndicator", "FlashcardFlip", "Popover", "PopoverTrigger", "PopoverContent", "Modal",
  "LinkCard", "Citation", "FollowUp", "EntityCard", "ImageGrid",
]);

/** The components a visual answer may use: CopilotKit's layout, text, tables, drawings and inputs, its Chart drawn by our own chart, and a flowchart. */
export const visualUI = createGenerativeUI({
  id: "knowledge-assistant/visual@1",
  extends: [standard],
  overrides: { Chart: { component: AppChart } },
  components: {
    Flowchart: {
      component: Flowchart,
      description: "A decision as boxes and labelled branches. The server writes it from draw_flowchart, never render_ui.",
      props: flowchartProps,
    },
  },
});

// The app's own colours, which already follow light and dark mode.
const text = { default: "--foreground", prose: "--foreground", primary: "--foreground", emphasis: "--foreground", secondary: "--muted-foreground", tertiary: "--muted-foreground" };

/** The standard components drawn in the app's colours and chart series. */
export const visualTheme: GenerativeUITheme = {
  ...Object.fromEntries(Object.entries(text).map(([token, variable]) => [`--a2ui-color-text-${token}`, `var(${variable})`])),
  ...Object.fromEntries([1, 2, 3, 4, 5, 6].map((n) => [`--a2ui-chart-${n}`, `var(--chart-${n})`])),
  "--a2ui-color-surface": "var(--card)",
  "--a2ui-color-panel": "var(--card)",
  "--a2ui-color-border-default": "var(--border)",
  "--a2ui-color-border-subtle": "var(--border)",
  "--a2ui-color-accent": "var(--primary)",
  "--a2ui-color-on-accent": "var(--primary-foreground)",
  "--a2ui-color-focus": "var(--ring)",
  "--a2ui-font-family": "inherit",
};
