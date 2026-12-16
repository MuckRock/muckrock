import { Fragment, type Node } from "prosemirror-model";
import { Plugin, PluginKey, type EditorState, type Transaction } from "prosemirror-state";
import { Decoration, DecorationSet, type NodeViewConstructor } from "prosemirror-view";

import { parseMarkdown, serializeMarkdown } from "./markdown";
import { plainSchema } from "./schema";
import { tagText } from "./templateTags";

/** The template language before and after the requester's own text. */
export interface RequestTemplate {
  intro: Fragment;
  outro: Fragment;
}

/** Placeholder values for one agency, by tag name */
export type TagValues = Record<string, string>;

const blocks = (text: string) => (text ? parseMarkdown(text, "plain").content : Fragment.empty);

export function parseTemplate(intro: string, outro: string): RequestTemplate {
  return { intro: blocks(intro), outro: blocks(outro) };
}

/** The whole request: the template with the requester's text in its place. */
export function requestDoc(template: RequestTemplate, docs: Fragment): Node {
  const middle = docs.size ? docs : Fragment.from(plainSchema.nodes.paragraph.create());
  return plainSchema.topNodeType.create(null, template.intro.append(middle).append(template.outro));
}

/** Where the requester's text starts and ends, if the template around it is unchanged. */
export function requestedDocsRange(
  doc: Node,
  template: RequestTemplate,
): { from: number; to: number; start: number; end: number } | null {
  const { intro, outro } = template;
  const end = doc.childCount - outro.childCount;
  if (end < intro.childCount) {
    return null;
  }
  for (let i = 0; i < intro.childCount; i++) {
    if (!doc.child(i).eq(intro.child(i))) return null;
  }
  for (let i = 0; i < outro.childCount; i++) {
    if (!doc.child(end + i).eq(outro.child(i))) return null;
  }
  let from = 0;
  for (let i = 0; i < intro.childCount; i++) from += doc.child(i).nodeSize;
  let to = from;
  for (let i = intro.childCount; i < end; i++) to += doc.child(i).nodeSize;
  return { from, to, start: intro.childCount, end };
}

/**
 * The requester's own text, or null if they changed the template language.
 *
 * Placeholders in their text count as a change: the server only fills them
 * in when the whole request is sent as written.
 */
export function requestedDocs(doc: Node, template: RequestTemplate): Fragment | null {
  const range = requestedDocsRange(doc, template);
  if (!range) {
    return null;
  }
  const docs = doc.content.cut(range.from, range.to);
  let hasTag = false;
  docs.descendants((node) => {
    hasTag ||= node.type.name === "template_tag";
  });
  return hasTag ? null : docs;
}

export const serializeBlocks = (content: Fragment) =>
  serializeMarkdown(plainSchema.topNodeType.create(null, content), "plain");

function placeholderWidget(text: string) {
  return () => {
    const span = document.createElement("span");
    span.className = "request-template__placeholder";
    span.setAttribute("aria-hidden", "true");
    span.textContent = text;
    return span;
  };
}

interface TemplateState {
  template: RequestTemplate | null;
}

export const requestTemplateKey = new PluginKey<TemplateState>("requestTemplate");

/** The template the document was built from, if any. */
export const templateOf = (state: EditorState) =>
  requestTemplateKey.getState(state)?.template ?? null;

/** Record the template a document is now built from. */
export const withTemplate = (tr: Transaction, template: RequestTemplate | null) =>
  tr.setMeta(requestTemplateKey, { template });

/**
 * Tracks the template around the requester's text, marks the unchanged
 * template language, and shows the placeholder where their text goes.
 */
export function requestTemplatePlugin(initial: () => RequestTemplate | null, placeholder: string) {
  return new Plugin<TemplateState>({
    key: requestTemplateKey,
    state: {
      init: () => ({ template: initial() }),
      apply: (tr, value) => tr.getMeta(requestTemplateKey) ?? value,
    },
    props: {
      decorations(state) {
        const template = templateOf(state);
        const range = template && requestedDocsRange(state.doc, template);
        if (!range) {
          return null;
        }
        const decorations: Decoration[] = [];
        state.doc.forEach((node, pos, index) => {
          const own = index >= range.start && index < range.end;
          if (!own) {
            decorations.push(
              Decoration.node(pos, pos + node.nodeSize, { class: "request-template__language" }),
            );
          } else if (range.end - range.start === 1 && node.isTextblock && !node.content.size) {
            // A widget rather than a CSS placeholder, so it pushes the next paragraph down
            decorations.push(
              Decoration.widget(pos + 1, placeholderWidget(placeholder), { side: 1, key: "placeholder" }),
            );
          }
        });
        return DecorationSet.create(state.doc, decorations);
      },
    },
  });
}

/** Draws placeholders, as their tag or as the given values. */
export function templateTagView(values: TagValues | null, descriptions: TagValues): NodeViewConstructor {
  return (node) => {
    const name = node.attrs.name;
    const value = values?.[name];
    const dom = document.createElement("span");
    dom.className = value == null ? "template-tag" : "template-tag is-preview";
    dom.dataset.tag = name;
    dom.textContent = value ?? tagText(name);
    const description = descriptions[name];
    if (description) {
      dom.title = value == null ? description : `${tagText(name)}: ${description}`;
    }
    return { dom, ignoreMutation: () => true };
  };
}
