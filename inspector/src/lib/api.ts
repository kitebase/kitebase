/**
 * The questions the page asks the server (kitebase/inspector.py), and the
 * shapes of the answers (kitebase/introspect.py). The answers describe the
 * application as it runs now: nothing is cached beyond the view that shows it.
 */

export type Severity = 'error' | 'warning' | 'info';

/** Whose a file is: what may be changed here, and what comes from elsewhere. */
export type Origin = 'project' | 'external' | 'core';

export interface Issue {
	severity: Severity;
	code: string;
	path: string;
	message: string;
	plugin: string | null;
	/** The plugins it concerns: the one named, or those that write the node. */
	plugins: string[];
}

export interface PluginInfo {
	name: string;
	version: string | null;
	description: string | null;
	depends_on: string[];
	dir: string;
	data_files: string[];
	sources: string[];
	origin: Origin;
	/** The repository it comes from. */
	from: string;
}

export interface AppSummary {
	app: { name?: string; version?: string; description?: string };
	root: string;
	plugins: PluginInfo[];
	counts: Record<string, number>;
}

/** What one plugin wrote at a place of one file, with its lines. */
export interface Layer {
	plugin: string;
	file: string;
	declared: unknown;
	line?: number;
	end?: number;
	text?: string;
}

export interface TypeStep {
	name: string;
	builtin: boolean;
	plugin: string | null;
	layers: Layer[];
}

export interface ColumnInfo {
	name: string;
	attributes: Record<string, unknown>;
	type: string | null;
	types: TypeStep[];
	origin: { kind: 'table' } | { kind: 'mixin'; type: string | null };
	layers: Layer[];
}

export interface TableSummary {
	name: string;
	label: string | null;
	plugins: string[];
	columns: number;
	mixins: string[];
}

export interface TableInfo {
	name: string;
	attributes: Record<string, unknown>;
	plugins: string[];
	layers: Layer[];
	columns: ColumnInfo[];
	used_by: { foreign_keys: string[]; views: string[]; pages: string[] };
}

export interface EndpointInfo {
	module: string;
	doc: string;
	docstring: string;
	file?: string;
	line?: number;
	origin?: Origin;
	from?: string;
}

export interface CatalogKey {
	type?: string;
	form?: string;
	list?: boolean;
	values?: string[];
	ref?: string;
	tokens?: string;
	derived?: boolean;
	doc?: string;
	see?: string;
}

export interface Catalog {
	roots: Record<string, string>;
	forms: Record<string, { doc?: string; see?: string; keys: Record<string, CatalogKey> }>;
	directives: Record<string, { family: string; doc: string; see?: string }>;
	tokens: Record<string, { doc: string; registry?: string; see?: string; names: Record<string, string> }>;
	uses: Record<string, { path: string; plugin: string | null; value: unknown }[]>;
}

/** A root of the merge: `tables`, `pages`, `roles`... */
export interface RootSummary {
	name: string;
	kind: 'map' | 'list' | 'value';
	count: number;
	plugins: string[];
	/** The module that reads the root; null when no loaded module does. */
	owner: string | null;
	/** Its nodes come as the client receives them (introspect.add_resolved). */
	resolved: boolean;
	/** Its nodes come with what the owner makes of them (introspect.add_detail). */
	detail: boolean;
}

export interface NodeChild {
	key: string;
	path: string;
	kind: 'map' | 'list' | 'value';
	summary: unknown;
	plugins: string[];
}

/** A cell of a block: a text, or one with a link to a node, a tone, a hint. */
export type Cell =
	| string
	| { text: string; path?: string; subject?: string; tone?: 'ok' | 'cond' | 'no' | 'faint'; title?: string };

/** What a plugin adds to the nodes of its root: links, or a table. */
export interface Block {
	title: string;
	doc?: string;
	links?: Cell[];
	columns?: string[];
	rows?: Cell[][];
}

/** A node of the merged tree as it runs, and the plugins that write it. */
export interface NodeInfo {
	path: string;
	trail: { key: string; path: string }[];
	kind: 'map' | 'list' | 'value';
	value: unknown;
	plugin: string | null;
	children: NodeChild[];
	layers: Layer[];
	layers_of: string;
	/** The node as the client receives it, and as a subject of the guard receives it. */
	resolved: {
		/** The endpoint that sends it. */
		via: string;
		subjects: string[];
		subject: string | null;
		refused?: string[];
		value?: unknown;
		error?: string;
	} | null;
	/** What the plugin of the root adds, when it does (introspect.add_detail). */
	detail: Block[] | null;
}

export interface SourceFile {
	plugin: string;
	file: string;
	text: string;
}

async function get<T>(path: string): Promise<T> {
	const res = await fetch(`/api/${path}`);
	const body = await res.json();
	if (!res.ok) throw new Error(body?.error ?? `${res.status}`);
	return body as T;
}

export const api = {
	app: () => get<AppSummary>('app'),
	issues: () => get<Issue[]>('issues'),
	catalog: () => get<Catalog>('catalog'),
	endpoints: () => get<Record<string, EndpointInfo>>('endpoints'),
	roots: () => get<RootSummary[]>('roots'),
	node: (path: string, subject?: string) =>
		get<NodeInfo>(`node?path=${encodeURIComponent(path)}${subject ? `&subject=${encodeURIComponent(subject)}` : ''}`),
	tables: () => get<TableSummary[]>('tables'),
	table: (name: string) => get<TableInfo>(`table/${encodeURIComponent(name)}`),
	source: (plugin: string, file: string) =>
		get<SourceFile>(`source/${encodeURIComponent(plugin)}/${encodeURIComponent(file)}`),
	version: () => get<{ stale: boolean; restart: boolean }>('version'),
	restart: () => fetch('/api/restart', { method: 'POST' })
};

/** The last pieces of a path, whatever its slashes. */
export const tail = (file: string, n: number) => file.split(/[\\/]/).slice(-n).join('/');
