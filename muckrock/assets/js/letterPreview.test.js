// @vitest-environment happy-dom
import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { mountLetterPreview } from "./letterPreview";

const STANDARD = { id: 1, jurisdiction: null, text: "Dear { agency name }:\n\n{ requested docs }\n\n{ closing }" };
const STATE = { id: 2, jurisdiction: "Massachusetts", text: "Under the { law name }:\n\n{ requested docs }" };

const agency = (id, name, template, values = {}) => ({
  id,
  name,
  template,
  values: { "agency name": name, "law name": "Public Records Law", closing: "Thanks,\nJo", ...values },
});

const LANGUAGE = {
  tags: [{ name: "closing", description: "Your closing" }],
  editable: 1,
  templates: [STANDARD, STATE],
  agencies: [agency(7, "FBI", 1), agency(8, "Boston Police", 2), agency(9, "CIA", 1)],
};

let preview;
let language;

function renderComposer({ checkbox = true } = {}) {
  document.body.innerHTML = `
    <form class="create-request">
      <fieldset class="requested_docs">
        <textarea id="id_requested_docs" name="requested_docs">Emails</textarea>
      </fieldset>
      ${checkbox ? '<input type="checkbox" id="id_edited_boilerplate" name="edited_boilerplate">' : ""}
    </form>`;
  return document.querySelector("textarea");
}

async function mountPreview(options) {
  const textarea = renderComposer(options);
  const focus = vi.fn();
  preview = mountLetterPreview(textarea, ["7", "8", "9"], { after: textarea.closest("fieldset"), focus });
  await vi.waitFor(() => expect(letter()).not.toBeNull());
  return { textarea, focus };
}

const letter = () => document.querySelector(".letter-preview__letter");
const select = () => document.querySelector(".letter-preview select");
const element = (name) => document.querySelector(`.letter-preview__${name}`);

function choose(value) {
  select().value = value;
  select().dispatchEvent(new Event("change", { bubbles: true }));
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
  it("shows the first agency's letter, with its values filled in", async () => {
    await mountPreview();
    expect(letter().textContent).toBe("Dear FBI:\n\nEmails\n\nThanks,\nJo");
    expect(document.querySelector(".letter-preview__docs").textContent).toBe("Emails");
    expect(document.querySelector("form").classList).toContain("has-letter-preview");
  });

  it("offers each agency's letter, grouped by the template it gets", async () => {
    await mountPreview();
    const groups = [...select().querySelectorAll("optgroup")].map((group) => [
      group.label,
      [...group.querySelectorAll("option")].map((option) => option.textContent),
    ]);
    expect(groups).toEqual([
      ["Standard template", ["FBI", "CIA"]],
      ["Massachusetts template", ["Boston Police"]],
    ]);
    choose("8");
    expect(letter().textContent).toBe("Under the Public Records Law:\n\nEmails");
  });

  it("follows the request text as it changes", async () => {
    const { textarea } = await mountPreview();
    textarea.value = "Emails and texts";
    textarea.dispatchEvent(new Event("input"));
    flushSync();
    expect(letter().textContent).toBe("Dear FBI:\n\nEmails and texts\n\nThanks,\nJo");
  });

  it("shows where a placeholder is filled in later", async () => {
    language = { ...LANGUAGE, agencies: [agency(7, "FBI", 1, { closing: undefined })] };
    await mountPreview();
    expect(select()).toBeNull();
    expect(document.querySelector(".letter-preview__agency").textContent).toBe("To FBI");
    const tag = document.querySelector(".letter-preview .template-tag");
    expect(tag.textContent).toBe("{ closing }");
    expect(tag.title).toBe("Your closing");
  });

  it("asks before editing the template language, naming the templates it replaces", async () => {
    const { textarea } = await mountPreview();
    element("edit").click();
    flushSync();
    expect(element("warning").textContent.replace(/\s+/g, " ")).toContain(
      "your version of the standard template, including those that would get the Massachusetts template.",
    );
    await vi.waitFor(() => expect(document.activeElement).toBe(element("warning")));
    element("cancel").click();
    flushSync();
    expect(element("warning")).toBeNull();
    expect(textarea.value).toBe("Emails");
    expect(document.querySelector("#id_edited_boilerplate").checked).toBe(false);
  });

  it("puts the whole letter in the request text once the requester confirms", async () => {
    const { textarea, focus } = await mountPreview();
    const changed = vi.fn();
    textarea.addEventListener("change", changed);
    element("edit").click();
    flushSync();
    element("confirm").click();
    flushSync();
    expect(textarea.value).toBe("Dear { agency name }:\n\nEmails\n\n{ closing }");
    expect(document.querySelector("#id_edited_boilerplate").checked).toBe(true);
    expect(document.querySelector("form").classList).toContain("edited-boilerplate");
    expect(changed).toHaveBeenCalled();
    expect(focus).toHaveBeenCalled();
    expect(element("edit")).toBeNull();

    choose("8");
    expect(letter().textContent).toBe("Dear Boston Police:\n\nEmails\n\nThanks,\nJo");
  });

  it("marks the request edited without the advanced options", async () => {
    await mountPreview({ checkbox: false });
    element("edit").click();
    flushSync();
    element("confirm").click();
    expect(document.querySelector('input[type="hidden"][name="edited_boilerplate"]').value).toBe("on");
  });

  it("shows the letter for the latest agencies chosen", async () => {
    await mountPreview();
    let answer;
    fetch.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    const stale = preview.setAgencies(["7"]);
    language = { ...LANGUAGE, agencies: [agency(9, "CIA", 1)] };
    await preview.setAgencies(["9"]);
    answer({ ok: true, json: async () => ({ ...LANGUAGE, agencies: [agency(7, "FBI", 1)] }) });
    await stale;
    flushSync();
    expect(letter().textContent).toBe("Dear CIA:\n\nEmails\n\nThanks,\nJo");
  });
});
