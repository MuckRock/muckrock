import { Schema, type NodeSpec } from "prosemirror-model";
import { schema as base } from "prosemirror-markdown";

const baseNodes = base.spec.nodes;

const bulletList: NodeSpec = {
  ...baseNodes.get("bullet_list"),
  attrs: {
    tight: { default: true },
    // Kept so editing a list doesn't swap the author's marker
    bullet: { default: "-" },
    // No blank line between this list and the paragraph before it
    joined: { default: false },
  },
};

const orderedList: NodeSpec = {
  ...baseNodes.get("ordered_list"),
  attrs: {
    order: { default: 1 },
    tight: { default: true },
    delimiter: { default: "." },
    joined: { default: false },
  },
};

// Raw HTML is shown as its source and written back unchanged; the server
// renders it (sanitized), so editing must not lose it.
const htmlBlock: NodeSpec = {
  group: "block",
  atom: true,
  attrs: { html: {} },
  toDOM: (node) => ["pre", { class: "markdown-editor__html" }, node.attrs.html],
  parseDOM: [
    {
      tag: "pre.markdown-editor__html",
      priority: 60,
      getAttrs: (dom) => ({ html: (dom as HTMLElement).textContent }),
    },
  ],
};

const htmlInline: NodeSpec = {
  group: "inline",
  inline: true,
  atom: true,
  attrs: { html: {} },
  toDOM: (node) => ["code", { class: "markdown-editor__html" }, node.attrs.html],
  parseDOM: [
    {
      tag: "code.markdown-editor__html",
      priority: 60,
      getAttrs: (dom) => ({ html: (dom as HTMLElement).textContent }),
    },
  ],
};

/** The CommonMark document model, plus raw HTML kept as written. */
export const schema = new Schema({
  nodes: baseNodes
    .update("bullet_list", bulletList)
    .update("ordered_list", orderedList)
    .addToEnd("html_block", htmlBlock)
    .addToEnd("html_inline", htmlInline),
  marks: base.spec.marks,
});
