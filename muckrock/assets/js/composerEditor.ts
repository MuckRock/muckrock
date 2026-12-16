import type { MarkdownEditor } from "./markdownEditor/editor";

const PLAIN_TEXT_PREFERENCE = "composer-plain-text";

function prefersPlainText(): boolean {
  try {
    return localStorage.getItem(PLAIN_TEXT_PREFERENCE) === "1";
  } catch {
    return false;
  }
}

function setPrefersPlainText(plain: boolean) {
  try {
    if (plain) {
      localStorage.setItem(PLAIN_TEXT_PREFERENCE, "1");
    } else {
      localStorage.removeItem(PLAIN_TEXT_PREFERENCE);
    }
  } catch {
    // Without storage the choice lasts until the page is left
  }
}

/**
 * Give the composer's request text a list toolbar, where the server enabled it.
 *
 * The text is still sent to agencies as typed. A button switches back to the
 * plain textarea, and the choice is remembered in this browser.
 */
export function setUpComposerEditor(): void {
  const textarea = document.querySelector<HTMLTextAreaElement>("textarea[data-markdown-editor]");
  if (!textarea) {
    return;
  }
  let editor: MarkdownEditor | null = null;

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "composer-editor-toggle";
  textarea.after(toggle);
  const showMode = () => {
    toggle.textContent = editor ? "Switch to plain text" : "Switch to list formatting";
  };

  async function useEditor(focus: boolean) {
    const { mountMarkdownEditor } = await import("./markdownEditor/editor");
    editor = mountMarkdownEditor(textarea!, {
      profile: "plain",
      toolbar: ["bulletList", "orderedList", "undo", "redo"],
    });
    showMode();
    if (focus) {
      editor.focus();
    }
  }

  function usePlainText(focus: boolean) {
    editor?.destroy();
    editor = null;
    showMode();
    // Lets the composer resize the textarea to its text
    textarea!.dispatchEvent(new Event("change", { bubbles: true }));
    if (focus) {
      textarea!.focus();
    }
  }

  toggle.addEventListener("click", () => {
    setPrefersPlainText(!!editor);
    if (editor) {
      usePlainText(true);
    } else {
      useEditor(true);
    }
  });

  if (prefersPlainText()) {
    showMode();
  } else {
    useEditor(false);
  }
}
