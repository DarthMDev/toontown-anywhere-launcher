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
function openModal({ title, desc, fields, submitText = 'OK', onSubmit }) {
  modalTitle.textContent = title;
  modalDesc.textContent = desc;
  modalError.textContent = '';
  modalFields.innerHTML = '';
  document.getElementById('modal-submit').textContent = submitText;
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
  modalBackdrop.classList.remove('hidden');
  const first = modalFields.querySelector('input');
  if (first) first.focus();
}

function closeModal() {
  modalBackdrop.classList.add('hidden');
  modalHandler = null;
}

modalCancel.addEventListener('click', () => {
  playSound('click.wav');
  closeModal();
});

modalForm.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (!modalHandler) return;
  const data = Object.fromEntries(new FormData(modalForm).entries());
  modalError.textContent = '';
  try {
    await modalHandler(data);
    closeModal();
  } catch (err) {
    playSound('alert.wav');
    modalError.textContent = String(err);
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
document.getElementById('btn-report-bug').addEventListener('click', () => {
  playSound('click.wav');
  invoke('open_url', { url: URLS.reportBug });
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

async function startLoginAndPlay() {
  const username = userInput.value.trim();
  const password = passInput.value;
  if (!username || !password) {
    playSound('alert.wav');
    loginStatus.textContent = 'Please enter a username and password.';
    return;
  }

  playSound('GUI_Click_Alt_v22.wav');
  playBtn.disabled = true;
  loginStatus.textContent = 'Signing in...';

  try {
    const auth = await invoke('auth_login', { username, password });
    localStorage.setItem('tta_last_user', username);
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
    loginStatus.textContent = String(err);
  } finally {
    playBtn.disabled = false;
  }
}

loginForm.addEventListener('submit', (e) => {
  e.preventDefault();
  startLoginAndPlay();
});

async function init() {
  const savedUser = localStorage.getItem('tta_last_user');
  if (savedUser) {
    userInput.value = savedUser;
    passInput.focus();
  } else {
    userInput.focus();
  }

  await listen('install-progress', (event) => {
    const { percent, message } = event.payload || {};
    setProgress(percent, message);
  });

  try {
    const info = await invoke('get_launcher_info');
    launcherVerEl.textContent = `Launcher v${info.launcher_version}`;
    gameVerEl.textContent = info.client_version ? `Client v${info.client_version}` : 'Client: not installed';
  } catch (_) {}
}

init();
