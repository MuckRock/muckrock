// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { setUpComposerEditor } from "./composerEditor";

const toggle = () => document.querySelector(".composer-editor-toggle");
const editorShown = () => document.querySelector(".markdown-editor") !== null;

function renderComposer(attrs = "data-markdown-editor") {
  document.body.innerHTML = `
    <fieldset class="requested_docs">
      <label for="id_requested_docs">Requested docs</label>
      <textarea id="id_requested_docs" name="requested_docs" ${attrs}>Please send:
- emails</textarea>
    </fieldset>`;
}

beforeEach(() => localStorage.clear());
afterEach(() => {
  if (editorShown()) toggle().click();
});

describe("setUpComposerEditor", () => {
  it("leaves the textarea alone unless the server marked it", () => {
    renderComposer("");
    setUpComposerEditor();
    expect(toggle()).toBeNull();
  });

  it("shows the editor with list buttons", async () => {
    renderComposer();
    setUpComposerEditor();
    await vi.waitFor(() => expect(editorShown()).toBe(true));
    const labels = [...document.querySelectorAll(".markdown-toolbar button")].map((b) => b.getAttribute("aria-label"));
    expect(labels).toEqual(["Bulleted list", "Numbered list", "Undo", "Redo"]);
    expect(toggle().textContent).toBe("Switch to plain text");
  });

  it("switches to the textarea and remembers the choice", async () => {
    renderComposer();
    setUpComposerEditor();
    await vi.waitFor(() => expect(editorShown()).toBe(true));
    toggle().click();
    expect(editorShown()).toBe(false);
    expect(document.querySelector("textarea").style.display).toBe("");
    expect(document.activeElement).toBe(document.querySelector("textarea"));

    renderComposer();
    setUpComposerEditor();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(editorShown()).toBe(false);
    expect(toggle().textContent).toBe("Switch to list formatting");
  });

  it("switches back to the editor", async () => {
    localStorage.setItem("composer-plain-text", "1");
    renderComposer();
    setUpComposerEditor();
    toggle().click();
    await vi.waitFor(() => expect(editorShown()).toBe(true));
    expect(localStorage.getItem("composer-plain-text")).toBeNull();
  });
});
