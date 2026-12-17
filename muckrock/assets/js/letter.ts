import { TEMPLATE_TAG_NAMES, tagText } from "./markdownEditor/templateTags";

export type TagValues = Record<string, string>;

export interface LetterTemplate {
  id: number;
  /** The jurisdiction the template is for, or null for the standard template */
  jurisdiction: string | null;
  text: string;
}

/**
 * Agencies that get the same letter: a state's, the federal government's, or
 * a locality's with template language of its own.
 */
export interface LetterGroup {
  /** The jurisdiction's id, which the requester's letter for the group is kept under */
  id: number;
  name: string;
  local: boolean;
  template: number | null;
}

export interface LetterAgency {
  id: number;
  name: string;
  /** The id of the group whose letter this agency gets */
  group: number;
  /** The template this agency gets, unless the requester writes their own letter */
  template: number | null;
  /** Filled in as sent; the proxy filer's name is a stand-in */
  values: TagValues;
  /** The values that change when the requester files without a proxy, if any */
  no_proxy_values: TagValues | null;
}

/** The agency endpoint's answer: see agency.views.template_language */
export interface TemplateLanguage {
  tags: { name: string; description: string }[];
  templates: LetterTemplate[];
  groups: LetterGroup[];
  agencies: LetterAgency[];
}

export type LetterKind = "agencies" | "jurisdictions";

/** The requester's own letters: an agency's, by its id, or every agency's in a group, by the group's id */
export type Letters = Partial<Record<LetterKind, Record<string, string>>>;

/**
 * A run of a letter's text: template language, the requester's text, a
 * placeholder's value, or a placeholder left to fill when the request is filed.
 */
export interface LetterPart {
  kind: "text" | "docs" | "value" | "tag";
  text: string;
  tag?: string;
}

const REQUESTED_DOCS = "requested docs";

// The order FOIATemplate._tags replaces placeholders in. A later placeholder
// is replaced inside earlier values too, so `{ agency name }` in the
// requester's text is filled but `{ law name }` isn't.
const FILL_ORDER = [
  "law name",
  "short name",
  "days",
  "waiver",
  REQUESTED_DOCS,
  "agency name",
  "name",
  "closing",
];

const TEMPLATE_URL = "/agency/template-language/";

export async function fetchTemplateLanguage(ids: string[]): Promise<TemplateLanguage> {
  const query = new URLSearchParams(ids.map((id) => ["agencies", id]));
  const response = await fetch(`${TEMPLATE_URL}?${query}`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(`Template language request failed: ${response.status}`);
  }
  return response.json();
}

/**
 * The letter an agency gets, as FOIATemplate.render writes it, in parts.
 *
 * Joining the parts' text gives the letter as sent.
 */
export function fillLetter(template: string, docs: string, values: TagValues): LetterPart[] {
  let parts: LetterPart[] = [{ kind: "text", text: template }];
  for (const name of FILL_ORDER) {
    const value = name === REQUESTED_DOCS ? docs : values[name];
    if (value == null) {
      continue;
    }
    const filled: LetterPart = { kind: name === REQUESTED_DOCS ? "docs" : "value", text: value, tag: name };
    parts = parts.flatMap((part) =>
      part.text
        .split(tagText(name))
        .flatMap((text, index) => [...(index ? [filled] : []), { ...part, text }]),
    );
  }
  // Placeholders filled before the requester's text was put in stay as typed
  const unfilled = TEMPLATE_TAG_NAMES.filter((name) => values[name] == null);
  const tags = new RegExp(`(\\{ (?:${unfilled.join("|")}) \\})`);
  return parts
    .flatMap((part): LetterPart[] =>
      part.kind === "value" || !unfilled.length
        ? [part]
        : part.text
            .split(tags)
            .map((text, index) => (index % 2 ? { kind: "tag", text, tag: text.slice(2, -2) } : { ...part, text })),
    )
    .filter((part) => part.text || (part.kind === "docs" && !docs));
}

/** The chosen agencies in each group, states first, each in the order they were chosen. */
export function groupsOf({ groups, agencies }: TemplateLanguage) {
  return groups
    .map((group) => ({ group, agencies: agencies.filter((agency) => agency.group === group.id) }))
    .filter(({ agencies }) => agencies.length)
    .sort(
      (a, b) =>
        Number(a.group.local) - Number(b.group.local) ||
        agencies.indexOf(a.agencies[0]) - agencies.indexOf(b.agencies[0]),
    );
}


/** What each placeholder becomes for this agency. */
export function agencyValues(agency: LetterAgency, noProxy: boolean): TagValues {
  return noProxy ? { ...agency.values, ...agency.no_proxy_values } : agency.values;
}

/** Will a volunteer filer send this agency's letter? */
export const isProxied = (agency: LetterAgency, noProxy: boolean) => !!agency.no_proxy_values && !noProxy;

const templateText = ({ templates }: TemplateLanguage, id: number | null) =>
  templates.find((template) => template.id === id)?.text ?? null;

/** The template language a group's letter is written in, or null without one. */
export const groupTemplate = (language: TemplateLanguage, group: LetterGroup) =>
  templateText(language, group.template);

/** The group's letter: the requester's version of its template language, or the template itself. */
export const groupText = (language: TemplateLanguage, group: LetterGroup, letters: Letters) =>
  letters.jurisdictions?.[group.id] ?? groupTemplate(language, group);

/** A letter the requester sends: a group's template language, or one customized for an agency. */
export interface LetterTab {
  key: string;
  group: LetterGroup;
  agencies: LetterAgency[];
  custom: boolean;
}

/**
 * Each letter the chosen agencies get: the groups' template language, states
 * first, then the agencies with letters of their own, each in the order chosen.
 *
 * A group whose agencies all have their own letters has no tab.
 */
export function tabsOf(language: TemplateLanguage, custom: Set<number>): LetterTab[] {
  const groups = groupsOf(language);
  const shared = groups
    .map(({ group, agencies }) => ({ group, agencies: agencies.filter((agency) => !custom.has(agency.id)) }))
    .filter(({ agencies }) => agencies.length)
    .map(({ group, agencies }) => ({ key: `group-${group.id}`, group, agencies, custom: false }));
  const own = language.agencies
    .filter((agency) => custom.has(agency.id))
    .flatMap((agency) => {
      const group = groups.find(({ group }) => group.id === agency.group)?.group;
      return group ? [{ key: `agency-${agency.id}`, group, agencies: [agency], custom: true }] : [];
    });
  return [...shared, ...own];
}
