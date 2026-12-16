<script lang="ts">
	import type { Snippet } from 'svelte';
	import { editor } from './editor.svelte';

	// Opens a file where it says, in the editor chosen; or copies where it is
	let { file, line, children }: { file: string; line?: number; children: Snippet } = $props();

	const link = $derived(editor.href(file, line));
	let copied = $state(false);

	async function copy(e: Event) {
		e.stopPropagation();
		await navigator.clipboard.writeText(line ? `${file}:${line}` : file);
		copied = true;
		setTimeout(() => (copied = false), 1200);
	}
</script>

{#if link}
	<a class="small" href={link} onclick={(e) => e.stopPropagation()}>{@render children()}</a>
{:else}
	<button class="linkish small" title="Copy the path and the line" onclick={copy}>{#if copied}copied{:else}{@render children()}{/if}</button>
{/if}
