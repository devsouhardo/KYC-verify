import type { Assignee } from "./api/types";

export interface AssignOption {
  value: string;
  label: string;
}

/** What a case is assigned to, as a person would say it: the teammate's email
    from the roster, the raw uid when that member has since been removed (an
    assignment must never blank out or crash because the roster moved on), or
    "Unassigned". */
export function assigneeLabel(roster: Assignee[], uid: string | null | undefined): string {
  if (!uid) return "Unassigned";
  return roster.find((m) => m.uid === uid)?.email ?? uid;
}

/** Options for the assignment picker: an explicit "Unassigned" (value ""),
    every roster member, and — only when the current assignee is off the
    roster — that raw uid, so the select can still show what is assigned. */
export function assignOptions(roster: Assignee[], assigned: string | null | undefined): AssignOption[] {
  const options: AssignOption[] = [{ value: "", label: "Unassigned" }];
  for (const m of roster) options.push({ value: m.uid, label: m.email });
  if (assigned && !roster.some((m) => m.uid === assigned)) options.push({ value: assigned, label: assigned });
  return options;
}
