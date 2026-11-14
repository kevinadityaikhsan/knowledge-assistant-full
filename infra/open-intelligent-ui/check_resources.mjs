import assert from "node:assert/strict";
import { listSkills, loadSkill } from "./dist/upstream/skills.js";

const skills = listSkills();
assert(skills.includes("master-agent-playbook"));
assert(skills.includes("svg-diagram-skill") && skills.includes("agent-skills-vol2"));
for (const name of skills) assert(loadSkill(name).trim(), `Empty design resource: ${name}`);
assert(skills.reduce((size, name) => size + loadSkill(name).length + 100, 0) <= 32_000,
  "Design references exceed the API context budget");
assert.throws(() => loadSkill("../LICENSE.upstream"), /Invalid skill name/);
console.log(`Verified ${skills.length} packaged design resources and path boundaries.`);
