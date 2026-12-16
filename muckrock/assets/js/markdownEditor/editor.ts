import "prosemirror-view/style/prosemirror.css";

import { mount, unmount } from "svelte";
import type { NodeType } from "prosemirror-model";
import { Slice } from "prosemirror-model";
import { EditorState, Plugin, type Command } from "prosemirror-state";
import { Decoration, DecorationSet, EditorView } from "prosemirror-view";
import { baseKeymap, chainCommands, exitCode, toggleMark } from "prosemirror-commands";
import { history, redo, undo } from "prosemirror-history";
import {
  InputRule,
  inputRules,
  textblockTypeInputRule,
  wrappingInputRule,
} from "prosemirror-inputrules";
import { keymap } from "prosemirror-keymap";
import { liftListItem, sinkListItem, splitListItem } from "prosemirror-schema-list";

import MarkdownToolbar from "../../components/MarkdownToolbar.svelte";
import { toggleLink, toggleList, toolbarItems, toolbarState, type ToolbarItemName } from "./commands";
import { parseMarkdown, serializeMarkdown, type MarkdownProfile } from "./markdown";
import { schema } from "./schema";

export interface MarkdownEditorOptions {
  profile?: MarkdownProfile;
  /** Toolbar buttons, in order; none hides the toolbar */
  toolbar?: ToolbarItemName[];
}

export interface MarkdownEditor {
  view: EditorView;
  /** The field's text, as it will be submitted. */
  getMarkdown(): string;
  /** Replace the editor's content and the field's text. */
  setMarkdown(text: string): void;
  focus(): void;
  /** Remove the editor and show the textarea again. */
  destroy(): void;
}

const { nodes } = schema;

let uid = 0;

const insertHardBreak: Command = chainCommands(exitCode, (state, dispatch) => {
  dispatch?.(state.tr.replaceSelectionWith(nodes.hard_break.create()).scrollIntoView());
  return true;
});

function listRules(): InputRule[] {
  return [
    wrappingInputRule(/^\s*([-+*])\s$/, nodes.bullet_list, (match) => ({ bullet: match[1] })),
    wrappingInputRule(
      /^(\d+)([.)])\s$/,
      nodes.ordered_list,
      (match) => ({ order: Number(match[1]), delimiter: match[2] }),
      (match, node) => node.childCount + node.attrs.order === Number(match[1]),
    ),
  ];
}

function markdownRules(): InputRule[] {
  return [
    ...listRules(),
    wrappingInputRule(/^\s*>\s$/, nodes.blockquote),
    textblockTypeInputRule(/^(#{1,6})\s$/, nodes.heading, (match) => ({ level: match[1].length })),
    textblockTypeInputRule(/^```$/, nodes.code_block),
  ];
}

function buildKeymap(profile: MarkdownProfile) {
  const listItem: NodeType = nodes.list_item;
  const keys: Record<string, Command> = {
    "Mod-z": undo,
    "Mod-y": redo,
    "Shift-Mod-z": redo,
    "Shift-Enter": insertHardBreak,
    Enter: splitListItem(listItem),
    "Mod-[": liftListItem(listItem),
    "Mod-]": sinkListItem(listItem),
    "Shift-Mod-8": toggleList(nodes.bullet_list),
    "Shift-Mod-7": toggleList(nodes.ordered_list),
  };
  if (profile === "markdown") {
    keys["Mod-b"] = toggleMark(schema.marks.strong);
    keys["Mod-i"] = toggleMark(schema.marks.em);
    keys["Mod-k"] = toggleLink;
  }
  return keymap(keys);
}

/** Shows the placeholder while the document is a single empty paragraph. */
function placeholderPlugin(text: string): Plugin {
  return new Plugin({
    props: {
      decorations(state) {
        const { doc } = state;
        const only = doc.childCount === 1 ? doc.firstChild : null;
        if (!only || !only.isTextblock || only.content.size > 0) {
          return null;
        }
        return DecorationSet.create(doc, [
          Decoration.node(0, only.nodeSize, {
            class: "markdown-editor__placeholder",
            "data-placeholder": text,
          }),
        ]);
      },
    },
  });
}

/** The element naming the textarea, given an id so the editor can reference it. */
function labelFor(textarea: HTMLTextAreaElement): HTMLLabelElement | null {
  const label =
    textarea.labels?.[0] ??
    (textarea.id ? document.querySelector<HTMLLabelElement>(`label[for="${textarea.id}"]`) : null);
  if (label && !label.id) {
    label.id = `${textarea.id || `markdown-editor-${uid}`}-label`;
  }
  return label;
}

/**
 * Replace a textarea with a Markdown editor that keeps the textarea's value in sync.
 *
 * The textarea stays in the form and is what gets submitted. Its value is
 * rewritten only once the content is edited, and each edit fires an `input`
 * event on it.
 */
export function mountMarkdownEditor(
  textarea: HTMLTextAreaElement,
  { profile = "markdown", toolbar = [] }: MarkdownEditorOptions = {},
): MarkdownEditor {
  const id = `markdown-editor-${++uid}`;
  const label = labelFor(textarea);
  const placeholder = textarea.placeholder;
  const describedBy = textarea.getAttribute("aria-describedby");
  const labelledBy = textarea.getAttribute("aria-labelledby") ?? label?.id;
  const ariaLabel = textarea.getAttribute("aria-label") ?? placeholder;
  const fieldName = (label?.textContent ?? ariaLabel ?? "").trim();
  const errorId = `${id}-error`;
  let invalid = false;

  const wrapper = document.createElement("div");
  wrapper.className = "markdown-editor";
  const content = document.createElement("div");
  const error = document.createElement("p");
  error.id = errorId;
  error.className = "markdown-editor__error";
  error.setAttribute("aria-live", "polite");
  error.hidden = true;

  const items = toolbarItems(toolbar);
  let toolbarComponent: ReturnType<typeof mount> | null = null;
  if (items.length) {
    const toolbarTarget = document.createElement("div");
    wrapper.append(toolbarTarget);
    toolbarComponent = mount(MarkdownToolbar, {
      target: toolbarTarget,
      props: {
        items,
        label: fieldName ? `${fieldName} formatting` : "Formatting",
        controls: `${id}-content`,
        onCommand: (name: ToolbarItemName) => {
          const item = items.find((candidate) => candidate.name === name);
          item?.run(view.state, view.dispatch, view);
          view.focus();
        },
      },
    });
  }
  wrapper.append(content, error);

  const toolbarPlugin = new Plugin({
    view: (editorView) => {
      const update = (updated: EditorView) =>
        toolbarComponent?.setState(toolbarState(items, updated.state));
      update(editorView);
      return { update };
    },
  });

  function setInvalid(message: string) {
    invalid = !!message;
    error.textContent = message;
    error.hidden = !invalid;
    wrapper.classList.toggle("is-invalid", invalid);
    view.setProps({});
  }

  function createState(text: string) {
    return EditorState.create({
      doc: parseMarkdown(text, profile),
      plugins: [
        inputRules({ rules: profile === "markdown" ? markdownRules() : listRules() }),
        buildKeymap(profile),
        keymap(baseKeymap),
        history(),
        ...(placeholder ? [placeholderPlugin(placeholder)] : []),
        toolbarPlugin,
      ],
    });
  }

  const view: EditorView = new EditorView(content, {
    state: createState(textarea.value),
    attributes: () => {
      const attrs: Record<string, string> = {
        id: `${id}-content`,
        class: "markdown-editor__content",
        role: "textbox",
        "aria-multiline": "true",
      };
      if (labelledBy) attrs["aria-labelledby"] = labelledBy;
      else if (ariaLabel) attrs["aria-label"] = ariaLabel;
      if (placeholder) attrs["aria-placeholder"] = placeholder;
      if (textarea.required) attrs["aria-required"] = "true";
      const described = [describedBy, invalid ? errorId : null].filter(Boolean).join(" ");
      if (described) attrs["aria-describedby"] = described;
      if (invalid) attrs["aria-invalid"] = "true";
      return attrs;
    },
    clipboardTextParser: (text) => Slice.maxOpen(parseMarkdown(text, profile).content),
    clipboardTextSerializer: (slice) =>
      serializeMarkdown(nodes.doc.create(null, slice.content), profile),
    dispatchTransaction(tr) {
      view.updateState(view.state.apply(tr));
      if (tr.docChanged) {
        textarea.value = serializeMarkdown(view.state.doc, profile);
        textarea.dispatchEvent(new Event("input", { bubbles: true }));
        if (invalid && textarea.checkValidity()) {
          setInvalid("");
        }
      }
    },
  });

  // A hidden field can't show the browser's message or take focus.
  const onInvalid = (event: Event) => {
    event.preventDefault();
    setInvalid(textarea.validationMessage);
    view.focus();
  };
  const onLabelClick = () => view.focus();
  textarea.addEventListener("invalid", onInvalid);
  label?.addEventListener("click", onLabelClick);

  const display = textarea.style.display;
  textarea.style.display = "none";
  textarea.after(wrapper);

  return {
    view,
    getMarkdown: () => textarea.value,
    setMarkdown(text: string) {
      view.updateState(createState(text));
      textarea.value = text;
    },
    focus: () => view.focus(),
    destroy() {
      const hadFocus = view.hasFocus();
      textarea.removeEventListener("invalid", onInvalid);
      label?.removeEventListener("click", onLabelClick);
      view.destroy();
      if (toolbarComponent) {
        unmount(toolbarComponent);
      }
      wrapper.remove();
      textarea.style.display = display;
      if (hadFocus) {
        textarea.focus();
      }
    },
  };
}
