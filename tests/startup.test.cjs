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

function launcher({ check, relaunch = async () => {}, plugins = true, storage = {}, login, tokenLogin, ensureInstalled, launchGame, serverUrl = 'https://server-a.example' } = {}) {
  const store = new Map(Object.entries(storage));
  const elements = new Map();
  const focusEvents = [];
  function element(id) {
    if (!elements.has(id)) {
      const classes = new Set(['state-login']);
      elements.set(id, {
        id, value: '', textContent: '', innerHTML: '', disabled: false, style: {},
        events: {}, children: [],
        classList: {
          add: (...names) => names.forEach((name) => classes.add(name)),
          remove: (...names) => names.forEach((name) => classes.delete(name)),
          contains: (name) => classes.has(name),
        },
        addEventListener(name, callback) { this.events[name] = callback; },
        appendChild(child) { this.children.push(child); },
        querySelector() { return this.children[0]; },
        play: async () => {}, pause() {}, focus() { focusEvents.push({ id, disabled: this.disabled }); },
      });
    }
    return elements.get(id);
  }
  const listenerReady = deferred();
  const calls = [];
  const invokeArgs = {};
  let progress;
  const tauri = {
    core: { invoke: async (command, args) => {
      calls.push(command);
      invokeArgs[command] = args;
      if (command === 'auth_login' && login) return login(args);
      if (command === 'auth_token_login' && tokenLogin) return tokenLogin(args);
      if (command === 'auth_login') throw new Error('Test sign-in stopped');
      if (command === 'ensure_installed' && ensureInstalled) return ensureInstalled(args);
      if (command === 'launch_game' && launchGame) return launchGame(args);
      return { launcher_version: '0.1.0', server_url: serverUrl };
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
      getItem: (key) => key === 'tta_news_v1' ? JSON.stringify({ at: Date.now(), items: [] }) : (store.has(key) ? store.get(key) : null),
      setItem: (key, value) => { store.set(key, String(value)); },
      removeItem: (key) => { store.delete(key); },
    },
    Audio: function () { this.play = async () => {}; },
    console,
  });
  vm.runInContext(source, context);
  const play = () => vm.runInContext('startLoginAndPlay()', context);
  element('input-username').value = 'toon';
  element('input-password').value = 'password';
  return { context, element, listenerReady, calls, invokeArgs, store, focusEvents, play, emitProgress: (payload) => progress({ payload }) };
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

const SERVER = 'https://server-a.example';
const SAVED = { tta_last_user: 'toon', tta_session: JSON.stringify({ user: 'toon', token: 'toon|1|0|sig', server: SERVER }) };
const ok = (token) => async () => ({ token, needs_recovery_setup: false });

async function ready(app) {
  app.listenerReady.resolve();
  await app.context.initialization;
}

test('a saved token signs in with one click and is replaced by the fresh one', async () => {
  const app = launcher({ storage: SAVED, tokenLogin: ok('fresh') });
  await ready(app);
  assert.equal(app.element('input-password').placeholder, 'Saved: click Play');
  assert.deepEqual(app.focusEvents.at(-1), { id: 'btn-play', disabled: false });
  app.element('input-username').value = 'Toon';
  app.element('input-password').value = '';
  await app.play();
  assert.ok(app.calls.includes('auth_token_login'));
  assert.ok(!app.calls.includes('auth_login'));
  assert.equal(app.invokeArgs.auth_token_login.token, 'toon|1|0|sig');
  assert.equal(app.invokeArgs.launch_game.token, 'fresh');
  assert.equal(app.store.get('tta_session'), JSON.stringify({ user: 'Toon', token: 'fresh', server: SERVER }));
});

test('a typed password wins over the saved token and saves the new token', async () => {
  const app = launcher({ storage: SAVED, login: ok('from-login') });
  await ready(app);
  await app.play();
  assert.ok(app.calls.includes('auth_login'));
  assert.ok(!app.calls.includes('auth_token_login'));
  assert.equal(app.store.get('tta_session'), JSON.stringify({ user: 'toon', token: 'from-login', server: SERVER }));
  assert.ok(!JSON.stringify([...app.store.values()]).includes('password'));
});

test('a rejected token is forgotten and the password is asked for', async () => {
  const app = launcher({ storage: SAVED, tokenLogin: async () => { throw { message: 'Please sign in again.', rejected: true }; } });
  await ready(app);
  app.element('input-password').value = '';
  await app.play();
  assert.equal(app.element('login-status').textContent, 'Please sign in again.');
  assert.equal(app.store.has('tta_session'), false);
  assert.equal(app.element('input-password').placeholder, 'Password');
  assert.ok(!app.calls.includes('launch_game'));
});

test('a temporary server error keeps the saved token', async () => {
  const app = launcher({ storage: SAVED, tokenLogin: async () => { throw { message: 'Sign-in failed (503 Service Unavailable)', rejected: false }; } });
  await ready(app);
  app.element('input-password').value = '';
  await app.play();
  assert.equal(app.element('login-status').textContent, 'Sign-in failed (503 Service Unavailable)');
  assert.equal(app.store.has('tta_session'), true);
});

test('an unreachable server keeps the saved token', async () => {
  const app = launcher({ storage: SAVED, tokenLogin: async () => { throw { message: 'Could not reach server: timed out', rejected: false }; } });
  await ready(app);
  app.element('input-password').value = '';
  await app.play();
  assert.equal(app.store.has('tta_session'), true);
});

test('install and launch failures keep the refreshed saved token', async () => {
  for (const failAt of ['ensureInstalled', 'launchGame']) {
    const app = launcher({
      storage: SAVED,
      tokenLogin: ok('fresh'),
      [failAt]: async () => { throw new Error(`${failAt} failed`); },
    });
    await ready(app);
    app.element('input-password').value = '';
    await app.play();
    assert.equal(app.store.get('tta_session'), JSON.stringify({ user: 'toon', token: 'fresh', server: SERVER }));
  }
});

test('the saved token is only used for the account and server it belongs to', async () => {
  const app = launcher({ storage: SAVED, tokenLogin: ok('fresh') });
  await ready(app);
  app.element('input-username').value = 'someone-else';
  app.element('input-password').value = '';
  await app.play();
  assert.deepEqual(app.calls.filter((c) => c.startsWith('auth_')), []);
  assert.equal(app.element('login-status').textContent, 'Please enter a username and password.');

  const otherServer = launcher({ storage: SAVED, serverUrl: 'https://server-b.example', tokenLogin: ok('fresh') });
  await ready(otherServer);
  assert.equal(otherServer.element('input-password').placeholder, undefined);
  otherServer.element('input-password').value = '';
  await otherServer.play();
  assert.deepEqual(otherServer.calls.filter((c) => c.startsWith('auth_')), []);

  const unbound = launcher({ storage: { tta_last_user: 'toon', tta_session: JSON.stringify({ user: 'toon', token: 'toon|1|0|sig' }) }, tokenLogin: ok('fresh') });
  await ready(unbound);
  unbound.element('input-password').value = '';
  await unbound.play();
  assert.deepEqual(unbound.calls.filter((c) => c.startsWith('auth_')), []);
});

test('a rejected token cannot start a second sign-in or clear a newer session', async () => {
  const tokenPending = deferred();
  const app = launcher({
    storage: SAVED,
    tokenLogin: () => tokenPending.promise,
    login: ok('newer-token'),
  });
  await ready(app);
  app.element('input-password').value = '';
  const first = app.play();
  await tick();
  // A second sign-in attempt while the first is in flight is ignored.
  app.element('input-username').value = 'other';
  app.element('input-password').value = 'secret';
  await app.play();
  assert.ok(!app.calls.includes('auth_login'));
  // Even if storage was updated externally before rejection arrived, the stale rejection leaves it intact.
  const newer = JSON.stringify({ user: 'other', token: 'newer-token', server: SERVER });
  app.store.set('tta_session', newer);
  tokenPending.reject({ message: 'Please sign in again.', rejected: true });
  await first;
  assert.equal(app.store.get('tta_session'), newer);
});
