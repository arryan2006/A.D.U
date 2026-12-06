// Turns the chat page exported from adu.py (www/index.html) into the phone app's page:
// bundles Capacitor + the speech plugins next to it and loads them before the page's script.
// Run through `npm run web` (or `npm run sync`), never by hand.
import { readFileSync, writeFileSync, copyFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const www = join(root, 'www');
const nm = join(root, 'node_modules');
mkdirSync(join(www, 'vendor'), { recursive: true });

const vendor = {
  'capacitor.js': '@capacitor/core/dist/capacitor.js',
  'speech-recognition.js': '@capacitor-community/speech-recognition/dist/plugin.js',
  'text-to-speech.js': '@capacitor-community/text-to-speech/dist/plugin.js',
};
for (const [name, src] of Object.entries(vendor)) copyFileSync(join(nm, src), join(www, 'vendor', name));
copyFileSync(join(root, '..', 'assets', 'icon-192.png'), join(www, 'icon.png'));

const page = join(www, 'index.html');
let html = readFileSync(page, 'utf8');
html = html.replace('<link rel="manifest" href="manifest.webmanifest">\n', '');   // only the web server has one
const tags = Object.keys(vendor).map(n => `<script src="vendor/${n}"></script>`).join('\n');
if (!html.includes('\n<script>\n')) throw new Error('main <script> not found in index.html');
html = html.replace('\n<script>\n', `\n${tags}\n<script>\n`);
writeFileSync(page, html);
console.log('www/ ready for the phone app');
