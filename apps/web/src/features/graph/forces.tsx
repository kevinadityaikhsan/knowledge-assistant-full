import type { Constraint, Fact, Force } from "@/lib/types";

/** The forces in the order a reader looks for them, each as it reads to someone it applies to. */
export const FORCES: { force: Force; label: string }[] = [
  { force: "obligation", label: "Must do" },
  { force: "prohibition", label: "Must not do" },
  { force: "permission", label: "May do" },
  { force: "recommendation", label: "Advised" },
  { force: "definition", label: "Definitions" },
  { force: "statement", label: "Statements" },
];

export function forceLabel(force: Force): string {
  return FORCES.find((item) => item.force === force)?.label ?? "Statements";
}

export function forceRank(force: Force): number {
  return FORCES.findIndex((item) => item.force === force);
}

/** ODRL's operators as words before a condition's own words, equality read as the words alone. */
const OPERATORS: Record<Constraint["operator"], string> = {
  eq: "", neq: "not", lt: "less than", lteq: "at most", gt: "more than", gteq: "at least",
  isA: "a kind of", isPartOf: "part of", isAnyOf: "any of",
};

/** A condition as a reader says it: what it is about where the page titles it, and its bound. */
export function conditionText(constraint: Constraint): string {
  const bound = [OPERATORS[constraint.operator], constraint.value].filter(Boolean).join(" ");
  return constraint.operand ? `${constraint.operand}: ${bound}` : bound;
}

/** A fact's value, the conditions it holds under and what sets it, under its sentence. */
export function FactTerms({ fact }: { fact: Fact }) {
  if (!fact.value && !fact.constraints.length && !fact.based_on) return null;
  return (
    <div className="grid gap-0.5 text-xs">
      {fact.value && <p className="font-medium">{fact.value}</p>}
      {fact.constraints.length > 0 && (
        <p className="text-muted-foreground">
          <span className="sr-only">Holds when: </span>{fact.constraints.map(conditionText).join(" · ")}
        </p>
      )}
      {fact.based_on && <p className="text-muted-foreground">Set by {fact.based_on.name}</p>}
    </div>
  );
}
