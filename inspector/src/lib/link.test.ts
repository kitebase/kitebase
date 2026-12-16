import assert from 'node:assert/strict';
import { test } from 'node:test';
import { fill } from './link.ts';

const CODE = 'vscode://file/{file}:{line}';
const OPEN = 'pycharm://open?file={file}&line={line}';

test('a path of Unix brings its own slash', () => {
	assert.equal(fill(CODE, '/home/ann/shop/model.yaml', 12), 'vscode://file/home/ann/shop/model.yaml:12');
	assert.equal(fill(OPEN, '/home/ann/shop/model.yaml', 12), 'pycharm://open?file=/home/ann/shop/model.yaml&line=12');
});

test('a path of Windows keeps its drive and turns its slashes', () => {
	assert.equal(fill(CODE, 'C:\\work\\shop\\model.yaml', 12), 'vscode://file/C:/work/shop/model.yaml:12');
	assert.equal(fill(OPEN, 'C:\\work\\shop\\model.yaml'), 'pycharm://open?file=C:/work/shop/model.yaml&line=1');
});

test('what means something in a link is escaped', () => {
	assert.equal(fill(CODE, '/a b/[id]#1&2.yaml', 3), 'vscode://file/a%20b/%5Bid%5D%231%262.yaml:3');
});
