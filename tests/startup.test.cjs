const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../ui/app.js'), 'utf8')
  .replace(/\binit\(\);\s*$/, 'globalThis.initialization = init();');

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

const tick = () => new Promise((resolve) => setImmediate(resolve));

function launcher({ check, relaunch = async () => {}, plugins = true } = {}) {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      const classes = new Set(['state-login']);
      elements.set(id, {
        value: '', textContent: '', innerHTML: '', disabled: false, style: {},
        events: {}, children: [],
        classList: {
          add: (...names) => names.forEach((name) => classes.add(name)),
          remove: (...names) => names.forEach((name) => classes.delete(name)),
          contains: (name) => classes.has(name),
        },
        addEventListener(name, callback) { this.events[name] = callback; },
        appendChild(child) { this.children.push(child); },
        querySelector() { return this.children[0]; },
        play: async () => {}, pause() {}, focus() {},
      });
    }
    return elements.get(id);
  }
  const listenerReady = deferred();
  const calls = [];
  let progress;
  const tauri = {
    core: { invoke: async (command) => {
      calls.push(command);
      if (command === 'auth_login') throw new Error('Test sign-in stopped');
      return { launcher_version: '0.1.0' };
    } },
    event: { listen: async (name, callback) => {
      assert.equal(name, 'install-progress');
      progress = callback;
      await listenerReady.promise;
      return () => {};
    } },
    window: { getCurrentWindow: () => ({}) },
  };
  if (plugins) {
    tauri.updater = { check: check || (async () => null) };
    tauri.process = { relaunch };
  }
  const context = vm.createContext({
    window: { __TAURI__: tauri },
    document: { getElementById: element, createElement: () => element(Symbol()) },
    localStorage: {
      getItem: (key) => key === 'tta_news_v1' ? JSON.stringify({ at: Date.now(), items: [] }) : null,
      setItem() {},
    },
    Audio: function () { this.play = async () => {}; },
    console,
  });
  vm.runInContext(source, context);
  const play = () => vm.runInContext('startLoginAndPlay()', context);
  element('input-username').value = 'toon';
  element('input-password').value = 'password';
  return { context, element, listenerReady, calls, play, emitProgress: (payload) => progress({ payload }) };
}

test('all Play entrypoints stay gated until the progress listener is ready', async () => {
  const app = launcher();
  await tick();
  assert.equal(app.element('btn-play').disabled, true);
  app.element('login-form').events.submit({ preventDefault() {} });
  app.element('btn-create').events.click();
  await app.play();
  assert.deepEqual(app.calls, []);
  assert.equal(app.element('modal-fields').children.length, 0);
  app.listenerReady.resolve();
  await app.context.initialization;
  assert.equal(app.element('btn-play').disabled, false);
  await app.play();
  assert.ok(app.calls.includes('auth_login'));
  app.emitProgress({ percent: 42, message: 'Installing game files' });
  assert.equal(app.element('progress-fill').style.width, '42%');
  assert.equal(app.element('status-text').textContent, 'Installing game files');
});

test('a failed update check falls back to login after the listener is ready', async () => {
  const check = deferred();
  const app = launcher({ check: (options) => {
    assert.equal(options.timeout, 8000);
    return check.promise;
  } });
  await app.play();
  assert.deepEqual(app.calls, []);
  check.reject(new Error('Network timeout'));
  await tick();
  assert.equal(app.element('btn-play').disabled, true);
  app.listenerReady.resolve();
  await app.context.initialization;
  assert.equal(app.element('btn-play').disabled, false);
  assert.equal(app.element('login-status').textContent, '');
});

test('a failed update download resets progress and releases Play safely', async () => {
  const download = deferred();
  let restarts = 0;
  const app = launcher({
    check: async () => ({ version: '0.2.0', downloadAndInstall: (callback, options) => {
      assert.equal(options.timeout, 180000);
      callback({ event: 'Started', data: { contentLength: 100 } });
      callback({ event: 'Progress', data: { chunkLength: 50 } });
      return download.promise;
    } }),
    relaunch: async () => { restarts += 1; },
  });
  await tick();
  assert.equal(app.element('progress-fill').style.width, '50%');
  await app.play();
  assert.deepEqual(app.calls, []);
  download.reject(new Error('Network timeout'));
  await tick();
  assert.ok(app.element('launcher').classList.contains('state-login'));
  assert.equal(app.element('progress-fill').style.width, '0%');
  assert.equal(app.element('btn-play').disabled, true);
  app.listenerReady.resolve();
  await app.context.initialization;
  assert.equal(app.element('btn-play').disabled, false);
  assert.equal(restarts, 0);
});

test('a successful launcher update restarts and keeps Play locked', async () => {
  let restarts = 0;
  const app = launcher({
    check: async () => ({ version: '0.2.0', downloadAndInstall: async () => {} }),
    relaunch: async () => { restarts += 1; },
  });
  await app.context.initialization;
  assert.equal(restarts, 1);
  assert.equal(app.element('btn-play').disabled, true);
  await app.play();
  assert.deepEqual(app.calls, []);
});

test('startup works before the updater plugin is configured', async () => {
  const app = launcher({ plugins: false });
  app.listenerReady.resolve();
  await app.context.initialization;
  assert.equal(app.element('btn-play').disabled, false);
  assert.ok(app.calls.includes('get_launcher_info'));
});
