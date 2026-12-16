'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(require.resolve('../app/assets/expiry-alerts.js'), 'utf8');

test('avisos por cuenta, control, fecha y franja entre cargas', async () => {
  const storage = new Map();
  const item = {id: 1, name: 'Alfajor X', expires_on: '2027-01-14'};
  const counter = {};
  const badge = {classList: {toggle(_, value) { badge.urgent = value; }}};
  const bell = {querySelector: () => badge, setAttribute(_, value) { this.label = value; }};
  async function load(items, user = 1, pathname = '/') {
    const messages = [];
    let refresh;
    vm.runInNewContext(source, {
      document: {
        querySelector: selector => selector === '.expiry-bell' ? bell : counter, addEventListener() {},
        createElement: () => ({append(text, link) { this.text = text; this.link = link; }})
      },
      window: {location: {pathname},
        addEventListener(event, handler) { if (event === 'pageshow') refresh = handler; },
        AppNotifications: {show: content => messages.push(content)}
      },
      navigator: {},
      localStorage: {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)},
      fetch: async () => ({ok: true, json: async () => ({items, user})})
    });
    await refresh();
    assert.equal(counter.hidden, !items.length);
    assert.equal(badge.hidden, !items.length);
    assert.equal(badge.urgent, items.some(item => item.days <= 7));
    assert.equal(bell.label, 'Avisos de vencimiento, ' + items.length + ' pendientes');
    return messages;
  }
  assert.equal((await load([])).length, 0);
  const month = {...item, stage: '30', days: 30};
  assert.match((await load([month]))[0].text, /Alfajor X vence en 30 días \(14\/01\/2027\)/);
  assert.equal((await load([{...month, days: 8}])).length, 0);
  assert.equal(counter.textContent, ' (1)');
  const late = {...item, stage: '7', days: 4};
  assert.equal((await load([late])).length, 1);
  assert.equal((await load([{...late, days: 0}])).length, 0);
  const expired = {...item, stage: 'overdue', days: -1};
  assert.equal((await load([expired])).length, 1);
  assert.equal((await load([expired])).length, 0);
  const group = [expired, {...late, id: 2}];
  const messages = await load(group, 2);
  assert.equal(messages.length, 1);
  assert.equal(messages[0].link.href, '/vencimientos/notificaciones');
  assert.equal(messages[0].link.textContent, 'Ver avisos');
  assert.equal((await load(Array(100).fill(month), 3, '/vencimientos/notificaciones')).length, 0);
  assert.equal(badge.textContent, '99+');
  assert.equal((await load(group, 2)).length, 0);
  assert.match((await load(group))[0].text, /vence en 4 días/);
  assert.equal((await load([{...late, id: 2, expires_on: '2027-01-15'}])).length, 1);
});
