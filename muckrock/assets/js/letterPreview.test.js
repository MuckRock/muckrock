// @vitest-environment happy-dom
import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mountLetterPreview } from "./letterPreview";

const STANDARD = { id: 1, jurisdiction: null, text: "Dear { agency name }:\n\n{ requested docs }\n\n{ closing }" };
const MASSACHUSETTS = { id: 2, jurisdiction: "Massachusetts", text: "Under the { law name }:\n\n{ requested docs }\n\n{ closing }" };

const agency = (id, name, state, template, values = {}, noProxyValues = null) => ({
  id,
  name,
  state,
  template,
  values: { "agency name": name, "law name": "Public Records Law", closing: "Thanks, Jo", ...values },
  no_proxy_values: noProxyValues,
});

const LANGUAGE = {
  tags: [{ name: "agency name", description: "The agency's name" }],
  templates: [STANDARD, MASSACHUSETTS],
  states: [
    { id: 20, name: "Federal", template: 1 },
    { id: 10, name: "Massachusetts", template: 2 },
  ],
  agencies: [
    agency(7, "FBI", 20, 1),
    agency(8, "Boston Police", 10, 2),
    agency(9, "State Police", 10, 2, { closing: "Filed by a filer" }, { closing: "Thanks, Jo" }),
  ],
};

let preview;
let language;

function renderComposer({ letters = "", edited = false } = {}) {
  document.body.innerHTML = `
    <form class="create-request">
      <fieldset class="requested_docs">
        <textarea id="id_requested_docs" name="requested_docs">Emails</textarea>
      </fieldset>
      <input type="hidden" name="letters" id="id_letters" value='${letters}'>
      <input type="checkbox" id="id_no_proxy" name="no_proxy">
      <input type="checkbox" id="id_edited_boilerplate" name="edited_boilerplate" ${edited ? "checked" : ""}>
    </form>`;
  return document.querySelector("textarea");
}

async function mountPreview(options) {
  const textarea = renderComposer(options);
  preview = mountLetterPreview(textarea, ["7", "8", "9"], textarea.closest("fieldset"));
  await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
  await vi.waitFor(() => expect(document.querySelector(".letter-preview").textContent).not.toContain("Loading"));
  return textarea;
}

const element = (name) => document.querySelector(`.letter-preview__${name}`);
const tabs = () => [...document.querySelectorAll('[role="tab"]')];
const editor = () => document.querySelector(".letter-preview__editor .ProseMirror");
const lettersField = () => JSON.parse(document.querySelector("#id_letters").value || "{}");

function click(target) {
  target.click();
  flushSync();
}

beforeEach(() => {
  language = LANGUAGE;
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ({ ok: true, json: async () => language })),
  );
});
afterEach(() => {
  preview?.destroy();
  preview = null;
  vi.unstubAllGlobals();
});

describe("mountLetterPreview", () => {
  it("shows a tab for each state, in the order the agencies were chosen", async () => {
    await mountPreview();
    expect(tabs().map((tab) => [tab.textContent.trim(), tab.getAttribute("aria-selected")])).toEqual([
      ["Federal", "true"],
      ["Massachusetts", "false"],
    ]);
    expect(element("panel").getAttribute("aria-labelledby")).toBe(tabs()[0].id);
    expect(element("agency").textContent).toBe("To FBI");
  });

  it("shows the state's letter in a read-only editor, with its values filled in", async () => {
    await mountPreview();
    expect(editor().getAttribute("contenteditable")).toBe("false");
    expect(editor().textContent).toBe("Dear FBI:EmailsThanks, Jo");
    expect(editor().querySelector(".letter-preview__docs").textContent).toBe("Emails");
    expect(element("agency-letters")).toBeNull();
  });

  it("leaves what differs between a state's agencies to be filled in for each", async () => {
    await mountPreview();
    click(tabs()[1]);
    expect(element("agency").textContent).toBe("To Boston Police and State Police");
    const tags = [...editor().querySelectorAll(".template-tag")].map((tag) => tag.textContent);
    expect(tags).toEqual(["{ closing }"]);
    expect(editor().textContent).toContain("Under the Public Records Law:");
    const letters = [...element("agency-letters").querySelectorAll(".letter-preview__letter")];
    expect(letters.map((letter) => letter.textContent)).toEqual([
      "Under the Public Records Law:\n\nEmails\n\nThanks, Jo",
      "Under the Public Records Law:\n\nEmails\n\nFiled by a filer",
    ]);
    expect(element("panel").textContent).toContain("Only state residents can file with State Police");
  });

  it("fills in what the agencies share once no proxy files any of them", async () => {
    await mountPreview();
    click(tabs()[1]);
    const noProxy = document.querySelector("#id_no_proxy");
    noProxy.checked = true;
    noProxy.dispatchEvent(new Event("change"));
    flushSync();
    expect(editor().textContent).toContain("Thanks, Jo");
    expect(element("panel").textContent).not.toContain("Only state residents");
  });

  it("moves between tabs with the arrow keys", async () => {
    await mountPreview();
    tabs()[0].dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    flushSync();
    await vi.waitFor(() => expect(document.activeElement).toBe(tabs()[1]));
    expect(tabs()[1].getAttribute("aria-selected")).toBe("true");
  });

  it("puts the request text into every letter as it changes", async () => {
    const textarea = await mountPreview();
    textarea.value = "Emails and texts";
    textarea.dispatchEvent(new Event("input"));
    flushSync();
    expect(editor().querySelector(".letter-preview__docs").textContent).toBe("Emails and texts");
  });

  it("asks before letting the requester write their own letter, and keeps it in the form", async () => {
    await mountPreview();
    const saved = vi.fn();
    document.querySelector("#id_letters").addEventListener("change", saved);
    click(element("edit"));
    expect(element("warning").textContent).toContain("Write your own Federal letter?");
    click(element("cancel"));
    expect(lettersField()).toEqual({});

    click(element("edit"));
    click(element("confirm"));
    expect(lettersField()).toEqual({ 20: STANDARD.text });
    expect(saved).toHaveBeenCalled();
    expect(editor().getAttribute("contenteditable")).toBe("true");
    expect(document.querySelector(".letter-preview__editor .markdown-toolbar")).not.toBeNull();
    expect(tabs()[0].textContent).toContain("your own");
  });

  it("keeps the requester's changes to their letter", async () => {
    await mountPreview();
    click(element("edit"));
    click(element("confirm"));
    const text = document.querySelector(".letter-preview__editor textarea");
    text.value = "Hello { agency name }:\n\n{ requested docs }";
    text.dispatchEvent(new Event("input"));
    flushSync();
    expect(lettersField()).toEqual({ 20: "Hello { agency name }:\n\n{ requested docs }" });
    expect(editor().getAttribute("contenteditable")).toBe("true");
  });

  it("uses the template language again after asking", async () => {
    await mountPreview({ letters: JSON.stringify({ 20: "Mine: { requested docs }" }) });
    expect(editor().getAttribute("contenteditable")).toBe("true");
    expect(editor().textContent).toBe("Mine: Emails");
    click(element("edit"));
    expect(element("warning").textContent).toContain("Your changes to this letter will be lost.");
    click(element("confirm"));
    expect(lettersField()).toEqual({});
    expect(editor().getAttribute("contenteditable")).toBe("false");
    expect(editor().textContent).toBe("Dear FBI:EmailsThanks, Jo");
  });

  it("asks for an agency before showing a letter", async () => {
    language = { ...LANGUAGE, states: [], agencies: [] };
    await mountPreview();
    expect(editor()).toBeNull();
    expect(element("note").textContent).toBe("Choose an agency to see the letter it gets.");
  });

  it("leaves a request whose whole text was edited in the old composer alone", () => {
    const textarea = renderComposer({ edited: true });
    expect(mountLetterPreview(textarea, ["7"], textarea.closest("fieldset"))).toBeNull();
    expect(document.querySelector(".letter-preview")).toBeNull();
  });

  it("shows the letters for the latest agencies chosen", async () => {
    await mountPreview();
    let answer;
    fetch.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const stale = preview.setAgencies(["7"]);
    language = { ...LANGUAGE, agencies: [LANGUAGE.agencies[1]] };
    await preview.setAgencies(["8"]);
    answer({ ok: true, json: async () => ({ ...LANGUAGE, agencies: [LANGUAGE.agencies[0]] }) });
    await stale;
    flushSync();
    expect(tabs()).toEqual([]);
    expect(element("agency").textContent).toBe("To Boston Police");
  });
});
