/** The link that opens a file, from the form an editor gives its own. */

/** The path as a link takes it: slashes forward, each piece escaped, the colon of a
 *  Windows drive left as it is. */
export function linkPath(file: string): string {
	return file.replaceAll('\\', '/').split('/').map((p) => (/^[A-Za-z]:$/.test(p) ? p : encodeURIComponent(p))).join('/');
}

export function fill(link: string, file: string, line?: number): string {
	const path = linkPath(file);
	// `name://file/{file}`: the slash is there already, and a path of Unix brings its own
	const at = link.includes('/{file}') && path.startsWith('/') ? path.slice(1) : path;
	return link.replaceAll('{file}', at).replaceAll('{line}', String(line ?? 1));
}
