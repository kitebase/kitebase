<script lang="ts">
	import { onMount } from 'svelte';
	import { api, type Issue, type Severity } from '../lib/api';
	import { href } from '../lib/router.svelte';
	import { origins } from '../lib/origins.svelte';
	import Plugin from '../lib/Plugin.svelte';
	import SortHead from '../lib/SortHead.svelte';
	import { Sorter } from '../lib/sorter.svelte';

	let issues = $state<Issue[] | null>(null);
	let error = $state('');
	let query = $state('');
	let shown = $state<Record<Severity, boolean>>({ error: true, warning: true, info: false });

	// The roots of the tree: a path under one of them opens its node
	let roots = $state<Set<string>>(new Set());

	onMount(() => {
		api.issues().then((i) => (issues = i)).catch((e) => (error = e.message));
		api.roots().then((r) => (roots = new Set(r.map((x) => x.name)))).catch(() => {});
	});

	const weight: Record<Severity, number> = { error: 0, warning: 1, info: 2 };
	const sort = new Sorter<Issue>({
		Severity: (i) => weight[i.severity],
		Code: (i) => i.code,
		Where: (i) => i.path,
		Message: (i) => i.message,
		Plugin: (i) => i.plugins.join(' '),
	});

	const inTree = (path: string) => roots.has(path.split(/[.[]/)[0]);

	const count = (s: Severity) => issues?.filter((i) => i.severity === s).length ?? 0;

	const filtered = $derived(
		(issues ?? []).filter((i) => {
			if (!shown[i.severity] || !origins.shows(i.plugins)) return false;
			const q = query.trim().toLowerCase();
			return !q || `${i.code} ${i.path} ${i.message} ${i.plugins.join(' ')}`.toLowerCase().includes(q);
		})
	);
</script>

<h1>Issues</h1>
<p class="muted small">What <code>kitebase check</code> says of the application as it is now.</p>

{#if error}
	<p class="muted">{error}</p>
{:else if issues}
	<div class="bar">
		{#each ['error', 'warning', 'info'] as const as s (s)}
			<label><input type="checkbox" bind:checked={shown[s]} /> {s} ({count(s)})</label>
		{/each}
		<input class="search" placeholder="Filter by code, path, message or plugin" bind:value={query} />
	</div>
	<table class="grid">
		<thead><tr>{#each Object.keys(sort.keys) as name (name)}<SortHead {sort} {name} />{/each}</tr></thead>
		<tbody>
			{#each sort.apply(filtered) as i, n (n)}
				<tr>
					<td><span class="badge {i.severity}">{i.severity}</span></td>
					<td class="mono small">{i.code}</td>
					<td class="mono small">{#if inTree(i.path)}<a href={href('tree', i.path)}>{i.path}</a>{:else}{i.path}{/if}</td>
					<td class="small">{i.message}</td>
					<td>{#each i.plugins as p (p)}<Plugin name={p} />{/each}</td>
				</tr>
			{:else}
				<tr><td colspan="5" class="faint small">Nothing here{origins.mine ? ' of the project' : ''}</td></tr>
			{/each}
		</tbody>
	</table>
{:else}
	<p class="muted">Loading...</p>
{/if}

<style>
	.bar { display: flex; gap: 1rem; align-items: center; margin-bottom: .75rem; }
	.bar label { white-space: nowrap; }
</style>
