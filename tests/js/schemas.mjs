// The schema documents for Node tests: read from where Python keeps them (the browser fetches the same files from the shell's schema/ folder).
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { makeSchemas } from '../../src/feed_me/pwa/js/core/validate.js';

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), '../../src/feed_me/schema/g1');
const json = f => JSON.parse(fs.readFileSync(path.join(ROOT, f), 'utf8'));
export const readJson = f => json(f);
const names = ['body.json', 'defs.json', 'draft.json', 'final.json', 'graph.json'];
export const schemas = makeSchemas({ docs: Object.fromEntries(names.map(n => [n, json('json/' + n)])), canon: json('canon.json'), units: json('units.json') });
