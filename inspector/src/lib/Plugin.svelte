<script lang="ts">
	import { origins } from './origins.svelte';

	// The name of a plugin, with the colour of whose it is
	let { name }: { name: string } = $props();

	const it = $derived(origins.get(name));
</script>

<span class="badge {it?.origin ?? ''}" title={it ? `${it.origin === 'project' ? 'of this project' : `from ${it.from}`}: ${it.dir}` : undefined}>{name}</span>
