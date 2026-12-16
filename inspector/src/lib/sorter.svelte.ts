/**
 * The order of a table, chosen on its headings: a click sorts by a column, the
 * second one turns it over, the third goes back to the order the data came in,
 * which often says something (the load order of the plugins).
 *
 * Each column gives what to compare, which is not always what it shows: a count
 * is a number, a list of plugins their names, a severity its weight.
 */
export type Value = string | number | null | undefined;

const words = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

export class Sorter<T> {
	by = $state<string | null>(null);
	down = $state(false);

	constructor(readonly keys: Record<string, (row: T) => Value>) {}

	click(name: string) {
		if (this.by !== name) [this.by, this.down] = [name, false];
		else if (!this.down) this.down = true;
		else [this.by, this.down] = [null, false];
	}

	/** The rows in the chosen order; those that compare equal keep theirs. */
	apply(rows: T[]): T[] {
		if (this.by === null) return rows;
		const key = this.keys[this.by];
		const turn = this.down ? -1 : 1;
		return [...rows].sort((a, b) => turn * compare(key(a), key(b)));
	}
}

/** Numbers as numbers, words as a person orders them, what is missing first. */
export function compare(a: Value, b: Value): number {
	const noA = a === null || a === undefined || a === '';
	const noB = b === null || b === undefined || b === '';
	if (noA || noB) return Number(noB) - Number(noA);
	if (typeof a === 'number' && typeof b === 'number') return a - b;
	return words.compare(String(a), String(b));
}
