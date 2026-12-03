// A small markdown renderer for the agent's replies. Plain JavaScript, no
// build step and nothing to download.
//
// Safe by construction: it never uses innerHTML. Text is parsed into a tree,
// and the tree is drawn with createElement and text nodes, so any HTML in a
// reply (from the model, a tool or a web page it read) shows as plain text.
// Only the tags in ALLOWED are ever made, and links open only http, https
// and mailto addresses.
//
// Handles what replies use: paragraphs, line breaks, headings, bold, italic,
// strikethrough, inline code, code blocks, bullet and numbered lists (nested
// by indenting), quotes, horizontal rules, tables and links.

(function () {
  const ALLOWED = new Set([
    "p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "strong", "em", "del", "code", "pre",
    "ul", "ol", "li", "blockquote", "hr", "table", "thead", "tbody", "tr", "th", "td", "a",
  ]);

  const FENCE = /^\s*(```|~~~)/;
  const HEADING = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
  const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
  const QUOTE = /^\s{0,3}>\s?(.*)$/;
  const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  const TABLE_LINE = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

  // --- blocks ---------------------------------------------------------------

  function parse(text) {
    return blocks(String(text || "").replace(/\r\n?/g, "\n").split("\n"));
  }

  function blocks(lines) {
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }

      const fence = line.match(FENCE);
      if (fence) {
        const code = [];
        i++;
        while (i < lines.length && !lines[i].trim().startsWith(fence[1])) code.push(lines[i++]);
        i++;  // the closing fence (or the end of a reply that was cut off)
        out.push({ tag: "pre", children: [{ tag: "code", children: [code.join("\n")] }] });
        continue;
      }

      const heading = line.match(HEADING);
      if (heading) {
        out.push({ tag: "h" + heading[1].length, children: inline(heading[2]) });
        i++;
        continue;
      }

      if (RULE.test(line)) { out.push({ tag: "hr" }); i++; continue; }

      if (QUOTE.test(line)) {
        const quoted = [];
        while (i < lines.length && QUOTE.test(lines[i])) quoted.push(lines[i++].match(QUOTE)[1]);
        out.push({ tag: "blockquote", children: blocks(quoted) });
        continue;
      }

      if (ITEM.test(line)) { i = list(lines, i, out); continue; }

      if (line.includes("|") && i + 1 < lines.length && TABLE_LINE.test(lines[i + 1])) {
        i = table(lines, i, out);
        continue;
      }

      const para = [];
      while (i < lines.length && lines[i].trim() && !startsBlock(lines, i)) para.push(lines[i++].trim());
      out.push({ tag: "p", children: joinLines(para) });
    }
    return out;
  }

  function startsBlock(lines, i) {
    const line = lines[i];
    return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) ||
      ITEM.test(line) || (line.includes("|") && i + 1 < lines.length && TABLE_LINE.test(lines[i + 1]));
  }

  // A list runs while lines are items or indented under one. Deeper items
  // become a list inside the item above them.
  function list(lines, i, out) {
    const first = lines[i].match(ITEM);
    const indent = first[1].length;
    const ordered = /\d/.test(first[2]);
    const node = { tag: ordered ? "ol" : "ul", children: [] };
    if (ordered && parseInt(first[2], 10) !== 1) node.start = parseInt(first[2], 10);
    let item = null;
    while (i < lines.length) {
      const line = lines[i];
      const m = line.match(ITEM);
      const lead = line.match(/^\s*/)[0].length;
      if (m && lead <= indent) {
        if (/\d/.test(m[2]) !== ordered) break;  // a different kind of list starts
        item = { text: [m[3]], under: [] };
        node.children.push(item);
        i++;
      } else if (!line.trim()) {
        // A blank line ends the list unless more of it follows, indented or as an item.
        const next = lines[i + 1];
        if (next === undefined || !next.trim()) break;
        const nextLead = next.match(/^\s*/)[0].length;
        const nextItem = next.match(ITEM);
        if (!(nextLead > indent || (nextItem && /\d/.test(nextItem[2]) === ordered))) break;
        i++;
      } else if (lead > indent) {
        if (item.under.length || ITEM.test(line)) item.under.push(line.slice(Math.min(lead, indent + 2)));
        else item.text.push(line.trim());  // the item's text wraps onto this line
        i++;
      } else {
        break;
      }
    }
    node.children = node.children.map((it) => ({
      tag: "li", children: [...joinLines(it.text), ...blocks(dedent(it.under))],
    }));
    out.push(node);
    return i;
  }

  function dedent(lines) {
    const leads = lines.filter((l) => l.trim()).map((l) => l.match(/^\s*/)[0].length);
    const cut = leads.length ? Math.min(...leads) : 0;
    return lines.map((l) => l.slice(cut));
  }

  function table(lines, i, out) {
    const cells = (line) => {
      let s = line.trim();
      if (s.startsWith("|")) s = s.slice(1);
      if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
      return s.split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
    };
    const head = cells(lines[i]);
    i += 2;
    const rows = [];
    while (i < lines.length && lines[i].trim() && lines[i].includes("|")) rows.push(cells(lines[i++]));
    const row = (tag, values) => ({
      tag: "tr",
      children: head.map((_, k) => ({ tag, children: inline(values[k] || "") })),
    });
    out.push({
      tag: "table",
      children: [
        { tag: "thead", children: [row("th", head)] },
        { tag: "tbody", children: rows.map((r) => row("td", r)) },
      ],
    });
    return i;
  }

  function joinLines(lines) {
    const out = [];
    lines.forEach((line, k) => {
      if (k) out.push({ tag: "br" });
      out.push(...inline(line));
    });
    return out;
  }

  // --- inline ---------------------------------------------------------------

  const INLINE = new RegExp([
    "(`+)([\\s\\S]*?[^`])\\1(?!`)",                       // 1, 2: `code`
    "\\*\\*(?=\\S)([\\s\\S]*?\\S)\\*\\*",                   // 3: **bold**
    "(?<![\\w])__(?=\\S)([\\s\\S]*?\\S)__(?![\\w])",        // 4: __bold__
    "\\*(?=[^\\s*])([\\s\\S]*?[^\\s*])\\*",                 // 5: *italic*
    "(?<![\\w])_(?=[^\\s_])([\\s\\S]*?[^\\s_])_(?![\\w])",  // 6: _italic_
    "~~(?=\\S)([\\s\\S]*?\\S)~~",                           // 7: ~~strike~~
    "\\[([^\\]]+)\\]\\(\\s*<?([^\\s)>]+)>?(?:\\s+\"[^\"]*\")?\\s*\\)",  // 8, 9: [text](url)
    "(https?:\\/\\/[^\\s<]*[^\\s<.,;:!?)\\]'\"*_])",          // 10: a bare web address
  ].join("|"), "g");

  function inline(text) {
    const out = [];
    let last = 0;
    INLINE.lastIndex = 0;
    let m;
    const found = [];
    while ((m = INLINE.exec(text))) found.push(m);
    for (const m of found) {
      if (m.index > last) out.push(unescape(text.slice(last, m.index)));
      last = m.index + m[0].length;
      if (m[2] !== undefined) out.push({ tag: "code", children: [m[2].replace(/^ (.*) $/, "$1")] });
      else if (m[3] !== undefined) out.push({ tag: "strong", children: inline(m[3]) });
      else if (m[4] !== undefined) out.push({ tag: "strong", children: inline(m[4]) });
      else if (m[5] !== undefined) out.push({ tag: "em", children: inline(m[5]) });
      else if (m[6] !== undefined) out.push({ tag: "em", children: inline(m[6]) });
      else if (m[7] !== undefined) out.push({ tag: "del", children: inline(m[7]) });
      else if (m[8] !== undefined) out.push(link(m[9], inline(m[8]), m[0]));
      else if (m[10] !== undefined) out.push(link(m[10], [m[10]], m[0]));
    }
    if (last < text.length) out.push(unescape(text.slice(last)));
    return out;
  }

  function unescape(text) {
    return text.replace(/\\([\\`*_{}\[\]()#+\-.!|~>])/g, "$1");
  }

  // Only real web and mail addresses become links; anything else
  // (javascript:, data:, relative paths) stays as the text it was written as.
  function safeHref(url) {
    try {
      const parsed = new URL(url);
      return ["http:", "https:", "mailto:"].includes(parsed.protocol) ? parsed.href : null;
    } catch {
      return null;
    }
  }

  function link(url, children, original) {
    const href = safeHref(url);
    return href ? { tag: "a", href, children } : original;
  }

  // --- drawing ----------------------------------------------------------------

  function draw(nodes, doc) {
    doc = doc || document;
    const fragment = doc.createDocumentFragment();
    for (const node of nodes) fragment.appendChild(drawNode(node, doc));
    return fragment;
  }

  function drawNode(node, doc) {
    if (typeof node === "string") return doc.createTextNode(node);
    if (!ALLOWED.has(node.tag)) throw new Error(`markdown: unexpected tag ${node.tag}`);
    const el = doc.createElement(node.tag);
    if (node.tag === "a") {
      el.setAttribute("href", node.href);
      el.setAttribute("target", "_blank");
      el.setAttribute("rel", "noopener noreferrer");
    }
    if (node.start) el.setAttribute("start", String(node.start));
    for (const child of node.children || []) el.appendChild(drawNode(child, doc));
    return el;
  }

  function renderMarkdown(text, doc) {
    return draw(parse(text), doc);
  }

  const api = { parse, renderMarkdown, safeHref, ALLOWED };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else window.renderMarkdown = renderMarkdown;
})();
