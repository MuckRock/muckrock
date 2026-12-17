import type { NodeViewConstructor } from "prosemirror-view";

import { mountMarkdownEditor, type MarkdownEditor } from "./markdownEditor/editor";
import { tagText } from "./markdownEditor/templateTags";
import type { TagValues } from "./letter";

const REQUESTED_DOCS = "requested docs";
const EMPTY_DOCS = "The documents you describe above go here.";

export interface LetterEditorParams {
  /** The letter, with its placeholders */
  text: string;
  /** Read-only until the requester chooses to write their own letter */
  editable: boolean;
  /** Placeholder values to show; the others are filled in for each agency */
  values: TagValues;
  docs: string;
  descriptions: TagValues;
  label: string;
  onchange(text: string): void;
}

/** Draws placeholders as their values, and `{ requested docs }` as the request. */
export function letterTagView(values: TagValues, docs: string, descriptions: TagValues): NodeViewConstructor {
  return (node) => {
    const name: string = node.attrs.name;
    const dom = document.createElement("span");
    dom.dataset.tag = name;
    if (name === REQUESTED_DOCS) {
      dom.className = docs ? "letter-preview__docs" : "letter-preview__docs is-empty";
      dom.textContent = docs || EMPTY_DOCS;
      dom.title = descriptions[name] ?? "";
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
  let editor: MarkdownEditor;
  const textarea = document.createElement("textarea");
  node.append(textarea);
  textarea.addEventListener("input", () => params.onchange(textarea.value));

  function show() {
    editor.view.setProps({
      editable: () => params.editable,
      nodeViews: { template_tag: letterTagView(params.values, params.docs, params.descriptions) },
    });
  }

  function mount() {
    textarea.value = params.text;
    textarea.setAttribute("aria-label", params.label);
    // Only a letter the requester is writing gets the toolbar
    editor = mountMarkdownEditor(textarea, {
      profile: "plain",
      toolbar: params.editable ? ["bulletList", "orderedList", "undo", "redo"] : [],
    });
    editor.view.dom.setAttribute("aria-readonly", String(!params.editable));
    show();
  }

  mount();

  return {
    update(next: LetterEditorParams) {
      const unlocked = next.editable !== params.editable;
      params = next;
      if (unlocked) {
        editor.destroy();
        mount();
        if (next.editable) {
          editor.focus();
        }
      } else if (next.text !== editor.getMarkdown()) {
        editor.setMarkdown(next.text);
      }
      show();
    },
    destroy() {
      editor.destroy();
      textarea.remove();
    },
  };
}
