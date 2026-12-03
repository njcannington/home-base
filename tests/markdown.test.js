// Tests for web/markdown.js. Run with: node --test tests/
// A tiny stand-in document records what gets drawn and prints it as HTML,
// with text escaped the way a browser's text nodes are.

const test = require("node:test");
const assert = require("node:assert");
const { renderMarkdown, safeHref } = require("../web/markdown.js");

const escape = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

function fakeDocument() {
  const made = [];
  const node = (tag) => ({
    tag, attrs: {}, kids: [],
    appendChild(child) { this.kids.push(child); return child; },
    setAttribute(name, value) { this.attrs[name] = value; },
    html() {
      if (this.text !== undefined) return escape(this.text);
      const inner = this.kids.map((k) => k.html()).join("");
      if (!this.tag) return inner;
      const attrs = Object.entries(this.attrs).map(([k, v]) => ` ${k}="${escape(v)}"`).join("");
      return this.tag === "br" || this.tag === "hr" ? `<${this.tag}${attrs}>` : `<${this.tag}${attrs}>${inner}</${this.tag}>`;
    },
  });
  return {
    made,
    createDocumentFragment: () => node(null),
    createElement: (tag) => { made.push(tag); return node(tag); },
    createTextNode: (text) => Object.assign(node(null), { text }),
  };
}

function html(markdown) {
  const doc = fakeDocument();
  return { html: renderMarkdown(markdown, doc).html(), made: doc.made };
}

test("paragraphs, line breaks and inline styles", () => {
  assert.strictEqual(
    html("Hi **Nic**, here's *the* plan with `code` and ~~old~~.\nNext line.\n\nNew para").html,
    "<p>Hi <strong>Nic</strong>, here's <em>the</em> plan with <code>code</code> and <del>old</del>.<br>Next line.</p><p>New para</p>",
  );
});

test("headings, rules and quotes", () => {
  assert.strictEqual(html("## Dinner plan\n---\n> a quote").html,
    "<h2>Dinner plan</h2><hr><blockquote><p>a quote</p></blockquote>");
});

test("bullet and numbered lists, nested", () => {
  assert.strictEqual(html("- milk\n- eggs\n  - a dozen\n- bread").html,
    "<ul><li>milk</li><li>eggs<ul><li>a dozen</li></ul></li><li>bread</li></ul>");
  assert.strictEqual(html("1. Monday\n2. Tuesday").html, "<ol><li>Monday</li><li>Tuesday</li></ol>");
  assert.strictEqual(html("3. Wednesday").html, '<ol start="3"><li>Wednesday</li></ol>');
});

test("a list right after a line of text", () => {
  assert.strictEqual(html("Here's the list:\n- milk\n- eggs").html,
    "<p>Here's the list:</p><ul><li>milk</li><li>eggs</li></ul>");
});

test("code blocks keep their text as is", () => {
  assert.strictEqual(html("```\n**not bold** <b>\n```").html,
    "<pre><code>**not bold** &lt;b&gt;</code></pre>");
});

test("tables", () => {
  assert.strictEqual(html("| Day | Meal |\n|---|---|\n| Mon | Tacos |").html,
    "<table><thead><tr><th>Day</th><th>Meal</th></tr></thead><tbody><tr><td>Mon</td><td>Tacos</td></tr></tbody></table>");
});

test("links open web addresses in a new tab", () => {
  assert.strictEqual(html("[Kroger](https://www.kroger.com/) and https://example.com/x.").html,
    '<p><a href="https://www.kroger.com/" target="_blank" rel="noopener noreferrer">Kroger</a> and ' +
    '<a href="https://example.com/x" target="_blank" rel="noopener noreferrer">https://example.com/x</a>.</p>');
});

test("HTML in a reply stays text", () => {
  const out = html('<script>alert(1)</script> <img src=x onerror="alert(1)"> **<b>hi</b>**');
  assert.ok(!out.made.includes("script") && !out.made.includes("img") && !out.made.includes("b"));
  assert.ok(out.html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
  assert.ok(out.html.includes("&lt;img src=x"));
});

test("unsafe links stay text", () => {
  for (const url of ["javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,hi", "/relative", "vbscript:x"]) {
    const out = html(`[click](${url})`);
    assert.ok(!out.made.includes("a"), url);
    assert.strictEqual(out.html, `<p>[click](${escape(url)})</p>`);
  }
  assert.strictEqual(safeHref("mailto:a@b.co"), "mailto:a@b.co");
});

test("only the allowed tags are ever made", () => {
  const { ALLOWED } = require("../web/markdown.js");
  const out = html("# h\n\n- **a** _b_ `c`\n\n> q\n\n| x |\n|---|\n| y |\n\n```\nz\n```\n\n[l](https://a.b)");
  for (const tag of out.made) assert.ok(ALLOWED.has(tag), tag);
});

test("half-written replies while streaming don't break", () => {
  for (const partial of ["**bol", "- ite", "```\ncode", "| a |\n|--", "[link](https://exa", ""]) {
    assert.doesNotThrow(() => html(partial), partial);
  }
});
