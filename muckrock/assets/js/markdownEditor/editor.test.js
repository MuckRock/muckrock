// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TextSelection } from "prosemirror-state";
import { flushSync } from "svelte";

import { mountMarkdownEditor } from "./editor";

let form;
let textarea;
let editor;

function setUp(value = "", attrs = "") {
  document.body.innerHTML = `
    <form>
      <label for="id_note">Note</label>
      <p id="help">Markdown is supported.</p>
      <textarea id="id_note" name="note" aria-describedby="help" ${attrs}></textarea>
    </form>`;
  form = document.querySelector("form");
  textarea = document.querySelector("textarea");
  textarea.value = value;
}

function mountEditor(options = { toolbar: ["bold", "italic", "link", "bulletList"] }) {
  editor = mountMarkdownEditor(textarea, options);
  flushSync();
  return editor;
}

function typeText(text) {
  const { view } = editor;
  view.dispatch(view.state.tr.insertText(text));
}

function selectAll() {
  const { view } = editor;
  view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, 1, view.state.doc.content.size - 1)));
  flushSync();
}

const content = () => document.querySelector(".markdown-editor__content");
const button = (label) => document.querySelector(`.markdown-toolbar [aria-label="${label}"]`);

beforeEach(() => setUp());
afterEach(() => {
  editor?.destroy();
  vi.unstubAllGlobals();
});

describe("mountMarkdownEditor", () => {
  it("hides the textarea and shows a labelled text box after it", () => {
    mountEditor();
    expect(textarea.style.display).toBe("none");
    expect(textarea.nextElementSibling.classList.contains("markdown-editor")).toBe(true);
    const box = content();
    expect(box.getAttribute("role")).toBe("textbox");
    expect(box.getAttribute("aria-multiline")).toBe("true");
    expect(document.getElementById(box.getAttribute("aria-labelledby")).textContent).toBe("Note");
    expect(box.getAttribute("aria-describedby")).toBe("help");
  });

  it("leaves the textarea's text alone until the content is edited", () => {
    setUp("* item one\n* item two\n\nSee [docs](https://example.com)");
    mountEditor();
    expect(textarea.value).toBe("* item one\n* item two\n\nSee [docs](https://example.com)");
    expect(content().querySelectorAll("li")).toHaveLength(2);
  });

  it("writes each edit to the textarea and fires an input event", () => {
    setUp("Hello");
    mountEditor();
    const onInput = vi.fn();
    form.addEventListener("input", onInput);
    editor.view.dispatch(editor.view.state.tr.insertText(" world", 6));
    expect(textarea.value).toBe("Hello world");
    expect(onInput).toHaveBeenCalledTimes(1);
  });

  it("bolds the selection from the toolbar and marks the button pressed", () => {
    setUp("Hello");
    mountEditor();
    selectAll();
    button("Bold").click();
    flushSync();
    expect(textarea.value).toBe("**Hello**");
    expect(button("Bold").getAttribute("aria-pressed")).toBe("true");
  });

  it("disables the link button until text is selected", () => {
    setUp("Hello");
    mountEditor();
    expect(button("Link").getAttribute("aria-disabled")).toBe("true");
    selectAll();
    expect(button("Link").getAttribute("aria-disabled")).toBe("false");
  });

  it("links the selection to the address entered", () => {
    setUp("Hello");
    mountEditor();
    vi.stubGlobal("prompt", vi.fn(() => "https://example.com"));
    selectAll();
    button("Link").click();
    expect(textarea.value).toBe("[Hello](https://example.com)");
  });

  it("turns a paragraph into a list from the toolbar", () => {
    setUp("one");
    mountEditor();
    button("Bulleted list").click();
    expect(textarea.value).toBe("- one");
  });

  it("moves between toolbar buttons with the arrow keys", () => {
    mountEditor();
    const buttons = document.querySelectorAll(".markdown-toolbar button");
    expect([...buttons].map((b) => b.tabIndex)).toEqual([0, -1, -1, -1]);
    buttons[0].dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    flushSync();
    expect(document.activeElement).toBe(buttons[3]);
    expect(buttons[3].tabIndex).toBe(0);
  });

  it("reads pasted Markdown as formatting", () => {
    mountEditor();
    editor.view.pasteText("- a\n- b");
    expect(content().querySelectorAll("li")).toHaveLength(2);
    expect(textarea.value).toBe("- a\n- b");
  });

  it("shows the field's validation message when the form is submitted empty", () => {
    setUp("", "required");
    mountEditor();
    form.requestSubmit();
    const error = document.querySelector(".markdown-editor__error");
    expect(error.hidden).toBe(false);
    expect(error.textContent).not.toBe("");
    expect(content().getAttribute("aria-invalid")).toBe("true");
    expect(content().getAttribute("aria-describedby")).toBe(`help ${error.id}`);

    typeText("Now filled in");
    expect(error.hidden).toBe(true);
    expect(content().hasAttribute("aria-invalid")).toBe(false);
  });

  it("shows the placeholder while empty", () => {
    setUp("", 'placeholder="Write a note"');
    mountEditor();
    expect(content().querySelector("[data-placeholder]").dataset.placeholder).toBe("Write a note");
    typeText("x");
    expect(content().querySelector("[data-placeholder]")).toBeNull();
  });

  it("replaces the content with setMarkdown", () => {
    mountEditor();
    editor.setMarkdown("New text\n\n- a");
    expect(textarea.value).toBe("New text\n\n- a");
    expect(content().querySelectorAll("li")).toHaveLength(1);
  });

  it("restores the textarea when destroyed", () => {
    setUp("Hello");
    mountEditor();
    typeText("Edited ");
    editor.destroy();
    editor = null;
    expect(textarea.style.display).toBe("");
    expect(document.querySelector(".markdown-editor")).toBeNull();
    expect(textarea.value).toBe("Edited Hello");
  });
});

describe("mountMarkdownEditor for plain text", () => {
  const plain = { profile: "plain", toolbar: ["bulletList", "orderedList", "undo", "redo"] };

  function press(key) {
    const { view } = editor;
    const event = new KeyboardEvent("keydown", { key, bubbles: true });
    view.someProp("handleKeyDown", (handler) => handler(view, event));
  }

  // Types as a person would, so input rules run
  function type(text) {
    const { view } = editor;
    for (const char of text) {
      const { from, to } = view.state.selection;
      const handled = view.someProp("handleTextInput", (handler) =>
        handler(view, from, to, char, () => view.state.tr.insertText(char, from, to)),
      );
      if (!handled) {
        view.dispatch(view.state.tr.insertText(char, from, to));
      }
    }
  }

  function textPos(text) {
    let found = null;
    editor.view.state.doc.descendants((node, pos) => {
      const index = node.isText ? node.text.indexOf(text) : -1;
      if (found === null && index !== -1) found = pos + index;
    });
    return found;
  }

  it("starts a new line on Enter and a new paragraph on a second Enter", () => {
    mountEditor(plain);
    type("Dear officer,");
    press("Enter");
    type("Please send");
    press("Enter");
    press("Enter");
    type("Thanks");
    expect(textarea.value).toBe("Dear officer,\nPlease send\n\nThanks");
  });

  it("starts a list right under the line above when typing a dash after a line break", () => {
    mountEditor(plain);
    type("Please send:");
    press("Enter");
    type("- emails");
    press("Enter");
    type("memos");
    expect(textarea.value).toBe("Please send:\n- emails\n- memos");
    expect(content().querySelectorAll("li")).toHaveLength(2);
  });

  it("makes only the selected lines into list items", () => {
    setUp("Please send:\nemails\nmemos\nThanks");
    mountEditor(plain);
    const { view } = editor;
    const selection = TextSelection.create(view.state.doc, textPos("mails"), textPos("mos"));
    view.dispatch(view.state.tr.setSelection(selection));
    button("Bulleted list").click();
    expect(textarea.value).toBe("Please send:\n- emails\n- memos\n\nThanks");
  });

  it("writes text exactly as typed, with no Markdown escaping", () => {
    mountEditor(plain);
    type("Records about *all* [x] items_here & <memos> # 1");
    expect(textarea.value).toBe("Records about *all* [x] items_here & <memos> # 1");
  });

  it("drops formatting from pasted HTML", () => {
    mountEditor(plain);
    editor.view.pasteHTML("<h1>Heading</h1><p><b>Bold</b> and <a href='https://example.com'>link</a></p>");
    expect(content().querySelector("strong, a, h1")).toBeNull();
    expect(textarea.value).toBe("Heading\n\nBold and link");
  });

  it("loads text another script sets with a change event", () => {
    setUp("Old text");
    mountEditor(plain);
    textarea.value = "Intro\n\n- one\n- two";
    textarea.dispatchEvent(new Event("change", { bubbles: true }));
    expect(content().querySelectorAll("li")).toHaveLength(2);
    expect(textarea.value).toBe("Intro\n\n- one\n- two");
  });
});
