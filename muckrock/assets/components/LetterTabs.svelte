<script>
  /**
   * A tab for each state the chosen agencies are in, holding the letter its
   * agencies get in an editor, where the requester can change it and preview
   * it as each agency gets it.
   */
  import { tick } from "svelte";

  import { agencyValues, isProxied, sharedValues, statesOf, stateText } from "../js/letter";
  import { letterEditor } from "../js/letterEditor";

  let { id, onletter } = $props();

  let language = $state(null);
  let docs = $state("");
  let letters = $state({});
  let noProxy = $state(false);
  let selected = $state(null);
  /** The agency each state's letter is previewed for, by state id, or EVERY */
  let previews = $state({});

  const EVERY = "every";

  /** Show the letters for this template language, the requester's text, and their choices. */
  export function update(next) {
    language = next.language;
    docs = next.docs;
    letters = next.letters;
    noProxy = next.noProxy;
  }

  const list = new Intl.ListFormat("en", { type: "conjunction" });

  let states = $derived(language ? statesOf(language) : []);
  let current = $derived(states.find(({ state }) => state.id === selected) ?? states[0]);
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let previewed = $derived.by(() => {
    if (!current) return null;
    const choice = previews[current.state.id];
    if (choice === EVERY && current.agencies.length > 1) return null;
    return current.agencies.find((agency) => String(agency.id) === choice) ?? current.agencies[0];
  });
  let values = $derived(
    previewed ? agencyValues(previewed, noProxy) : current ? sharedValues(current.agencies, noProxy) : {},
  );
  let text = $derived(current ? stateText(language, current.state, letters, previewed) : null);
  let template = $derived(current ? stateText(language, current.state, {}, previewed) : null);
  let ownTemplates = $derived(
    current ? current.agencies.filter((agency) => agency.template !== current.state.template) : [],
  );
  let written = $derived(current ? current.state.id in letters : false);
  let proxied = $derived(current ? current.agencies.filter((agency) => isProxied(agency, noProxy)) : []);

  function agencyNames(agencies) {
    return list.format(agencies.map((agency) => agency.name));
  }

  async function choose(stateId, focus = false) {
    selected = stateId;
    if (focus) {
      await tick();
      document.getElementById(`${id}-tab-${stateId}`)?.focus();
    }
  }

  function tabKeydown(event, index) {
    const last = states.length - 1;
    const moves = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    };
    if (event.key in moves) {
      event.preventDefault();
      choose(states[moves[event.key]].state.id, true);
    }
  }
</script>

<section class="letter-preview" aria-labelledby="{id}-heading">
  <h3 id="{id}-heading" class="letter-preview__heading">
    {states.length > 1 ? `Your letters to ${states.length} states` : "Your letter"}
  </h3>

  {#if !language}
    <p class="letter-preview__note">Loading the letter…</p>
  {:else if !current}
    <p class="letter-preview__note">Choose an agency to see the letter it gets.</p>
  {:else}
    {#if states.length > 1}
      <div class="letter-preview__tabs" role="tablist" aria-labelledby="{id}-heading">
        {#each states as { state }, index (state.id)}
          <button
            type="button"
            role="tab"
            id="{id}-tab-{state.id}"
            class="letter-preview__tab"
            aria-selected={state.id === current.state.id}
            aria-controls="{id}-panel"
            tabindex={state.id === current.state.id ? 0 : -1}
            onclick={() => choose(state.id)}
            onkeydown={(event) => tabKeydown(event, index)}
          >
            {state.name}{#if state.id in letters}<span class="letter-preview__written">, edited</span>{/if}
          </button>
        {/each}
      </div>
    {/if}

    <div
      class="letter-preview__panel"
      id="{id}-panel"
      role={states.length > 1 ? "tabpanel" : undefined}
      aria-labelledby={states.length > 1 ? `${id}-tab-${current.state.id}` : undefined}
    >
      <p class="letter-preview__agency">To {agencyNames(current.agencies)}</p>
      <div class="letter-preview__for">
        <label for="{id}-for">Preview for</label>
        <select
          id="{id}-for"
          value={previewed ? String(previewed.id) : EVERY}
          onchange={(event) => (previews[current.state.id] = event.currentTarget.value)}
        >
          {#each current.agencies as agency (agency.id)}
            <option value={String(agency.id)}>{agency.name}</option>
          {/each}
          {#if current.agencies.length > 1}
            <option value={EVERY}>Every {current.state.name} agency</option>
          {/if}
        </select>
      </div>

      {#if text == null}
        <p class="letter-preview__note">There’s no template language for {previewed?.name ?? current.state.name} yet.</p>
      {:else}
        {#key current.state.id}
          <div
            class="letter-preview__editor"
            use:letterEditor={{
              text,
              template,
              values,
              docs,
              descriptions,
              label: `Letter to ${current.state.name} agencies`,
              onchange: (changed) => onletter(current.state.id, changed),
            }}
          ></div>
        {/key}
      {/if}

      {#if written}
        <p class="letter-preview__note">
          You changed this letter, so {current.agencies.length > 1 ? "these agencies get" : "this agency gets"} your
          version instead of our template language for {current.state.name}. Undo your changes to use the template
          language again.
        </p>
      {:else if previewed && ownTemplates.includes(previewed)}
        <p class="letter-preview__note">
          {previewed.name} has its own template language. If you change this letter, every agency here gets your
          version.
        </p>
      {:else if ownTemplates.length}
        <p class="letter-preview__note">
          {agencyNames(ownTemplates)}
          {ownTemplates.length > 1 ? "have their" : "has its"} own template language. Choose
          {ownTemplates.length > 1 ? "one" : "it"} to preview {ownTemplates.length > 1 ? "its" : "that"} letter.
        </p>
      {/if}
      {#if proxied.length}
        <p class="letter-preview__note">
          Only state residents can file with {agencyNames(proxied)}, so one of our volunteer filers in
          {current.state.name} sends it for you.
        </p>
      {/if}
    </div>
  {/if}
</section>
