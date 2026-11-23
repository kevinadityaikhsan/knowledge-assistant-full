import { loadSkill } from "./upstream/skills.js";

function section(skill: string, heading: string): string {
  const content = loadSkill(skill).split(`\n## ${heading}\n`)[1]?.split("\n## ")[0]?.trim();
  if (!content) throw new Error(`Missing design guidance: ${skill}/${heading}`);
  return `## ${heading}\n\n${content}`;
}

export const designGuidance = [
  section("master-agent-playbook", "Functional and accessible answers"),
  section("svg-diagram-skill", "Component Patterns"),
  section("svg-diagram-skill", "Task and accessibility checks"),
].join("\n\n");
