import { TEMPLATE_TAG_NAMES, tagText } from "./markdownEditor/templateTags";

export type TagValues = Record<string, string>;

export interface LetterTemplate {
  id: number;
  /** The jurisdiction the template is for, or null for the standard template */
  jurisdiction: string | null;
  text: string;
}

export interface LetterAgency {
  id: number;
  name: string;
  /** The agency's state, or "Federal" */
  state: string;
  /** The template this agency gets, unless the requester edits it */
  template: number | null;
  /** Filled in as sent; the proxy filer's name is a stand-in */
  values: TagValues;
  /** The values that change when the requester files without a proxy, if any */
  no_proxy_values: TagValues | null;
}

/** The agency endpoint's answer: see agency.views.template_language */
export interface TemplateLanguage {
  tags: { name: string; description: string }[];
  /** The template the requester starts from when editing the template language */
  editable: number | null;
  templates: LetterTemplate[];
  agencies: LetterAgency[];
}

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

/** The agencies that share each template, in the order the agencies were chosen. */
export function templateGroups({ templates, agencies }: TemplateLanguage) {
  const groups = new Map<number, { template: LetterTemplate; agencies: LetterAgency[] }>();
  for (const agency of agencies) {
    const template = templates.find(({ id }) => id === agency.template);
    if (template) {
      if (!groups.has(template.id)) {
        groups.set(template.id, { template, agencies: [] });
      }
      groups.get(template.id)!.agencies.push(agency);
    }
  }
  return [...groups.values()];
}

export const templateLabel = ({ jurisdiction }: LetterTemplate) =>
  jurisdiction ? `${jurisdiction} template` : "Standard template";

/**
 * The whole letter to start editing from, with the requester's text in place,
 * or null without a template.
 */
export function editableText(language: TemplateLanguage, docs: string): string | null {
  const template = language.templates.find(({ id }) => id === language.editable);
  if (!template) {
    return null;
  }
  const marker = tagText(REQUESTED_DOCS);
  return template.text.includes(marker)
    ? template.text.split(marker).join(docs)
    : `${template.text}\n\n${docs}`;
}

/** A letter that one or more agencies in a state get, but for their names. */
export interface StateLetter {
  state: string;
  agencies: LetterAgency[];
  parts: LetterPart[];
  /** Is a volunteer filer sending it? */
  proxied: boolean;
}

/** Stands in for the agency's name in a letter that several agencies get */
export const EACH_AGENCY_NAME = "[each agency’s name]";

const isProxied = (agency: LetterAgency, noProxy: boolean) => !!agency.no_proxy_values && !noProxy;

/**
 * The letters the agencies get, one for each state and set of differences,
 * in the order the agencies were chosen. Agencies without a template are left out.
 *
 * An edited letter is the requester's text for every agency.
 */
export function stateLetters(
  language: TemplateLanguage,
  docs: string,
  { edited = false, noProxy = false } = {},
): StateLetter[] {
  const letters = new Map<string, StateLetter>();
  for (const agency of language.agencies) {
    const template = edited ? docs : language.templates.find(({ id }) => id === agency.template)?.text;
    if (template == null) {
      continue;
    }
    const proxied = isProxied(agency, noProxy);
    const values = proxied ? agency.values : { ...agency.values, ...agency.no_proxy_values };
    const shared = fillLetter(template, docs, { ...values, "agency name": EACH_AGENCY_NAME });
    const key = [agency.state, ...shared.map(({ text }) => text)].join("\u0000");
    const letter = letters.get(key);
    if (letter) {
      letter.agencies.push(agency);
      letter.parts = shared;
    } else {
      letters.set(key, {
        state: agency.state,
        agencies: [agency],
        parts: fillLetter(template, docs, values),
        proxied,
      });
    }
  }
  return [...letters.values()];
}
