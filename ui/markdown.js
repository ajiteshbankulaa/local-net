'use strict';

window.localNetMarkdown = (() => {
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function appendInline(parent, text) {
    // Tokenize inline code, links, bold, italic, strike, bare URLs
    const pattern = /(`[^`\n]+`)|(\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\))|(\*\*([^*\n]+)\*\*)|(~~([^~\n]+)~~)|(\*([^*\n]+)\*)|(https?:\/\/[^\s<>"\])]+)/g;
    let last = 0;
    let match;
    while ((match = pattern.exec(text)) !== null) {
      if (match.index > last) {
        parent.append(document.createTextNode(text.slice(last, match.index)));
      }
      if (match[1]) {
        parent.append(el('code', 'md-inline-code', match[1].slice(1, -1)));
      } else if (match[2]) {
        const a = el('a', 'md-link', match[3]);
        a.href = match[4];
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        parent.append(a);
      } else if (match[5]) {
        parent.append(el('strong', undefined, match[6]));
      } else if (match[7]) {
        parent.append(el('del', undefined, match[8]));
      } else if (match[9]) {
        parent.append(el('em', undefined, match[10]));
      } else if (match[11]) {
        const a = el('a', 'md-link', match[11]);
        a.href = match[11];
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        parent.append(a);
      }
      last = pattern.lastIndex;
    }
    if (last < text.length) {
      parent.append(document.createTextNode(text.slice(last)));
    }
  }

  function renderCodeBlock(lang, code) {
    const card = el('div', 'code-card');
    const bar = el('div', 'code-card-head');
    bar.append(el('span', 'code-lang', lang || 'text'));
    const copyBtn = el('button', 'code-copy', 'Copy');
    copyBtn.type = 'button';
    copyBtn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(code);
        copyBtn.textContent = 'Copied ✓';
        setTimeout(() => { copyBtn.textContent = 'Copy'; }, 1600);
      } catch {
        copyBtn.textContent = 'Copy failed';
      }
    });
    bar.append(copyBtn);
    const pre = el('pre', 'code-card-pre');
    pre.append(el('code', undefined, code));
    card.append(bar, pre);
    return card;
  }

  function isTableRow(line) {
    const trimmed = line.trim();
    return trimmed.startsWith('|') && trimmed.endsWith('|') && trimmed.length > 2;
  }

  function isTableSep(line) {
    return /^\|(?:\s*:?-{3,}:?\s*\|)+$/.test(line.trim());
  }

  function splitCells(line) {
    return line.trim().slice(1, -1).split('|').map((c) => c.trim());
  }

  function renderTextChunk(container, rawText) {
    const lines = rawText.replace(/\r\n/g, '\n').split('\n');
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) {
        i += 1;
        continue;
      }

      // Headings
      const h = line.match(/^(#{1,4})\s+(.+)$/);
      if (h) {
        const node = el('h' + Math.min(4, h[1].length + 1), 'md-heading');
        appendInline(node, h[2].trim());
        container.append(node);
        i += 1;
        continue;
      }

      // Horizontal rule
      if (/^(?:---|\*\*\*|___)\s*$/.test(line.trim())) {
        container.append(el('hr', 'md-hr'));
        i += 1;
        continue;
      }

      // Table
      if (i + 1 < lines.length && isTableRow(line) && isTableSep(lines[i + 1])) {
        const wrap = el('div', 'md-table-wrap');
        const table = el('table', 'md-table');
        const thead = el('thead');
        const trHead = el('tr');
        splitCells(line).forEach((cell) => {
          const th = el('th');
          appendInline(th, cell);
          trHead.append(th);
        });
        thead.append(trHead);
        table.append(thead);
        const tbody = el('tbody');
        i += 2;
        while (i < lines.length && isTableRow(lines[i])) {
          const tr = el('tr');
          splitCells(lines[i]).forEach((cell) => {
            const td = el('td');
            appendInline(td, cell);
            tr.append(td);
          });
          tbody.append(tr);
          i += 1;
        }
        table.append(tbody);
        wrap.append(table);
        container.append(wrap);
        continue;
      }

      // Blockquote
      if (line.trimStart().startsWith('> ')) {
        const quote = el('blockquote', 'md-quote');
        const buf = [];
        while (i < lines.length && lines[i].trimStart().startsWith('> ')) {
          buf.push(lines[i].replace(/^\s*>\s?/, ''));
          i += 1;
        }
        renderTextChunk(quote, buf.join('\n'));
        container.append(quote);
        continue;
      }

      // Lists (unordered / ordered)
      const ulMatch = line.match(/^\s*[-*]\s+(.+)$/);
      const olMatch = line.match(/^\s*\d+\.\s+(.+)$/);
      if (ulMatch || olMatch) {
        const ordered = Boolean(olMatch);
        const list = el(ordered ? 'ol' : 'ul', 'md-list');
        const itemRe = ordered ? /^\s*\d+\.\s+(.+)$/ : /^\s*[-*]\s+(.+)$/;
        while (i < lines.length) {
          const m = lines[i].match(itemRe);
          if (!m) break;
          const li = el('li');
          appendInline(li, m[1]);
          list.append(li);
          i += 1;
        }
        container.append(list);
        continue;
      }

      // Paragraph
      const pLines = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !/^(#{1,4})\s+/.test(lines[i]) &&
        !lines[i].trimStart().startsWith('> ') &&
        !/^\s*(?:[-*]|\d+\.)\s+/.test(lines[i]) &&
        !(i + 1 < lines.length && isTableRow(lines[i]) && isTableSep(lines[i + 1]))
      ) {
        pLines.push(lines[i]);
        i += 1;
      }
      const p = el('p', 'md-p');
      pLines.forEach((pLine, idx) => {
        if (idx > 0) p.append(document.createElement('br'));
        appendInline(p, pLine);
      });
      container.append(p);
    }
  }

  function render(text, role = 'assistant') {
    const root = el('div', 'studio-content md-body');
    if (role !== 'assistant') {
      root.textContent = text;
      return root;
    }
    const normalized = String(text || '').replace(/\r\n/g, '\n');
    const parts = normalized.split(/```/);
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i];
      if (i % 2 === 1) {
        const nl = part.indexOf('\n');
        const lang = nl >= 0 ? part.slice(0, nl).trim() : '';
        const code = nl >= 0 ? part.slice(nl + 1).replace(/\n$/, '') : part;
        root.append(renderCodeBlock(lang, code));
      } else if (part.trim()) {
        renderTextChunk(root, part);
      }
    }
    return root;
  }

  return { render };
})();
