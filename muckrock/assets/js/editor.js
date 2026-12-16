/* editor.js
**
** Replaces every `textarea.prose-editor` with a Markdown editor. The editor
** is loaded only on pages that have one.
*/

const textareas = document.querySelectorAll('textarea.prose-editor');
const toggle = document.getElementById('toggle-prosemirror');

if (textareas.length) {
  import('./markdownEditor/editor').then(({ mountMarkdownEditor }) => {
    let editors = [];
    const mountAll = () => {
      editors = Array.from(textareas, (textarea) =>
        mountMarkdownEditor(textarea, { toolbar: ['bold', 'italic', 'link', 'bulletList', 'orderedList'] })
      );
    };
    if (!toggle || toggle.checked) {
      mountAll();
    }
    if (toggle) {
      toggle.addEventListener('change', () => {
        if (toggle.checked) {
          mountAll();
        } else {
          editors.forEach((editor) => editor.destroy());
          editors = [];
        }
      });
    }
  });
}
