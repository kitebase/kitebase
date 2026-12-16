import { fill } from './link';

/**
 * The editor files are opened in: what this person chose, kept by the server in a
 * file of theirs (kitebase/inspector_editor.py).
 */
export interface EditorInfo {
	choice: string;
	/** Chosen for this project only. */
	here: boolean;
	everywhere: string;
	/** The file that keeps it. */
	path: string;
	editors: { id: string; label: string; link: string }[];
}

export const COPY = 'copy';

class Editor {
	info = $state<EditorInfo | null>(null);
	error = $state('');

	async load() {
		const res = await fetch('/api/editor');
		if (res.ok) this.info = await res.json();
	}

	async choose(choice: string, here: boolean) {
		const res = await fetch('/api/editor', { method: 'POST', body: JSON.stringify({ choice, here }) });
		const body = await res.json().catch(() => ({}));
		this.error = res.ok ? '' : (body.error ?? `${res.status}`);
		if (res.ok) this.info = body;
	}

	/** The link to a file, or null when the choice is to copy where it is. */
	href(file: string, line?: number): string | null {
		const choice = this.info?.choice ?? 'vscode';
		if (choice === COPY) return null;
		const known = this.info?.editors.find((e) => e.id === choice)?.link;
		return fill(known ?? (choice.includes('://') ? choice : 'vscode://file/{file}:{line}'), file, line);
	}
}

export const editor = new Editor();
