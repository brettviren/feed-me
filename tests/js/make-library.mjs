// Write a large feed-me JSONL library for stressing the PWA: the import fodder (22 recipes, 139 ingredients, 13 equipment, its user and
// records) plus N synthetic recipes, each with its own lineage and a correct ID.   node tests/js/make-library.mjs 5000 > big.jsonl
import { fodderLines, syntheticRecipes } from './synth.mjs';

const n = Number(process.argv[2] ?? 5000);
if (!Number.isInteger(n) || n < 0) { console.error('usage: node tests/js/make-library.mjs [number of synthetic recipes] > library.jsonl'); process.exit(2); }
const out = [];
for (const l of fodderLines()) out.push(JSON.stringify(l));
for (const l of await syntheticRecipes(n)) out.push(JSON.stringify(l));
process.stdout.write(out.join('\n') + '\n');
