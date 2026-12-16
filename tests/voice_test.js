// Runs the page script against a stub DOM and speech API: node tests/voice_test.js
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const els = {};
const made = [];
const el = () => ({classList: {add() {}, remove() {}}, scrollIntoView() {}, children: [], dataset: {},
  appendChild(c) { c.parent = this; this.children.push(c); },
  remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }});
let rec, starts = 0;
const ctx = {
  console: {warn() {}, error() {}},
  document: {getElementById: id => els[id] = els[id] || el(), createElement: () => made[made.push(el()) - 1]},
  window: {speechSynthesis: {getVoices: () => [], cancel() {}, speak: u => u.onend()},
           SpeechRecognition: function () { rec = this; this.start = () => starts++; this.stop = () => {}; }},
  SpeechSynthesisUtterance: function () {},
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(__dirname + '/../static/index.html', 'utf8').split('<script>')[1].split('</script>')[0], ctx);
ctx.showCard({demo_otp: '123456'});
assert.ok(made.some(d => String(d.textContent).includes('123456')), 'demo code is shown');
const shown = () => els.cards.children.map(d => d.textContent);
els.cards.children.length = 0;
ctx.render([{request_id: 'r1', kind: 'return', product: 'X'}]);
ctx.render([{escalated: true}, {escalated: true}]);
assert.strictEqual(shown().length, 2, 'Confirm survives later cards, duplicates removed');
ctx.render([{request_id: 'r2', kind: 'cancel', product: 'Y'}]);
assert.strictEqual(shown().length, 1, 'newer proposal replaces older button');
const spoken = [];
ctx.window.speechSynthesis.speak = u => spoken.push(u);
let reopened = 0;
ctx.speakAgentResponse('a', () => reopened++);
ctx.speakAgentResponse('b', () => reopened++);
spoken[0].onerror(); spoken[1].onend();
assert.strictEqual(reopened, 1);
ctx.window.speechSynthesis.speak = u => u.onend();
ctx.startCall();
assert.strictEqual(starts, 1);
rec.onerror({error: 'aborted'});
assert.strictEqual(starts, 2);
rec.onerror({error: 'not-allowed'});
rec.onend();
assert.strictEqual(starts, 2);
assert.match(els.liveUtterance.innerText, /type instead/);
console.log('voice checks passed');
