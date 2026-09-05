import type { DocumentClass, DocumentOption, DocumentSide, DocumentType } from "./api/types";
import { t } from "./i18n.ts";

/** The registry entry for an id, from whatever list the server sent. */
export function documentOption(options: DocumentOption[] | undefined, id: DocumentType): DocumentOption | undefined {
  return options?.find((o) => o.id === id);
}

/** What to call a document. The registry name when the server described it;
    otherwise the id humanised ("ph_philid" → "Ph Philid") — a legible
    fallback for an API that predates document_options, never a raw slug. */
export function documentLabel(options: DocumentOption[] | undefined, id: DocumentType): string {
  return (
    documentOption(options, id)?.name ??
    id
      .split("_")
      .filter(Boolean)
      .map((part) => part[0].toUpperCase() + part.slice(1))
      .join(" ")
  );
}

/** Which sides the applicant photographs, from the registry's `sides`. Unknown
    document (no bootstrap yet, or an id the server did not describe): both,
    which is the safe default — one extra photo beats a missing back. */
export function sidesFor(option: DocumentOption | undefined): DocumentSide[] {
  if (!option) return ["doc-front", "doc-back"];
  return option.sides.map((side) => (side === "back" ? "doc-back" : "doc-front"));
}

/** The picker's one-line note under a document, from its sides and class. */
export function documentNote(option: DocumentOption | undefined): string {
  if (!option) return t("document.noteGuide");
  if (option.sides.length > 1) return t("document.noteBoth");
  return option.class === "passport" ? t("document.notePassport") : t("document.noteFront");
}

/** Three classes, three icons — never a per-document icon map. */
export function documentIcon(cls: DocumentClass | undefined): "id" | "doc" | "compass" {
  if (cls === "passport") return "compass";
  if (cls === "drivers_license") return "doc";
  return "id";
}

/** The level editor's checkbox list: every catalogue entry, plus any id the
    level already names that the catalogue no longer carries (disabled since,
    or unknown to this build), so a saved level round-trips unchanged. */
export function levelDocumentOptions(catalogue: DocumentOption[], selected: DocumentType[]): { id: DocumentType; label: string }[] {
  const rows = catalogue.map((o) => ({ id: o.id, label: `${o.name} (${o.country})` }));
  for (const id of selected) if (!catalogue.some((o) => o.id === id)) rows.push({ id, label: id });
  return rows;
}
