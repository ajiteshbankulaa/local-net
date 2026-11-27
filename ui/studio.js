'use strict';

(() => {
  const modes = {
    chat: { kind: 'chat', name: 'Chat', list: 'Recent chats', item: 'chat' },
    projects: { kind: 'project', name: 'Projects', list: 'Projects', item: 'project' },
    assistant: { kind: 'agent', name: 'Assistant', list: 'Agents', item: 'agent' },
  };
  const defaults = { recent: 6, steps: 3, memory: 460, evidence: 720, recall: true,
    auto_compact: true, learning: false, vision: false, strategy: 'balanced', model: '', model_profile: '', subagent_model_profile: '' };
  const current = { page: null, ids: {}, detail: null, stamp: {}, loading: false };
  const fileLink = (name, id) => {
    const link = element('a', name, 'studio-file-link');
    link.href = '/api/studio/file/' + id;
    link.download = '';
    return link;
  };
  const button = (label, callback) => {
    const result = element('button', label, 'text-button');
    result.type = 'button';
    action(result, callback);
    return result;
  };
  const spaceId = () => current.ids[current.page];
  const post = (route, body) => api('/api/studio/' + route, { space: spaceId(), ...body });
  const directions = [['concise', 'Concise'], ['explore', 'Explore'], ['verify', 'Verify'], ['act', 'Act']];
  let live;

  function followConversation() {
    const scroll = $('studio-scroll');
    if (scroll.scrollHeight - scroll.clientHeight - scroll.scrollTop >= 90) return;
    requestAnimationFrame(() => { scroll.scrollTop = scroll.scrollHeight; });
  }

  function activity(visible, label, text = '', extra = {}) {
    followConversation();
    $('studio-live').hidden = !visible;
    $('studio-live').dataset.phase = extra.phase || 'preparing';
    if (label && $('studio-pending').textContent !== label) $('studio-pending').textContent = label;
    const speedBadge = $('studio-live-speed');
    if (speedBadge) {
      const tps = extra.metrics?.tok_s;
      speedBadge.hidden = !visible || !tps;
      if (tps) speedBadge.textContent = `${tps} tok/s`;
    }
    const thinkWrap = $('studio-live-thinking-wrap');
    const thinkEl = $('studio-live-thinking');
    const thinkMeta = $('studio-live-thinking-meta');
    if (thinkWrap && thinkEl) {
      const reasoning = visible && extra.reasoning ? String(extra.reasoning) : '';
      thinkWrap.hidden = !reasoning;
      thinkEl.textContent = reasoning;
      if (thinkMeta) {
        const estTok = Math.max(1, Math.round(reasoning.length / 4));
        thinkMeta.textContent = reasoning ? `~${estTok} tokens` : '';
      }
      if (reasoning) thinkEl.scrollTop = thinkEl.scrollHeight;
    }
    const approvalBox = $('studio-approval');
    if (approvalBox) {
      const req = visible && extra.approval ? extra.approval : null;
      approvalBox.hidden = !req;
      if (!req) {
        approvalBox.replaceChildren();
        delete approvalBox.dataset.reqId;
      } else if (approvalBox.dataset.reqId !== req.id) {
        approvalBox.dataset.reqId = req.id;
        const header = element('strong', `Tool permission required: ${req.server} → ${req.tool}`);
        const args = element('pre', JSON.stringify(req.arguments || {}, null, 2), 'studio-tool-result');
        const actions = element('div', undefined, 'studio-action-row');
        const allow = element('button', 'Approve & Run', 'primary compact');
        const deny = element('button', 'Deny', 'secondary compact danger-btn');
        allow.type = 'button';
        deny.type = 'button';
        const respond = async (approved) => {
          allow.disabled = true;
          deny.disabled = true;
          await api('/api/studio/approve', { id: req.id, approved });
        };
        action(allow, () => respond(true));
        action(deny, () => respond(false));
        actions.append(allow, deny);
        approvalBox.replaceChildren(header, args, actions);
      }
    }
    if (window.localNetMarkdown && text) {
      $('studio-live-text').replaceChildren(window.localNetMarkdown.render(text, 'assistant'));
    } else {
      $('studio-live-text').textContent = text;
    }
  }

  function watchTurn(id) {
    if (live?.id === id) return;
    live?.source.close();
    live = null;
    if (!id) return;
    const source = new EventSource('/api/studio/live/' + id);
    live = { id, source };
    source.onmessage = (event) => {
      if (live?.source !== source) return;
      const update = JSON.parse(event.data);
      if (update.phase === 'done') {
        source.close();
        refresh().catch(() => {});
        return;
      }
      const labels = {
        planning: 'Planning on Modal',
        preparing: 'Preparing context',
        thinking: 'Thinking',
        writing: 'Writing',
        tool: 'Using a tool',
        comparing: 'Comparing drafts',
        'awaiting approval': 'Awaiting approval',
      };
      activity(true, labels[update.phase] || update.phase, update.text, {
        reasoning: update.reasoning,
        metrics: update.metrics,
        approval: update.approval,
        phase: update.phase,
      });
    };
  }

  function wheel(trigger, items, choose, caption) {
    const menu = element('div', undefined, 'steering-wheel');
    menu.setAttribute('popover', 'auto');
    menu.setAttribute('aria-label', caption);
    const center = element('span', caption, 'wheel-center');
    menu.append(center);
    trigger.after(menu);
    let held, timer, dragging = false, origin, selected;
    const pick = (index) => {
      menu.hidePopover();
      trigger.focus();
      Promise.resolve(choose(items[index][0])).catch((error) => notify(error.message, true));
    };
    const buttons = items.map(([, name], index) => {
      const entry = element('button', name, 'wheel-choice');
      entry.type = 'button';
      entry.dataset.position = String(index);
      entry.addEventListener('click', () => pick(index));
      menu.append(entry);
      return entry;
    });
    function show(focus) {
      if (!menu.matches(':popover-open')) menu.showPopover();
      if (focus) buttons[0].focus();
    }
    trigger.addEventListener('click', () => {
      if (dragging) { dragging = false; return; }
      if (menu.matches(':popover-open')) menu.hidePopover();
      else show(true);
    });
    trigger.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      held = event.pointerId;
      origin = [event.clientX, event.clientY];
      selected = undefined;
      dragging = false;
      trigger.setPointerCapture(held);
      timer = setTimeout(() => { dragging = true; show(false); }, 220);
    });
    trigger.addEventListener('pointermove', (event) => {
      if (event.pointerId !== held) return;
      const x = event.clientX - origin[0], y = event.clientY - origin[1];
      const distance = Math.hypot(x, y);
      if (distance > 14 && !dragging) { clearTimeout(timer); dragging = true; show(false); }
      if (!dragging) return;
      const angle = (Math.atan2(y, x) + Math.PI / 2 + 2 * Math.PI) % (2 * Math.PI);
      const index = Math.round(angle / (Math.PI / 2)) % 4;
      selected = distance >= 24 && index < buttons.length ? index : undefined;
      buttons.forEach((entry, i) => { entry.dataset.highlight = String(i === selected); });
    });
    function release(event) {
      if (event.pointerId !== held) return;
      clearTimeout(timer);
      held = undefined;
      if (dragging && selected !== undefined && event.type === 'pointerup') pick(selected);
      if (event.type === 'pointercancel' && menu.matches(':popover-open')) menu.hidePopover();
      buttons.forEach((entry) => { delete entry.dataset.highlight; });
    }
    trigger.addEventListener('pointerup', release);
    trigger.addEventListener('pointercancel', release);
    menu.addEventListener('keydown', (event) => {
      const index = ['ArrowUp', 'ArrowRight', 'ArrowDown', 'ArrowLeft'].indexOf(event.key);
      if (index >= 0 && buttons[index]) { event.preventDefault(); buttons[index].focus(); }
    });
  }

  wheel($('studio-steer'), directions, (direction) => {
    current.direction = current.direction === direction ? '' : direction;
    $('studio-steer').textContent = directions.find(([value]) => value === current.direction)?.[1] || 'Steer';
  }, 'Steer next message');

  function messageBody(message) {
    if (window.localNetMarkdown) {
      return window.localNetMarkdown.render(message.content, message.role);
    }
    const body = element('div', undefined, 'studio-content');
    body.textContent = message.content;
    return body;
  }

  function turnControls() {
    const temperature = $('turn-temperature').value;
    const model = $('composer-model-select').value;
    return {
      model_profile: model.startsWith('@') ? '' : model,
      use_modal: model === '@modal',
      hybrid: model === '@hybrid',
      subagent_model_profile: $('turn-subagent-profile')?.value || '',
      thinking: $('turn-thinking').value,
      thinking_mode: $('turn-thinking-mode')?.value || 'auto',
      thinking_budget: Number($('turn-thinking-budget')?.value ?? -1),
      thinking_steer: ($('turn-thinking-steer')?.value || '').trim(),
      candidates: Number($('turn-candidates').value),
      steer: $('turn-steer').checked,
      direction: current.direction || '',
      ...(temperature === '' ? {} : { temperature: Number(temperature) }),
    };
  }

  function renderMessages(messages) {
    const thread = $('studio-transcript');
    followConversation();
    let latestAllocation = null;
    thread.replaceChildren(...messages.map((message, idx) => {
      if (message.role === 'assistant' && message.details?.allocation) {
        latestAllocation = message.details.allocation;
      }
      const row = element('article', undefined, 'studio-message');
      row.dataset.role = message.role;
      const head = element('header');
      const titleGroup = element('div', undefined, 'msg-head-left');
      titleGroup.append(element('strong', message.role === 'assistant' ? 'Local Net' :
        message.role === 'error' ? 'Run issue' : message.details.routine ? 'Routine' : 'You'));
      const time = element('time', new Date(message.created).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }));
      time.dateTime = message.created;
      titleGroup.append(time);
      const actions = element('div', undefined, 'msg-actions');
      actions.append(button('Copy', async () => {
        await navigator.clipboard.writeText(message.content || '');
        notify('Message copied.');
      }));
      if (message.role === 'user') {
        actions.append(button('Edit', async () => {
          $('studio-prompt').value = message.content || '';
          await post('message-truncate', { id: message.id });
          await refresh();
          $('studio-prompt').focus();
        }));
      }
      if (message.role === 'assistant' && !current.sending) {
        const prevUser = [...messages.slice(0, idx)].reverse().find((m) => m.role === 'user');
        if (prevUser) {
          actions.append(button('Regenerate', async () => {
            await post('message-truncate', { id: prevUser.id });
            await post('turn', { message: prevUser.content, controls: turnControls() });
            await refresh();
          }));
        }
      }
      actions.append(button('Delete', async () => {
        await post('message-delete', { id: message.id });
        await refresh();
      }));
      head.append(titleGroup, actions);
      row.append(head, messageBody(message));
      if (message === messages.at(-1) && message.details.branches?.length > 1) {
        const branches = element('button', 'Choose draft', 'secondary compact');
        branches.type = 'button';
        row.append(branches);
        wheel(branches, message.details.branches.map((_, index) => [index, 'Draft ' + (index + 1)]), async (index) => {
          await post('branch', { message: message.id, index });
          await refresh();
        }, 'Choose draft');
      }
      for (const file of message.details.artifacts || []) row.append(fileLink(file.name + ' ↓', file.id));
      if (current.page === 'assistant' && message.role === 'assistant' && 'speechSynthesis' in window) {
        row.append(button('Read aloud', () => {
          const voice = speechSynthesis.getVoices().find((voice) => voice.localService
            && voice.lang.slice(0, 2) === navigator.language.slice(0, 2))
            || speechSynthesis.getVoices().find((voice) => voice.localService);
          if (!voice) throw new Error('This browser has no on-device speech voice available.');
          if (speechSynthesis.speaking) { speechSynthesis.cancel(); return; }
          const utterance = new SpeechSynthesisUtterance(message.content.slice(0, 6000));
          utterance.voice = voice;
          speechSynthesis.speak(utterance);
        }));
      }
      if (message.role === 'assistant' && message.details.subagents?.length) {
        const subList = element('div', undefined, 'subagent-list');
        for (const sub of message.details.subagents) {
          const card = element('details', undefined, 'subagent-card');
          const sum = element('summary');
          sum.append(
            element('span', sub.role, 'subagent-role'),
            element('span', sub.task.slice(0, 70)),
            element('span', (sub.elapsed_s ? sub.elapsed_s + 's' : ''), 'hint')
          );
          const body = window.localNetMarkdown ? window.localNetMarkdown.render(sub.summary || '', 'assistant') : element('p', sub.summary || '');
          card.append(sum, body);
          subList.append(card);
        }
        row.append(subList);
      }
      if (message.role === 'assistant' && message.details.reasoning) {
        const rBox = element('details');
        rBox.append(element('summary', 'Model reasoning'), element('pre', message.details.reasoning, 'studio-tool-result'));
        row.append(rBox);
      }
      if (message.role === 'assistant' && message.details.model) {
        const trace = element('details');
        trace.append(element('summary', 'Context & activity'));
        const { model, input, estimated_input, budget, image_count, metrics } = message.details;
        const speed = metrics?.tok_s ? ` · ${metrics.tok_s} tok/s` : '';
        trace.append(element('p', model + ' · ' + (input ?? estimated_input) + ' input tokens' +
          (input == null ? ' (estimated)' : '') + ' · budget ' + budget + (image_count ? ' · ' + image_count + ' images' : '') + speed, 'hint'));
        if (message.details.drafts > 1) trace.append(element('p', message.details.drafts + ' drafts compared', 'hint'));
        for (const step of message.details.tools || []) {
          trace.append(element('strong', step.name), element('p', step.result, 'studio-tool-result'));
        }
        row.append(trace);
      }
      return row;
    }));
    if ($('studio-token-bar') && window.localNetSuperApp) {
      $('studio-token-bar').hidden = !latestAllocation;
      if (latestAllocation) window.localNetSuperApp.renderTokenBar($('studio-token-bar'), latestAllocation);
    }
    if (!messages.length) {
      const page = current.page;
      const name = modes[page].item;
      const blank = element('div', undefined, 'studio-blank');
      const newSpace = name === 'agent' ? 'Create an agent' : 'Create a ' + name;
      blank.append(element('h2', page === 'chat' ? 'What would you like to work on?' : current.detail ? 'Start a conversation' : newSpace));
      if (page !== 'chat' && !current.detail) {
        const create = element('button', 'New ' + name, 'secondary');
        create.type = 'button';
        create.addEventListener('click', () => $('studio-new').click());
        blank.append(create);
      }
      thread.append(blank);
    }
  }

  function renderSources(sources) {
    $('studio-source-list').replaceChildren(...sources.map((source) => {
      const row = element('div', undefined, 'studio-list-row');
      const isImage = source.kind !== 'folder' && /\.(png|jpe?g|webp)$/i.test(source.name || '');
      const left = element('div', undefined, 'source-meta');
      if (isImage) {
        const thumb = document.createElement('img');
        thumb.src = '/api/studio/file/' + source.id;
        thumb.alt = source.name;
        thumb.className = 'source-thumb';
        left.append(thumb);
      }
      const title = source.kind === 'folder' ? element('span', source.name + ' · folder') : fileLink(source.name, source.id);
      title.title = source.kind === 'folder' ? source.location : source.name;
      left.append(title);
      row.append(left, button('Remove', async () => {
        await post('detach', { id: source.id });
        await refresh();
      }));
      return row;
    }));
    if (!sources.length) $('studio-source-list').append(element('p', 'No attached sources.', 'hint'));
  }

  function renderNotes(notes) {
    const query = ($('studio-note-search')?.value || '').trim().toLowerCase();
    const summaryBox = $('studio-summary-box');
    if (summaryBox) {
      const summary = (current.detail?.summary || '').trim();
      summaryBox.hidden = !summary;
      summaryBox.textContent = summary ? 'Rolling session summary:\n' + summary : '';
    }
    const filtered = query ? notes.filter((n) => (n.content + ' ' + (n.tags || '') + ' ' + n.kind).toLowerCase().includes(query)) : notes;
    $('studio-note-list').replaceChildren(...filtered.map((note) => {
      const row = element('article', undefined, 'studio-note-row');
      const head = element('div');
      head.append(element('strong', title(note.kind) + (note.state === 'proposed' ? ' · Suggested' : '')));
      if (note.pinned) head.append(element('span', 'PINNED', 'note-badge-pin'));
      if (note.importance >= 4) head.append(element('span', 'IMP ' + note.importance, 'note-badge-imp'));
      row.append(head);
      if (note.tags) {
        const tagWrap = element('div', undefined, 'note-tags');
        note.tags.split(',').map((t) => t.trim()).filter(Boolean).forEach((t) => tagWrap.append(element('span', '#' + t, 'note-tag')));
        row.append(tagWrap);
      }
      const value = element('p', note.content);
      row.append(value);
      const controls = element('div', undefined, 'studio-action-row');
      async function review(actionName, content, tags) {
        await post('note-review', { id: note.id, action: actionName, content, tags });
        await refresh();
      }
      if (note.state === 'proposed') controls.append(button('Keep', () => review('keep')));
      controls.append(button(note.pinned ? 'Unpin' : 'Pin', () => review(note.pinned ? 'unpin' : 'pin')));
      controls.append(button('Edit', () => {
        const editor = element('textarea');
        editor.value = note.content;
        editor.rows = 3;
        editor.maxLength = 1500;
        editor.setAttribute('aria-label', 'Edit memory entry');
        value.replaceWith(editor);
        controls.replaceChildren(button('Save', () => review('edit', editor.value)), button('Cancel', () => renderNotes(notes)));
        editor.focus();
      }), button('Remove', () => review('remove')));
      row.append(controls);
      return row;
    }));
    if (!filtered.length) $('studio-note-list').append(element('p', query ? 'No matching memory entries.' : 'No saved memory or skills.', 'hint'));
    const exports = notes.length ? ['json', 'md'].map((format) => {
      const link = element('a', format === 'json' ? 'Export JSON' : 'Export Markdown', 'studio-file-link');
      link.href = '/api/studio/memory/' + spaceId() + '/' + format;
      link.download = '';
      return link;
    }) : [];
    $('studio-memory-export').replaceChildren(...exports);
  }

  function renderRoutines(routines) {
    $('studio-routine-list').replaceChildren(...routines.map((routine) => {
      const row = element('article', undefined, 'studio-note-row');
      row.append(element('p', routine.goal));
      const next = new Date(routine.next_run).toLocaleString();
      row.append(element('p', title(routine.status) + (routine.enabled ? ' · next ' + next : ''), 'hint'));
      const controls = element('div', undefined, 'studio-action-row');
      const set = async (actionName) => {
        await post('routine-state', { id: routine.id, action: actionName });
        await refresh();
      };
      controls.append(button('Run now', async () => {
        await post('routine-run', { id: routine.id });
        await refresh();
      }), button(routine.enabled ? 'Pause' : 'Resume', () => set(routine.enabled ? 'pause' : 'resume')),
      button('Remove', () => set('remove')));
      row.append(controls);
      return row;
    }));
    if (!routines.length) $('studio-routine-list').append(element('p', 'No scheduled routines.', 'hint'));
  }

  function syncComposerModels(detail) {
    const profiles = (typeof settings !== 'undefined' && Array.isArray(settings?.model_profiles)) ? settings.model_profiles : [];
    const files = (typeof config !== 'undefined' && Array.isArray(config?.runtime?.files)) ? config.runtime.files : [];
    const ggufOpts = files.map((f) => ['gguf:' + f, f.split(/[\\/]/).pop().replace(/\.gguf$/i, '')]);
    const profOpts = profiles.map((p) => [p.id, p.name || p.id]);
    const composer = $('composer-model-select');
    const localOptions = [['', 'Local model'], ...ggufOpts, ...profOpts];
    const modalOptions = settings?.modal_endpoint ? [['@modal', 'Modal GPU']] : [];
    if (settings?.modal_planner_endpoint) modalOptions.push(['@hybrid', 'Hybrid · 14B + local']);
    const entries = [...localOptions, ...modalOptions];
    const chosen = composer.value || detail?.options?.model_profile || '';
    options(composer, entries, entries.some(([id]) => id === chosen) ? chosen : '');
    const subagent = $('turn-subagent-profile');
    options(subagent, [['', 'Same as main / global'], ...profOpts],
      subagent.value || detail?.options?.subagent_model_profile || '');
    updateModelLocation();
  }

  function updateModelLocation() {
    const model = $('composer-model-select').value;
    const note = $('studio-modal-note');
    note.hidden = !model.startsWith('@');
    note.textContent = model === '@hybrid'
      ? 'Modal receives context for one planning request. The local model handles the reply and tools.'
      : 'Modal receives this message and the context included with it. Uses cloud compute.';
    $('composer-location').textContent = model === '@hybrid' ? 'Hybrid' : model === '@modal' ? 'Modal cloud' : 'On this PC';
  }

  function renderSettings(detail) {
    if (typeof syncModelProfileSelect === 'function') syncModelProfileSelect();
    syncComposerModels(detail);
    $('studio-title').value = detail.title;
    $('studio-instructions').value = detail.instructions;
    const choices = { ...defaults, ...detail.options };
    for (const [key, value] of Object.entries(choices)) {
      const input = $('studio-' + key);
      if (!input) continue;
      if (input.type === 'checkbox') input.checked = value;
      else input.value = value;
    }
  }

  function render(detail, active) {
    current.detail = detail;
    $('studio-turn').hidden = !detail && current.page !== 'chat';
    $('studio-inspector').hidden = !detail;
    $('studio-context-toggle').hidden = !detail;
    const showDetails = Boolean(detail && current.showDetails);
    $('studio-side').hidden = !showDetails;
    $('studio-side').parentElement.classList.toggle('with-details', showDetails);
    $('studio-context-toggle').setAttribute('aria-expanded', String(showDetails));
    $('studio-context-toggle').textContent = showDetails ? 'Hide details' : 'Details';
    $('studio-agent-routines').hidden = current.page !== 'assistant';
    $('studio-learning-label').hidden = current.page !== 'assistant';
    if (detail && active === detail.id) {
      if (!live) activity(true, 'Thinking');
      watchTurn(detail.id);
    } else {
      watchTurn(null);
      if (!current.sending && !current.loading) activity(false);
    }
    $('studio-send').disabled = Boolean(active || current.sending);
    const header = detail?.title || modes[current.page].name;
    $('studio-heading').textContent = header;
    $('composer-workspace').textContent = current.page === 'projects' && detail ? '▱ ' + detail.title : '▱ Projects';
    $('studio-page').dataset.welcome = String(current.page === 'chat' && !detail && !current.sending);
    $('studio-page').dataset.emptyThread = String(Boolean(detail && !detail.messages?.length && !active));
    const parts = { messages: detail?.messages || [], sources: detail?.sources || [],
      notes: detail?.notes || [], routines: detail?.routines || [],
      settings: detail ? [detail.id, detail.title, detail.instructions, detail.options] : null };
    for (const [key, value] of Object.entries(parts)) {
      const stamp = JSON.stringify(value);
      if (current.stamp[key] === stamp) continue;
      current.stamp[key] = stamp;
      if (key === 'messages') renderMessages(value);
      else if (key === 'sources') renderSources(value);
      else if (key === 'notes') renderNotes(value);
      else if (key === 'routines') renderRoutines(value);
      else if (detail) renderSettings(detail);
    }
  }

  async function refresh() {
    if (!studioPages.includes(state.page) || !current.page) return;
    const page = current.page;
    const info = await api('/api/studio');
    if (info.pdf) {
      $('attachment-install-state').textContent = 'PDF parser ready.';
      $('install-attachments').disabled = true;
    }
    if (current.page !== page || state.page !== page) return;
    const list = info.spaces.filter((item) => item.kind === modes[page].kind);
    if (current.ids[page] === undefined) current.ids[page] = page === 'chat' ? '' : list[0]?.id || '';
    const selected = current.ids[page];
    renderProjects(info.spaces);
    const choices = JSON.stringify([list.map((item) => [item.id, item.title]), selected]);
    if ($('studio-spaces').dataset.choices !== choices) {
      $('studio-spaces').dataset.choices = choices;
      $('studio-spaces').replaceChildren(...list.map((item) => {
        const entry = element('button', item.title, 'history-item');
        entry.type = 'button';
        entry.title = item.title;
        entry.setAttribute('aria-current', String(item.id === selected));
        entry.addEventListener('click', () => selectSpace(item.id));
        return entry;
      }));
      if (!list.length) $('studio-spaces').append(element('p', page === 'assistant' ? 'No agents yet' : 'No chats yet', 'no-spaces'));
    }
    const detail = selected ? await api('/api/studio/space/' + selected) : null;
    if (current.page !== page || state.page !== page || current.ids[page] !== selected) return;
    render(detail, detail?.active || info.active);
    filterSidebar();
  }

  function renderProjects(spaces) {
    const list = $('sidebar-projects');
    const projects = spaces.filter((item) => item.kind === 'project');
    const active = state.page === 'projects' ? current.ids.projects : '';
    const stamp = JSON.stringify([projects.map(({id, title}) => [id, title]), active]);
    if (list.dataset.choices === stamp) return;
    list.dataset.choices = stamp;
    list.replaceChildren(...projects.map((project) => {
      const entry = element('button', project.title, 'history-item');
      entry.type = 'button';
      entry.title = project.title;
      if (project.id === active) entry.setAttribute('aria-current', 'true');
      entry.addEventListener('click', () => openProject(project.id));
      return entry;
    }));
    if (!projects.length) list.append(element('p', 'No projects yet', 'empty-history'));
    filterSidebar();
  }

  function filterSidebar() {
    const query = $('sidebar-filter').value.trim().toLowerCase();
    for (const item of all('#sidebar-projects .history-item, #studio-spaces .history-item')) {
      item.hidden = !item.textContent.toLowerCase().includes(query);
    }
  }
  let createProjectOnOpen = false;
  function openProject(id) {
    if (id) current.ids.projects = id;
    if (state.page === 'projects') {
      if (id) selectSpace(id);
      else $('studio-new').click();
      return;
    }
    createProjectOnOpen = !id;
    go('projects');
  }

  async function create(titleValue) {
    const page = current.page;
    const { id } = await api('/api/studio/create', { kind: modes[page].kind, title: titleValue });
    current.ids[page] = id;
    $('studio-create').hidden = true;
    current.stamp = {};
    await refresh();
  }

  async function ensureChat(name) {
    if (!spaceId()) await create(name.length > 55 ? name.slice(0, 52).trimEnd() + '…' : name || 'New chat');
  }

  function form(id, handler) {
    $(id).addEventListener('submit', async (event) => {
      event.preventDefault();
      const submit = event.submitter || $(id).querySelector('button[type=submit]');
      if (submit?.disabled) return;
      if (submit) submit.disabled = true;
      try { await handler(); } catch (error) { notify(error.message, true); }
      finally { if (submit) submit.disabled = false; }
    });
  }

  function open(page) {
    if (current.page !== page) {
      current.page = page;
      watchTurn(null);
      current.stamp = {};
      current.detail = null;
      current.showDetails = false;
      $('studio-create').hidden = true;
      $('studio-prompt').value = '';
      $('composer-model-select').value = '';
      closeCommands();
      $('studio-new').textContent = 'New ' + modes[page].item;
      $('studio-spaces-label').textContent = modes[page].list;
      $('studio-name-label').textContent = title(modes[page].item) + ' name';
      syncComposerModels(null);
      render(null);
    }
    if (page === 'projects' && createProjectOnOpen) {
      createProjectOnOpen = false;
      $('studio-new').click();
    }
    refresh().catch((error) => notify(error.message, true));
  }

  function selectSpace(id) {
    current.ids[current.page] = id;
    current.stamp = {};
    $('studio-prompt').value = '';
    $('studio-create').hidden = true;
    $('sidebar-toggle').setAttribute('aria-expanded', 'false');
    $('studio-scroll').scrollTop = 0;
    $('composer-model-select').value = '';
    syncComposerModels(null);
    refresh().catch((error) => notify(error.message, true));
  }
  $('studio-new').addEventListener('click', () => {
    if (current.page === 'chat') {
      selectSpace('');
      render(null);
      $('studio-prompt').focus();
      return;
    }
    $('studio-create').hidden = false;
    $('studio-name').value = '';
    $('studio-name').focus();
  });
  $('studio-cancel-create').addEventListener('click', () => { $('studio-create').hidden = true; });
  form('studio-create', () => create($('studio-name').value));
  form('studio-turn', async () => {
    const prompt = $('studio-prompt').value.trim();
    if (!prompt || current.sending) return;
    if (!token) throw new Error('Local Net is still connecting. Reload this dashboard if the connection does not recover.');
    if (!$('turn-temperature').checkValidity()) {
      $('studio-turn-popover').showPopover?.();
      $('turn-temperature').reportValidity();
      return;
    }
    current.sending = true;
    activity(true, 'Sending message…');
    try {
      const controls = turnControls();
      await ensureChat(prompt.split('\n')[0]);
      await post('turn', { message: prompt, controls });
      if (controls.use_modal || controls.hybrid) {
        $('composer-model-select').value = '';
        updateModelLocation();
      }
      $('studio-turn-popover').hidePopover?.();
      $('studio-prompt').value = '';
      current.direction = '';
      $('studio-steer').textContent = 'Steer';
      await refresh();
    } finally {
      current.sending = false;
      await refresh().catch(() => {});
    }
  });
  $('composer-model-select').addEventListener('change', updateModelLocation);
  $('turn-steer-chips')?.addEventListener('click', (event) => {
    const chip = event.target.closest('button[data-steer]');
    if (!chip) return;
    const input = $('turn-thinking-steer');
    if (!input) return;
    input.value = chip.dataset.steer;
    input.focus();
  });
  const promptField = $('studio-prompt');
  const commandMenu = $('studio-commands');
  const commandButton = $('studio-command-button');
  const commands = [
    ['subagent', 'Delegate a focused subtask to a specialist subagent (e.g. /subagent Researcher ...)'],
    ['team', 'Run parallel specialist subagents (e.g. /team Researcher: audit docs | Coder: check code)'],
    ['compact', 'Compact older conversation turns into a rolling summary to save context'],
    ['web', 'Search the public web'],
    ['open', 'Read a public URL. Add a question on the next line.'],
    ['search', 'Search this conversation’s attachments'],
    ['calc', 'Evaluate arithmetic'],
    ['time', 'Show local date and time'],
    ['mcp', 'Choose a configured MCP server and tool'],
  ];
  let commandRows = [];
  let commandIndex = 0;
  let commandRevision = 0;

  function closeCommands() {
    commandRevision++;
    commandRows = [];
    commandMenu.hidden = true;
    commandButton.setAttribute('aria-expanded', 'false');
  }

  function highlightCommand() {
    commandRows.forEach((row, index) => row.classList.toggle('command-active', index === commandIndex));
    commandRows[commandIndex]?.scrollIntoView({ block: 'nearest' });
  }

  function fillCommand(value) {
    promptField.value = value;
    closeCommands();
    promptField.focus();
    promptField.setSelectionRange(value.length, value.length);
  }

  async function showCommands() {
    const revision = ++commandRevision;
    const value = promptField.value;
    const server = value.match(/^\/mcp\s+([^\s]+)\s+([^\s]*)$/i);
    const servers = value.match(/^\/mcp\s+([^\s]*)$/i);
    const prefix = value.match(/^\/([a-z-]*)$/i);
    if (!prefix && !servers && !server) {
      closeCommands();
      return;
    }
    commandMenu.hidden = false;
    commandButton.setAttribute('aria-expanded', 'true');
    commandRows = [];
    commandIndex = 0;
    let entries;
    try {
      if (server || servers) {
        commandMenu.replaceChildren(element('div', 'Loading MCP commands…', 'command-note'));
        if (server) {
          const { tools } = await api('/api/mcp/tools', { server: server[1] });
          entries = tools.filter((tool) => tool.name.toLowerCase().startsWith(server[2].toLowerCase()))
            .map((tool) => [tool.name, tool.description || 'MCP tool', () => {
              const fields = Object.fromEntries((tool.inputSchema?.required || []).map((name) => [name, null]));
              const command = '/mcp ' + server[1] + ' ' + tool.name + ' ';
              fillCommand(command + JSON.stringify(fields));
              promptField.setSelectionRange(command.length, promptField.value.length);
            }]);
        } else {
          const data = await api('/api/mcp/servers');
          entries = data.servers.filter((name) => name.toLowerCase().startsWith(servers[1].toLowerCase()))
            .map((name) => [name, 'List tools', () => {
              fillCommand('/mcp ' + name + ' ');
              showCommands();
            }]);
        }
      } else {
        entries = commands.filter(([name]) => name.startsWith(prefix[1].toLowerCase()))
          .map(([name, description]) => ['/' + name, description, () => {
            fillCommand('/' + name + ' ');
            if (name === 'mcp') showCommands();
          }]);
      }
    } catch (error) {
      if (revision === commandRevision) commandMenu.replaceChildren(element('div', error.message, 'command-note'));
      return;
    }
    if (revision !== commandRevision) return;
    commandRows = entries.map(([name, description, choose]) => {
      const row = element('button', undefined, 'command-row');
      row.type = 'button';
      row.append(element('strong', name), element('span', description));
      row.addEventListener('click', choose);
      return row;
    });
    commandMenu.replaceChildren(...(commandRows.length ? commandRows : [
      element('div', servers && !servers[1] ? 'Configure a server in Tools → MCP.' : 'No matching commands.', 'command-note')
    ]));
    highlightCommand();
  }
  promptField.addEventListener('input', showCommands);
  commandButton.addEventListener('click', () => {
    $('studio-add-menu')?.hidePopover?.();
    if (!commandMenu.hidden) return closeCommands();
    if (promptField.value && !promptField.value.startsWith('/')) {
      notify('Type / at the start of a new message to choose a command.');
      return;
    }
    if (!promptField.value) promptField.value = '/';
    promptField.focus();
    showCommands();
  });
  document.addEventListener('pointerdown', (event) => {
    if (!$('studio-turn').contains(event.target)) closeCommands();
  });
  promptField.addEventListener('keydown', (event) => {
    if (!commandMenu.hidden && !event.isComposing) {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeCommands();
        return;
      }
      if (commandRows.length && ['ArrowUp', 'ArrowDown'].includes(event.key)) {
        event.preventDefault();
        const offset = event.key === 'ArrowDown' ? 1 : -1;
        commandIndex = (commandIndex + offset + commandRows.length) % commandRows.length;
        highlightCommand();
        return;
      }
      if (commandRows.length && ['Enter', 'Tab'].includes(event.key) && !event.shiftKey) {
        event.preventDefault();
        commandRows[commandIndex].click();
        return;
      }
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!$('studio-send').disabled) $('studio-turn').requestSubmit($('studio-send'));
    }
  });
  $('studio-add-file').addEventListener('click', () => {
    $('studio-add-menu')?.hidePopover?.();
    $('studio-files').click();
  });
  async function pickFolder() {
    await ensureChat('Folder chat');
    const target = spaceId();
    notify('Choose a folder in the Windows dialog. If it does not appear, use Attach folder in the composer.');
    const result = await post('pick-folder', {});
    if (result.cancelled) return;
    if (spaceId() === target && studioPages.includes(state.page)) {
      current.showDetails = true;
      await refresh();
    }
    notify('Attached ' + result.name + ' as a read-only folder.');
  }
  $('studio-add-folder').addEventListener('click', () => {
    $('studio-add-menu')?.hidePopover?.();
    $('studio-folder-files').click();
  });
  $('studio-mount').textContent = 'Link live folder';
  action('studio-mount', pickFolder);
  $('studio-import-folder').addEventListener('click', () => $('studio-folder-files').click());
  $('studio-context-toggle').addEventListener('click', () => {
    current.showDetails = !current.showDetails;
    render(current.detail, live?.id);
  });
  async function uploadFiles(rawFiles) {
    if (current.loading) return;
    const files = [...rawFiles];
    if (!files.length) return;
    current.loading = true;
    const page = current.page;
    try {
      const supported = /\.(?:txt|md|csv|tsv|json|yaml|yml|toml|xml|log|py|js|ts|tsx|jsx|css|html|sql|rs|go|ps1|java|cs|cpp|png|jpe?g|webp|pdf)$/i;
      const eligible = files.filter((file) => supported.test(file.name) && file.size > 0 && file.size <= 16 * 1024 ** 2
        && !(file.webkitRelativePath || file.name).split('/').some((part) => part.startsWith('.') || part === 'node_modules'));
      if (!eligible.length) throw new Error('Choose supported documents, code, PDFs, or images up to 16 MiB each.');
      await ensureChat(eligible[0].name);
      current.showDetails = true;
      const space = spaceId();
      let added = 0;
      for (const file of eligible.slice(0, 250)) {
        if (current.page !== page) break;
        activity(true, 'Attaching ' + (added + 1) + ' of ' + Math.min(eligible.length, 250) + '…');
        const data = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(',', 2)[1]);
          reader.onerror = () => reject(new Error('Could not read ' + file.name));
          reader.readAsDataURL(file);
        });
        await api('/api/studio/upload', { space, name: file.webkitRelativePath || file.name, data });
        added += 1;
      }
      notify('Attached ' + added + ' file' + (added === 1 ? '.' : 's.') +
        (files.length > added ? ' ' + (files.length - added) + ' skipped.' : ''));
    } catch (error) {
      notify(error.message, true);
    } finally {
      current.loading = false;
      await refresh().catch((error) => notify(error.message, true));
    }
  }

  for (const id of ['studio-files', 'studio-folder-files']) $(id).addEventListener('change', async () => {
    try {
      await uploadFiles($(id).files);
    } finally {
      $(id).value = '';
    }
  });
  const composerDrop = $('studio-turn');
  composerDrop?.addEventListener('dragover', (event) => {
    if ([...(event.dataTransfer?.types || [])].includes('Files')) {
      event.preventDefault();
      composerDrop.classList.add('drop-active');
    }
  });
  composerDrop?.addEventListener('dragleave', (event) => {
    if (!composerDrop.contains(event.relatedTarget)) composerDrop.classList.remove('drop-active');
  });
  composerDrop?.addEventListener('drop', (event) => {
    composerDrop.classList.remove('drop-active');
    const files = event.dataTransfer?.files;
    if (files?.length) {
      event.preventDefault();
      uploadFiles(files);
    }
  });
  action('studio-cancel-turn', async () => {
    await api('/api/studio/cancel', {});
    notify('Stopping turn…');
  });
  $('studio-note-search')?.addEventListener('input', () => {
    if (current.detail) renderNotes(current.detail.notes || []);
  });
  action('studio-compact-btn', async () => {
    const res = await post('compact', {});
    await refresh();
    notify(res.compacted ? `Compacted ${res.compacted} messages (~${res.saved_tokens} tokens freed).` : 'Context is already compact.');
  });
  action('studio-note-consolidate', async () => {
    const res = await post('note-consolidate', {});
    await refresh();
    notify(res.removed ? `Removed ${res.removed} duplicate memory entr${res.removed === 1 ? 'y' : 'ies'}.` : 'Memory is already deduplicated.');
  });
  form('studio-note', async () => {
    await post('note', {
      kind: $('studio-note-kind').value,
      content: $('studio-note-text').value,
      tags: $('studio-note-tags')?.value || '',
      importance: Number($('studio-note-importance')?.value || 3),
      pinned: Boolean($('studio-note-pinned')?.checked),
    });
    $('studio-note-text').value = '';
    if ($('studio-note-tags')) $('studio-note-tags').value = '';
    if ($('studio-note-importance')) $('studio-note-importance').value = '3';
    if ($('studio-note-pinned')) $('studio-note-pinned').checked = false;
    await refresh();
  });
  form('studio-settings', async () => {
    const choices = {};
    for (const key of Object.keys(defaults)) {
      const input = $('studio-' + key);
      if (!input) continue;
      choices[key] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value;
    }
    await post('update', { title: $('studio-title').value, instructions: $('studio-instructions').value, ...choices });
    await refresh();
    notify('Space settings saved.');
  });
  form('studio-routine', async () => {
    await post('routine', { goal: $('studio-routine-goal').value, minutes: Number($('studio-routine-minutes').value) });
    $('studio-routine-goal').value = '';
    await refresh();
  });
  async function pollStudio() {
    if (token && !current.loading) await refresh().catch(() => {});
    setTimeout(pollStudio, 1500);
  }
  async function attachTool(tool) {
    if (!spaceId()) throw new Error('Open the chat, project, or personal agent that should receive this tool result first.');
    const target = spaceId();
    const result = await api('/api/mcp/call', tool);
    const data = JSON.stringify(result, null, 2);
    const blob = new Blob([data], { type: 'application/json' });
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',', 2)[1]);
      reader.onerror = () => reject(new Error('Cannot read this MCP result.'));
      reader.readAsDataURL(blob);
    });
    const safeName = tool.tool.replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 90) || 'tool';
    await api('/api/studio/upload', { space: target, name: 'mcp-' + safeName + '.json', data: encoded });
    return result;
  }
  window.localNetStudio = { open, attachTool, openProject, renderProjects, filterSidebar, syncModels: () => syncComposerModels(current.detail), openMemory() {
    const page = current.page || 'chat';
    go(page);
    current.showDetails = true;
    $('studio-note-list').closest('details').open = true;
    if (current.detail) render(current.detail, null);
  } };
  if (studioPages.includes(state.page)) open(state.page);
  pollStudio();
})();
