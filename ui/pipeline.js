'use strict';

window.localNetSuperApp = (() => {
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function tokenizeCommand(line) {
    const args = [];
    let current = '';
    let quote = '';
    for (let i = 0; i < line.length; i += 1) {
      const ch = line[i];
      if (quote) {
        if (ch === quote) quote = '';
        else current += ch;
      } else if (ch === '"' || ch === "'") {
        quote = ch;
      } else if (/\s/.test(ch)) {
        if (current) {
          args.push(current);
          current = '';
        }
      } else {
        current += ch;
      }
    }
    if (current) args.push(current);
    return args;
  }

  // 1. Visual Check Pill Builder synced with #checks textarea
  function initCheckBuilder(textarea) {
    const host = document.getElementById('check-builder');
    if (!host || !textarea) return;

    const presets = [
      ['pytest', ['python', '-m', 'pytest', '-q']],
      ['unittest', ['python', '-m', 'unittest', '-q']],
      ['ruff', ['python', '-m', 'ruff', 'check', '.']],
      ['npm test', ['npm', 'test']],
      ['tsc', ['npx', 'tsc', '--noEmit']],
      ['cargo test', ['cargo', 'test']],
    ];

    let rawMode = false;

    function parseLines() {
      return textarea.value
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean)
        .map((l) => {
          try { return JSON.parse(l); } catch { return tokenizeCommand(l); }
        })
        .filter((arr) => Array.isArray(arr) && arr.length > 0);
    }

    function writeLines(list) {
      textarea.value = list.map((arr) => JSON.stringify(arr)).join('\n');
      render();
    }

    function render() {
      host.replaceChildren();
      const top = el('div', 'check-builder-top');
      const presetRow = el('div', 'preset-chips');
      for (const [label, cmd] of presets) {
        const chip = el('button', 'chip-btn', '+ ' + label);
        chip.type = 'button';
        chip.addEventListener('click', () => {
          const list = parseLines();
          if (!list.some((x) => JSON.stringify(x) === JSON.stringify(cmd))) list.push(cmd);
          writeLines(list);
        });
        presetRow.append(chip);
      }
      const toggle = el('button', 'text-button', rawMode ? 'Visual builder' : 'Raw JSON');
      toggle.type = 'button';
      toggle.addEventListener('click', () => {
        rawMode = !rawMode;
        textarea.hidden = !rawMode;
        render();
      });
      top.append(presetRow, toggle);
      host.append(top);

      textarea.hidden = !rawMode;
      if (rawMode) return;

      const pills = el('div', 'check-pills');
      const list = parseLines();
      list.forEach((cmd, idx) => {
        const pill = el('span', 'check-pill');
        pill.append(el('code', undefined, cmd.join(' ')));
        const rm = el('button', 'pill-rm', '×');
        rm.type = 'button';
        rm.title = 'Remove command';
        rm.addEventListener('click', () => {
          list.splice(idx, 1);
          writeLines(list);
        });
        pill.append(rm);
        pills.append(pill);
      });
      host.append(pills);

      const row = el('div', 'input-row check-add-row');
      const input = el('input');
      input.type = 'text';
      input.placeholder = 'Type command e.g. python -m pytest -q tests/test_app.py';
      input.spellcheck = false;
      const addBtn = el('button', 'secondary compact', 'Add check');
      addBtn.type = 'button';
      const commit = () => {
        const tokens = tokenizeCommand(input.value.trim());
        if (!tokens.length) return;
        const next = parseLines();
        next.push(tokens);
        input.value = '';
        writeLines(next);
      };
      addBtn.addEventListener('click', commit);
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
          e.preventDefault();
          commit();
        }
      });
      row.append(input, addBtn);
      host.append(row);
    }

    render();
    return { refresh: render };
  }

  // 2. Token Budget Stacked Gauge
  function renderTokenBar(container, alloc) {
    if (!container) return;
    container.replaceChildren();
    if (!alloc || !alloc.context) return;

    const ctx = alloc.context || 4096;
    const segments = [
      ['System', alloc.system || 0, 'var(--seg-1, #bc6040)'],
      ['Task & Notes', (alloc.task || 0) + (alloc.instructions || 0) + (alloc.notes || 0), 'var(--seg-2, #d49a6a)'],
      ['Memory', alloc.memory || 0, 'var(--seg-3, #7da17e)'],
      ['History', alloc.history || 0, 'var(--seg-4, #6c8ead)'],
      ['Evidence', (alloc.evidence || 0) + (alloc.source || 0) + (alloc.references || 0), 'var(--seg-5, #a98bb8)'],
      ['Output Cap', alloc.output || 0, 'var(--seg-6, #5e7266)'],
    ].filter((s) => s[1] > 0);

    const used = segments.reduce((sum, s) => sum + s[1], 0);
    const pct = Math.min(100, Math.round((used / ctx) * 100));

    const header = el('div', 'token-bar-head');
    header.append(
      el('span', 'token-bar-title', 'Context allocation'),
      el('span', 'token-bar-stats', `${used.toLocaleString()} / ${ctx.toLocaleString()} tok (${pct}%)`)
    );
    const bar = el('div', 'token-bar');
    for (const [label, val, color] of segments) {
      const seg = el('div', 'token-seg');
      seg.style.width = `${Math.max(1.5, (val / ctx) * 100)}%`;
      seg.style.background = color;
      seg.title = `${label}: ${val} tokens`;
      bar.append(seg);
    }
    const legend = el('div', 'token-legend');
    for (const [label, val, color] of segments) {
      const item = el('span', 'token-legend-item');
      const dot = el('i', 'token-dot');
      dot.style.background = color;
      item.append(dot, document.createTextNode(`${label} ${val}`));
      legend.append(item);
    }
    container.append(header, bar, legend);
  }

  // 3. Visual Pipeline Stage Composer & Ribbon
  const defaultStages = [
    { id: 'librarian', kind: 'librarian', name: 'Librarian', enabled: true, model_profile: '', max_tokens: 384, temperature: 0.12, tool_steps: 0, instructions: '' },
    { id: 'diagnose', kind: 'diagnose', name: 'Architect & Diagnose', enabled: true, model_profile: '', max_tokens: 512, temperature: 0.12, tool_steps: 0, instructions: '' },
    { id: 'coder', kind: 'coder', name: 'Worktree ReAct Coder', enabled: true, model_profile: '', max_tokens: 1152, temperature: 0.18, tool_steps: 2, instructions: '' },
    { id: 'critic', kind: 'critic', name: 'Post-Verify Critic', enabled: false, model_profile: '', max_tokens: 320, temperature: 0.12, tool_steps: 0, instructions: '' },
  ];

  function effectiveStages(settings) {
    if (Array.isArray(settings?.pipeline) && settings.pipeline.length) {
      return settings.pipeline.map((s) => ({ ...s }));
    }
    const list = [];
    list.push({ ...defaultStages[0], enabled: settings?.librarian !== false, instructions: settings?.library_instructions || '' });
    try {
      const advs = JSON.parse(settings?.advisors || '[]');
      advs.forEach((a, idx) => {
        list.push({
          id: 'advisor-' + (idx + 1), kind: 'advisor', name: a.name, enabled: true,
          model_profile: '', max_tokens: 320, temperature: 0.12, tool_steps: 0, instructions: a.instructions || '',
        });
      });
    } catch {}
    list.push({ ...defaultStages[1], enabled: settings?.diagnose !== false, instructions: settings?.diagnosis_instructions || '' });
    list.push({
      ...defaultStages[2], enabled: true, max_tokens: settings?.output || 1152,
      temperature: settings?.temperature ?? 0.18, tool_steps: settings?.coder_tool_steps ?? 2,
      instructions: settings?.coder_instructions || '',
    });
    list.push({ ...defaultStages[3], enabled: Boolean(settings?.critic), instructions: settings?.critic_instructions || '' });
    return list;
  }

  function renderCodingRibbon(container, settings) {
    if (!container) return;
    container.replaceChildren();
    const stages = effectiveStages(settings);
    const profiles = new Map((settings?.model_profiles || []).map((p) => [p.id, p.name]));
    const items = [
      { name: 'Retrieve (AST+RRF)', enabled: true, meta: (settings?.chunks || 10) + ' chunks' },
      ...stages.map((s) => ({
        name: s.name,
        enabled: s.enabled,
        meta: [s.kind === 'coder' && s.tool_steps ? `ReAct×${s.tool_steps}` : '', profiles.get(s.model_profile) || ''].filter(Boolean).join(' · '),
      })),
      { name: 'Verify Worktree', enabled: true, meta: settings?.worktree_links !== false ? 'Linked deps' : 'Clean' },
    ];
    items.forEach((item) => {
      const node = el('span', 'ribbon-node' + (item.enabled ? ' active' : ' off'));
      node.append(el('strong', undefined, item.name));
      if (item.meta) node.append(el('small', undefined, item.meta));
      container.append(node);
    });
  }

  function renderPipelineStudio(container, settings, onChange) {
    if (!container) return;
    const stages = effectiveStages(settings);
    const profiles = settings?.model_profiles || [];
    container.replaceChildren();

    const toolbar = el('div', 'section-actions');
    const addAdv = el('button', 'secondary compact', '+ Add Advisor Stage');
    addAdv.type = 'button';
    addAdv.addEventListener('click', () => {
      const next = [...stages];
      const idx = Math.max(0, next.findIndex((s) => s.kind === 'coder'));
      next.splice(idx, 0, {
        id: 'advisor-' + Date.now().toString(36).slice(-4),
        kind: 'advisor', name: 'Compatibility Advisor', enabled: true,
        model_profile: '', max_tokens: 320, temperature: 0.12, tool_steps: 0,
        instructions: 'Identify public API contracts and edge cases to preserve.',
      });
      onChange(next);
    });
    const resetBtn = el('button', 'text-button', 'Reset to preset defaults');
    resetBtn.type = 'button';
    resetBtn.addEventListener('click', () => onChange([]));
    toolbar.append(addAdv, resetBtn);
    container.append(toolbar);

    const grid = el('div', 'stage-cards');
    stages.forEach((stage, index) => {
      const card = el('article', 'stage-card' + (stage.enabled ? '' : ' disabled'));
      const head = el('div', 'stage-card-head');
      const left = el('label', 'check');
      const toggle = el('input');
      toggle.type = 'checkbox';
      toggle.checked = stage.enabled;
      toggle.disabled = stage.kind === 'coder';
      toggle.addEventListener('change', () => {
        stages[index].enabled = toggle.checked;
        onChange(stages);
      });
      left.append(toggle, el('strong', undefined, stage.name), el('span', 'badge-kind', stage.kind));

      const btns = el('div', 'stage-moves');
      const up = el('button', 'secondary compact', '↑');
      up.type = 'button';
      up.disabled = index === 0;
      up.addEventListener('click', () => {
        [stages[index - 1], stages[index]] = [stages[index], stages[index - 1]];
        onChange(stages);
      });
      const down = el('button', 'secondary compact', '↓');
      down.type = 'button';
      down.disabled = index === stages.length - 1;
      down.addEventListener('click', () => {
        [stages[index + 1], stages[index]] = [stages[index], stages[index + 1]];
        onChange(stages);
      });
      btns.append(up, down);
      if (stage.kind === 'advisor') {
        const del = el('button', 'secondary compact', '×');
        del.type = 'button';
        del.addEventListener('click', () => {
          stages.splice(index, 1);
          onChange(stages);
        });
        btns.append(del);
      }
      head.append(left, btns);
      card.append(head);

      const controls = el('div', 'stage-card-grid');
      const nameLbl = el('label', undefined, 'Stage name');
      const nameIn = el('input');
      nameIn.value = stage.name;
      nameIn.maxLength = 60;
      nameIn.addEventListener('change', () => { stages[index].name = nameIn.value.trim() || stage.kind; onChange(stages); });
      nameLbl.append(nameIn);

      const profLbl = el('label', undefined, 'Model route');
      const profSel = el('select');
      const profOpts = [['', 'Global runtime model'], ...profiles.map((p) => [p.id, p.name])];
      profOpts.forEach(([val, txt]) => {
        const opt = el('option', undefined, txt);
        opt.value = val;
        profSel.append(opt);
      });
      profSel.value = stage.model_profile || '';
      profSel.addEventListener('change', () => { stages[index].model_profile = profSel.value; onChange(stages); });
      profLbl.append(profSel);

      const tokLbl = el('label', undefined, 'Max tokens');
      const tokIn = el('input');
      tokIn.type = 'number';
      tokIn.min = 64;
      tokIn.max = 8192;
      tokIn.value = stage.max_tokens || 512;
      tokIn.addEventListener('change', () => { stages[index].max_tokens = Number(tokIn.value) || 512; onChange(stages); });
      tokLbl.append(tokIn);

      const tempLbl = el('label', undefined, 'Temperature');
      const tempIn = el('input');
      tempIn.type = 'number';
      tempIn.min = 0;
      tempIn.max = 1.5;
      tempIn.step = 0.02;
      tempIn.value = stage.temperature ?? 0.18;
      tempIn.addEventListener('change', () => { stages[index].temperature = Number(tempIn.value); onChange(stages); });
      tempLbl.append(tempIn);

      controls.append(nameLbl, profLbl, tokLbl, tempLbl);

      if (stage.kind === 'coder') {
        const stepLbl = el('label', undefined, 'Worktree ReAct steps');
        const stepIn = el('input');
        stepIn.type = 'number';
        stepIn.min = 0;
        stepIn.max = 6;
        stepIn.value = stage.tool_steps ?? 2;
        stepIn.addEventListener('change', () => { stages[index].tool_steps = Number(stepIn.value); onChange(stages); });
        stepLbl.append(stepIn);
        controls.append(stepLbl);
      }

      const instLbl = el('label', 'wide', 'Role instructions');
      const instIn = el('textarea');
      instIn.rows = 2;
      instIn.placeholder = 'Optional custom guidance for this stage…';
      instIn.value = stage.instructions || '';
      instIn.addEventListener('change', () => { stages[index].instructions = instIn.value; onChange(stages); });
      instLbl.append(instIn);
      controls.append(instLbl);

      card.append(controls);
      grid.append(card);
    });
    container.append(grid);
  }

  // 4. Model Profile Manager
  function renderModelProfiles(container, profiles, onChange) {
    if (!container) return;
    const list = Array.isArray(profiles) ? profiles.map((p) => ({ ...p })) : [];
    container.replaceChildren();

    const addBtn = el('button', 'secondary compact', '+ Add Model Profile');
    addBtn.type = 'button';
    addBtn.addEventListener('click', () => {
      list.push({
        id: 'profile-' + (list.length + 1),
        name: 'Fast Local 3B',
        endpoint: 'http://127.0.0.1:8080/v1',
        model: '',
        api_key_env: 'LOCALNET_MODEL_KEY',
        context: 8192,
        disable_thinking: true,
      });
      onChange(list);
    });
    container.append(addBtn);

    if (!list.length) {
      container.append(el('p', 'hint', 'No specialized model profiles yet. Add profiles to route Librarian/Critic to fast 3B models and Coder to larger models.'));
      return;
    }

    const grid = el('div', 'profile-cards');
    list.forEach((p, idx) => {
      const card = el('article', 'stage-card');
      const head = el('div', 'stage-card-head');
      head.append(el('strong', undefined, p.name || p.id));
      const rm = el('button', 'secondary compact', 'Remove');
      rm.type = 'button';
      rm.addEventListener('click', () => { list.splice(idx, 1); onChange(list); });
      head.append(rm);

      const fields = el('div', 'stage-card-grid');
      const makeInput = (label, key, type = 'text', placeholder = '') => {
        const lbl = el('label', undefined, label);
        const inp = el('input');
        inp.type = type;
        inp.value = p[key] ?? '';
        inp.placeholder = placeholder;
        inp.addEventListener('change', () => {
          list[idx][key] = type === 'number' ? Number(inp.value) : inp.value.trim();
          onChange(list);
        });
        lbl.append(inp);
        return lbl;
      };
      fields.append(
        makeInput('Profile ID', 'id', 'text', 'fast-3b'),
        makeInput('Display Name', 'name', 'text', 'Fast Local 3B'),
        makeInput('Loopback Endpoint URL', 'endpoint', 'text', 'http://127.0.0.1:8080/v1'),
        makeInput('Model ID', 'model', 'text', 'Blank = server default'),
        makeInput('Context Window', 'context', 'number', '8192'),
        makeInput('API Key Env Var', 'api_key_env', 'text', 'LOCALNET_MODEL_KEY')
      );
      card.append(head, fields);
      grid.append(card);
    });
    container.append(grid);
  }

  // 5. Blueprints Cards
  function renderBlueprints(container, blueprints, callbacks) {
    if (!container) return;
    container.replaceChildren();
    const grid = el('div', 'blueprint-grid');
    for (const bp of blueprints || []) {
      const card = el('article', 'blueprint-card');
      const head = el('div', 'blueprint-head');
      head.append(el('strong', undefined, bp.name));
      if (bp.builtin) head.append(el('span', 'badge-kind', 'Built-in'));
      card.append(head, el('p', 'hint', bp.description || 'Custom workflow & stage blueprint.'));
      const row = el('div', 'studio-action-row');
      const applyBtn = el('button', 'primary compact', 'Apply');
      applyBtn.type = 'button';
      applyBtn.addEventListener('click', () => callbacks.onApply(bp.id));
      const exportBtn = el('button', 'secondary compact', 'Export JSON');
      exportBtn.type = 'button';
      exportBtn.addEventListener('click', () => callbacks.onExport(bp));
      row.append(applyBtn, exportBtn);
      if (!bp.builtin) {
        const delBtn = el('button', 'text-button', 'Delete');
        delBtn.type = 'button';
        delBtn.addEventListener('click', () => callbacks.onDelete(bp.id));
        row.append(delBtn);
      }
      card.append(row);
      grid.append(card);
    }
    container.append(grid);
  }

  // 6. Auto Schema Form for MCP Tool Arguments
  function renderMcpSchemaForm(container, tool, argsTextarea) {
    if (!container) return;
    container.replaceChildren();
    const schema = tool?.inputSchema;
    const props = schema?.properties;
    if (!props || !Object.keys(props).length) return;

    let currentObj = {};
    try { currentObj = JSON.parse(argsTextarea.value || '{}'); } catch {}

    const formBox = el('div', 'mcp-schema-form');
    formBox.append(el('strong', 'mcp-schema-title', `Inputs for ${tool.name}`));
    const required = new Set(schema.required || []);

    Object.entries(props).forEach(([key, def]) => {
      const wrap = el('label', def.type === 'boolean' ? 'check' : '');
      let input;
      if (Array.isArray(def.enum)) {
        input = el('select');
        def.enum.forEach((v) => {
          const opt = el('option', undefined, String(v));
          opt.value = v;
          input.append(opt);
        });
        input.value = currentObj[key] ?? def.default ?? def.enum[0];
      } else if (def.type === 'boolean') {
        input = el('input');
        input.type = 'checkbox';
        input.checked = Boolean(currentObj[key] ?? def.default ?? false);
      } else if (def.type === 'integer' || def.type === 'number') {
        input = el('input');
        input.type = 'number';
        input.value = currentObj[key] ?? def.default ?? 0;
      } else {
        input = el('input');
        input.type = 'text';
        input.value = currentObj[key] ?? def.default ?? '';
        input.placeholder = def.description || key;
      }
      const sync = () => {
        let obj = {};
        try { obj = JSON.parse(argsTextarea.value || '{}'); } catch {}
        obj[key] = def.type === 'boolean' ? input.checked : (def.type === 'integer' || def.type === 'number') ? Number(input.value) : input.value;
        argsTextarea.value = JSON.stringify(obj, null, 2);
      };
      input.addEventListener('input', sync);
      input.addEventListener('change', sync);
      if (def.type === 'boolean') {
        wrap.append(input, document.createTextNode(key + (required.has(key) ? ' *' : '')));
      } else {
        wrap.append(document.createTextNode(key + (required.has(key) ? ' *' : '')), input);
      }
      if (def.description && def.type !== 'boolean') {
        wrap.append(el('span', 'hint', def.description));
      }
      formBox.append(wrap);
    });
    container.append(formBox);
  }

  // 7. Global Ctrl+K Command Palette
  function initCommandPalette(getEntries) {
    const dialog = document.getElementById('cmd-palette');
    const input = document.getElementById('cmd-palette-input');
    const list = document.getElementById('cmd-palette-list');
    const trigger = document.getElementById('open-palette');
    if (!dialog || !input || !list) return;

    let items = [];
    let selected = 0;

    function renderList() {
      const q = input.value.trim().toLowerCase();
      items = getEntries().filter((e) => !q || (e.label + ' ' + (e.meta || '')).toLowerCase().includes(q)).slice(0, 18);
      if (selected >= items.length) selected = Math.max(0, items.length - 1);
      list.replaceChildren(...items.map((item, idx) => {
        const btn = el('button', 'cmd-item' + (idx === selected ? ' active' : ''));
        btn.type = 'button';
        btn.append(el('span', 'cmd-cat', item.category || 'Action'), el('strong', undefined, item.label));
        if (item.meta) btn.append(el('small', undefined, item.meta));
        btn.addEventListener('click', () => {
          close();
          item.run();
        });
        return btn;
      }));
      if (!items.length) list.append(el('p', 'hint', 'No matching commands or spaces.'));
    }

    function open() {
      dialog.hidden = false;
      input.value = '';
      selected = 0;
      renderList();
      requestAnimationFrame(() => input.focus());
    }

    function close() {
      dialog.hidden = true;
    }

    if (trigger) trigger.addEventListener('click', open);
    dialog.addEventListener('pointerdown', (e) => { if (e.target === dialog) close(); });
    input.addEventListener('input', () => { selected = 0; renderList(); });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
      else if (e.key === 'ArrowDown' && items.length) {
        e.preventDefault(); selected = (selected + 1) % items.length; renderList();
      } else if (e.key === 'ArrowUp' && items.length) {
        e.preventDefault(); selected = (selected - 1 + items.length) % items.length; renderList();
      } else if (e.key === 'Enter' && items[selected]) {
        e.preventDefault(); const chosen = items[selected]; close(); chosen.run();
      }
    });

    document.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        if (dialog.hidden) open();
        else close();
      }
    });

    return { open, close };
  }

  return {
    initCheckBuilder,
    renderTokenBar,
    effectiveStages,
    renderCodingRibbon,
    renderPipelineStudio,
    renderModelProfiles,
    renderBlueprints,
    renderMcpSchemaForm,
    initCommandPalette,
  };
})();
