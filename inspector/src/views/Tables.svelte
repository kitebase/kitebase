<script lang="ts">
	import { onMount } from 'svelte';
	import { api, type TableSummary } from '../lib/api';
	import { href } from '../lib/router.svelte';
	import { origins } from '../lib/origins.svelte';
	import Plugin from '../lib/Plugin.svelte';
	import SortHead from '../lib/SortHead.svelte';
	import { Sorter } from '../lib/sorter.svelte';

	let tables = $state<TableSummary[] | null>(null);
	let error = $state('');
	let query = $state('');

	onMount(() => {
		api.tables().then((t) => (tables = t)).catch((e) => (error = e.message));
	});

	const sort = new Sorter<TableSummary>({
		Table: (t) => t.name,
		Label: (t) => t.label,
		'Declared by': (t) => t.plugins.join(' '),
		Mixins: (t) => t.mixins.join(' '),
		Columns: (t) => t.columns,
	});

	const filtered = $derived(
		(tables ?? []).filter((t) => {
			if (!origins.shows(t.plugins)) return false;
			const q = query.trim().toLowerCase();
			return !q || `${t.name} ${t.label ?? ''} ${t.plugins.join(' ')}`.toLowerCase().includes(q);
		})
	);
</script>

<h1>Tables</h1>
{#if error}
	<p class="muted">{error}</p>
{:else if tables}
	<input class="search" placeholder="Filter by name, label or plugin" bind:value={query} />
	<table class="grid" style="margin-top: .75rem">
		<thead><tr>{#each Object.keys(sort.keys) as name (name)}<SortHead {sort} {name} />{/each}</tr></thead>
		<tbody>
			{#each sort.apply(filtered) as t (t.name)}
				<tr>
					<td class="mono"><a href={href('tables', t.name)}>{t.name}</a></td>
					<td>{t.label ?? ''}</td>
					<td>{#each t.plugins as p (p)}<Plugin name={p} />{/each}</td>
					<td>{#each t.mixins as m (m)}<span class="badge">{m}</span>{/each}</td>
					<td>{t.columns}</td>
				</tr>
			{:else}
				<tr><td colspan="5" class="faint small">Nothing here{origins.mine ? ' of the project' : ''}</td></tr>
			{/each}
		</tbody>
	</table>
{:else}
	<p class="muted">Loading...</p>
{/if}
