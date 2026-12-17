import { mount, unmount } from "svelte";

import LetterTabs from "../components/LetterTabs.svelte";
import { fetchTemplateLanguage, type Letters, type TemplateLanguage } from "./letter";

export interface LetterPreviewHandle {
  /** Show the letters for these agencies. */
  setAgencies(ids: string[]): Promise<void>;
  destroy(): void;
}

/** The form's letters field, added if the page doesn't render one. */
function lettersField(form: HTMLFormElement): HTMLInputElement {
  let field = form.querySelector<HTMLInputElement>('[name="letters"]');
  if (!field) {
    field = document.createElement("input");
    field.type = "hidden";
    field.name = "letters";
    form.append(field);
  }
  return field;
}

function readLetters(field: HTMLInputElement): Letters {
  try {
    const letters = JSON.parse(field.value || "{}");
    return letters && typeof letters === "object" && !Array.isArray(letters) ? letters : {};
  } catch {
    return {};
  }
}

/**
 * Show the letter for each state the chosen agencies are in, below the request text.
 *
 * A letter the requester writes for a state is kept in the form's letters field.
 * A request whose whole text was edited in the old composer gets no letters.
 */
export function mountLetterPreview(
  textarea: HTMLTextAreaElement,
  agencyIds: string[],
  after: Element,
): LetterPreviewHandle | null {
  const form = textarea.form!;
  const edited = form.querySelector<HTMLInputElement>('[name="edited_boilerplate"]');
  if (edited?.checked) {
    return null;
  }
  const field = lettersField(form);
  const noProxy = form.querySelector<HTMLInputElement>('[name="no_proxy"]');
  let letters = readLetters(field);
  let language: TemplateLanguage | null = null;
  let loads = 0;

  const target = document.createElement("div");
  target.className = "letter-preview-container";
  after.after(target);
  form.classList.add("has-letter-preview");

  function setLetter(stateId: number, text: string | null) {
    letters = { ...letters, [stateId]: text ?? "" };
    if (text == null) {
      delete letters[stateId];
    }
    field.value = JSON.stringify(letters);
    // Autosaves the draft
    field.dispatchEvent(new Event("change", { bubbles: true }));
    show();
  }

  const component = mount(LetterTabs, {
    target,
    props: { id: `${textarea.id || "request"}-letters`, onletter: setLetter },
  });
  const show = () =>
    component.update({ language, docs: textarea.value, letters, noProxy: !!noProxy?.checked });

  async function setAgencies(ids: string[]) {
    const load = ++loads;
    const next = await fetchTemplateLanguage(ids).catch(() => null);
    if (load === loads && next) {
      language = next;
      show();
    }
  }

  textarea.addEventListener("input", show);
  textarea.addEventListener("change", show);
  noProxy?.addEventListener("change", show);
  show();
  setAgencies(agencyIds);

  return {
    setAgencies,
    destroy() {
      loads++;
      textarea.removeEventListener("input", show);
      textarea.removeEventListener("change", show);
      noProxy?.removeEventListener("change", show);
      unmount(component);
      target.remove();
      form.classList.remove("has-letter-preview");
    },
  };
}
