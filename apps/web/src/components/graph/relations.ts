/** How each fact predicate reads on an edge, and as a heading from either end of the fact. */
export const RELATIONS: Record<string, { edge: string; outgoing: string; incoming: string }> = {
  approves: { edge: "approves", outgoing: "Approves", incoming: "Approved by" },
  requires: { edge: "requires", outgoing: "Requires", incoming: "Required by" },
  responsible_for: { edge: "responsible for", outgoing: "Responsible for", incoming: "Handled by" },
  applies_to: { edge: "applies to", outgoing: "Applies to", incoming: "Covered by" },
  uses: { edge: "uses", outgoing: "Uses", incoming: "Used by" },
  part_of: { edge: "part of", outgoing: "Part of", incoming: "Includes" },
  has_limit: { edge: "limit", outgoing: "Limits", incoming: "Limits" },
  has_deadline: { edge: "deadline", outgoing: "Deadlines", incoming: "Deadlines" },
  has_value: { edge: "value", outgoing: "Values", incoming: "Values" },
  defined_as: { edge: "defined as", outgoing: "Definition", incoming: "Defines" },
  related_to: { edge: "related to", outgoing: "Related", incoming: "Related" },
};

export function relation(predicate: string) {
  return RELATIONS[predicate] ?? RELATIONS.related_to;
}
