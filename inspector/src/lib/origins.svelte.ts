/**
 * Whose each plugin is: of the project, of another repository, of the core. The
 * application says it once, and every badge and the filter of the page read it here.
 */
import type { AppSummary, Origin } from './api';

class Origins {
	private of = $state<Record<string, { origin: Origin; from: string; dir: string }>>({});
	/** Only what the project writes, or writes into. */
	mine = $state(false);

	load(summary: AppSummary) {
		this.of = Object.fromEntries(summary.plugins.map((p) => [p.name, { origin: p.origin, from: p.from, dir: p.dir }]));
	}

	get(plugin: string) {
		return this.of[plugin] ?? null;
	}

	/** Whether the filter leaves in what these plugins write. */
	shows(plugins: string[]): boolean {
		return !this.mine || plugins.some((p) => this.of[p]?.origin === 'project');
	}

	showsOrigin(origin: Origin | undefined): boolean {
		return !this.mine || origin === 'project';
	}
}

export const origins = new Origins();
