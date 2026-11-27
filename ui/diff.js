'use strict';

window.localNetDiff = (() => {
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function parsePatch(raw) {
    const lines = String(raw || '').replace(/\r\n/g, '\n').split('\n');
    const files = [];
    let current = null;
    let hunk = null;
    let oldLine = 0;
    let newLine = 0;

    for (const line of lines) {
      if (line.startsWith('diff --git ')) {
        const match = line.match(/^diff --git a\/(.+?) b\/(.+)$/);
        current = { name: match ? match[2] : line.slice(11), added: 0, removed: 0, hunks: [], raw: [line] };
        files.push(current);
        hunk = null;
        continue;
      }
      if (!current) {
        if (!line.trim()) continue;
        current = { name: 'patch', added: 0, removed: 0, hunks: [], raw: [] };
        files.push(current);
      }
      current.raw.push(line);
      if (line.startsWith('+++ ')) {
        const candidate = line.slice(4).trim();
        if (candidate && candidate !== '/dev/null') current.name = candidate.replace(/^b\//, '');
        continue;
      }
      if (line.startsWith('--- ') || line.startsWith('index ') || line.startsWith('new file') || line.startsWith('deleted file')) {
        continue;
      }
      const hunkMatch = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$/);
      if (hunkMatch) {
        oldLine = Number(hunkMatch[1]);
        newLine = Number(hunkMatch[2]);
        hunk = { header: line, rows: [] };
        current.hunks.push(hunk);
        continue;
      }
      if (!hunk) continue;
      if (line.startsWith('+')) {
        current.added += 1;
        hunk.rows.push({ type: 'add', oldNum: '', newNum: newLine++, text: line.slice(1) });
      } else if (line.startsWith('-')) {
        current.removed += 1;
        hunk.rows.push({ type: 'del', oldNum: oldLine++, newNum: '', text: line.slice(1) });
      } else if (line.startsWith(' ') || line === '') {
        if (line === '' && hunk.rows.length === 0) continue;
        hunk.rows.push({ type: 'ctx', oldNum: oldLine++, newNum: newLine++, text: line.slice(1) });
      }
    }
    return files;
  }

  function renderUnifiedHunk(hunk) {
    const table = el('div', 'diff-table unified');
    const hdr = el('div', 'diff-hunk-head', hunk.header);
    table.append(hdr);
    for (const row of hunk.rows) {
      const line = el('div', 'diff-row diff-' + row.type);
      line.append(
        el('span', 'diff-ln', String(row.oldNum)),
        el('span', 'diff-ln', String(row.newNum)),
        el('span', 'diff-sig', row.type === 'add' ? '+' : row.type === 'del' ? '-' : ' '),
        el('span', 'diff-code', row.text || ' ')
      );
      table.append(line);
    }
    return table;
  }

  function renderSplitHunk(hunk) {
    const table = el('div', 'diff-table split');
    table.append(el('div', 'diff-hunk-head', hunk.header));
    const rows = hunk.rows;
    let i = 0;
    while (i < rows.length) {
      if (rows[i].type === 'ctx') {
        const pair = el('div', 'diff-split-row');
        pair.append(
          el('span', 'diff-ln', String(rows[i].oldNum)),
          el('span', 'diff-code', rows[i].text || ' '),
          el('span', 'diff-ln', String(rows[i].newNum)),
          el('span', 'diff-code', rows[i].text || ' ')
        );
        table.append(pair);
        i += 1;
      } else {
        const dels = [];
        const adds = [];
        while (i < rows.length && rows[i].type !== 'ctx') {
          if (rows[i].type === 'del') dels.push(rows[i]);
          else adds.push(rows[i]);
          i += 1;
        }
        const count = Math.max(dels.length, adds.length);
        for (let k = 0; k < count; k += 1) {
          const d = dels[k];
          const a = adds[k];
          const pair = el('div', 'diff-split-row');
          pair.append(
            el('span', 'diff-ln ' + (d ? 'diff-del' : 'diff-blank'), d ? String(d.oldNum) : ''),
            el('span', 'diff-code ' + (d ? 'diff-del' : 'diff-blank'), d ? d.text || ' ' : ''),
            el('span', 'diff-ln ' + (a ? 'diff-add' : 'diff-blank'), a ? String(a.newNum) : ''),
            el('span', 'diff-code ' + (a ? 'diff-add' : 'diff-blank'), a ? a.text || ' ' : '')
          );
          table.append(pair);
        }
      }
    }
    return table;
  }

  function render(raw, mode = 'unified') {
    const files = parsePatch(raw);
    const root = el('div', 'diff-files');
    if (!files.length) {
      root.append(el('pre', 'diff-view', raw));
      return root;
    }
    for (const file of files) {
      const card = el('details', 'diff-file-card');
      card.open = true;
      const sum = el('summary', 'diff-file-head');
      sum.append(el('strong', 'diff-file-name', file.name));
      const stats = el('span', 'diff-stats');
      stats.append(el('span', 'stat-add', '+' + file.added), el('span', 'stat-del', '-' + file.removed));
      sum.append(stats);
      card.append(sum);
      const body = el('div', 'diff-file-body');
      for (const h of file.hunks) {
        body.append(mode === 'split' ? renderSplitHunk(h) : renderUnifiedHunk(h));
      }
      if (!file.hunks.length) {
        body.append(el('pre', 'diff-view', file.raw.join('\n')));
      }
      card.append(body);
      root.append(card);
    }
    return root;
  }

  return { render, parsePatch };
})();
