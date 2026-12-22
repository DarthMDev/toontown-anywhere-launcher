const { invoke } = window.__TAURI__.core;
const { listen } = window.__TAURI__.event;
const { getCurrentWindow } = window.__TAURI__.window;

const root = document.getElementById('launcher');
const installVideo = document.getElementById('install-video');
const loginForm = document.getElementById('login-form');
const userInput = document.getElementById('input-username');
const passInput = document.getElementById('input-password');
const playBtn = document.getElementById('btn-play');
const loginStatus = document.getElementById('login-status');
const progressFill = document.getElementById('progress-fill');
const statusText = document.getElementById('status-text');
const launcherVerEl = document.getElementById('launcher-version');
const gameVerEl = document.getElementById('game-version');

const modalBackdrop = document.getElementById('modal-backdrop');
const modalTitle = document.getElementById('modal-title');
const modalDesc = document.getElementById('modal-desc');
const modalFields = document.getElementById('modal-fields');
const modalError = document.getElementById('modal-error');
const modalForm = document.getElementById('modal-form');
const modalCancel = document.getElementById('modal-cancel');

const URLS = {
  reportBug: 'https://discord.gg/f7YYstu7dA',
  faq: 'https://toontown.puffsco.com/#faq',
  homepage: 'https://toontown.puffsco.com/',
};

function playSound(name) {
  try {
    const audio = new Audio(`assets/audio/${name}`);
    audio.volume = 0.65;
    audio.play().catch(() => {});
  } catch (_) {}
}

function setState(state) {
  root.classList.remove('state-login', 'state-installing', 'state-playing');
  root.classList.add(`state-${state}`);
  if (state === 'installing') {
    installVideo.muted = false;
    installVideo.volume = 0.7;
    installVideo.play().catch(() => {
      installVideo.muted = true;
      installVideo.play().catch(() => {});
    });
  } else {
    installVideo.pause();
  }
}

function setProgress(pct, text) {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  progressFill.style.width = `${clamped}%`;
  if (text) statusText.textContent = text;
}

let modalHandler = null;
let modalId = 0; // so a slow submit cannot close or write into a form opened after it
let sending = false; // one request per form at a time
function openModal({ title, desc, fields, submitText = 'OK', onSubmit }) {
  modalTitle.textContent = title;
  modalDesc.textContent = desc;
  modalError.textContent = '';
  modalFields.innerHTML = '';
  const submit = document.getElementById('modal-submit');
  submit.textContent = submitText;
  submit.disabled = false;
  sending = false;
  fields.forEach((f) => {
    const lbl = document.createElement('label');
    lbl.textContent = f.label;
    const inp = document.createElement('input');
    inp.name = f.name;
    inp.type = f.type || 'text';
    inp.value = f.value || '';
    inp.required = f.required !== false;
    modalFields.appendChild(lbl);
    modalFields.appendChild(inp);
  });
  modalHandler = onSubmit;
  modalId += 1;
  modalBackdrop.classList.remove('hidden');
  const first = modalFields.querySelector('input');
  if (first) first.focus();
}

function closeModal() {
  modalBackdrop.classList.add('hidden');
  modalHandler = null;
  modalId += 1;
}

modalCancel.addEventListener('click', () => {
  playSound('click.wav');
  closeModal();
});

modalForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!modalHandler || sending) return;
  const data = Object.fromEntries(new FormData(modalForm).entries());
  modalError.textContent = '';
  const id = modalId;
  const submit = document.getElementById('modal-submit');
  sending = true;
  submit.disabled = true;
  try {
    await modalHandler(data);
    if (id === modalId) closeModal();
  } catch (err) {
    if (id !== modalId) return;
    playSound('alert.wav');
    modalError.textContent = String(err);
  } finally {
    // a newer form has its own state, so leave it alone
    if (id === modalId) {
      sending = false;
      submit.disabled = false;
    }
  }
});

// Window controls
document.getElementById('btn-close').addEventListener('click', () => {
  playSound('click.wav');
  getCurrentWindow().close();
});
document.getElementById('btn-minimize').addEventListener('click', () => {
  playSound('click.wav');
  getCurrentWindow().minimize();
});
document.getElementById('btn-quit').addEventListener('click', () => {
  playSound('click.wav');
  getCurrentWindow().close();
});

// External links
document.getElementById('btn-report-bug').addEventListener('click', async () => {
  playSound('click.wav');
  // the form says where the report goes, so ask for the address if startup has not filled it in yet
  let server = currentServerUrl;
  if (!server) {
    const id = modalId;
    try {
      server = (await invoke('get_launcher_info')).server_url || '';
    } catch (_) {}
    if (id !== modalId || !modalBackdrop.classList.contains('hidden')) return; // cancelled or changed while waiting
  }
  const official = server === URLS.homepage.replace(/\/$/, '');
  openModal({
    title: 'Report a Bug',
    // say where it goes when the launcher has been pointed at another server
    desc: `Tell us what went wrong. Your note, username and the recent game log go to ${
      official ? 'the Toontown: Anywhere team' : server ? `the server at ${server}` : "the launcher's game server"
    }.`,
    fields: [{ name: 'note', label: 'What went wrong?' }],
    submitText: 'Send',
    onSubmit: async (d) => {
      const id = modalId;
      let attached;
      try {
        attached = await invoke('send_log', { name: userInput.value.trim(), note: d.note.trim() });
      } catch (err) {
        if (id !== modalId) return; // cancelled or replaced while sending
        invoke('open_url', { url: URLS.reportBug });
        throw new Error(`${err} You can report it on Discord instead.`);
      }
      if (id !== modalId) return;
      loginStatus.textContent = attached ? 'Report sent, thank you!' : 'Note sent, but there was no game log to attach.';
    },
  });
});
document.getElementById('btn-faq').addEventListener('click', () => {
  playSound('click.wav');
  invoke('open_url', { url: URLS.faq });
});
document.getElementById('btn-homepage').addEventListener('click', () => {
  playSound('click.wav');
  invoke('open_url', { url: URLS.homepage });
});

// Forgot password flow (/recover)
document.getElementById('btn-forgot').addEventListener('click', () => {
  if (startupBusy) return; // the launcher may restart for its own update; do not open an account form meanwhile
  playSound('click.wav');
  openModal({
    title: 'Reset Password',
    desc: 'Enter your username, your two recovery answers, and a new password.',
    fields: [
      { name: 'username', label: 'Username', value: userInput.value.trim() },
      { name: 'nick', label: 'Your nickname (recovery answer 1)' },
      { name: 'toon', label: 'Your toon name (recovery answer 2)' },
      { name: 'newPassword', label: 'New password', type: 'password' },
    ],
    submitText: 'Reset Password',
    onSubmit: async (d) => {
      await invoke('auth_recover', {
        username: d.username,
        nick: d.nick,
        toon: d.toon,
        newPassword: d.newPassword,
      });
      userInput.value = d.username;
      passInput.value = d.newPassword;
      loginStatus.textContent = 'Password updated! Click Play to sign in.';
    },
  });
});

// Create account flow (uses /auth auto-registration)
document.getElementById('btn-create').addEventListener('click', () => {
  if (startupBusy) return; // the launcher may restart for its own update; do not open an account form meanwhile
  playSound('click.wav');
  openModal({
    title: 'Create Account',
    desc: 'Pick a new Toontown: Anywhere username and password.',
    fields: [
      { name: 'username', label: 'Username' },
      { name: 'password', label: 'Password', type: 'password' },
      { name: 'confirm', label: 'Confirm password', type: 'password' },
    ],
    submitText: 'Create & Play',
    onSubmit: async (d) => {
      if (d.password !== d.confirm) {
        throw new Error('Passwords do not match.');
      }
      userInput.value = d.username.trim();
      passInput.value = d.password;
      await startLoginAndPlay();
    },
  });
});

async function promptRecoverySetup(token) {
  return new Promise((resolve) => {
    openModal({
      title: 'Set Recovery Answers',
      desc: 'In case you ever forget your password, choose two answers you will remember.',
      fields: [
        { name: 'nick', label: 'A nickname for yourself' },
        { name: 'toon', label: 'Your favorite toon name' },
      ],
      submitText: 'Save',
      onSubmit: async (d) => {
        await invoke('auth_set_recovery', { token, nick: d.nick, toon: d.toon });
        resolve();
      },
    });
    const prevCancel = modalCancel.onclick;
    modalCancel.onclick = () => {
      modalCancel.onclick = prevCancel;
      resolve();
    };
  });
}

// The sign-in token the server hands back is kept (with the account name and issuing server) so the next launch can sign in with one click
// instead of the password; the password itself is never stored. A token lasts 30 days, each sign-in gives a fresh one, and a password change ends it.
const SESSION_KEY = 'tta_session';
let currentServerUrl = '';
let authBusy = false;
function authErrorMessage(err) {
  return err && typeof err === 'object' && typeof err.message === 'string' ? err.message : String(err);
}
function isRejectedAuthError(err) {
  return !!(err && typeof err === 'object' && err.rejected === true);
}
function savedSession() {
  try {
    const s = JSON.parse(localStorage.getItem(SESSION_KEY) || 'null');
    if (!s || !s.user || !s.token || !s.server || !currentServerUrl) return null;
    return s.server === currentServerUrl ? s : null;
  } catch (_) { return null; }
}
function saveSession(user, token) {
  try {
    if (token && currentServerUrl) {
      localStorage.setItem(SESSION_KEY, JSON.stringify({ user, token, server: currentServerUrl }));
    } else if (!token) {
      localStorage.removeItem(SESSION_KEY);
    }
  } catch (_) {}
}
function forgetSession(expectedToken) {
  try {
    if (expectedToken !== undefined) {
      const current = JSON.parse(localStorage.getItem(SESSION_KEY) || 'null');
      if (!current || current.token !== expectedToken) return;
    }
    localStorage.removeItem(SESSION_KEY);
  } catch (_) {}
  passInput.placeholder = 'Password';
}

async function startLoginAndPlay() {
  if (startupBusy || authBusy) return; // the launcher is still checking for its own update, or a sign-in is already running
  const username = userInput.value.trim();
  const password = passInput.value;
  const session = savedSession();
  // Nothing typed in the password box and a saved token for this account: sign in with the token.
  const useToken = !password && !!session && session.user.toLowerCase() === username.toLowerCase();
  if (!username || (!password && !useToken)) {
    playSound('alert.wav');
    loginStatus.textContent = 'Please enter a username and password.';
    return;
  }

  authBusy = true;
  playSound('GUI_Click_Alt_v22.wav');
  playBtn.disabled = true;
  loginStatus.textContent = 'Signing in...';

  try {
    let auth;
    try {
      auth = useToken
        ? await invoke('auth_token_login', { token: session.token })
        : await invoke('auth_login', { username, password });
    } catch (err) {
      // Only an explicit credential rejection from authentication invalidates the saved token.
      // Temporary server errors, network failures, and later install/launch failures keep it.
      if (useToken && isRejectedAuthError(err)) forgetSession(session.token);
      throw err;
    }
    localStorage.setItem('tta_last_user', username);
    saveSession(username, auth.token);
    if (auth.needs_recovery_setup) {
      await promptRecoverySetup(auth.token);
    }

    setState('installing');
    setProgress(5, 'Checking client and game files...');
    await invoke('ensure_installed');

    playSound('treasure_whoosh.wav');
    setState('playing');
    setProgress(100, 'Launching Toontown: Anywhere...');
    await invoke('launch_game', { token: auth.token });

    setState('login');
    setProgress(0, 'Ready to play');
    loginStatus.textContent = '';
  } catch (err) {
    playSound('alert.wav');
    setState('login');
    setProgress(0, 'Ready to play');
    loginStatus.textContent = authErrorMessage(err);
  } finally {
    authBusy = false;
    playBtn.disabled = false;
  }
}

loginForm.addEventListener('submit', (e) => {
  e.preventDefault();
  startLoginAndPlay();
});

// Launcher self-update: ask GitHub's latest.json (through the Tauri updater plugin) whether a newer launcher exists. If so, show the install
// screen, download and install it, and restart into it. Any failure (no plugin yet, offline, no newer version) just carries on to the sign-in.
// While this runs (startupBusy) Play is locked, so an update can never restart the launcher in the middle of a sign-in or a game-file
// install; both the check and the download have time limits so a stalled network falls through to the sign-in.
let startupBusy = true;
const UPDATE_CHECK_TIMEOUT_MS = 8000;
const UPDATE_DOWNLOAD_TIMEOUT_MS = 180000;

async function installLauncherUpdate(update, proc) {
  setState('installing');
  setProgress(0, `Updating the launcher to v${update.version}...`);
  let total = 0;
  let got = 0;
  await update.downloadAndInstall((ev) => {
    if (ev.event === 'Started') total = ev.data.contentLength || 0;
    else if (ev.event === 'Progress') {
      got += ev.data.chunkLength || 0;
      if (total) setProgress((got / total) * 100, `Updating the launcher to v${update.version}...`);
    } else if (ev.event === 'Finished') setProgress(100, 'Restarting...');
  }, { timeout: UPDATE_DOWNLOAD_TIMEOUT_MS });
  await proc.relaunch();
}

async function updateLauncherIfNeeded() {
  let installing = false;
  try {
    const updater = window.__TAURI__ && window.__TAURI__.updater;
    const proc = window.__TAURI__ && window.__TAURI__.process;
    if (updater && proc) {
      const update = await updater.check({ timeout: UPDATE_CHECK_TIMEOUT_MS });
      if (update) {
        installing = true;
        await installLauncherUpdate(update, proc);
        return true; // the launcher restarts; Play stays locked
      }
    }
  } catch (_) {
    if (installing) {
      setState('login');
      setProgress(0, 'Ready to play');
    }
  }
  return false;
}

async function init() {
  playBtn.disabled = true;
  const savedUser = localStorage.getItem('tta_last_user');
  if (savedUser && !userInput.value) {
    userInput.value = savedUser;
  }
  loginStatus.textContent = 'Checking for launcher updates...';
  if (await updateLauncherIfNeeded()) return;
  if (loginStatus.textContent === 'Checking for launcher updates...') loginStatus.textContent = '';
  await listen('install-progress', (event) => {
    const { percent, message } = event.payload || {};
    setProgress(percent, message);
  });
  try {
    const info = await invoke('get_launcher_info');
    currentServerUrl = info.server_url || '';
    launcherVerEl.textContent = `Launcher v${info.launcher_version}`;
    gameVerEl.textContent = info.client_version ? `Client v${info.client_version}` : 'Client: not installed';
  } catch (_) {}
  // Every Play entrypoint remains gated until progress events can be received.
  startupBusy = false;
  playBtn.disabled = false;

  const currentUser = userInput.value.trim();
  if (currentUser) {
    const session = savedSession();
    if (session && session.user.toLowerCase() === currentUser.toLowerCase()) {
      passInput.placeholder = 'Saved: click Play';
      playBtn.focus();
    } else {
      passInput.focus();
    }
  } else {
    userInput.focus();
  }
}

// Game News (the left panel): the pull requests merged into the live game and website branches, the same feed the Discord commit channel shows.
// The newest 15 are read from GitHub; a copy is kept for ten minutes (GitHub rations anonymous requests), and if GitHub cannot be reached the last
// copy is used, then the news file on the website.
const newsPane = document.getElementById('news-pane');
function loadNews() {
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const when = (iso) => { const d = new Date(iso); return isNaN(d) ? '' : `${MONTHS[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}`; };
  const plain = (t) => String(t || '').split('\n').filter((l) => !/generated with|co-authored-by/i.test(l)).join(' ')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/[#*`>_]+/g, ' ').replace(/\s+/g, ' ').trim();
  const clip = (t, n) => (t.length <= n ? t : t.slice(0, n - 1).replace(/\s+\S*$/, '') + '\u2026');
  const draw = (items) => {
    newsPane.innerHTML = items.length
      ? items.map((n) => `<div class="news-item">${n.date ? `<div class="news-date">${esc(n.date)}${n.by ? ' \u00b7 ' + esc(n.by) : ''}</div>` : ''}` +
          `<div class="news-title">${n.url ? `<a href="${esc(n.url)}" data-url="${esc(n.url)}">${esc(n.title)}</a>` : esc(n.title)}</div>` +
          `${n.body ? `<div class="news-body">${esc(n.body)}</div>` : ''}</div>`).join('')
      : '<div class="news-item news-body">No news right now. Check back soon!</div>';
  };
  const FEEDS = [['lPuffyy/open-toontown-anywhere', 'anywhere'], ['lPuffyy/toontown-anywhere', 'main']];
  const KEY = 'tta_news_v1';
  const fromCache = () => { try { const c = JSON.parse(localStorage.getItem(KEY) || 'null'); return c && Array.isArray(c.items) ? c : null; } catch (_) { return null; } };
  const cached = fromCache();
  draw(cached ? cached.items : []);
  if (cached && Date.now() - cached.at < 600000) return;
  Promise.all(FEEDS.map(([repo, base]) =>
    fetch(`https://api.github.com/repos/${repo}/pulls?state=closed&base=${base}&sort=updated&direction=desc&per_page=20`, { headers: { Accept: 'application/vnd.github+json' } })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((prs) => prs.filter((p) => p.merged_at).map((p) => ({ at: p.merged_at, date: when(p.merged_at), by: (p.user && p.user.login) || '', title: p.title, body: clip(plain(p.body), 160), url: p.html_url })))))
    .then((lists) => {
      const items = [].concat(...lists).sort((a, b) => (a.at < b.at ? 1 : -1)).slice(0, 15);
      if (!items.length) return Promise.reject('empty');
      draw(items);
      try { localStorage.setItem(KEY, JSON.stringify({ at: Date.now(), items })); } catch (_) {}
    })
    .catch(() => {
      if (cached) return;
      fetch('https://toontown.puffsco.com/play/news.json').then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
        .then((j) => draw(Array.isArray(j) ? j : (j && j.items) || [])).catch(() => {});
    });
}
// links in the news open in the person's browser, like the bottom buttons
newsPane.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-url]');
  if (!a) return;
  e.preventDefault();
  playSound('click.wav');
  invoke('open_url', { url: a.dataset.url });
});
loadNews();

init();
