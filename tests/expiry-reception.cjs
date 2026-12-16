const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');

function run(name, context) {
  const source = fs.readFileSync(require.resolve('../app/assets/' + name), 'utf8');
  vm.runInNewContext(source, {...context, window: context});
}

function camera(secure, media, detector) {
  const scan = {dataset: {reader: '/assets/zxing-0.21.3.min.js'}};
  const input = {focus() {}, dispatchEvent(e) { this.event = e.type; }};
  const status = {}, video = {play() {}};
  const dialog = {
    querySelector: selector => ({video, p: status, button: {}})[selector],
    showModal() { this.open = true; }, close() { this.open = false; this.onclose(); }
  };
  const scripts = [];
  const document = {
    addEventListener() {}, createElement: () => ({}),
    head: {append(script) { scripts.push(script.src); script.onload(); }},
    querySelector: selector => ({'#scan': scan, '#camera': dialog, '#expiry-search': input})[selector]
  };
  run('expiry-camera.js', {
    navigator: {mediaDevices: {getUserMedia: media}}, document, isSecureContext: secure,
    addEventListener() {}, Event, BarcodeDetector: detector,
    ZXing: {BrowserMultiFormatReader: class { decode() { return {getText: () => '000123'}; } }}
  });
  return {scan, input, status, scripts, dialog};
}

test('HTTPS y permiso denegado dejan disponible la entrada manual', async () => {
  const insecure = camera(false, () => assert.fail());
  await insecure.scan.onclick();
  assert.match(insecure.status.textContent, /HTTPS.*a mano/);
  const denied = camera(true, async () => { throw new DOMException('', 'NotAllowedError'); });
  await denied.scan.onclick();
  assert.match(denied.status.textContent, /Sin permiso.*a mano/);
  assert.deepEqual(denied.scripts, []);
});

test('lector nativo o local diferido, conserva ceros y apaga la cámara', async () => {
  class Detector {
    static getSupportedFormats() { return ['ean_13']; }
    detect() { return [{rawValue: '000456'}]; }
  }
  for (const native of [Detector, undefined]) {
    let stopped = false;
    const stream = {getTracks: () => [{stop() { stopped = true; }}]};
    const {scan, input, scripts} = camera(true, () => stream, native);
    assert.deepEqual(scripts, []);
    await scan.onclick();
    assert.deepEqual(scripts, native ? [] : ['/assets/zxing-0.21.3.min.js']);
    assert.equal(input.value, native ? '000456' : '000123');
    assert.equal(input.event, 'input');
    assert.ok(stopped);
  }
});

test('resumen global manual, sin notas ni envíos al abrir', async () => {
  let shared;
  const nodes = {};
  const find = key => nodes[key] ??= {querySelector: find, querySelectorAll: () => [], replaceChildren() {}};
  find('.expiries').dataset = {report: '{"items":[]}', reasons: '{}'};
  find('#expiry-search').closest = () => ({});
  find('#preview').showModal = () => {};
  const report = {today: '2026-12-01', items: [
    {days: -1, product: {name: 'Té & miel'}, notes: 'privado', expires_on: '2026-11-30'},
    {days: 60, notice_days: 60, product: {name: 'Leche'}, lot: 'A1', expires_on: '2027-01-30'}
  ]};
  run('expiries.js', {
    document: {querySelector: find}, location: {search: '?producto=7'}, URLSearchParams,
    AppSuggestions: {attach() {}}, navigator: {share: ({text}) => { shared = text; }},
    fetch: async url => {
      assert.equal(url, '/vencimientos?franja=alerts');
      return {ok: true, json: () => report};
    }
  });
  await find('#share').onclick();
  assert.equal(shared, undefined);
  const url = new URL(find('a').href);
  assert.equal(url.origin, 'https://wa.me');
  assert.match(url.searchParams.get('text'), /Vencidos.*Té & miel.*en aviso.*Leche.*A1/s);
  assert.doesNotMatch(url.searchParams.get('text'), /privado/);
  await find('[data-send]').onclick();
  assert.equal(shared, url.searchParams.get('text'));
});
