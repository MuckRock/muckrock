import type { MarkType, NodeType } from "prosemirror-model";
import type { Command, EditorState } from "prosemirror-state";
import { toggleMark } from "prosemirror-commands";
import { redo, undo } from "prosemirror-history";
import { liftListItem, wrapInList } from "prosemirror-schema-list";

import { schema } from "./schema";

/** A button in the editor's toolbar. */
export interface ToolbarItem {
  name: ToolbarItemName;
  label: string;
  /** ProseMirror key name, such as `Mod-b` */
  key?: string;
  /** Whether the button shows a pressed state */
  toggle: boolean;
  run: Command;
  isActive?: (state: EditorState) => boolean;
}

export type ToolbarItemName =
  | "bold"
  | "italic"
  | "link"
  | "bulletList"
  | "orderedList"
  | "undo"
  | "redo";

/** The state of each toolbar button, keyed by item name. */
export type ToolbarState = Record<string, { active: boolean; enabled: boolean }>;

const isMac = typeof navigator !== "undefined" && /Mac|iP(hone|[oa]d)/.test(navigator.platform);

/** A key name as people read it: `Mod-Shift-z` is `Ctrl+Shift+Z`, or `⌘⇧Z` on a Mac. */
export function shortcutLabel(key: string): string {
  const parts = key.split("-");
  const last = parts.pop()!.toUpperCase();
  const mods = parts.map((mod) => {
    if (mod === "Mod") return isMac ? "⌘" : "Ctrl";
    if (mod === "Shift") return isMac ? "⇧" : "Shift";
    if (mod === "Alt") return isMac ? "⌥" : "Alt";
    return mod;
  });
  return isMac ? [...mods, last].join("") : [...mods, last].join("+");
}

/** The `aria-keyshortcuts` value for a key name. */
export function ariaShortcut(key: string): string {
  return key
    .split("-")
    .map((part) => (part === "Mod" ? (isMac ? "Meta" : "Control") : part))
    .map((part, i, all) => (i === all.length - 1 ? part.toUpperCase() : part))
    .join("+");
}

function markActive(state: EditorState, type: MarkType): boolean {
  const { from, $from, to, empty } = state.selection;
  if (empty) {
    return !!type.isInSet(state.storedMarks || $from.marks());
  }
  return state.doc.rangeHasMark(from, to, type);
}

/** The list type the selection is directly inside, if any. */
function currentList(state: EditorState): { type: NodeType; pos: number } | null {
  const { $from } = state.selection;
  for (let depth = $from.depth; depth > 0; depth--) {
    const node = $from.node(depth);
    if (node.type === schema.nodes.bullet_list || node.type === schema.nodes.ordered_list) {
      return { type: node.type, pos: $from.before(depth) };
    }
  }
  return null;
}

/** Turn the selected paragraphs into a list, switch the list's type, or lift them out of it. */
export function toggleList(type: NodeType): Command {
  return (state, dispatch) => {
    const list = currentList(state);
    if (!list) {
      return wrapInList(type)(state, dispatch);
    }
    if (list.type === type) {
      return liftListItem(schema.nodes.list_item)(state, dispatch);
    }
    if (dispatch) {
      dispatch(state.tr.setNodeMarkup(list.pos, type));
    }
    return true;
  };
}

/** Link the selection to an address the user enters, or unlink it. */
export const toggleLink: Command = (state, dispatch) => {
  const type = schema.marks.link;
  if (markActive(state, type)) {
    return toggleMark(type)(state, dispatch);
  }
  if (state.selection.empty) {
    return false;
  }
  if (dispatch) {
    const href = window.prompt("Link address")?.trim();
    if (!href) {
      return true;
    }
    return toggleMark(type, { href })(state, dispatch);
  }
  return true;
};

const ITEMS: Record<ToolbarItemName, ToolbarItem> = {
  bold: {
    name: "bold",
    label: "Bold",
    key: "Mod-b",
    toggle: true,
    run: toggleMark(schema.marks.strong),
    isActive: (state) => markActive(state, schema.marks.strong),
  },
  italic: {
    name: "italic",
    label: "Italic",
    key: "Mod-i",
    toggle: true,
    run: toggleMark(schema.marks.em),
    isActive: (state) => markActive(state, schema.marks.em),
  },
  link: {
    name: "link",
    label: "Link",
    key: "Mod-k",
    toggle: true,
    run: toggleLink,
    isActive: (state) => markActive(state, schema.marks.link),
  },
  bulletList: {
    name: "bulletList",
    label: "Bulleted list",
    key: "Mod-Shift-8",
    toggle: true,
    run: toggleList(schema.nodes.bullet_list),
    isActive: (state) => currentList(state)?.type === schema.nodes.bullet_list,
  },
  orderedList: {
    name: "orderedList",
    label: "Numbered list",
    key: "Mod-Shift-7",
    toggle: true,
    run: toggleList(schema.nodes.ordered_list),
    isActive: (state) => currentList(state)?.type === schema.nodes.ordered_list,
  },
  undo: { name: "undo", label: "Undo", key: "Mod-z", toggle: false, run: undo },
  redo: { name: "redo", label: "Redo", key: "Mod-Shift-z", toggle: false, run: redo },
};

/** The toolbar items with these names, in order. */
export function toolbarItems(names: ToolbarItemName[]): ToolbarItem[] {
  return names.map((name) => ITEMS[name]);
}

/** Which buttons are pressed and which would do anything in this state. */
export function toolbarState(items: ToolbarItem[], state: EditorState): ToolbarState {
  return Object.fromEntries(
    items.map((item) => [
      item.name,
      { active: item.isActive?.(state) ?? false, enabled: item.run(state) },
    ]),
  );
}
