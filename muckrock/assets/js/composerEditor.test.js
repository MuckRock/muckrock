// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setUpComposerEditor } from "./composerEditor";

const toggle = () => document.querySelector(".composer-editor-toggle");
const editorShown = () => document.querySelector(".requested_docs .markdown-editor") !== null;

function renderComposer(attrs = "data-markdown-editor") {
  document.body.innerHTML = `
    <form>
      <fieldset class="requested_docs">
        <label for="id_requested_docs">Requested docs</label>
        <textarea id="id_requested_docs" name="requested_docs" ${attrs}>Please send:
- emails</textarea>
      </fieldset>
    </form>`;
}

const LANGUAGE = {
  tags: [],
  templates: [{ id: 1, jurisdiction: null, text: "Hello,\n\n{ requested docs }\n\nThanks" }],
  groups: [{ id: 20, name: "Federal", local: false, template: 1 }],
  agencies: [{ id: 3, name: "FBI", group: 20, template: 1, values: {}, no_proxy_values: null }],
};

beforeEach(() => {
  localStorage.clear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({ ok: true, json: async () => LANGUAGE })),
  );
});
afterEach(() => {
  if (editorShown()) toggle().click();
  vi.unstubAllGlobals();
});

describe("setUpComposerEditor", () => {
  it("leaves the textarea alone unless the server marked it", () => {
    renderComposer("");
    setUpComposerEditor([]);
    expect(toggle()).toBeNull();
  });

  it("shows the editor with list buttons", async () => {
    renderComposer();
    setUpComposerEditor([]);
    await vi.waitFor(() => expect(editorShown()).toBe(true));
    const labels = [...document.querySelectorAll(".requested_docs .markdown-toolbar button")].map((b) => b.getAttribute("aria-label"));
    expect(labels).toEqual(["Bulleted list", "Numbered list", "Undo", "Redo"]);
    expect(toggle().textContent).toBe("Switch to plain text");
  });

  it("previews the letter for the chosen agencies, and again when they change", async () => {
    renderComposer();
    const composer = setUpComposerEditor(["3"]);
    const letter = () => document.querySelector(".letter-preview__editor .ProseMirror");
    await vi.waitFor(() => expect(letter()).not.toBeNull());
    expect(document.querySelector("fieldset + .letter-preview-container")).not.toBeNull();
    expect(letter().textContent).toMatch(/^Hello,Please send:\s*- emailsThanks$/);
    expect(fetch).toHaveBeenLastCalledWith("/agency/template-language/?agencies=3", expect.anything());
    composer.setAgencies(["3", "4"]);
    expect(fetch).toHaveBeenLastCalledWith(
      "/agency/template-language/?agencies=3&agencies=4",
      expect.anything(),
    );
  });

  it("switches to the textarea and remembers the choice", async () => {
    renderComposer();
    setUpComposerEditor([]);
    await vi.waitFor(() => expect(editorShown()).toBe(true));
    toggle().click();
    expect(editorShown()).toBe(false);
    expect(document.querySelector("textarea").style.display).toBe("");
    expect(document.activeElement).toBe(document.querySelector("textarea"));

    renderComposer();
    setUpComposerEditor([]);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(editorShown()).toBe(false);
    expect(toggle().textContent).toBe("Switch to list formatting");
  });

  it("switches back to the editor", async () => {
    localStorage.setItem("composer-plain-text", "1");
    renderComposer();
    setUpComposerEditor([]);
    toggle().click();
    await vi.waitFor(() => expect(editorShown()).toBe(true));
    expect(localStorage.getItem("composer-plain-text")).toBeNull();
  });
});
