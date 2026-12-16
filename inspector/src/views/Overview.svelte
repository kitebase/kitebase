<script lang="ts">
	import type { AppSummary, PluginInfo } from '../lib/api';
	import PluginName from '../lib/Plugin.svelte';
	import { origins } from '../lib/origins.svelte';
	import SortHead from '../lib/SortHead.svelte';
	import { Sorter } from '../lib/sorter.svelte';

	let { summary }: { summary: AppSummary | null } = $props();

	const sort = new Sorter<PluginInfo>({
		Plugin: (p) => p.name,
		From: (p) => p.from,
		'Depends on': (p) => p.depends_on.length,
		'Data files': (p) => p.data_files.length,
		Python: (p) => p.sources.length,
		Directory: (p) => p.dir,
	});
</script>

{#if summary}
	<h1>{summary.app.name ?? 'Application'}</h1>
	<p class="muted">{summary.app.description ?? ''} <span class="faint mono">{summary.root}</span></p>

	<div class="counts">
		{#each Object.entries(summary.counts) as [what, n] (what)}
			<div class="card"><div class="n">{n}</div><div class="small muted">{what}</div></div>
		{/each}
	</div>

	<h2>Plugins{#if !sort.by}, in load order{/if}</h2>
	<table class="grid">
		<thead><tr>{#each Object.keys(sort.keys) as name (name)}<SortHead {sort} {name} />{/each}</tr></thead>
		<tbody>
			{#each sort.apply(summary.plugins.filter((p) => origins.shows([p.name]))) as p (p.name)}
				<tr>
					<td><strong>{p.name}</strong> <span class="faint small">{p.version ?? ''}</span>
						{#if p.description}<div class="small muted">{p.description}</div>{/if}</td>
					<td><span class="badge {p.origin}">{p.from}</span></td>
					<td>{#each p.depends_on as d (d)}<PluginName name={d} />{/each}</td>
					<td class="mono small">{p.data_files.join(', ')}</td>
					<td class="mono small">{p.sources.join(', ')}</td>
					<td class="mono small faint">{p.dir}</td>
				</tr>
			{/each}
		</tbody>
	</table>
{:else}
	<p class="muted">Loading...</p>
{/if}

<style>
	.counts { display: flex; gap: .75rem; flex-wrap: wrap; margin: 1rem 0; }
	.counts .card { min-width: 7rem; }
	.n { font-size: 1.4rem; font-weight: 600; }
</style>
