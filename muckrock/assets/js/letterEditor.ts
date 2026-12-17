import type { NodeViewConstructor } from "prosemirror-view";

import { mountMarkdownEditor } from "./markdownEditor/editor";
import { parseMarkdown, serializeMarkdown } from "./markdownEditor/markdown";
import { tagText } from "./markdownEditor/templateTags";
import { fillLetter, type LetterPart, type TagValues } from "./letter";

const REQUESTED_DOCS = "requested docs";
const EMPTY_DOCS = "The documents you describe above go here.";

export interface LetterEditorParams {
  /** The letter, with its placeholders */
  text: string;
  /** The template the letter starts from */
  template: string;
  /** Placeholder values to show; the others are filled in for each agency */
  values: TagValues;
  docs: string;
  descriptions: TagValues;
  label: string;
  /** Read-only until the requester chooses to customize the letter */
  editable: boolean;
  /** Called with the letter as written, or null once it's back to the template */
  onchange(text: string | null): void;
}

const normalized = new Map<string, string>();

/** The text as the editor writes it, so a letter can be compared with its template. */
function normalize(text: string): string {
  if (!normalized.has(text)) {
    normalized.set(text, serializeMarkdown(parseMarkdown(text, "plain"), "plain"));
  }
  return normalized.get(text)!;
}

/** Draws a run of the request text, with the placeholders the server fills in it. */
function docsPart(part: LetterPart): Node {
  if (part.kind === "docs" || part.kind === "text") {
    return document.createTextNode(part.text);
  }
  const span = document.createElement("span");
  span.className = part.kind === "value" ? "letter-preview__value" : "template-tag";
  span.textContent = part.text;
  return span;
}

/** Draws placeholders as their values, and `{ requested docs }` as the request. */
export function letterTagView(values: TagValues, docs: string, descriptions: TagValues): NodeViewConstructor {
  return (node) => {
    const name: string = node.attrs.name;
    const dom = document.createElement("span");
    dom.dataset.tag = name;
    if (name === REQUESTED_DOCS) {
      dom.className = docs ? "letter-preview__docs" : "letter-preview__docs is-empty";
      dom.title = descriptions[name] ?? "";
      if (docs) {
        dom.append(...fillLetter(tagText(REQUESTED_DOCS), docs, values).map(docsPart));
      } else {
        dom.textContent = EMPTY_DOCS;
      }
    } else if (values[name] != null) {
      dom.className = "letter-preview__value";
      dom.textContent = values[name];
      dom.title = tagText(name);
    } else {
      dom.className = "template-tag";
      dom.textContent = tagText(name);
      dom.title = `Filled in for each agency. ${descriptions[name] ?? ""}`.trim();
    }
    return { dom, ignoreMutation: () => true };
  };
}

/**
 * A Svelte action that shows a letter in its own editor, with the values
 * filled in on screen and the placeholders kept in its text.
 */
export function letterEditor(node: HTMLElement, initial: LetterEditorParams) {
  let params = initial;
  const textarea = document.createElement("textarea");
  textarea.value = params.text;
  textarea.setAttribute("aria-label", params.label);
  node.append(textarea);
  textarea.addEventListener("input", () =>
    params.onchange(textarea.value === normalize(params.template) ? null : textarea.value),
  );
  // Mounted once with its toolbar: a component mounted during an update is torn down by the next one
  const editor = mountMarkdownEditor(textarea, {
    profile: "plain",
    toolbar: ["bulletList", "orderedList", "undo", "redo"],
  });

  function show() {
    node.classList.toggle("is-read-only", !params.editable);
    editor.view.dom.setAttribute("aria-readonly", String(!params.editable));
    editor.view.setProps({
      editable: () => params.editable,
      nodeViews: { template_tag: letterTagView(params.values, params.docs, params.descriptions) },
    });
  }
  show();

  return {
    update(next: LetterEditorParams) {
      const unlocked = next.editable && !params.editable;
      params = next;
      // Reloading would drop the undo history, so only a letter changed elsewhere is
      if (normalize(next.text) !== normalize(editor.getMarkdown())) {
        editor.setMarkdown(next.text);
      }
      show();
      if (unlocked) {
        editor.focus();
      }
    },
    destroy() {
      editor.destroy();
      textarea.remove();
    },
  };
}
