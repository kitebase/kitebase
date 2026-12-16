<script lang="ts">
	import { COPY, editor } from './editor.svelte';

	// The choice of the editor: made once, good for every project, or for this one only
	const OTHER = 'other';
	const info = $derived(editor.info);
	const known = $derived(!!info && (info.choice === COPY || info.editors.some((e) => e.id === info.choice)));

	let writing = $state(false);
	let link = $state('');

	function pick(e: Event) {
		const value = (e.currentTarget as HTMLSelectElement).value;
		writing = value === OTHER;
		if (writing) link = known ? 'myeditor://open?file={file}&line={line}' : (info?.choice ?? '');
		else void editor.choose(value, info?.here ?? false);
	}

	async function keep(e: Event) {
		e.preventDefault();
		await editor.choose(link.trim(), info?.here ?? false);
		if (!editor.error) writing = false;
	}
</script>

{#if info}
	<div class="choice small">
		<label>Opens files in
			<select value={writing || !known ? OTHER : info.choice} onchange={pick}>
				{#each info.editors as e (e.id)}<option value={e.id}>{e.label}</option>{/each}
				<option value={COPY}>copy path and line</option>
				<option value={OTHER}>another...</option>
			</select>
		</label>
		{#if writing || !known}
			<form onsubmit={keep}>
				{#if writing}<input class="search mono" bind:value={link} aria-label="Link of the editor" /><button type="submit">Keep</button>
				{:else}<span class="mono muted">{info.choice}</span> <button type="button" class="linkish" onclick={() => { writing = true; link = info.choice; }}>change</button>{/if}
			</form>
		{/if}
		<label><input type="checkbox" checked={info.here}
			onchange={(e) => editor.choose(e.currentTarget.checked ? info.choice : info.everywhere, e.currentTarget.checked)} /> for this project only</label>
		{#if editor.error}<p class="error">{editor.error}</p>{/if}
		<p class="faint path" title={info.path}>{info.path}</p>
	</div>
{/if}

<style>
	.choice { display: flex; flex-direction: column; gap: .4rem; }
	select, .search { width: 100%; }
	form { display: flex; flex-direction: column; gap: .3rem; align-items: flex-start; }
	.error { color: var(--error); margin: 0; }
	.path { margin: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; direction: rtl; text-align: left; }
</style>
