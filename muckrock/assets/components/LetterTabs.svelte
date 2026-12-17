<script>
  /**
   * A tab for each letter the chosen agencies get, named for its jurisdiction:
   * one per state, then one per locality with template language of its own.
   * Each holds the letter in an editor, read-only until the requester chooses
   * to customize it, showing it as each agency gets it or as the template it
   * starts from.
   */
  import { tick } from "svelte";

  import { agencyValues, groupsOf, groupText, isProxied } from "../js/letter";
  import { letterEditor } from "../js/letterEditor";

  let { id, onletter } = $props();

  let language = $state(null);
  let docs = $state("");
  let letters = $state({});
  let noProxy = $state(false);
  let selected = $state(null);
  /** The agency each group's letter is shown to, by group id, or TEMPLATE */
  let previews = $state({});

  const TEMPLATE = "template";
  /** The groups whose letters the requester chose to customize, by group id */
  let customizing = $state({});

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
  let name = $derived(current?.group.name ?? "");
  let descriptions = $derived(Object.fromEntries((language?.tags ?? []).map((tag) => [tag.name, tag.description])));
  let previewed = $derived.by(() => {
    if (!current) return null;
    const choice = previews[current.group.id];
    if (choice === TEMPLATE) return null;
    return current.agencies.find((agency) => String(agency.id) === choice) ?? current.agencies[0];
  });
  let values = $derived(previewed ? agencyValues(previewed, noProxy) : {});
  let text = $derived(current ? groupText(language, current.group, letters) : null);
  let template = $derived(current ? groupText(language, current.group, {}) : null);
  let written = $derived(current ? current.group.id in letters : false);
  // Stays editable once customized, so undoing back to the template doesn't lock it mid-edit
  let editable = $derived(current ? written || !!customizing[current.group.id] : false);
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
        {#each groups as { group }, index (group.id)}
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
            {group.name}{#if group.id in letters}<span class="letter-preview__written">, edited</span>{/if}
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
      <div class="letter-preview__to">
        <label for="{id}-to">To</label>
        <select
          id="{id}-to"
          value={previewed ? String(previewed.id) : TEMPLATE}
          onchange={(event) => (previews[current.group.id] = event.currentTarget.value)}
        >
          {#each current.agencies as agency (agency.id)}
            <option value={String(agency.id)}>{agency.name}</option>
          {/each}
          <option value={TEMPLATE}>Any {name} agency (template)</option>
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
              editable,
              onchange: (changed) => {
                onletter(current.group.id, changed);
                customizing[current.group.id] = true;
              },
            }}
          ></div>
        {/key}
        {#if !editable}
          <div class="letter-preview__actions">
            <button
              type="button"
              class="letter-preview__customize"
              onclick={() => (customizing[current.group.id] = true)}
            >
              Customize letter
            </button>
          </div>
        {/if}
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
