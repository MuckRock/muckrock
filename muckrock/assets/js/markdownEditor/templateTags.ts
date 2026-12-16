import type MarkdownIt from "markdown-it";
import type { NodeSpec } from "prosemirror-model";

/** Placeholders the server replaces in request text; see TEMPLATE_TAGS in foia/models/templates.py */
export const TEMPLATE_TAG_NAMES = [
  "law name",
  "short name",
  "days",
  "agency name",
  "waiver",
  "name",
  "closing",
];

const TAG = new RegExp(`^\\{ (${TEMPLATE_TAG_NAMES.join("|")}) \\}`);

/** How a placeholder is written in request text. */
export const tagText = (name: string) => `{ ${name} }`;

/** A placeholder, which can't be edited, only removed whole. */
export const templateTag: NodeSpec = {
  group: "inline",
  inline: true,
  atom: true,
  attrs: { name: {} },
  toDOM: (node) => [
    "span",
    { class: "template-tag", "data-tag": node.attrs.name },
    tagText(node.attrs.name),
  ],
  parseDOM: [
    {
      tag: "span.template-tag",
      getAttrs: (dom) => {
        const name = (dom as HTMLElement).dataset.tag;
        return name && TEMPLATE_TAG_NAMES.includes(name) ? { name } : false;
      },
    },
  ],
};

/** A markdown-it rule that reads `{ law name }` and the like as `template_tag` tokens. */
export function templateTagRule(md: MarkdownIt): void {
  md.inline.ruler.push("template_tag", (state, silent) => {
    if (state.src.charCodeAt(state.pos) !== 0x7b /* { */) {
      return false;
    }
    const match = TAG.exec(state.src.slice(state.pos));
    if (!match) {
      return false;
    }
    if (!silent) {
      state.push("template_tag", "", 0).meta = { name: match[1] };
    }
    state.pos += match[0].length;
    return true;
  });
}
