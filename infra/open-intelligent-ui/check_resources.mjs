import assert from "node:assert/strict";
import { listSkills, loadSkill } from "./dist/upstream/skills.js";
import { designGuidance } from "./dist/guidance.js";

const skills = listSkills();
assert(skills.includes("master-agent-playbook"));
assert(skills.includes("svg-diagram-skill") && skills.includes("agent-skills-vol2"));
for (const name of skills) assert(loadSkill(name).trim(), `Empty design resource: ${name}`);
assert(designGuidance.length <= 32_000,
  "Design references exceed the API context budget");
assert(designGuidance.includes("## Functional and accessible answers"));
assert(designGuidance.includes("## Component Patterns"));
assert(designGuidance.includes("## Task and accessibility checks"));
assert(!/sendPrompt|openLink|query_data|A2UI|cdn\./.test(designGuidance));
assert.throws(() => loadSkill("../LICENSE.upstream"), /Invalid skill name/);
console.log(`Verified ${skills.length} packaged design resources and path boundaries.`);
