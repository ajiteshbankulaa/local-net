'use strict';

const $ = (id) => document.getElementById(id);
const all = (selector) => [...document.querySelectorAll(selector)];
const labels = {
  setup: 'Setup', chat: 'Chat', projects: 'Projects', assistant: 'Assistant',
  runtime: 'Models',
  plugins: 'MCP tools', mcp: 'MCP tools', settings: 'Preferences', memory: 'Memory & templates',
};
const studioPages = ['chat', 'projects', 'assistant'];
const fieldGroups = {
  'connection-fields': [
    ['endpoint', 'OpenAI-compatible local URL'], ['model', 'Main Model ID', '', 'Blank uses the first model returned by the server.'],
    ['subagent_model', 'Subagent Model ID', '', 'Optional model ID for subagents (blank uses main model).'],
    ['subagent_model_profile', 'Subagent Model Profile ID', '', 'Optional profile ID for subagents (e.g. fast local or cloud).'],
  ],
  'modal-fields': [
    ['modal_endpoint', 'Private worker URL', '', 'HTTPS address ending in .modal.run/v1'],
    ['modal_planner_endpoint', '14B planner URL', '', 'Private endpoint used for one planning call in Hybrid orchestrator mode.'],
    ['modal_model', 'Model ID'], ['modal_context', 'Context window', 'number'],
  ],
  'runtime-fields': [
    ['llama', 'llama-server executable'], ['gguf', 'GGUF path'], ['mmproj', 'Vision projector GGUF', '', 'Optional and model-specific. Projector processing uses CPU.'],
    ['context', 'Context window', 'number'],
    ['layers', 'GPU layers', 'number', '0 runs on CPU. Increase gradually while monitoring VRAM.'],
    ['cache', 'KV cache precision', ['f16', 'q8_0', 'q4_0']],
    ['flash', 'Flash Attention', ['auto', 'on', 'off']], ['threads', 'CPU threads', 'number', '0 lets llama.cpp choose.'],
    ['batch', 'Batch size', 'number'], ['ubatch', 'Micro-batch size', 'number'],
    ['parallel_slots', 'Parallel KV slots', 'number', '1 avoids splitting small VRAM; 2–4 accelerates concurrent subagents.'],
    ['spec_decoding', 'Speculative decoding', [['none', 'Off'], ['ngram-cache', 'N-gram Cache (Zero VRAM speedup)'], ['ngram-simple', 'N-gram Simple'], ['draft', 'Draft Model GGUF']]],
    ['spec_draft_gguf', 'Draft model GGUF path', '', 'Optional tiny model (e.g. 0.5B) when Speculative decoding = Draft Model GGUF.'],
    ['auto_start', 'Start managed model when Local Net opens', 'check'],
  ],
  'rag-fields': [
    ['embedding', 'CPU semantic embeddings', [['', 'Off · lexical retrieval'], 'BAAI/bge-small-en-v1.5', 'nomic-ai/nomic-embed-text-v1.5']],
    ['memory', 'Task ledger format', [['both', 'JSON and Markdown'], ['json', 'JSON'], ['markdown', 'Markdown']]],
    ['chunks', 'Primary excerpts', 'number'], ['file_limit', 'Maximum indexed files', 'number'],
    ['graph', 'Include one-hop dependency signatures', 'check'], ['tokenizer', 'Use llama.cpp tokenizer', 'check'],
    ['remember', 'Remember verified tasks across runs & sync to Studio memory', 'check'],
  ],
};

let state = { page: "chat" };
let token;
let settings;
let selectedTheme = 'editorial';
let settingsFields = {};
let config;
let toast;
let blueprints = [];

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function options(select, entries, value) {
  select.replaceChildren(...entries.map((entry) => {
    const [id, label] = Array.isArray(entry) ? entry : [entry, entry];
    const option = element('option', label);
    option.value = id;
    return option;
  }));
  if (value !== undefined) select.value = value;
}

async function api(path, body) {
  const request = body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-LocalNet-Token': token },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, request);
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || 'Request failed.');
  return value;
}

function notify(message, error = false) {
  clearTimeout(toast);
  $('message').hidden = false;
  $('message').dataset.error = String(error);
  $('message').textContent = message;
  if (!error) toast = setTimeout(() => { $('message').hidden = true; }, 4500);
}

function action(buttonId, run) {
  const button = typeof buttonId === 'string' ? $(buttonId) : buttonId;
  button.addEventListener('click', async () => {
    $('message').hidden = true;
    button.disabled = true;
    try { await run(); } catch (error) { notify(error.message, true); }
    finally { button.disabled = false; }
  });
}

function navigate(page) {
  if (page === 'workspace') history.replaceState(null, '', '#chat');
  if (!Object.hasOwn(labels, page)) page = 'chat';
  state.page = page;
  $('message').hidden = true;
  window.scrollTo({ top: 0, behavior: 'instant' });
  const inStudio = studioPages.includes(page);
  $('studio-page').hidden = !inStudio;
  $('space-history').hidden = !inStudio || page === 'projects';
  $('workspace-mode').value = inStudio ? page : '';
  $('sidebar-toggle').setAttribute('aria-expanded', 'false');
  if (['workflow', 'mcp', 'plugins', 'memory', 'settings'].includes(page)) $('advanced-nav').open = true;
  $('new-task-label').textContent = ({ projects: 'New project', assistant: 'New agent' })[page] || 'New chat';
  const surface = { mcp: 'plugins', settings: 'workflow', memory: 'workflow' }[page] || page;
  for (const name of ['setup', 'runtime', 'workflow', 'plugins']) $(name + '-page').hidden = name !== surface;
  const workflowTab = page === 'memory' ? 'memory' : page === 'settings' ? 'settings' : 'loops';
  for (const section of all('[data-workflow]')) section.hidden = section.dataset.workflow !== workflowTab;
  const wfHeader = $('workflow-page').querySelector('h1');
  const wfSub = $('workflow-page').querySelector('.view-header p');
  wfHeader.textContent = labels[page];
  wfSub.textContent = ({
    memory: 'Manage reusable Super-App blueprints, retrieval settings, and cross-session memory.',
    settings: 'Choose appearance and preferences.',
  })[page] || '';
  wfSub.hidden = !wfSub.textContent;
  for (const section of all('#plugins-page .settings-section')) section.hidden = false;
  if (inStudio) window.localNetStudio?.open(page);
  const navHighlight = page === 'mcp' ? 'plugins' : page;
  for (const link of all('nav [data-page]')) {
    if (link.dataset.page === navHighlight) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  for (const link of all('.workspace-rail a')) {
    if (link.hash === '#' + page) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  $('page-label').textContent = labels[page];
  if (page === 'runtime' && !$('hardware').childElementCount) refreshHardware().catch((error) => notify(error.message, true));
  if (surface === 'plugins') loadMcp().catch((error) => notify(error.message, true));
  if (page === 'setup' && !setupChecked) checkSetupHardware();
}

function go(page) {
  if (location.hash === '#' + page) navigate(page);
  else location.hash = page;
}

function title(text) { return text.charAt(0).toUpperCase() + text.slice(1); }

function renderCustomStudios() {
  if (!window.localNetSuperApp || !settings) return;
  const currentSettings = readSettings();
  window.localNetSuperApp.renderModelProfiles($('model-profiles-studio'), currentSettings.model_profiles || [], (nextProfiles) => {
    settings.model_profiles = nextProfiles;
    syncModelProfileSelect();
    renderCustomStudios();
  });
  syncModelProfileSelect();
}

function syncModelProfileSelect() {
  const select = $('studio-model_profile');
  if (!select || !settings) return;
  const prev = select.value;
  options(select, [['', 'Global runtime default'], ...(settings.model_profiles || []).map((p) => [p.id, p.name])], prev);
}

function renderBlueprintsUI() {
  if (!window.localNetSuperApp) return;
  window.localNetSuperApp.renderBlueprints($('blueprint-list'), blueprints, {
    async onApply(id) {
      const res = await api('/api/blueprints', { action: 'apply', id });
      settings = res.settings;
      blueprints = res.blueprints;
      fillSettings(settings);
      renderBlueprintsUI();
      notify('Blueprint applied.');
    },
    onExport(bp) {
      const blob = new Blob([JSON.stringify(bp, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = (bp.id || 'blueprint') + '.json';
      a.click();
      URL.revokeObjectURL(url);
    },
    async onDelete(id) {
      const res = await api('/api/blueprints', { action: 'delete', id });
      blueprints = res.blueprints;
      renderBlueprintsUI();
      notify('Blueprint removed.');
    },
  });
}

function buildSettings() {
  for (const [group, fields] of Object.entries(fieldGroups)) {
    for (const [key, text, type, help] of fields) {
      const label = element('label');
      let input;
      if (Array.isArray(type)) {
        input = element('select');
        options(input, type);
      } else if (type === 'area' || type === 'wide') {
        input = element('textarea', undefined, type === 'wide' ? 'code-input' : '');
        input.rows = 3;
        if (type === 'wide') label.className = 'wide';
      } else {
        input = element('input');
        input.type = { check: 'checkbox', number: 'number', decimal: 'number' }[type] || 'text';
        if (type === 'decimal') input.step = '0.01';
        if (input.type === 'text') input.spellcheck = false;
      }
      if (type === 'check') {
        label.className = 'check';
        label.append(input, document.createTextNode(text));
      } else {
        label.append(document.createTextNode(text), input);
      }
      if (help) label.append(element('span', help, 'hint'));
      input.id = 'setting-' + key;
      settingsFields[key] = input;
      $(group).append(label);
    }
  }
  options($('turn-thinking'), [['', 'Space default'], ...Object.keys(config.thinking).map((level) => [level, title(level)])]);
  options($('catalog'), Object.entries(config.models).map(([id, details]) => [id, details[0]]));
  $('catalog').value = 'qwen35';

}

function renderThemeSwatches(activeTheme) {
  const host = $('theme-swatches');
  if (!host) return;
  const normalized = activeTheme === 'dark' ? 'editorial' : activeTheme === 'light' ? 'daylight' : (activeTheme || 'editorial');
  selectedTheme = normalized;
  const themes = [
    { id: 'editorial', name: 'Editorial Espresso', desc: 'Warm dark espresso & terracotta', bg: '#201d19', card: '#2a251f', accent: '#c86947' },
    { id: 'daylight', name: 'Daylight Paper', desc: 'Crisp warm paper & sienna', bg: '#f8f7f4', card: '#fffefa', accent: '#9c4529' },
    { id: 'obsidian', name: 'Obsidian OLED', desc: 'Deep neutral charcoal & copper', bg: '#0f1012', card: '#17181c', accent: '#d97757' },
    { id: 'cyber', name: 'Cyber Slate', desc: 'Midnight slate & warm amber', bg: '#11181c', card: '#182227', accent: '#e09145' },
    { id: 'system', name: 'System Auto', desc: 'Follows Windows light/dark mode', bg: '#2c2722', card: '#f8f7f4', accent: '#c86947' },
  ];
  host.replaceChildren(...themes.map((t) => {
    const btn = element('button', undefined, 'theme-swatch' + (normalized === t.id ? ' active' : ''));
    btn.type = 'button';
    btn.setAttribute('role', 'radio');
    btn.setAttribute('aria-checked', String(normalized === t.id));
    const preview = element('span', undefined, 'swatch-preview');
    preview.style.background = `linear-gradient(135deg, ${t.bg} 0%, ${t.bg} 55%, ${t.card} 55%, ${t.card} 100%)`;
    const dot = element('i', undefined, 'swatch-dot');
    dot.style.background = t.accent;
    preview.append(dot);
    const meta = element('span', undefined, 'swatch-meta');
    meta.append(element('strong', t.name), element('small', t.desc));
    btn.append(preview, meta);
    btn.addEventListener('click', () => {
      selectedTheme = t.id;
      document.documentElement.dataset.theme = t.id;
      renderThemeSwatches(t.id);
    });
    return btn;
  }));
}

function fillSettings(values) {
  for (const [key, input] of Object.entries(settingsFields)) {
    if (input.type === 'checkbox') input.checked = values[key];
    else input.value = values[key] ?? '';
  }
  selectedTheme = values.theme === 'dark' ? 'editorial' : values.theme === 'light' ? 'daylight' : (values.theme || 'editorial');
  document.documentElement.dataset.theme = selectedTheme;
  renderThemeSwatches(selectedTheme);
  renderCustomStudios();
  window.localNetStudio?.syncModels();
}

function readSettings() {
  const values = { ...settings, theme: selectedTheme };
  for (const [key, input] of Object.entries(settingsFields)) {
    values[key] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value;
  }
  return values;
}

async function saveSettings() {
  settings = await api('/api/settings', readSettings());
  fillSettings(settings);
  notify('Settings saved.');
}

function renderRuntime(runtime) {
  const files = $('downloaded-files');
  const old = files.value;
  options(files, [['', 'Choose a file'], ...runtime.files.map((path) => [path, path.split(/[\\/]/).pop()])], old);
  $('stop-runtime').disabled = !runtime.managed;
  $('start-runtime').disabled = runtime.managed;
  $('download').disabled = runtime.download.status === 'downloading';
  const download = runtime.download;
  const transfer = download.total ? Math.floor(download.received / download.total * 100) + '%' :
    Math.round((download.received || 0) / 1024 ** 2) + ' MiB';
  $('download-status').textContent = {
    downloading: 'Downloading · ' + transfer, ready: 'Downloaded. Select the file below.',
    failed: download.error || 'Download failed.',
  }[download.status] || '';
  if (runtime.exit_code !== null && runtime.exit_code !== 0) {
    $('runtime-connection').textContent = 'The managed runtime exited with code ' + runtime.exit_code + '. Read the server log below.';
  }
}

function renderMcpStatus(servers) {
  const box = $('mcp-pool-status');
  if (!box || !Array.isArray(servers)) return;
  box.replaceChildren(...servers.map((srv) => {
    const chip = element('div', undefined, 'mcp-status-chip');
    chip.dataset.state = srv.status;
    chip.append(
      element('span', undefined, 'mcp-dot'),
      element('strong', srv.name),
      element('span', `${srv.status} · ${srv.policy} · ${srv.tool_count} tools`, 'hint')
    );
    if (srv.error) chip.title = srv.error;
    return chip;
  }));
}

async function refreshHardware() {
  const data = await api('/api/hardware');
  const specs = [[data.cpu_threads, 'logical CPU threads'], [data.ram_gib ?? 'Unknown', 'GiB RAM']];
  specs.push(...data.gpus.map((gpu) => [gpu.name, gpu.used_mib + ' / ' + gpu.total_mib + ' MiB VRAM']));
  if (!data.gpus.length) specs.push(['VRAM', 'unavailable via nvidia-smi']);
  $('hardware').replaceChildren(...specs.map(([value, label]) => {
    const row = element('span');
    row.append(element('strong', value), document.createTextNode(' ' + label));
    return row;
  }));
}

let setupChecked = false;
let setupState;

async function checkSetupHardware() {
  setupChecked = true;
  try {
    const data = await api('/api/hardware');
    const gpu = data.gpus[0];
    if (gpu) {
      $('setup-backend').value = 'cuda';
      $('setup-hardware').textContent = gpu.name + ' · ' + gpu.total_mib + ' MiB VRAM detected';
    } else {
      $('setup-hardware').textContent = data.cpu_threads + ' logical CPU threads detected. CPU runs on the widest range of machines.';
    }
  } catch {
    $('setup-hardware').textContent = 'Automatic hardware detection was unavailable. Choose CPU for a compatible starting point.';
  }
}

async function renderSetup(setup) {
  const previous = setupState;
  setupState = setup;
  const active = setup.status === 'running';
  $('setup-options').disabled = active;
  $('install-rag').disabled = active || config.rag_installed;
  if (setup.kind === 'rag') {
    $('rag-install-state').textContent = setup.message || '';
  } else if (setup.kind === 'attachments') {
    $('attachment-install-state').textContent = setup.message || '';
    $('install-attachments').disabled = active || setup.status === 'ready';
  } else {
    $('setup-progress').hidden = setup.status === 'idle';
    $('setup-message').textContent = setup.message;
    $('setup-warning').textContent = setup.warning;
    $('open-workspace').hidden = setup.status !== 'ready';
    $('setup-runtime-log').hidden = setup.status !== 'failed';
    for (const step of all('[data-setup-stage]')) step.dataset.current = String(step.dataset.setupStage === setup.stage);
    const transfer = $('setup-transfer');
    transfer.hidden = !active || !setup.received;
    if (setup.total) {
      transfer.max = setup.total;
      transfer.value = setup.received;
    } else {
      transfer.removeAttribute('value');
    }
  }
  if (setup.status === 'ready' && previous?.status !== 'ready') {
    settings = await api('/api/settings');
    fillSettings(settings);
    config.rag_installed = !!settings.embedding;
    $('install-rag').disabled = config.rag_installed;
    if (setup.kind === 'runtime') {
      $('model-status').dataset.connected = 'true';
      $('model-label').textContent = 'Local model connected';
    }
  }
}

function renderMcp(value) {
  $('mcp-config').value = JSON.stringify(value, null, 2);
  options($('mcp-server'), Object.keys(value.mcpServers));
}

async function loadMcp() {
  const [cfg, statusRes] = await Promise.all([
    mcpLoaded ? null : api('/api/mcp'),
    api('/api/mcp/status').catch(() => null),
  ]);
  if (cfg) {
    renderMcp(cfg);
    mcpLoaded = true;
  }
  if (statusRes) renderMcpStatus(statusRes.servers);
}

function selectedTool() {
  const server = $('mcp-server').value;
  const tool = $('tool-name').value.trim();
  if (!server || !tool) throw new Error('Choose an MCP server and tool.');
  const args = JSON.parse($('tool-args').value);
  if (!args || typeof args !== 'object' || Array.isArray(args)) throw new Error('Tool arguments must be an object.');
  return { server, tool, arguments: args };
}

function output(id, text) {
  $(id).hidden = false;
  $(id).textContent = text;
}

async function connectRuntime() {
  try {
    const { models, onboarded } = await api('/api/runtime/connect', {});
    settings.onboarded = onboarded;
    $('model-status').dataset.connected = String(!!models.length);
    $('model-label').textContent = models.length ? 'Local model connected' : 'No model loaded';
    $('runtime-connection').textContent = models.length ? 'Models · ' + models.join(', ') : 'The server reported no loaded models.';
  } catch (error) {
    $('model-status').dataset.connected = 'false';
    $('model-label').textContent = 'Model offline';
    $('runtime-connection').textContent = error.message;
    throw error;
  }
}

async function refresh() {
  const response = await api('/api/status');
  renderRuntime(response.runtime);
  renderMcpStatus(response.mcp_status);
  await renderSetup(response.setup);
}

async function init() {
  config = await api('/api/bootstrap');
  token = config.token;
  settings = config.settings;
  if (!settings.onboarded) $('model-label').textContent = 'Set up a model';
  blueprints = config.blueprints || [];
  buildSettings();
  fillSettings(settings);
  renderBlueprintsUI();
  renderMcpStatus(config.mcp_status);
  options($('setup-model'), Object.entries(config.models).map(([id, details]) => [id, details[0]]), 'qwen25');
  $('install-rag').disabled = config.rag_installed;
  renderRuntime(config.runtime);
  navigate(location.hash.slice(1));
  window.addEventListener('hashchange', () => navigate(location.hash.slice(1)));
  $('workspace-mode').addEventListener('change', (event) => go(event.target.value));
  $('sidebar-toggle').addEventListener('click', (event) => {
    const button = event.currentTarget;
    button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
  });
  $('sidebar-filter').addEventListener('input', window.localNetStudio.filterSidebar);
  $('composer-workspace').addEventListener('click', () => {
    if (state.page !== 'projects') {
      go('projects');
      return;
    }
    $('sidebar-toggle').setAttribute('aria-expanded', 'true');
    $('sidebar-filter').focus();
  });
  $('sidebar-new-project').addEventListener('click', () => window.localNetStudio.openProject());
  action('test-modal', async () => {
    $('modal-test-result').textContent = 'Connecting to Modal. A cold start may take a minute.';
    try {
      const { models } = await api('/api/modal/connect', {});
      $('modal-test-result').textContent = 'Connected · ' + models.join(', ');
    } catch (error) {
      $('modal-test-result').textContent = error.message;
    }
  });
  if (!studioPages.includes(state.page)) {
    api('/api/studio').then(({spaces}) => window.localNetStudio.renderProjects(spaces)).catch(() => {});
  }
  for (const button of all('.save')) action(button, saveSettings);
  action('probe-runtime', async () => {
    const info = await api('/api/runtime/probe', {});
    $('model-status').dataset.connected = String(!!info.models.length);
    $('model-label').textContent = info.models.length ? 'Local model connected' : 'No model loaded';
    const ctxText = info.n_ctx ? ` · Runtime n_ctx=${info.n_ctx}` : '';
    const modText = info.modalities?.vision ? ' · Vision active' : '';
    $('runtime-connection').textContent = (info.models.length ? 'Models · ' + info.models.join(', ') : 'No models loaded.') + ctxText + modText;
  });
  action('save-blueprint', async () => {
    const name = prompt('Blueprint name:', 'My Custom Workflow');
    if (!name || !name.trim()) return;
    const id = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'custom';
    const current = readSettings();
    const res = await api('/api/blueprints', {
      action: 'save',
      blueprint: { id, name: name.trim(), description: 'User-saved harness & stage blueprint.', settings: current },
    });
    blueprints = res.blueprints;
    renderBlueprintsUI();
    notify('Blueprint saved.');
  });
  $('import-blueprint')?.addEventListener('click', () => $('blueprint-file').click());
  $('blueprint-file')?.addEventListener('change', async () => {
    const file = $('blueprint-file').files?.[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      const res = await api('/api/blueprints', { action: 'save', blueprint: parsed });
      blueprints = res.blueprints;
      renderBlueprintsUI();
      notify('Imported blueprint ' + (parsed.name || parsed.id));
    } catch (error) {
      notify(error.message, true);
    } finally {
      $('blueprint-file').value = '';
    }
  });
  $('new-task').addEventListener('click', () => {
    if (studioPages.includes(state.page)) $('studio-new').click();
    else go('chat');
  });
  $('open-space-memory').addEventListener('click', () => window.localNetStudio.openMemory());
  $('model-status').addEventListener('click', () => go('runtime'));
  for (const id of ['existing-runtime', 'setup-runtime-log']) $(id).addEventListener('click', () => go('runtime'));
  $('guided-setup').addEventListener('click', () => go('setup'));
  $('open-workspace').addEventListener('click', () => go('chat'));
  $('setup-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    $('setup-options').disabled = true;
    try {
      await renderSetup(await api('/api/setup', {
        backend: $('setup-backend').value, model: $('setup-model').value,
        rag: $('setup-rag').checked, auto_start: $('setup-autostart').checked,
      }));
    } catch (error) {
      $('setup-options').disabled = false;
      notify(error.message, true);
    }
  });
  for (const button of all('[data-tab]')) button.addEventListener('click', () => {
    state.tab = button.dataset.tab;
    updateTabs();
    renderInspector().catch((error) => notify(error.message, true));
  });
  action('install-rag', async () => {
    await renderSetup(await api('/api/setup/rag', {}));
  });
  action('install-attachments', async () => {
    await renderSetup(await api('/api/setup/attachments', {}));
  });
  action('refresh-hardware', refreshHardware);
  action('connect', connectRuntime);
  action('download', async () => renderRuntime(await api('/api/runtime/download', { model: $('catalog').value })));
  action('download-custom', async () => {
    const repo = $('custom-hf-repo').value.trim();
    const filename = $('custom-hf-file').value.trim();
    if (!repo || !filename) throw new Error('Enter both a Hugging Face repo (owner/repo) and a .gguf filename.');
    renderRuntime(await api('/api/runtime/download-custom', { repo, filename }));
    notify('Custom GGUF download started.');
  });
  action('autotune-runtime', async () => {
    const res = await api('/api/runtime/autotune', {});
    settings = res.settings;
    fillSettings(settings);
    if (res.runtime) renderRuntime(res.runtime);
    notify('Auto-tuned for max speed: ' + res.summary + (res.restarted ? ' (Runtime restarted!)' : ''));
  });
  action('select-file', () => {
    if (!$('downloaded-files').value) throw new Error('Choose a downloaded GGUF first.');
    settingsFields.gguf.value = $('downloaded-files').value;
    notify('GGUF selected. Save runtime settings to use it.');
  });
  action('start-runtime', async () => {
    renderRuntime(await api('/api/runtime/start', {}));
    notify('Runtime starting. Test the connection after the model loads.');
  });
  action('stop-runtime', async () => renderRuntime(await api('/api/runtime/stop', {})));
  action('show-command', async () => output('runtime-output', (await api('/api/runtime/command', {})).command));
  action('show-runtime-log', async () => output('runtime-output', (await api('/api/runtime/log')).text || 'No managed runtime log yet.'));
  action('save-mcp', async () => {
    renderMcp(await api('/api/mcp', JSON.parse($('mcp-config').value)));
    await loadMcp();
    notify('MCP configuration saved.');
  });
  action('load-mcp-example', () => {
    $('mcp-config').value = JSON.stringify({
      mcpServers: {
        example: {
          command: 'python', args: ['-m', 'harness.example_mcp'],
          policy: 'auto', scopes: ['chat', 'project', 'agent'],
        },
      },
    }, null, 2);
  });
  action('list-tools', async () => {
    if (!$('mcp-server').value) {
      notify('Add and save an MCP server above (or click Load bundled example) before discovering tools.');
      return;
    }
    const { tools } = await api('/api/mcp/tools', { server: $('mcp-server').value });
    $('tool-list').replaceChildren(...tools.map((tool) => {
      const button = element('button', tool.name + (tool.description ? ' · ' + tool.description : ''), 'tool-entry');
      button.type = 'button';
      button.addEventListener('click', () => {
        $('tool-name').value = tool.name;
        $('tool-args').value = JSON.stringify(Object.fromEntries(
          (tool.inputSchema?.required || []).map((key) => [key, tool.inputSchema.properties?.[key]?.default ?? ''])
        ), null, 2);
        window.localNetSuperApp?.renderMcpSchemaForm($('mcp-schema-form'), tool, $('tool-args'));
        output('mcp-output', JSON.stringify(tool.inputSchema, null, 2));
      });
      return button;
    }));
    if (!tools.length) $('tool-list').append(element('p', 'The server returned no tools.', 'hint'));
    await loadMcp();
  });
  action('call-tool', async () => output('mcp-output', JSON.stringify(await api('/api/mcp/call', selectedTool()), null, 2)));
  action('attach-tool-space', async () => {
    const result = await window.localNetStudio.attachTool(selectedTool());
    output('mcp-output', JSON.stringify(result, null, 2));
    notify('Tool result attached to the last open space.');
  });

  window.localNetSuperApp?.initCommandPalette(() => [
    { category: 'Workspace', label: 'Chat', meta: '#chat', run: () => go('chat') },
    { category: 'Workspace', label: 'Projects', meta: '#projects', run: () => go('projects') },
    { category: 'Workspace', label: 'Agents', meta: '#assistant', run: () => go('assistant') },
    { category: 'Control', label: 'MCP & Tools', meta: '#plugins', run: () => go('plugins') },
    { category: 'Control', label: 'Models', meta: '#runtime', run: () => go('runtime') },
    { category: 'Control', label: 'Memory & Blueprints', meta: '#memory', run: () => go('memory') },
    { category: 'Control', label: 'Settings', meta: '#settings', run: () => go('settings') },
    { category: 'Action', label: 'Cancel Active Chat Turn', meta: 'Abort', run: () => api('/api/studio/cancel', {}) },
    ...['editorial', 'daylight', 'obsidian', 'cyber'].map((t) => ({
      category: 'Theme', label: 'Switch Theme · ' + title(t), meta: t,
      run: () => { selectedTheme = t; document.documentElement.dataset.theme = t; saveSettings(); },
    })),
    ...blueprints.map((bp) => ({
      category: 'Blueprint', label: 'Apply · ' + bp.name, meta: bp.id,
      run: async () => {
        const res = await api('/api/blueprints', { action: 'apply', id: bp.id });
        settings = res.settings;
        fillSettings(settings);
        notify('Applied ' + bp.name);
      },
    })),
  ]);

  let interrupted = 0;
  let previousConnectionLabel;
  async function poll() {
    try {
      await refresh();
      if (interrupted >= 3 && $('model-label').textContent === 'Dashboard connection interrupted') {
        $('model-label').textContent = previousConnectionLabel;
      }
      interrupted = 0;
    } catch {
      interrupted += 1;
      if (interrupted === 3) {
        previousConnectionLabel = $('model-label').textContent;
        $('model-label').textContent = 'Dashboard connection interrupted';
      }
    }
    finally { setTimeout(poll, 1350); }
  }
  await renderSetup(config.setup);
  poll();
}

init().catch((error) => notify(error.message, true));
