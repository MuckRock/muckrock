// @vitest-environment happy-dom
import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mountLetterPreview } from "./letterPreview";

const STANDARD = { id: 1, jurisdiction: null, text: "Dear { agency name }:\n\n{ requested docs }\n\n{ closing }" };
const MASSACHUSETTS = { id: 2, jurisdiction: "Massachusetts", text: "Under the { law name }:\n\n{ requested docs }\n\n{ closing }" };

const agency = (id, name, group, template, values = {}, noProxyValues = null) => ({
  id,
  name,
  group,
  template,
  values: { "agency name": name, "law name": "Public Records Law", closing: "Thanks, Jo", ...values },
  no_proxy_values: noProxyValues,
});

const LANGUAGE = {
  tags: [{ name: "agency name", description: "The agency's name" }],
  templates: [STANDARD, MASSACHUSETTS],
  groups: [
    { id: 20, name: "Federal", local: false, template: 1 },
    { id: 10, name: "Massachusetts", local: false, template: 2 },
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

/** Writes the letter as the editor would after the requester's changes. */
function type(text) {
  const textarea = document.querySelector(".letter-preview__editor textarea");
  textarea.value = text;
  textarea.dispatchEvent(new Event("change"));
  textarea.dispatchEvent(new Event("input"));
  flushSync();
}

const options = () =>
  [...document.querySelectorAll(".letter-preview__to option")].map((option) => [option.textContent, option.selected]);

function sendTo(value) {
  const select = document.querySelector(".letter-preview__to select");
  select.value = value;
  select.dispatchEvent(new Event("change", { bubbles: true }));
  flushSync();
}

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
  it("shows a tab for each state's letter, named for the state, in the order the agencies were chosen", async () => {
    await mountPreview();
    expect(tabs().map((tab) => [tab.textContent.trim(), tab.getAttribute("aria-selected")])).toEqual([
      ["Federal", "true"],
      ["Massachusetts", "false"],
    ]);
    expect(element("panel").getAttribute("aria-labelledby")).toBe(tabs()[0].id);
  });

  it("shows the state's letter read-only, with its values filled in", async () => {
    await mountPreview();
    expect(editor().getAttribute("contenteditable")).toBe("false");
    expect(editor().getAttribute("aria-readonly")).toBe("true");
    expect(element("editor").classList.contains("is-read-only")).toBe(true);
    expect(element("customize").textContent.trim()).toBe("Customize letter");
    expect(editor().textContent).toBe("Dear FBI:EmailsThanks, Jo");
    expect(editor().querySelector(".letter-preview__docs").textContent).toBe("Emails");
    expect(options()).toEqual([
      ["FBI", true],
      ["Any Federal agency (template)", false],
    ]);
  });

  it("shows the state's letter as each of its agencies gets it", async () => {
    await mountPreview();
    click(tabs()[1]);
    expect(document.querySelector(".letter-preview__to label").textContent).toBe("To");
    expect(options()).toEqual([
      ["Boston Police", true],
      ["State Police", false],
      ["Any Massachusetts agency (template)", false],
    ]);
    expect(editor().textContent).toBe("Under the Public Records Law:EmailsThanks, Jo");
    sendTo("9");
    expect(editor().textContent).toBe("Under the Public Records Law:EmailsFiled by a filer");
    expect(element("panel").textContent).toContain("Only state residents can file with State Police");
    click(tabs()[0]);
    click(tabs()[1]);
    expect(options()[1]).toEqual(["State Police", true]);
  });

  it("shows the template, with every placeholder left to fill in", async () => {
    await mountPreview();
    click(tabs()[1]);
    sendTo("template");
    const tags = [...editor().querySelectorAll(".template-tag")].map((tag) => tag.textContent);
    expect(tags).toEqual(["{ law name }", "{ closing }"]);
    expect(editor().querySelector(".letter-preview__docs").textContent).toBe("Emails");
  });

  it("shows the agency's own closing once no proxy files it", async () => {
    await mountPreview();
    click(tabs()[1]);
    sendTo("9");
    const noProxy = document.querySelector("#id_no_proxy");
    noProxy.checked = true;
    noProxy.dispatchEvent(new Event("change"));
    flushSync();
    expect(editor().textContent).toContain("Thanks, Jo");
    expect(element("panel").textContent).not.toContain("Only state residents");
  });

  it("fills the placeholders the requester typed, as the agency gets them", async () => {
    const textarea = await mountPreview();
    textarea.value = "Emails to { agency name } under { law name }";
    textarea.dispatchEvent(new Event("input"));
    flushSync();
    expect(editor().querySelector(".letter-preview__docs").textContent).toBe("Emails to FBI under { law name }");
  });

  it("gives a locality with its own template language a tab of its own, after the states", async () => {
    const city = { ...LANGUAGE.agencies[1], group: 30, template: 3 };
    language = {
      ...LANGUAGE,
      templates: [...LANGUAGE.templates, { id: 3, jurisdiction: "Boston", text: "Boston: { requested docs }" }],
      groups: [...LANGUAGE.groups, { id: 30, name: "Boston, MA", local: true, template: 3 }],
      agencies: [LANGUAGE.agencies[0], city, LANGUAGE.agencies[2]],
    };
    await mountPreview();
    expect(tabs().map((tab) => tab.textContent.trim())).toEqual(["Federal", "Massachusetts", "Boston, MA"]);
    click(tabs()[1]);
    expect(options().map(([name]) => name)).toEqual(["State Police", "Any Massachusetts agency (template)"]);
    click(tabs()[2]);
    expect(editor().textContent).toBe("Boston: Emails");
  });

  it("shows only the locality's tab when no other agency in its state was chosen", async () => {
    const city = { ...LANGUAGE.agencies[1], group: 30, template: 3 };
    language = {
      ...LANGUAGE,
      templates: [...LANGUAGE.templates, { id: 3, jurisdiction: "Boston", text: "Boston: { requested docs }" }],
      groups: [...LANGUAGE.groups, { id: 30, name: "Boston, MA", local: true, template: 3 }],
      agencies: [city, LANGUAGE.agencies[0]],
    };
    await mountPreview();
    expect(tabs().map((tab) => tab.textContent.trim())).toEqual(["Federal", "Boston, MA"]);
    expect(element("heading").textContent.trim()).toBe("Your 2 letters");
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

  it("gives an agency whose letter is customized a tab of its own", async () => {
    await mountPreview();
    click(tabs()[1]);
    sendTo("9");
    click(element("customize"));
    expect(tabs().map((tab) => [tab.textContent.trim(), tab.getAttribute("aria-selected")])).toEqual([
      ["Federal", "false"],
      ["Massachusetts", "false"],
      ["State Police, customized", "true"],
    ]);
    expect(editor().getAttribute("contenteditable")).toBe("true");
    expect(element("editor").classList.contains("is-read-only")).toBe(false);
    await vi.waitFor(() => expect(document.activeElement).toBe(editor()));
    expect(options()).toEqual([["State Police", true]]);
    expect(element("customize")).toBeNull();
    expect(element("panel").textContent).toContain("Only State Police gets this letter.");
    click(tabs()[1]);
    expect(options().map(([name]) => name)).toEqual(["Boston Police", "Any Massachusetts agency (template)"]);
    expect(editor().getAttribute("contenteditable")).toBe("false");
  });

  it("replaces a tab whose only agency's letter is customized", async () => {
    await mountPreview();
    click(element("customize"));
    expect(tabs().map((tab) => tab.textContent.trim())).toEqual(["Massachusetts", "FBI, customized"]);
  });

  it("keeps a customized letter in the form for its agency alone", async () => {
    await mountPreview();
    click(tabs()[1]);
    sendTo("9");
    click(element("customize"));
    const saved = vi.fn();
    document.querySelector("#id_letters").addEventListener("change", saved);
    type("Hello { agency name }:\n\n{ requested docs }");
    expect(lettersField()).toEqual({ 9: "Hello { agency name }:\n\n{ requested docs }" });
    expect(saved).toHaveBeenCalled();
    click(tabs()[1]);
    expect(editor().textContent).toBe("Under the Public Records Law:EmailsThanks, Jo");
  });

  it("keeps a customized letter's tab once its changes are undone", async () => {
    await mountPreview({ letters: JSON.stringify({ 9: "Mine: { requested docs }" }) });
    expect(tabs().map((tab) => tab.textContent.trim())).toEqual(["Federal", "Massachusetts", "State Police, customized"]);
    click(tabs()[2]);
    expect(editor().textContent).toBe("Mine: Emails");
    expect(editor().getAttribute("contenteditable")).toBe("true");
    type(MASSACHUSETTS.text);
    expect(lettersField()).toEqual({});
    expect(tabs()[2].textContent.trim()).toBe("State Police, customized");
    expect(editor().textContent).toBe("Under the Public Records Law:EmailsFiled by a filer");
  });

  it("can't customize the template, only an agency's letter", async () => {
    await mountPreview();
    click(tabs()[1]);
    sendTo("template");
    expect(element("customize")).toBeNull();
  });

  it("asks for an agency before showing a letter", async () => {
    language = { ...LANGUAGE, groups: [], agencies: [] };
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
    expect(options()[0]).toEqual(["Boston Police", true]);
  });
});
