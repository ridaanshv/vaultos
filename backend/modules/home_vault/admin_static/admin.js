'use strict';

(function () {
  const setupScreen = document.getElementById('adminSetupScreen');
  const setupForm = document.getElementById('adminSetupForm');
  const setupPassword = document.getElementById('setupPassword');
  const setupPasswordConfirm = document.getElementById('setupPasswordConfirm');
  const setupError = document.getElementById('setupError');

  const loginScreen = document.getElementById('adminLoginScreen');
  const loginForm = document.getElementById('adminLoginForm');
  const loginPasswordInput = document.getElementById('adminLoginPassword');
  const loginError = document.getElementById('adminLoginError');

  const appScreen = document.getElementById('adminAppScreen');
  const logoutBtn = document.getElementById('adminLogoutBtn');
  const backToVaultLink = document.getElementById('backToVaultLink');
  const statusBanner = document.getElementById('adminStatusBanner');
  const sharesListContainer = document.getElementById('sharesListContainer');

  const browseDrivesBtn = document.getElementById('browseDrivesBtn');
  const browseUpBtn = document.getElementById('browseUpBtn');
  const browsePathBtn = document.getElementById('browsePathBtn');
  const browserCurrentPath = document.getElementById('browserCurrentPath');
  const browserList = document.getElementById('browserList');

  const addShareForm = document.getElementById('addShareForm');
  const sharePathInput = document.getElementById('sharePathInput');
  const shareNameInput = document.getElementById('shareNameInput');
  const addStepUpPassword = document.getElementById('addStepUpPassword');
  const addShareError = document.getElementById('addShareError');

  const removeModal = document.getElementById('removeModal');
  const removeModalDesc = document.getElementById('removeModalDesc');
  const removeShareForm = document.getElementById('removeShareForm');
  const removeStepUpPassword = document.getElementById('removeStepUpPassword');
  const removeShareError = document.getElementById('removeShareError');
  const cancelRemoveBtn = document.getElementById('cancelRemoveBtn');

  let currentBrowseParent = null;
  let pendingRemoveShareName = null;
  let lastSuggestedName = '';

  function formatBytes(bytes) {
    if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes < 0) return '—';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx++;
    }
    return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
  }

  async function adminFetch(url, options = {}) {
    const headers = Object.assign(
      { 'X-Vault-CSRF': '1', 'X-Requested-With': 'HomeVault' },
      options.headers || {}
    );
    const fetchOpts = Object.assign({}, options, { headers, credentials: 'same-origin' });
    if (options.body && typeof options.body === 'object') {
      headers['Content-Type'] = 'application/json';
      fetchOpts.body = JSON.stringify(options.body);
    }
    const res = await fetch(url, fetchOpts);
    let data = {};
    try { data = await res.json(); } catch (_) {}
    return { ok: res.ok, status: res.status, data };
  }

  function showError(el, msg) {
    el.textContent = msg || '';
    el.classList.toggle('is-hidden', !msg);
  }

  function showStatus(msg) {
    statusBanner.textContent = msg || '';
    statusBanner.classList.toggle('is-hidden', !msg);
  }

  function showScreen(which) {
    setupScreen.classList.toggle('is-hidden', which !== 'setup');
    loginScreen.classList.toggle('is-hidden', which !== 'login');
    appScreen.classList.toggle('is-hidden', which !== 'app');
  }

  function renderShares(shares) {
    sharesListContainer.textContent = '';
    if (!Array.isArray(shares) || shares.length === 0) {
      const empty = document.createElement('p');
      empty.className = 'field-hint';
      empty.textContent = 'No external shared folders configured (VaultOS defaults to internal vault_data/storage/HomeVault).';
      sharesListContainer.appendChild(empty);
      return;
    }

    for (const share of shares) {
      const card = document.createElement('div');
      card.className = 'drive-card';

      const title = document.createElement('div');
      title.className = 'drive-card-title';
      title.textContent = share.name;
      card.appendChild(title);

      const pathEl = document.createElement('div');
      pathEl.className = 'drive-card-path';
      pathEl.textContent = share.path;
      card.appendChild(pathEl);

      const meta = document.createElement('div');
      meta.className = 'field-hint';
      meta.textContent = share.online
        ? `${formatBytes(share.freeBytes)} free of ${formatBytes(share.totalBytes)}`
        : 'OFFLINE (path unreachable)';
      card.appendChild(meta);

      if (typeof share.freeBytes === 'number' && typeof share.totalBytes === 'number' && share.totalBytes > 0) {
        const pct = Math.min(100, Math.max(0, Math.round(((share.totalBytes - share.freeBytes) / share.totalBytes) * 100)));
        const meter = document.createElement('progress');
        meter.className = 'storage-meter';
        meter.max = 100;
        meter.value = pct;
        card.appendChild(meter);
      }

      const removeBtn = document.createElement('button');
      removeBtn.type = 'button';
      removeBtn.className = 'btn btn-danger btn-sm';
      removeBtn.textContent = 'Stop Sharing';
      removeBtn.addEventListener('click', () => {
        pendingRemoveShareName = share.name;
        removeModalDesc.textContent = `Stop sharing "${share.name}" (${share.path})? Files on disk will NOT be deleted.`;
        removeStepUpPassword.value = '';
        showError(removeShareError, '');
        removeModal.classList.remove('is-hidden');
        removeStepUpPassword.focus();
      });
      card.appendChild(removeBtn);
      sharesListContainer.appendChild(card);
    }
  }

  async function loadShares() {
    const res = await adminFetch('/admin-api/shares');
    if (res.status === 401) { showScreen('login'); return; }
    if (res.ok) {
      if (res.data.main_port) {
        backToVaultLink.href = `http://${window.location.hostname}:${res.data.main_port}/vault`;
      }
      renderShares(res.data.shares || []);
    }
  }

  function suggestName(folderPath) {
    const trimmed = String(folderPath || '').trim().replace(/[\\/]+$/, '');
    if (!trimmed || /^[a-zA-Z]:$/.test(trimmed)) return '';
    const parts = trimmed.split(/[\\/]/).filter(Boolean);
    if (!parts.length) return '';
    return parts[parts.length - 1].replace(/[^a-zA-Z0-9 _-]/g, '_').slice(0, 40);
  }

  async function browsePath(targetPath = '') {
    const clean = String(targetPath || '').trim();
    const url = clean ? `/admin-api/browse?path=${encodeURIComponent(clean)}` : '/admin-api/browse';
    const res = await adminFetch(url);
    if (res.status === 401) { showScreen('login'); return; }
    if (!res.ok) { showError(addShareError, res.data.detail || res.data.error || 'Cannot browse folder.'); return; }
    showError(addShareError, '');

    const { currentPath, parentPath, entries } = res.data;
    currentBrowseParent = parentPath;
    browseUpBtn.disabled = parentPath === null || parentPath === undefined;

    if (currentPath) {
      browserCurrentPath.textContent = `Current folder: ${currentPath}`;
      sharePathInput.value = currentPath;
      const suggested = suggestName(currentPath);
      if (!shareNameInput.value.trim() || shareNameInput.value.trim() === lastSuggestedName) {
        shareNameInput.value = suggested;
        lastSuggestedName = suggested;
      }
    } else {
      browserCurrentPath.textContent = 'Select a drive to browse its subfolders:';
    }

    browserList.textContent = '';
    if (!Array.isArray(entries) || entries.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'field-hint';
      empty.textContent = 'No subfolders found in this location.';
      browserList.appendChild(empty);
      return;
    }

    for (const item of entries) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-sm';
      btn.style.justifyContent = 'flex-start';
      btn.textContent = item.type === 'drive' ? `[Drive] ${item.name}` : `[Folder] ${item.name}`;
      btn.addEventListener('click', () => {
        sharePathInput.value = item.path;
        const suggested = suggestName(item.path);
        if (!shareNameInput.value.trim() || shareNameInput.value.trim() === lastSuggestedName) {
          shareNameInput.value = suggested;
          lastSuggestedName = suggested;
        }
        void browsePath(item.path);
      });
      browserList.appendChild(btn);
    }
  }

  setupForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    showError(setupError, '');
    const pwd = setupPassword.value;
    if (pwd.length < 12) { showError(setupError, 'Password must be at least 12 characters.'); return; }
    if (pwd !== setupPasswordConfirm.value) { showError(setupError, 'Passwords do not match.'); return; }
    const res = await adminFetch('/admin-api/setup', { method: 'POST', body: { password: pwd } });
    if (!res.ok) { showError(setupError, res.data.detail || 'Setup failed.'); return; }
    setupPassword.value = '';
    setupPasswordConfirm.value = '';
    showScreen('app');
    await Promise.all([loadShares(), browsePath('')]);
  });

  loginForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    showError(loginError, '');
    const res = await adminFetch('/admin-api/login', { method: 'POST', body: { password: loginPasswordInput.value } });
    if (!res.ok) { showError(loginError, res.data.detail || 'Sign-in failed.'); return; }
    loginPasswordInput.value = '';
    showScreen('app');
    await Promise.all([loadShares(), browsePath('')]);
  });

  logoutBtn.addEventListener('click', async () => {
    await adminFetch('/admin-api/logout', { method: 'POST' });
    showScreen('login');
  });

  browseDrivesBtn.addEventListener('click', () => void browsePath(''));
  browsePathBtn.addEventListener('click', () => void browsePath(sharePathInput.value.trim()));
  browseUpBtn.addEventListener('click', () => {
    if (currentBrowseParent !== null && currentBrowseParent !== undefined) void browsePath(currentBrowseParent);
  });

  addShareForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    showError(addShareError, '');
    showStatus('');
    const res = await adminFetch('/admin-api/shares/add', {
      method: 'POST',
      body: {
        name: shareNameInput.value.trim(),
        path: sharePathInput.value.trim(),
        password: addStepUpPassword.value,
      },
    });
    addStepUpPassword.value = '';
    if (res.status === 401 && String(res.data.detail || '').toLowerCase().includes('session')) {
      showScreen('login');
      return;
    }
    if (!res.ok) { showError(addShareError, res.data.detail || 'Failed to add share.'); return; }
    sharePathInput.value = '';
    shareNameInput.value = '';
    lastSuggestedName = '';
    renderShares(res.data.shares || []);
    showStatus(`Shared folder "${res.data.added.name}" added in-place.`);
  });

  cancelRemoveBtn.addEventListener('click', () => removeModal.classList.add('is-hidden'));
  removeShareForm.addEventListener('submit', async (e) => {
    e.preventDefault();
    showError(removeShareError, '');
    if (!pendingRemoveShareName) return;
    const res = await adminFetch('/admin-api/shares/remove', {
      method: 'POST',
      body: { name: pendingRemoveShareName, password: removeStepUpPassword.value },
    });
    removeStepUpPassword.value = '';
    if (!res.ok) { showError(removeShareError, res.data.detail || 'Failed to remove share.'); return; }
    const removed = pendingRemoveShareName;
    removeModal.classList.add('is-hidden');
    renderShares(res.data.shares || []);
    showStatus(`Stopped sharing "${removed}". Files on disk remain untouched.`);
  });

  async function init() {
    const res = await adminFetch('/admin-api/session');
    if (res.ok && res.data.main_port) {
      backToVaultLink.href = `http://${window.location.hostname}:${res.data.main_port}/vault`;
    }
    if (!res.ok || !res.data.initialized) {
      showScreen('setup');
    } else if (res.data.authenticated) {
      showScreen('app');
      await Promise.all([loadShares(), browsePath('')]);
    } else {
      showScreen('login');
    }
  }

  void init();
})();
