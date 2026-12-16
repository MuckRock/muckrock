// @vitest-environment happy-dom
import { flushSync } from "svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EACH_AGENCY_NAME } from "./letter";
import { mountLetterPreview } from "./letterPreview";

const STANDARD = { id: 1, jurisdiction: null, text: "Dear { agency name }:\n\n{ requested docs }\n\n{ closing }" };
const STATE = { id: 2, jurisdiction: "Massachusetts", text: "Under the { law name }:\n\n{ requested docs }" };

const agency = (id, name, template, noProxyValues = null) => ({
  id,
  name,
  state: template === 2 ? "Massachusetts" : "Federal",
  template,
  values: { "agency name": name, "law name": "Public Records Law", closing: "Thanks,\nJo" },
  no_proxy_values: noProxyValues,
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
      <input type="checkbox" id="id_no_proxy" name="no_proxy">
      ${checkbox ? '<input type="checkbox" id="id_edited_boilerplate" name="edited_boilerplate">' : ""}
    </form>`;
  return document.querySelector("textarea");
}

async function mountPreview(options) {
  const textarea = renderComposer(options);
  const focus = vi.fn();
  preview = mountLetterPreview(textarea, ["7", "8", "9"], { after: textarea.closest("fieldset"), focus });
  await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
  await vi.waitFor(() => expect(document.querySelector(".letter-preview").textContent).not.toContain("Loading"));
  return { textarea, focus };
}

const letter = () => document.querySelector(".letter-preview__letter");
const letters = () => [...document.querySelectorAll(".letter-preview__letter")].map((text) => text.textContent);
const element = (name) => document.querySelector(`.letter-preview__${name}`);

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
  it("shows a letter for each state, with its values filled in", async () => {
    await mountPreview();
    expect(element("heading").textContent.trim()).toBe("Preview your 2 letters");
    const states = [...document.querySelectorAll(".letter-preview__state")].map((state) => [
      state.querySelector("summary").textContent.trim().replace(/\s+/g, " "),
      state.open,
    ]);
    expect(states).toEqual([
      ["Federal FBI and CIA", true],
      ["Massachusetts Boston Police", true],
    ]);
    expect(letters()).toEqual([
      `Dear ${EACH_AGENCY_NAME}:\n\nEmails\n\nThanks,\nJo`,
      "Under the Public Records Law:\n\nEmails",
    ]);
    expect(element("value").title).toBe("FBI and CIA");
    expect(element("docs").textContent).toBe("Emails");
    expect(document.querySelector("form").classList).toContain("has-letter-preview");
  });

  it("opens only the first letter when there are many", async () => {
    const agencies = ["Texas", "Ohio", "Iowa", "Utah"].map((state, index) => ({ ...agency(index, `${state} DOT`, 1), state }));
    language = { ...LANGUAGE, agencies };
    await mountPreview();
    expect([...document.querySelectorAll(".letter-preview__state")].map((state) => state.open)).toEqual([
      true,
      false,
      false,
      false,
    ]);
  });

  it("follows the request text as it changes", async () => {
    const { textarea } = await mountPreview();
    textarea.value = "Emails and texts";
    textarea.dispatchEvent(new Event("input"));
    flushSync();
    expect(letters()[1]).toBe("Under the Public Records Law:\n\nEmails and texts");
  });

  it("shows the letter as filed by a proxy, unless the requester files it themselves", async () => {
    language = {
      ...LANGUAGE,
      agencies: [
        {
          ...agency(7, "Austin Police", 1, { closing: "Thanks,\nJo Doe" }),
          state: "Texas",
          values: { "agency name": "Austin Police", closing: "Filed by a filer" },
        },
      ],
    };
    await mountPreview();
    expect(element("state")).toBeNull();
    expect(element("agency").textContent).toBe("To Austin Police");
    expect(letter().textContent).toBe("Dear Austin Police:\n\nEmails\n\nFiled by a filer");
    expect(element("note").textContent).toContain("one of our volunteer filers in Texas sends it");

    const noProxy = document.querySelector("#id_no_proxy");
    noProxy.checked = true;
    noProxy.dispatchEvent(new Event("change"));
    flushSync();
    expect(letter().textContent).toBe("Dear Austin Police:\n\nEmails\n\nThanks,\nJo Doe");
    expect(element("note")).toBeNull();
  });

  it("asks for an agency before showing a letter", async () => {
    language = { ...LANGUAGE, agencies: [] };
    await mountPreview();
    expect(letter()).toBeNull();
    expect(element("note").textContent).toBe("Choose an agency to see the letter it gets.");
    expect(element("edit")).toBeNull();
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

    expect(letters()[1]).toBe("Dear Boston Police:\n\nEmails\n\nThanks,\nJo");
    expect(element("intro").textContent).toContain("Every agency gets your version");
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
