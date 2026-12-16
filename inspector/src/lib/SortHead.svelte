<script lang="ts" generics="T">
	import type { Sorter } from './sorter.svelte';

	// The heading of a column its sorter knows by this name
	let { sort, name, label = name }: { sort: Sorter<T>; name: string; label?: string } = $props();

	const here = $derived(sort.by === name);
</script>

<th aria-sort={here ? (sort.down ? 'descending' : 'ascending') : undefined}>
	<button type="button" onclick={() => sort.click(name)}>{label}<span class="mark" aria-hidden="true">{#if here}{#if sort.down}&#9660;{:else}&#9650;{/if}{/if}</span></button>
</th>

<style>
	button { background: none; border: 0; padding: 0; font: inherit; color: inherit; cursor: pointer; white-space: nowrap; }
	button:hover { color: var(--text); }
	.mark { display: inline-block; width: 1em; margin-left: .25rem; font-size: 9px; }
</style>
