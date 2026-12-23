// Look at every page of Setup as a person meets it, in a private headless Chrome.
//   node page_sweep.mjs http://127.0.0.1:18765 [PICTURES_DIR]
// At three widths, light and dark, in every state of Home and at every question it checks that
//   1. every control gets the click at its place (a picture does not show that something lies over a button),
//   2. every text has its contrast against what lies under it (4.5:1, large text 3:1),
//   3. nothing is wider than the window.
// Exit 1 names each fault. It presses nothing and saves nothing. PICTURES_DIR gets a picture of each place.
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [url, pictures] = process.argv.slice(2);
const chromePath = process.env.CHROME || ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', '/usr/bin/google-chrome', '/usr/bin/chromium'].find(existsSync);
if (!url || !chromePath) { console.error('usage: node page_sweep.mjs URL [PICTURES_DIR]   (CHROME=<path> when Chrome is elsewhere)'); process.exit(2); }

const OFF = { running: false, ready: false }, WAITS = { running: true, ready: false };
const READY = { running: true, ready: true, state: 'IDLE', microphone: 'Headset Microphone' };
const HOME = {
  'off': OFF,
  'after a crash': { ...OFF, crashed_at: 1766400000 },
  'starting': WAITS,
  'no microphone': { ...WAITS, waiting_for: 'mic' },
  'no internet': { ...WAITS, waiting_for: 'speech' },
  'a first download': { ...WAITS, waiting_for: 'speech-download' },
  'keys in use': { ...WAITS, waiting_for: 'hotkeys', waiting_detail: 'Another app already uses Ctrl + `.' },
  'a permission': { ...OFF, permission: { code: 'macos_accessibility', label: 'Accessibility', program: 'Odicto', message: 'Odicto needs it to write your words.', quit_and_reopen: true } },
  'ready': READY,
  'notices': { ...READY, crashed_at: 1766400000, update: { version: '99.0.0', state: 'ready' }, notices: [
    { code: 'ai_key', message: 'AI answers are off until you add your Groq key.', view: 'connections' },
    { code: 'gpu', message: 'The graphics card is not used.', view: 'speech' }] },
};
const PAGES = ['subtitles', 'settings', 'speech', 'controls', 'ai', 'polish', 'prompt', 'connections', 'appearance', 'updates', 'system'];
const QUESTIONS = ['languages', 'listen', 'keys', 'ai', 'account'];

// These three run in the page.
function answerStatus() {   // Home shows the state that the sweep asks for
  const real = window.fetch;
  window.fetch = function (path) {
    const answer = real.apply(this, arguments);
    if (!window.SWEEP || String(path).split('?')[0] !== '/status') return answer;
    return answer.then((reply) => reply.json()).then((status) => new Response(JSON.stringify({ ...status, ...window.SWEEP }), { headers: { 'Content-Type': 'application/json' } }));
  };
}
function covered(root) {
  const bad = [];
  let seen = 0;
  for (const node of root.querySelectorAll('button, a[href], input:not([type=hidden]), select, textarea, summary, [role=button], [role=radio], [role=switch], [role=option], [tabindex="0"]')) {
    if (node.disabled || node.id === 'skip_link' || node.closest('[inert]') || !node.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    node.scrollIntoView({ block: 'center', behavior: 'instant' });
    const box = node.getBoundingClientRect();
    if (box.width < 3 || box.height < 3) continue;
    seen++;
    const over = new Set();
    for (const [across, down] of [[.5, .5], [.12, .5], [.88, .5], [.5, .2], [.5, .8]]) {
      const hit = document.elementFromPoint(box.left + box.width * across, box.top + box.height * down);
      const own = hit && (node.contains(hit) || hit.closest('label')?.contains(node) || node.closest('label')?.contains(hit));
      if (!own) over.add(hit ? hit.id || hit.className || hit.tagName : 'the edge of the window');
    }
    if (over.size) bad.push(`${node.id || node.className || node.tagName} "${node.textContent.replace(/\s+/g, ' ').trim().slice(0, 30)}" is under ${[...over].join(', ')}`);
  }
  scrollTo(0, 0);
  return { seen, bad };
}
function dim(root) {
  const pen = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), known = {}, bad = new Set();
  let seen = 0;
  const paint = (css) => {   // any CSS colour as [r, g, b, alpha]
    if (!known[css]) {
      pen.clearRect(0, 0, 1, 1); pen.fillStyle = css; pen.fillRect(0, 0, 1, 1);
      known[css] = [...pen.getImageData(0, 0, 1, 1).data].map((part) => part / 255);
    }
    return known[css];
  };
  const over = (top, under) => {
    const alpha = top[3] + under[3] * (1 - top[3]);
    return alpha ? [0, 1, 2].map((i) => (top[i] * top[3] + under[i] * under[3] * (1 - top[3])) / alpha).concat(alpha) : [0, 0, 0, 0];
  };
  const light = (colour) => colour.slice(0, 3).map((part) => part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4)
    .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i], 0);
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) {
    const words = walk.currentNode.nodeValue.trim(), node = walk.currentNode.parentElement, box = node.getBoundingClientRect();
    if (!words || box.width < 2 || box.height < 2 || !node.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue;
    if (node.closest('script, style, [aria-hidden="true"], [inert], :disabled, [aria-disabled="true"]')) continue;
    const style = getComputedStyle(node), size = parseFloat(style.fontSize), large = size >= 24 || (size >= 18.66 && style.fontWeight >= 700);
    if (style.clip === 'rect(0px, 0px, 0px, 0px)') continue;
    let ink = paint(style.color), ground = [0, 0, 0, 0];
    for (let part = node; part; part = part.parentElement) {
      const own = getComputedStyle(part), fill = paint(own.backgroundColor), fade = (colour) => [...colour.slice(0, 3), colour[3] * own.opacity];
      ink = fade(over(ink, fill)); ground = fade(over(ground, fill));
    }
    const [a, b] = [light(ink), light(ground)], ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    seen++;
    if (ratio < (large ? 3 : 4.5) - 0.005) bad.add(`"${words.slice(0, 40)}" has ${ratio.toFixed(2)}:1`);
  }
  return { seen, bad: [...bad] };
}
const CHECK = `(() => { ${covered} ${dim}
  const root = document.querySelector('dialog[open]') || document.querySelector('.overlay:not([hidden])') || document.body;
  const wide = document.documentElement.scrollWidth - innerWidth;
  return { controls: covered(root), texts: dim(root), wide }; })()`;

const profile = mkdtempSync(join(tmpdir(), 'odicto-sweep-'));
const chrome = spawn(chromePath, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
  '--no-default-browser-check', '--disable-extensions', '--hide-scrollbars', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
const port = await new Promise((found, failed) => {
  let said = '';
  chrome.on('exit', () => failed(new Error('Chrome did not start: ' + said)));
  chrome.stderr.on('data', (part) => { said += part; const line = /ws:\/\/[^:]+:(\d+)/.exec(said); if (line) found(line[1]); });
});
const tab = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((one) => one.type === 'page');
const socket = new WebSocket(tab.webSocketDebuggerUrl);
await new Promise((open) => socket.addEventListener('open', open));
const waiting = new Map(), faults = [], missing = new Set();
let asked = 0;
socket.addEventListener('message', (event) => {
  const said = JSON.parse(event.data);
  if (said.id) { waiting.get(said.id)(said.result); waiting.delete(said.id); }
  else if (said.method === 'Runtime.exceptionThrown') faults.push('an error in the script: ' + (said.params.exceptionDetails.exception?.description || said.params.exceptionDetails.text));
});
const send = (method, params = {}) => new Promise((answer) => { waiting.set(++asked, answer); socket.send(JSON.stringify({ id: asked, method, params })); });
const pause = (ms) => new Promise((done) => setTimeout(done, ms));
const run = async (code) => {
  const { result, exceptionDetails } = await send('Runtime.evaluate', { expression: code, returnByValue: true, awaitPromise: true });
  if (exceptionDetails) throw new Error((exceptionDetails.exception?.description || exceptionDetails.text) + '\nin ' + code.slice(0, 200));
  return result.value;
};

let places = 0, controls = 0, texts = 0;
async function look(name) {
  const { controls: pressed, texts: read, wide } = await run(CHECK);
  places++; controls += pressed.seen; texts += read.seen;
  if (!read.seen) faults.push(name + ': nothing shows');
  for (const fault of [...pressed.bad, ...read.bad, ...(wide > 0 ? [`the page is ${wide} px wider than the window`] : [])]) faults.push(name + ': ' + fault);
  if (!pictures) return;
  const { data } = await send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(join(pictures, name.replace(/[^\w]+/g, '-') + '.png'), Buffer.from(data, 'base64'));
}

try {
  if (pictures) mkdirSync(pictures, { recursive: true });
  await send('Runtime.enable'); await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `(${answerStatus})()` });
  for (const width of [1200, 700, 390]) {
    for (const scheme of ['dark', 'light']) {
      const at = `, ${width} px, ${scheme}`;
      await send('Emulation.setDeviceMetricsOverride', { width, height: 860, deviceScaleFactor: 1, mobile: false });
      await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: scheme }] });
      await run('try { localStorage.clear(); } catch (e) {}');
      await send('Page.navigate', { url }); await pause(1200);
      if (await run('FIRST_MINUTE')) { await look('home, first minute' + at); await run("skipFirstMinute(); ''"); }
      for (const [name, state] of Object.entries(HOME)) {
        await run(`window.SWEEP = ${JSON.stringify(state)}; showView('overview'); pollStatus(); ''`); await pause(450);
        await look('home, ' + name + at);
      }
      for (const name of PAGES) {
        const shown = await run(`showView('${name}'); document.querySelectorAll('.view.active details').forEach((part) => { part.open = true; }); CURRENT_VIEW`); await pause(350);
        if (shown === name) await look(name + at);
        else missing.add(name);   // only a managed install has Updates
      }
      for (const name of QUESTIONS) {
        await run(`openSheet('${name}', false, 'groq'); ''`); await pause(450);
        await look('question, ' + name + at);
        await run("el('sheet').close(); ''"); await pause(300);
      }
    }
  }
} finally {
  socket.close(); chrome.removeAllListeners('exit');
  await new Promise((gone) => { chrome.on('exit', gone); chrome.kill(); });
  rmSync(profile, { recursive: true, force: true, maxRetries: 5 });
}
console.log(`${places} places, ${controls} controls, ${texts} texts: ${faults.length ? faults.length + ' faults' : 'ok'}`);
if (missing.size) console.log(`not in this Setup, so not checked: ${[...missing].join(', ')}`);
for (const fault of faults) console.log('  ' + fault);
process.exit(faults.length ? 1 : 0);
