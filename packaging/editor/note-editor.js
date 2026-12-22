// AI Atelier note editor: CodeMirror 6 + an Obsidian-style "live preview".
// Build with `npm install && npm run build` → static/vendor/note-editor.js (global `NoteEditor`).
//
// Live preview: Markdown is rendered in place (headings, bold, links, images,
// checkboxes, quotes, code blocks …). The syntax characters are only shown on
// the line(s) the cursor is on, so you can still edit them.

import { EditorState, Compartment, EditorSelection } from "@codemirror/state";
import { EditorView, Decoration, ViewPlugin, WidgetType, keymap, drawSelection, placeholder } from "@codemirror/view";
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { markdown, markdownLanguage, markdownKeymap } from "@codemirror/lang-markdown";
import { syntaxTree, syntaxHighlighting, HighlightStyle } from "@codemirror/language";
import { tags as t, styleTags, Tag } from "@lezer/highlight";

// ---------------------------------------------------------------- ==highlight== syntax
const highlightTag = Tag.define();
const HighlightDelim = { resolve: "Highlight", mark: "HighlightMark" };
const HighlightExt = {
  defineNodes: [{ name: "Highlight" }, { name: "HighlightMark" }],
  parseInline: [{
    name: "Highlight",
    parse(cx, next, pos) {
      if (next !== 61 || cx.char(pos + 1) !== 61 || cx.char(pos + 2) === 61) return -1;
      return cx.addDelimiter(HighlightDelim, pos, pos + 2, true, true);
    },
    after: "Emphasis",
  }],
  props: [styleTags({ Highlight: highlightTag, HighlightMark: t.processingInstruction })],
};

// ---------------------------------------------------------------- styling
const highlight = HighlightStyle.define([
  { tag: t.heading1, fontSize: "1.65em", fontWeight: "700", lineHeight: "1.3" },
  { tag: t.heading2, fontSize: "1.35em", fontWeight: "700", lineHeight: "1.3" },
  { tag: t.heading3, fontSize: "1.15em", fontWeight: "700" },
  { tag: [t.heading4, t.heading5, t.heading6], fontWeight: "700" },
  { tag: t.strong, fontWeight: "700" },
  { tag: t.emphasis, fontStyle: "italic" },
  { tag: t.strikethrough, textDecoration: "line-through" },
  { tag: highlightTag, backgroundColor: "#5b4d00", color: "#fff3bf", borderRadius: "3px" },
  { tag: [t.link, t.url], color: "#b7aaff" },
  { tag: t.monospace, fontFamily: "ui-monospace, 'Cascadia Code', 'JetBrains Mono', Consolas, monospace" },
  { tag: t.quote, color: "#c4c0d8" },
  { tag: [t.processingInstruction, t.contentSeparator, t.labelName], color: "#6b6f77" },
  { tag: t.list, color: "#9a9ea6" },
]);

const darkTheme = EditorView.theme({
  "&": { color: "#e7e7ea", backgroundColor: "transparent", height: "100%" },
  ".cm-content": { caretColor: "#fff" },
  ".cm-cursor, .cm-dropCursor": { borderLeftColor: "#fff" },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection": { backgroundColor: "#3b3470 !important" },
}, { dark: true });

// ---------------------------------------------------------------- widgets
class ImageWidget extends WidgetType {
  constructor(src, alt, id) { super(); this.src = src; this.alt = alt; this.id = id; }
  eq(o) { return o.src === this.src && o.alt === this.alt; }
  toDOM() {
    const img = document.createElement("img");
    img.className = "cm-lp-img";
    img.src = this.src;
    img.alt = this.alt;
    img.title = this.alt || (this.id ? "Click to open full size" : this.src);
    if (this.id) img.dataset.img = this.id;
    return img;
  }
  ignoreEvent() { return false; }
}

// An image the editor can't show (e.g. one that lives in another app): its alt text as a chip
class ImageChipWidget extends WidgetType {
  constructor(text, title) { super(); this.text = text; this.title = title; }
  eq(o) { return o.text === this.text && o.title === this.title; }
  toDOM() {
    const el = document.createElement("span");
    el.className = "cm-lp-imgchip";
    el.textContent = "🖼 " + (this.text || "image");
    if (this.title) el.title = this.title;
    return el;
  }
  ignoreEvent() { return false; }
}

class CheckboxWidget extends WidgetType {
  constructor(checked, pos) { super(); this.checked = checked; this.pos = pos; }
  eq(o) { return o.checked === this.checked && o.pos === this.pos; }
  toDOM(view) {
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "cm-lp-check";
    box.checked = this.checked;
    box.addEventListener("mousedown", e => {
      e.preventDefault();
      view.dispatch({ changes: { from: this.pos + 1, to: this.pos + 2, insert: this.checked ? " " : "x" } });
    });
    return box;
  }
  ignoreEvent() { return true; }
}

class BulletWidget extends WidgetType {
  eq() { return true; }
  toDOM() { const s = document.createElement("span"); s.className = "cm-lp-bullet"; s.textContent = "•"; return s; }
}

class HrWidget extends WidgetType {
  eq() { return true; }
  toDOM() { const s = document.createElement("span"); s.className = "cm-lp-hr"; return s; }
}

class FenceWidget extends WidgetType {
  constructor(lang, code) { super(); this.lang = lang; this.code = code; }
  eq(o) { return o.lang === this.lang && o.code === this.code; }
  toDOM() {
    const s = document.createElement("span");
    s.className = "cm-lp-fence-label";
    s.textContent = this.lang || "code";
    const b = document.createElement("button");
    b.className = "cm-lp-copy";
    b.textContent = "⧉ copy";
    b.title = "Copy this block";
    b.addEventListener("mousedown", e => {
      e.preventDefault();
      e.stopPropagation();
      navigator.clipboard?.writeText(this.code).then(() => {
        b.textContent = "✓ copied";
        setTimeout(() => { b.textContent = "⧉ copy"; }, 1200);
      }).catch(() => { });
    });
    s.appendChild(b);
    return s;
  }
  ignoreEvent() { return true; }
}

const hide = Decoration.replace({});
const lineDeco = cls => Decoration.line({ class: cls });

// ---------------------------------------------------------------- live preview
function buildDecorations(view, resolveImage) {
  const { state } = view;
  const doc = state.doc;
  const out = [];
  const activeLines = new Set();
  if (view.hasFocus) {
    for (const r of state.selection.ranges) {
      const a = doc.lineAt(r.from).number, b = doc.lineAt(r.to).number;
      for (let n = a; n <= b; n++) activeLines.add(n);
    }
  }
  const isActive = (from, to) => {
    const a = doc.lineAt(from).number, b = doc.lineAt(to).number;
    for (let n = a; n <= b; n++) if (activeLines.has(n)) return true;
    return false;
  };
  const hideWithSpace = node => {
    let end = node.to;
    if (doc.sliceString(end, end + 1) === " ") end++;
    out.push(hide.range(node.from, end));
  };

  for (const { from, to } of view.visibleRanges) {
    syntaxTree(state).iterate({
      from, to,
      enter(ref) {
        const name = ref.name;
        const node = ref.node;
        const h = /^ATXHeading(\d)$/.exec(name);
        if (h) {
          const line = doc.lineAt(ref.from);
          out.push(lineDeco(`cm-lp-h cm-lp-h${h[1]}`).range(line.from));
          if (!isActive(ref.from, ref.to)) {
            const mark = node.getChild("HeaderMark");
            if (mark && mark.from === line.from) hideWithSpace(mark);
            const marks = node.getChildren("HeaderMark");
            if (marks.length > 1) out.push(hide.range(marks[marks.length - 1].from, marks[marks.length - 1].to));
          }
          return;
        }
        switch (name) {
          case "EmphasisMark":
          case "StrikethroughMark":
          case "HighlightMark":
            if (!isActive(ref.from, ref.to)) out.push(hide.range(ref.from, ref.to));
            return;
          case "InlineCode":
            out.push(Decoration.mark({ class: "cm-lp-code" }).range(ref.from, ref.to));
            if (!isActive(ref.from, ref.to)) for (const m of node.getChildren("CodeMark")) out.push(hide.range(m.from, m.to));
            return false;
          case "Image": {
            if (isActive(ref.from, ref.to)) return false;
            const urlNode = node.getChild("URL");
            if (!urlNode) return false;
            const url = doc.sliceString(urlNode.from, urlNode.to);
            const marks = node.getChildren("LinkMark");
            const alt = marks.length >= 2 ? doc.sliceString(marks[0].to, marks[1].from) : "";
            const res = resolveImage(url);
            if (!res) return false;
            if (res.text != null) {
              if (isActive(ref.from, ref.to)) return false;     // show the source while editing it
              out.push(Decoration.replace({ widget: new ImageChipWidget(alt || res.text, res.title) }).range(ref.from, ref.to));
              return false;
            }
            out.push(Decoration.replace({ widget: new ImageWidget(res.src, alt, res.id) }).range(ref.from, ref.to));
            return false;
          }
          case "Link": {
            const marks = node.getChildren("LinkMark");
            const urlNode = node.getChild("URL");
            if (marks.length < 2) return false;
            const labelFrom = marks[0].to, labelTo = marks[1].from;
            const url = urlNode ? doc.sliceString(urlNode.from, urlNode.to) : "";
            if (labelTo > labelFrom) {
              out.push(Decoration.mark({ class: "cm-lp-link", attributes: { "data-url": url, title: url ? `${url}\nCtrl+click to open` : "" } }).range(labelFrom, labelTo));
            }
            if (!isActive(ref.from, ref.to) && urlNode) {
              out.push(hide.range(ref.from, labelFrom));
              out.push(hide.range(labelTo, ref.to));
            }
            return false;
          }
          case "URL": {
            const parent = node.parent;
            if (parent && (parent.name === "Autolink" || parent.name === "Paragraph" || parent.name === "Document")) {
              const url = doc.sliceString(ref.from, ref.to);
              out.push(Decoration.mark({ class: "cm-lp-link", attributes: { "data-url": url, title: "Ctrl+click to open" } }).range(ref.from, ref.to));
            }
            return;
          }
          case "ListItem": {
            const listMark = node.getChild("ListMark");
            const task = node.getChild("Task");
            if (!listMark) return;
            const line = doc.lineAt(listMark.from);
            const active = activeLines.has(line.number);
            if (task) {
              const tm = task.getChild("TaskMarker");
              if (tm) {
                const checked = /\[[xX]\]/.test(doc.sliceString(tm.from, tm.to));
                if (checked) out.push(lineDeco("cm-lp-task-done").range(line.from));
                if (!active) {
                  out.push(hide.range(listMark.from, tm.from));
                  out.push(Decoration.replace({ widget: new CheckboxWidget(checked, tm.from) }).range(tm.from, tm.to));
                }
              }
            } else if (!active && /^[-*+]$/.test(doc.sliceString(listMark.from, listMark.to))) {
              out.push(Decoration.replace({ widget: new BulletWidget() }).range(listMark.from, listMark.to));
            }
            return;
          }
          case "Blockquote": {
            const a = doc.lineAt(ref.from).number, b = doc.lineAt(ref.to).number;
            for (let n = a; n <= b; n++) out.push(lineDeco("cm-lp-quote").range(doc.line(n).from));
            return;
          }
          case "QuoteMark":
            if (!activeLines.has(doc.lineAt(ref.from).number)) hideWithSpace(node);
            return;
          case "HorizontalRule":
            if (!isActive(ref.from, ref.to)) out.push(Decoration.replace({ widget: new HrWidget() }).range(ref.from, ref.to));
            return;
          case "FencedCode": {
            const first = doc.lineAt(ref.from), last = doc.lineAt(ref.to);
            const active = isActive(ref.from, ref.to);
            for (let n = first.number; n <= last.number; n++) {
              let cls = "cm-lp-codeblock";
              if (n === first.number) cls += " cm-lp-code-first";
              if (n === last.number) cls += " cm-lp-code-last";
              out.push(lineDeco(cls).range(doc.line(n).from));
            }
            if (!active && last.number > first.number) {
              const info = node.getChild("CodeInfo");
              const lang = info ? doc.sliceString(info.from, info.to) : "";
              const text = node.getChild("CodeText");
              const code = text ? doc.sliceString(text.from, text.to) : "";
              out.push(Decoration.replace({ widget: new FenceWidget(lang, code) }).range(first.from, first.to));
              if (/^\s*(`{3,}|~{3,})\s*$/.test(last.text)) out.push(hide.range(last.from, last.to));
            }
            return false;
          }
          default:
            return;
        }
      },
    });
  }
  return Decoration.set(out, true);
}

function livePreview(resolveImage) {
  return [
    ViewPlugin.fromClass(class {
      constructor(view) { this.decorations = buildDecorations(view, resolveImage); }
      update(u) {
        if (u.docChanged || u.viewportChanged || u.selectionSet || u.focusChanged ||
            syntaxTree(u.startState) !== syntaxTree(u.state)) {
          this.decorations = buildDecorations(u.view, resolveImage);
        }
      }
    }, { decorations: v => v.decorations }),
    EditorView.editorAttributes.of({ class: "cm-live" }),
  ];
}

// ---------------------------------------------------------------- public API
export function create(parent, opts = {}) {
  const mode = new Compartment();
  const resolveImage = opts.resolveImage || (url => (/^https?:/i.test(url) ? { src: url } : null));
  const extFor = m => (m === "live" ? livePreview(resolveImage) : EditorView.editorAttributes.of({ class: "cm-source" }));

  const wrapCmd = (l, r = l) => view => { api.wrap(l, r); return true; };
  const extensions = [
    history(),
    drawSelection(),
    EditorView.lineWrapping,
    EditorView.contentAttributes.of({ spellcheck: "true", autocorrect: "on" }),
    markdown({ base: markdownLanguage, extensions: [HighlightExt], addKeymap: false }),
    syntaxHighlighting(highlight),
    darkTheme,
    placeholder(opts.placeholder || "Start writing…"),
    keymap.of([
      { key: "Mod-b", run: wrapCmd("**") },
      { key: "Mod-i", run: wrapCmd("*") },
      { key: "Mod-k", run: () => { api.link(); return true; } },
      { key: "Mod-s", run: () => { opts.onSave && opts.onSave(); return true; } },
      ...markdownKeymap,
      indentWithTab,
      ...historyKeymap,
      ...defaultKeymap,
    ]),
    mode.of(extFor(opts.mode || "live")),
    EditorView.updateListener.of(u => { if (u.docChanged && opts.onChange) opts.onChange(u.state.doc.toString()); }),
    EditorView.domEventHandlers({
      mousedown(e) {
        const img = e.target.closest && e.target.closest("img[data-img]");
        if (img && opts.onOpenImage) { e.preventDefault(); opts.onOpenImage(img.dataset.img); return true; }
        const link = e.target.closest && e.target.closest(".cm-lp-link");
        if (link && (e.ctrlKey || e.metaKey) && link.dataset.url) {
          e.preventDefault();
          window.open(link.dataset.url, "_blank", "noopener");
          return true;
        }
        return false;
      },
    }),
  ];
  const makeState = doc => EditorState.create({ doc: doc || "", extensions });
  const view = new EditorView({ state: makeState(opts.doc), parent });

  const api = {
    view,
    getValue: () => view.state.doc.toString(),
    setValue(doc) { view.setState(makeState(doc)); },
    setMode(m) { view.dispatch({ effects: mode.reconfigure(extFor(m)) }); },
    focus() { view.focus(); },
    destroy() { view.destroy(); },
    insert(text) {
      view.dispatch(view.state.replaceSelection(text), { scrollIntoView: true });
      view.focus();
    },
    wrap(l, r = l, ph = "text") {
      view.dispatch(view.state.changeByRange(range => {
        const text = view.state.sliceDoc(range.from, range.to) || ph;
        return {
          changes: { from: range.from, to: range.to, insert: l + text + r },
          range: EditorSelection.range(range.from + l.length, range.from + l.length + text.length),
        };
      }));
      view.focus();
    },
    link() {
      const r = view.state.selection.main;
      const label = view.state.sliceDoc(r.from, r.to) || "link text";
      const insert = `[${label}](https://)`;
      view.dispatch({
        changes: { from: r.from, to: r.to, insert },
        selection: { anchor: r.from + label.length + 3, head: r.from + insert.length - 1 },
      });
      view.focus();
    },
    // prefix = "# ", "- ", "- [ ] ", "> " … or "1." for a numbered list
    prefixLines(prefix) {
      const { state } = view;
      const r = state.selection.main;
      const a = state.doc.lineAt(r.from).number, b = state.doc.lineAt(r.to).number;
      const lines = [];
      for (let n = a; n <= b; n++) lines.push(state.doc.line(n));
      const numbered = prefix === "1.";
      const has = l => numbered ? /^\d+\. /.test(l.text) : l.text.startsWith(prefix);
      const all = lines.every(has);
      const strip = /^(#{1,6} |> |- \[[ xX]\] |[-*+] |\d+\. )/;
      const changes = lines.map((l, k) => {
        const text = all ? l.text.replace(numbered ? /^\d+\. / : prefix, "")
          : (numbered ? `${k + 1}. ` : prefix) + l.text.replace(strip, "");
        return { from: l.from, to: l.to, insert: text };
      });
      view.dispatch({ changes });
      view.focus();
    },
    insertBlock(text) {
      const { state } = view;
      const r = state.selection.main;
      const line = state.doc.lineAt(r.from);
      const before = line.text.trim() && r.from === line.to ? "\n" : "";
      api.insert(before + text);
    },
    setLine(n, text) {
      const line = view.state.doc.line(n + 1);
      view.dispatch({ changes: { from: line.from, to: line.to, insert: text } });
    },
  };
  return api;
}
