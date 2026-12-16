<script>
  /**
   * The letter each chosen agency gets, built from the requester's text, with a
   * way to edit the template language behind a warning.
   */
  import { tick } from "svelte";

  import { fillLetter, templateGroups, templateLabel } from "../js/letter";
  import { tagText } from "../js/markdownEditor/templateTags";

  let { id, onedit } = $props();

  let language = $state(null);
  let docs = $state("");
  let edited = $state(false);
  let noProxy = $state(false);
  let selected = $state("");
  let confirming = $state(false);
  let editButton = $state();
  let warning = $state();

  /** Show the letter for this template language, the requester's text, and their choices. */
  export function update(next) {
    language = next.language;
    docs = next.docs;
    edited = next.edited;
    noProxy = next.noProxy;
    if (edited) {
      confirming = false;
    }
  }

  let groups = $derived(language ? templateGroups(language) : []);
  let agencies = $derived(groups.flatMap((group) => group.agencies));
  let agency = $derived(agencies.find((candidate) => String(candidate.id) === selected) ?? agencies[0]);
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let proxied = $derived(!!agency?.no_proxy_values && !noProxy);
  let parts = $derived.by(() => {
    if (!agency) {
      return [];
    }
    const values = proxied ? agency.values : { ...agency.values, ...agency.no_proxy_values };
    if (edited) {
      return fillLetter(docs, docs, values);
    }
    const template = language.templates.find((candidate) => candidate.id === agency.template);
    return template ? fillLetter(template.text, docs, values) : [];
  });
  let canEdit = $derived(!edited && !!agency && language.editable != null);
  let otherTemplates = $derived(
    groups
      .map((group) => group.template)
      .filter((other) => other.id !== language?.editable)
      .map(templateLabel),
  );

  const EMPTY_DOCS = "The documents you describe above go here.";
  const PART_CLASSES = {
    docs: "letter-preview__docs",
    value: "letter-preview__value",
    tag: "template-tag",
  };

  function partClass(part) {
    const name = PART_CLASSES[part.kind];
    return part.kind === "docs" && !part.text ? `${name} is-empty` : name;
  }

  function partTitle(part) {
    if (part.kind === "value") {
      return tagText(part.tag);
    }
    return part.kind === "tag" ? descriptions[part.tag] : undefined;
  }

  async function ask() {
    confirming = true;
    await tick();
    warning?.focus();
  }

  async function cancel() {
    confirming = false;
    await tick();
    editButton?.focus();
  }
</script>

<section class="letter-preview" aria-labelledby="{id}-heading">
  <div class="letter-preview__header">
    <h3 id="{id}-heading" class="letter-preview__heading">Preview your letter</h3>
    {#if agencies.length > 1}
      <label class="letter-preview__agency">
        <span>To</span>
        <select value={String(agency.id)} onchange={(event) => (selected = event.currentTarget.value)}>
          {#if groups.length > 1}
            {#each groups as group (group.template.id)}
              <optgroup label={templateLabel(group.template)}>
                {#each group.agencies as option (option.id)}
                  <option value={String(option.id)}>{option.name}</option>
                {/each}
              </optgroup>
            {/each}
          {:else}
            {#each agencies as option (option.id)}
              <option value={String(option.id)}>{option.name}</option>
            {/each}
          {/if}
        </select>
      </label>
    {:else if agency}
      <p class="letter-preview__agency">To {agency.name}</p>
    {/if}
  </div>

  {#if parts.length}
    <!-- One line, since the letter's whitespace is shown as it is -->
    <div class="letter-preview__letter">{#each parts as part, index (index)}<span class={partClass(part)} title={partTitle(part)}>{part.text || EMPTY_DOCS}</span>{/each}</div>
  {:else if !language}
    <p class="letter-preview__note">Loading the letter…</p>
  {:else if !agencies.length}
    <p class="letter-preview__note">Choose an agency to see the letter it gets.</p>
  {/if}

  {#if edited}
    <p class="letter-preview__note">
      You’ve edited the template language, so every agency gets your version, with the placeholders in
      &#123; brackets &#125; filled in for each.
    </p>
  {:else if groups.length > 1}
    <p class="letter-preview__note">
      These agencies get different letters, each from the template for its jurisdiction.
    </p>
  {/if}
  {#if proxied}
    <p class="letter-preview__note">
      {agency.name} only answers requests from state residents, so one of our volunteer filers sends it
      for you.
    </p>
  {/if}

  {#if canEdit}
    {#if confirming}
      <div
        class="letter-preview__warning"
        role="group"
        aria-labelledby="{id}-warning"
        tabindex="-1"
        bind:this={warning}
      >
        <p id="{id}-warning">
          <strong>Edit the template language?</strong>
          {#if otherTemplates.length}
            Every agency will get your version of the standard template, including those that would get the
            {otherTemplates.join(" or the ")}.
          {:else}
            Every agency will get your version of the letter, instead of the template language we keep up to
            date.
          {/if}
          You can’t switch back to the template once you’ve edited it.
        </p>
        <button type="button" class="letter-preview__confirm" onclick={onedit}>Edit the template language</button>
        <button type="button" class="letter-preview__cancel" onclick={cancel}>Cancel</button>
      </div>
    {:else}
      <button type="button" class="letter-preview__edit" bind:this={editButton} onclick={ask}>
        Edit the template language…
      </button>
    {/if}
  {/if}
</section>
