// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TextSelection } from "prosemirror-state";
import { flushSync } from "svelte";

import { mountRequestEditor } from "./requestEditor";

const TAGS = [
  { name: "law name", description: "The relevant transparency law" },
  { name: "agency name", description: "The agency's name" },
  { name: "closing", description: "Your closing" },
];

const AGENCIES = {
  1: {
    id: 1,
    name: "Boston Police Department",
    values: {
      "law name": "Massachusetts Public Records Law",
      "agency name": "Boston Police Department",
      closing: "Sincerely,\n\nJane Doe",
    },
  },
  2: {
    id: 2,
    name: "Austin Police Department",
    values: { "law name": "Texas Public Information Act", "agency name": "Austin Police Department" },
  },
};

const DEFAULT_TEMPLATE = {
  intro: "To Whom It May Concern:\n\nPursuant to the { law name }, I request:",
  outro: "Thank you.\n\n{ closing }",
};
const TEXAS_TEMPLATE = {
  intro: "Dear { agency name }:\n\nUnder the { law name }, I request:",
  outro: "{ closing }",
};

function respond(url) {
  const ids = new URL(url, "http://localhost").searchParams.getAll("agencies");
  const template = ids.length === 1 && ids[0] === "2" ? TEXAS_TEMPLATE : DEFAULT_TEMPLATE;
  return { ...template, tags: TAGS, agencies: ids.map((id) => AGENCIES[id]) };
}

let request;
let textarea;
let form;

function render(value = "", { edited = false, checkbox = true } = {}) {
  document.body.innerHTML = `
    <form>
      <label for="id_requested_docs">Requested docs</label>
      <textarea id="id_requested_docs" name="requested_docs" placeholder="Describe the records"></textarea>
      ${checkbox ? `<input type="checkbox" name="edited_boilerplate" ${edited ? "checked" : ""}>` : ""}
    </form>`;
  form = document.querySelector("form");
  textarea = document.querySelector("textarea");
  textarea.value = value;
}

async function mount(ids = ["1"]) {
  request = await mountRequestEditor(textarea, ids);
  flushSync();
  return request;
}

const view = () => request.editor.view;
const edited = () => form.querySelector('[name="edited_boilerplate"]');
const content = () => document.querySelector(".markdown-editor__content");
const tags = () => [...content().querySelectorAll(".template-tag")].map((tag) => tag.textContent);

function insertAt(pos, text) {
  view().dispatch(view().state.tr.insertText(text, pos));
}

function textPos(text) {
  let found = null;
  view().state.doc.descendants((node, pos) => {
    const index = node.isText ? node.text.indexOf(text) : -1;
    if (found === null && index !== -1) found = pos + index;
  });
  return found;
}

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url) => ({ ok: true, json: async () => respond(url) })),
  );
});
afterEach(() => {
  request?.destroy();
  request = null;
  vi.unstubAllGlobals();
});

describe("mountRequestEditor", () => {
  it("shows the template language around the requester's text", async () => {
    render("All emails about parking");
    await mount();
    expect(content().textContent).toBe(
      "To Whom It May Concern:Pursuant to the { law name }, I request:" +
        "All emails about parkingThank you.{ closing }",
    );
    expect(tags()).toEqual(["{ law name }", "{ closing }"]);
    expect(textarea.value).toBe("All emails about parking");
    expect(form.classList.contains("has-request-template")).toBe(true);
  });

  it("puts the cursor at the end of the requester's text", async () => {
    render("All emails");
    await mount();
    expect(view().state.selection.from).toBe(textPos("All emails") + "All emails".length);
  });

  it("keeps only the requester's text in the field while the template is unchanged", async () => {
    render("All emails");
    await mount();
    insertAt(view().state.selection.from, " and memos");
    expect(textarea.value).toBe("All emails and memos");
    expect(edited().checked).toBe(false);
  });

  it("sends the whole request as written once the template language changes", async () => {
    render("All emails");
    await mount();
    insertAt(textPos("Thank you."), "Please hurry. ");
    expect(textarea.value).toBe(
      "To Whom It May Concern:\n\nPursuant to the { law name }, I request:\n\n" +
        "All emails\n\nPlease hurry. Thank you.\n\n{ closing }",
    );
    expect(edited().checked).toBe(true);
    expect(form.classList.contains("edited-boilerplate")).toBe(true);
    expect(document.querySelector(".request-template__status").textContent).toMatch(/as written/);
  });

  it("goes back to the requester's text when the change is undone", async () => {
    render("All emails");
    await mount();
    insertAt(textPos("Thank you."), "Please hurry. ");
    const tr = view().state.tr.delete(textPos("Please hurry. "), textPos("Thank you."));
    view().dispatch(tr);
    expect(textarea.value).toBe("All emails");
    expect(edited().checked).toBe(false);
  });

  it("treats a placeholder in the requester's text as a template change", async () => {
    render("All emails");
    await mount();
    const { schema } = view().state;
    const pos = view().state.selection.from;
    view().dispatch(view().state.tr.insert(pos, schema.nodes.template_tag.create({ name: "agency name" })));
    expect(edited().checked).toBe(true);
    expect(textarea.value).toContain("All emails{ agency name }");
  });

  it("records the change in a hidden field when the page has no checkbox", async () => {
    render("All emails", { checkbox: false });
    await mount();
    insertAt(textPos("Thank you."), "Please hurry. ");
    expect(edited().type).toBe("hidden");
    expect(edited().value).toBe("on");
  });

  it("removes a placeholder whole, never part of it", async () => {
    render("All emails");
    await mount();
    const pos = textPos(", I request:");
    view().dispatch(view().state.tr.delete(pos - 1, pos));
    expect(tags()).toEqual(["{ closing }"]);
    expect(textarea.value).toContain("Pursuant to the , I request:");
  });

  it("previews each placeholder's value for the chosen agency", async () => {
    render("All emails");
    await mount(["1", "2"]);
    const select = document.querySelector(".template-preview select");
    expect([...select.options].map((option) => option.text)).toEqual([
      "Placeholders",
      "Boston Police Department",
      "Austin Police Department",
    ]);
    select.value = "2";
    select.dispatchEvent(new Event("change"));
    expect(tags()).toEqual(["Texas Public Information Act", "{ closing }"]);
    select.value = "1";
    select.dispatchEvent(new Event("change"));
    expect(tags()).toEqual(["Massachusetts Public Records Law", "Sincerely,\n\nJane Doe"]);
    expect(textarea.value).toBe("All emails");
  });

  it("hides the preview until an agency is chosen", async () => {
    render("All emails");
    await mount([]);
    expect(document.querySelector(".template-preview").hidden).toBe(true);
  });

  it("swaps in the new agency's template, keeping the requester's text", async () => {
    render("All emails");
    await mount(["1"]);
    await request.setAgencies(["2"]);
    expect(content().textContent).toBe(
      "Dear { agency name }:Under the { law name }, I request:All emails{ closing }",
    );
    expect(textarea.value).toBe("All emails");
    expect(document.querySelector(".template-preview select").options).toHaveLength(2);
  });

  it("keeps a changed template when the agencies change", async () => {
    render("All emails");
    await mount(["1"]);
    insertAt(textPos("Thank you."), "Please hurry. ");
    await request.setAgencies(["2"]);
    expect(content().textContent).toContain("Please hurry. Thank you.");
    expect(edited().checked).toBe(true);
  });

  it("recognises a saved request whose template language is unchanged", async () => {
    render(
      "To Whom It May Concern:\n\nPursuant to the { law name }, I request:\n\nAll emails" +
        "\n\nThank you.\n\n{ closing }",
      { edited: true },
    );
    await mount();
    expect(document.querySelector(".request-template__status").textContent).toBe("");
    insertAt(textPos("All emails") + "All emails".length, " and memos");
    expect(textarea.value).toBe("All emails and memos");
    expect(edited().checked).toBe(false);
  });

  it("shows only the requester's text if the template can't be loaded", async () => {
    fetch.mockRejectedValue(new Error("offline"));
    render("All emails");
    await mount();
    expect(content().textContent).toBe("All emails");
    expect(form.classList.contains("has-request-template")).toBe(false);
    view().dispatch(view().state.tr.setSelection(TextSelection.atEnd(view().state.doc)));
    insertAt(view().state.selection.from, "!");
    expect(textarea.value).toBe("All emails!");
  });

  it("shows the placeholder text where the requester's text goes", async () => {
    render("");
    await mount();
    expect(content().querySelector(".request-template__placeholder").textContent).toBe(
      "Describe the records",
    );
    expect(textarea.value).toBe("");
  });
});
