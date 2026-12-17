<script>
  /**
   * A tab for each letter the chosen agencies get: one per state, then one per
   * locality with template language of its own. Each holds the letter in an
   * editor, where the requester can change it and preview it as each agency
   * gets it.
   */
  import { tick } from "svelte";

  import { agencyValues, groupName, groupsOf, groupText, isProxied, sharedValues } from "../js/letter";
  import { letterEditor } from "../js/letterEditor";

  let { id, onletter } = $props();

  let language = $state(null);
  let docs = $state("");
  let letters = $state({});
  let noProxy = $state(false);
  let selected = $state(null);
  /** The agency each group's letter is previewed for, by group id, or EVERY */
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

  let groups = $derived(language ? groupsOf(language) : []);
  let current = $derived(groups.find(({ group }) => group.id === selected) ?? groups[0]);
  let name = $derived(current ? groupName(current.group, current.agencies) : "");
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let previewed = $derived.by(() => {
    if (!current) return null;
    const choice = previews[current.group.id];
    if (choice === EVERY && current.agencies.length > 1) return null;
    return current.agencies.find((agency) => String(agency.id) === choice) ?? current.agencies[0];
  });
  let values = $derived(
    previewed ? agencyValues(previewed, noProxy) : current ? sharedValues(current.agencies, noProxy) : {},
  );
  let text = $derived(current ? groupText(language, current.group, letters) : null);
  let template = $derived(current ? groupText(language, current.group, {}) : null);
  let written = $derived(current ? current.group.id in letters : false);
  let proxied = $derived(current ? current.agencies.filter((agency) => isProxied(agency, noProxy)) : []);

  function agencyNames(agencies) {
    return list.format(agencies.map((agency) => agency.name));
  }

  async function choose(groupId, focus = false) {
    selected = groupId;
    if (focus) {
      await tick();
      document.getElementById(`${id}-tab-${groupId}`)?.focus();
    }
  }

  function tabKeydown(event, index) {
    const last = groups.length - 1;
    const moves = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    };
    if (event.key in moves) {
      event.preventDefault();
      choose(groups[moves[event.key]].group.id, true);
    }
  }
</script>

<section class="letter-preview" aria-labelledby="{id}-heading">
  <h3 id="{id}-heading" class="letter-preview__heading">
    {groups.length > 1 ? `Your ${groups.length} letters` : "Your letter"}
  </h3>

  {#if !language}
    <p class="letter-preview__note">Loading the letter…</p>
  {:else if !current}
    <p class="letter-preview__note">Choose an agency to see the letter it gets.</p>
  {:else}
    {#if groups.length > 1}
      <div class="letter-preview__tabs" role="tablist" aria-labelledby="{id}-heading">
        {#each groups as { group, agencies }, index (group.id)}
          <button
            type="button"
            role="tab"
            id="{id}-tab-{group.id}"
            class="letter-preview__tab"
            aria-selected={group.id === current.group.id}
            aria-controls="{id}-panel"
            tabindex={group.id === current.group.id ? 0 : -1}
            onclick={() => choose(group.id)}
            onkeydown={(event) => tabKeydown(event, index)}
          >
            {groupName(group, agencies)}{#if group.id in letters}<span class="letter-preview__written">, edited</span>{/if}
          </button>
        {/each}
      </div>
    {/if}

    <div
      class="letter-preview__panel"
      id="{id}-panel"
      role={groups.length > 1 ? "tabpanel" : undefined}
      aria-labelledby={groups.length > 1 ? `${id}-tab-${current.group.id}` : undefined}
    >
      <p class="letter-preview__agency">To {agencyNames(current.agencies)}</p>
      <div class="letter-preview__for">
        <label for="{id}-for">Preview for</label>
        <select
          id="{id}-for"
          value={previewed ? String(previewed.id) : EVERY}
          onchange={(event) => (previews[current.group.id] = event.currentTarget.value)}
        >
          {#each current.agencies as agency (agency.id)}
            <option value={String(agency.id)}>{agency.name}</option>
          {/each}
          {#if current.agencies.length > 1}
            <option value={EVERY}>Every {name} agency</option>
          {/if}
        </select>
      </div>

      {#if text == null}
        <p class="letter-preview__note">There’s no template language for {name} yet.</p>
      {:else}
        {#key current.group.id}
          <div
            class="letter-preview__editor"
            use:letterEditor={{
              text,
              template,
              values,
              docs,
              descriptions,
              label: `${name} letter`,
              onchange: (changed) => onletter(current.group.id, changed),
            }}
          ></div>
        {/key}
      {/if}

      {#if written}
        <p class="letter-preview__note">
          You changed this letter, so {current.agencies.length > 1 ? "these agencies get" : "this agency gets"} your
          version instead of our template language for {name}. Undo your changes to use the template
          language again.
        </p>
      {/if}
      {#if proxied.length}
        <p class="letter-preview__note">
          Only state residents can file with {agencyNames(proxied)}, so one of our volunteer filers sends it for
          you.
        </p>
      {/if}
    </div>
  {/if}
</section>
