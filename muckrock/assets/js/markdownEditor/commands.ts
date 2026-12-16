import type { MarkType, Node, NodeType } from "prosemirror-model";
import { TextSelection, type Command, type EditorState, type Transaction } from "prosemirror-state";
import { toggleMark } from "prosemirror-commands";
import { redo, undo } from "prosemirror-history";
import { liftListItem, wrapInList } from "prosemirror-schema-list";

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

const isList = (node: Node) =>
  node.type.name === "bullet_list" || node.type.name === "ordered_list";

/** The list the selection is directly inside, if any. */
function currentList(state: EditorState): { node: Node; pos: number } | null {
  const { $from } = state.selection;
  for (let depth = $from.depth; depth > 0; depth--) {
    if (isList($from.node(depth))) {
      return { node: $from.node(depth), pos: $from.before(depth) };
    }
  }
  return null;
}

/** Where each line of a paragraph starts and ends, as offsets into it. */
function lineRanges(paragraph: Node): [number, number][] {
  const lines: [number, number][] = [];
  let start = 0;
  paragraph.forEach((child, offset) => {
    if (child.type.name === "hard_break") {
      lines.push([start, offset]);
      start = offset + 1;
    }
  });
  lines.push([start, paragraph.content.size]);
  return lines;
}

/**
 * Make the selected lines of a paragraph into list items, leaving the other
 * lines as paragraphs before and after the list.
 */
function linesToList(state: EditorState, type: NodeType): Transaction | null {
  const { $from, $to } = state.selection;
  const paragraph = $from.parent;
  if (!$from.sameParent($to) || paragraph.type.name !== "paragraph") {
    return null;
  }
  const lines = lineRanges(paragraph);
  if (lines.length === 1) {
    return null;
  }
  const { nodes } = state.schema;
  const lineAt = (offset: number) => lines.findIndex(([a, b]) => offset >= a && offset <= b);
  const first = lineAt($from.parentOffset);
  const last = lineAt($to.parentOffset);
  const selected = lines.slice(first, last + 1);
  const items = selected.map(([a, b]) =>
    nodes.list_item.create(null, nodes.paragraph.create(null, paragraph.content.cut(a, b))),
  );
  const before =
    first > 0 ? nodes.paragraph.create(null, paragraph.content.cut(0, lines[first - 1][1])) : null;
  const after =
    last < lines.length - 1 ? nodes.paragraph.create(null, paragraph.content.cut(lines[last + 1][0])) : null;
  const list = type.create({ ...type.defaultAttrs, joined: !!before }, items);
  const blocks = [before, list, after].filter((node): node is Node => node !== null);

  const listStart = $from.before() + (before?.nodeSize ?? 0);
  // Item `index` starts after the list's opening token; its text after the item's and paragraph's
  const posIn = (index: number, offset: number) =>
    listStart + 1 + items.slice(0, index).reduce((sum, item) => sum + item.nodeSize, 0) + 2 + offset;
  const tr = state.tr.replaceWith($from.before(), $from.after(), blocks);
  return tr.setSelection(
    TextSelection.create(
      tr.doc,
      posIn(0, $from.parentOffset - selected[0][0]),
      posIn(selected.length - 1, $to.parentOffset - selected[selected.length - 1][0]),
    ),
  );
}

/** Turn the selected lines into a list, switch the list's type, or lift them out of it. */
export function toggleList(listName: "bullet_list" | "ordered_list"): Command {
  return (state, dispatch) => {
    const type: NodeType = state.schema.nodes[listName];
    const list = currentList(state);
    if (list?.node.type === type) {
      return liftListItem(state.schema.nodes.list_item)(state, dispatch);
    }
    if (list) {
      dispatch?.(state.tr.setNodeMarkup(list.pos, type, { ...type.defaultAttrs, joined: list.node.attrs.joined }));
      return true;
    }
    const tr = linesToList(state, type);
    if (!tr) {
      return wrapInList(type)(state, dispatch);
    }
    dispatch?.(tr.scrollIntoView());
    return true;
  };
}

/** Link the selection to an address the user enters, or unlink it. */
export const toggleLink: Command = (state, dispatch) => {
  const type = state.schema.marks.link;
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

function toggleMarkNamed(name: string): Command {
  return (state, dispatch) => toggleMark(state.schema.marks[name])(state, dispatch);
}

const ITEMS: Record<ToolbarItemName, ToolbarItem> = {
  bold: {
    name: "bold",
    label: "Bold",
    key: "Mod-b",
    toggle: true,
    run: toggleMarkNamed("strong"),
    isActive: (state) => markActive(state, state.schema.marks.strong),
  },
  italic: {
    name: "italic",
    label: "Italic",
    key: "Mod-i",
    toggle: true,
    run: toggleMarkNamed("em"),
    isActive: (state) => markActive(state, state.schema.marks.em),
  },
  link: {
    name: "link",
    label: "Link",
    key: "Mod-k",
    toggle: true,
    run: toggleLink,
    isActive: (state) => markActive(state, state.schema.marks.link),
  },
  bulletList: {
    name: "bulletList",
    label: "Bulleted list",
    key: "Mod-Shift-8",
    toggle: true,
    run: toggleList("bullet_list"),
    isActive: (state) => currentList(state)?.node.type.name === "bullet_list",
  },
  orderedList: {
    name: "orderedList",
    label: "Numbered list",
    key: "Mod-Shift-7",
    toggle: true,
    run: toggleList("ordered_list"),
    isActive: (state) => currentList(state)?.node.type.name === "ordered_list",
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
