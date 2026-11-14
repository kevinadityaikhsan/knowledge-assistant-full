import assert from "node:assert/strict";
import { listSkills, loadSkill } from "./dist/upstream/skills.js";

const skills = listSkills();
assert(skills.includes("master-agent-playbook"));
for (const name of skills) assert(loadSkill(name).trim(), `Empty design resource: ${name}`);
assert.throws(() => loadSkill("../LICENSE.upstream"), /Invalid skill name/);
console.log(`Verified ${skills.length} packaged design resources and path boundaries.`);
