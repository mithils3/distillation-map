"""The Method view: the text of the paper, word for word. paper-method.tex holds Problem Setup and Method as they stand in the paper
(its first line names the paper repo, the commit and the line range). This module expands the paper's number macros (paper-numbers.tex, the paper's own values), turns \\paragraph into a bold run-in heading, \\citep into the paper's
author-year text and \\cref into the paper's own name (numbers from the compiled PDF, in paper-labels.json), and typesets the maths
with KaTeX at build time (katex_render.mjs), so that no maths library loads on the page.
"""
import base64
import hashlib
import html
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
LABELS = json.loads((HERE / "paper-labels.json").read_text())
# a section, figure or table of the paper that the site shows as a view of its own: the name links there
VIEW_LINKS = {"sec:controls": "#controls"}
FIG_ORDER = ["fig:overview", "fig:weights"]
# the figures of the paper as PNG files next to this module (served as method/fig1.png and method/fig2.png), drawn from the paper PDFs with
# pdftocairo -png -singlefile -scale-to-x 1944 -scale-to-y -1 teaser47.pdf fig1 (and -scale-to-x 1300 for weights.pdf, fig2)
FIG_FILES = {"fig:overview": "fig1.png", "fig:weights": "fig2.png"}
FIG_DIR = "method/"


def strip_comments(s):
    return re.sub(r"(?<!\\)%.*$", "", s, flags=re.M)


def group(s, i):
    """The text inside the braces that open at s[i], and the index after the closing brace."""
    assert s[i] == "{", s[i:i + 20]
    d = 0
    for j in range(i, len(s)):
        d += (s[j] == "{") - (s[j] == "}")
        if d == 0:
            return s[i + 1:j], j + 1
    raise ValueError("unbalanced braces")


def macros(path=None):
    """The \\newcommand{\\name}{body} lines of paper-numbers.tex."""
    src = strip_comments((path or HERE / "paper-numbers.tex").read_text())
    out = {}
    for m in re.finditer(r"\\newcommand\{\\(\w+)\}", src):
        out[m.group(1)], _ = group(src, m.end())
    return out


def expand(s, mac):
    """Every \\name (and \\name{}) of a macro replaced by its body; \\ensuremath is left for pieces()."""
    for _ in range(8):
        n = re.sub(r"\\(\w+)(?:\{\})?", lambda m: mac[m.group(1)] if m.group(1) in mac else m.group(0), s)
        if n == s:
            break
        s = n
    return s


def ensure(s, in_math):
    """\\ensuremath{x} is x inside maths and $x$ in text."""
    while "\\ensuremath{" in s:
        i = s.index("\\ensuremath{")
        body, j = group(s, i + len("\\ensuremath"))
        s = s[:i] + (body if in_math else "$" + body + "$") + s[j:]
    return s


def pieces(s, mac):
    """The paper text s in order as (is_math, text) pieces, its macros expanded."""
    out = []
    parts = strip_comments(s).split("$")
    assert len(parts) % 2 == 1, s
    for i, p in enumerate(parts):
        p = ensure(expand(p, mac), i % 2 == 1)
        if i % 2:
            out.append((True, p))
        else:
            sub = p.split("$")
            out += [(k % 2 == 1, q) for k, q in enumerate(sub)]
    return out


def cite_text(keys):
    return "(" + "; ".join("%s, %s" % tuple(LABELS["cites"][k.strip()]) for k in keys.split(",")) + ")"


def cref_name(label):
    n = LABELS["labels"][label]
    if label.startswith("sec:"):
        return ("Appendix " if n[0].isalpha() else "Section ") + n
    return {"fig": "Figure ", "tab": "Table ", "eq": "Equation ("}[label.split(":")[0]] + n + (")" if label.startswith("eq:") else "")


def anchor(label):
    return "pm-" + label.replace(":", "-")


def cref_html(label, links=True):
    name = cref_name(label)
    if label in VIEW_LINKS:
        return '<a href="%s">%s</a>' % (VIEW_LINKS[label], name)
    if links and label in ("sec:method", "sec:setup") or links and label.startswith(("fig:", "eq:")):
        return '<a href="#%s">%s</a>' % (anchor(label), name)
    return name


class Math:
    def __init__(self):
        self.items = []

    def add(self, tex, display):
        self.items.append({"tex": tex.strip(), "display": display})
        return "\x00%d\x00" % (len(self.items) - 1)

    def render(self):
        cache = HERE / "katex-cache.json"
        key = hashlib.sha256(json.dumps(self.items, sort_keys=True).encode()).hexdigest()
        if cache.exists():
            held = json.loads(cache.read_text())
            if held.get("key") == key:
                return held["out"]
        if not shutil.which("node"):
            raise RuntimeError("katex-cache.json is stale and node is missing: run site/src/build.py on a machine with node and commit the cache")
        r = subprocess.run(["node", str(HERE / "katex_render.mjs")], input=json.dumps(self.items), capture_output=True, text=True, cwd=HERE)
        assert r.returncode == 0, r.stderr[-800:]
        out = json.loads(r.stdout)
        cache.write_text(json.dumps({"key": key, "out": out}, indent=0, sort_keys=True))
        return out


def text_cmds(p):
    p = html.escape(p, quote=False)
    p = re.sub(r"\\citep\{([^}]*)\}", lambda m: cite_text(m.group(1)), p)
    p = re.sub(r"\\cref\{([^}]*)\}", lambda m: cref_html(m.group(1)), p)
    p = re.sub(r"\\texttt\{([^}]*)\}", r"<code>\1</code>", p)
    p = re.sub(r"\\emph\{([^}]*)\}", r"<em>\1</em>", p)
    p = p.replace("\\ ", " ").replace("\\%", "%").replace("~", "\u00a0")
    p = re.sub(r"\{\}", "", p)
    p = p.replace("{,}", ",")          # a thousands comma in the paper source (\trainTokens is 110{,}000)
    p = p.replace("---", "\u2014")      # the em dash ligature of LaTeX, as the PDF sets it
    assert "\\" not in p, p
    return p


def inline(s, mac, M):
    """One piece of paper text as HTML: maths go to KaTeX placeholders."""
    ps = [(m, M.add(p, False) if m else text_cmds(p)) for m, p in pieces(s, mac)]
    out = []
    for i, (m, h) in enumerate(ps):
        if m:       # a formula keeps the punctuation after it, and the bracket before it, on its own line
            lead = re.search(r"\($", out[-1]) if out and not ps[i - 1][0] else None
            if lead:
                out[-1] = out[-1][:lead.start()]
                h = lead.group(0) + h
            if i + 1 < len(ps) and not ps[i + 1][0]:
                tail = re.match(r"[.,;:!?)\]]+", ps[i + 1][1])
                if tail:
                    ps[i + 1] = (False, ps[i + 1][1][tail.end():])
                    h = h + tail.group(0)
            h = '<span class="pm-nb">' + h + "</span>"
        out.append(h)
    return "".join(out)


def para(s, mac, M):
    s = s.strip()
    head = ""
    if s.startswith("\\paragraph{"):
        t, j = group(s, len("\\paragraph"))
        head = '<b class="pm-h">%s</b> ' % inline(t, mac, M)
        s = s[j:]
    return head + inline(" ".join(s.split()), mac, M)


def caption(tex, mac, M):
    m = re.search(r"\\caption(?:of\{figure\})?\{", tex)
    c, _ = group(tex, m.end() - 1)
    return inline(" ".join(c.split()), mac, M)


def sections(tex):
    """(title, label, body) of each \\section of paper-method.tex, with \\budget and \\budgetend dropped."""
    tex = strip_comments(tex)
    tex = re.sub(r"\\budget\{[^}]*\}\{[^}]*\}", "", tex)
    tex = tex.replace("\\budgetend", "")
    out = []
    for part in re.split(r"(?=\\section\{)", tex):
        if not part.strip():
            continue
        t, j = group(part, len("\\section"))
        lab = re.match(r"\s*\\label\{([^}]+)\}", part[j:])
        out.append((t, lab.group(1), part[j + lab.end():]))
    return out


def chunks(body):
    """Paragraph-sized pieces of a section: ("p", text) and ("eq", label, tex), in order. A text piece that follows an equation continues
    its paragraph."""
    out = []
    for para_ in re.split(r"\n\s*\n", body):
        if not para_.strip():
            continue
        segs = re.split(r"\\begin\{equation\}(.*?)\\end\{equation\}", para_, flags=re.S)
        for k, seg in enumerate(segs):
            if k % 2:
                lab = re.search(r"\\label\{([^}]+)\}", seg).group(1)
                out.append(("eq", lab, re.sub(r"\\label\{[^}]+\}", "", seg)))
            elif seg.strip():
                out.append(("p" if k == 0 else "cont", seg))
    return out


def figures_tex():
    a, b = strip_comments((HERE / "paper-figures.tex").read_text()).split("\\begin{figure}")[1:3]
    return {"fig:overview": a, "fig:weights": b}


def used_macros():
    src = (HERE / "paper-method.tex").read_text() + (HERE / "paper-figures.tex").read_text()
    return sorted({m for m in re.findall(r"\\(\w+)", strip_comments(src)) if m in macros()})


def katex_css(htmls):
    """KaTeX's stylesheet with the woff2 files of the fonts the typeset maths uses inlined, nothing else loaded."""
    d = HERE / "katex"
    css = (d / "katex.min.css").read_text()
    used = " ".join(htmls)
    has = lambda c: re.search(r'class="[^"]*\b(?:%s)\b' % c, used)
    need = {"Main-Regular"}
    for pat, fonts in (("mathnormal", ["Math-Italic"]), ("mathbb", ["AMS-Regular"]), ("mathcal", ["Caligraphic-Regular"]),
                       ("mathit|textit", ["Main-Italic"]), ("mathbf|textbf", ["Main-Bold"]), ("mathsf|textsf", ["SansSerif-Regular"]),
                       ("mathtt|texttt", ["Typewriter-Regular"]), ("mathfrak", ["Fraktur-Regular"]),
                       ("delimsizing|op-symbol|stretchy", ["Size1-Regular", "Size2-Regular", "Size3-Regular", "Size4-Regular"])):
        if has(pat):
            need.update(fonts)

    def face(m):
        name = re.search(r"KaTeX_([\w-]+)\.woff2", m.group(0))
        if not name or name.group(1) not in need:
            return ""
        b = base64.b64encode((d / "fonts" / ("KaTeX_%s.woff2" % name.group(1))).read_bytes()).decode()
        return re.sub(r"src:.*?;?(?=\})", 'src:url(data:font/woff2;base64,%s) format("woff2")' % b, m.group(0), flags=re.S)

    return re.sub(r"@font-face\{[^}]*\}", face, css)


STYLE = """
.pm{max-width:760px;margin-top:0}
.pm .pm-nb{white-space:nowrap}
.pm h2{margin:2.2rem 0 .8rem}
.pm h2:first-child{margin-top:0}
.pm p{margin:0 0 .9rem}
.pm p.pm-c{margin-top:-.2rem}
.pm .pm-h{font-weight:700}
.pm .pm-eq{margin:.9rem 0;overflow-x:auto;overflow-y:hidden;max-width:100%;-webkit-overflow-scrolling:touch}
.pm .pm-eq .katex-display{margin:.4rem 0;text-align:center}
.pm .pm-eq .katex-display>.katex>.katex-html{width:max-content;min-width:100%;box-sizing:border-box;padding-right:3.2rem}
.pm .katex{font-size:1.06em}
.pm figure{margin:1.4rem 0}
.pm figure img{display:block;max-width:100%;height:auto}
.pm figcaption{margin-top:.5rem}
"""


def build():
    """{"html", "css", "n_math"}: the Method view (its section) and the stylesheet it needs."""
    mac = macros()
    M = Math()
    figs_tex = figures_tex()
    placed, body = set(), []
    eq_n = 0
    for title, label, sec in sections((HERE / "paper-method.tex").read_text()):
        num = LABELS["labels"][label]
        body.append('<h2 id="%s">%s %s</h2>' % (anchor(label), num, inline(title, mac, M)))
        for c in chunks(sec):
            if c[0] == "eq":
                eq_n += 1
                assert LABELS["labels"][c[1]] == str(eq_n), (c[1], eq_n)
                body.append('<div class="pm-eq" id="%s">%s</div>' % (anchor(c[1]), M.add(c[2] + "\\tag{%d}" % eq_n, True)))
                continue
            body.append('<p%s>%s</p>' % (' class="pm-c"' if c[0] == "cont" else "", para(c[1], mac, M)))
            raw = c[1]
            for f in FIG_ORDER:
                if f not in placed and re.search(r"\\cref\{[^}]*\b%s\b" % re.escape(f), raw):
                    placed.add(f)
                    w, h = struct.unpack(">II", (HERE / FIG_FILES[f]).read_bytes()[16:24])
                    body.append('<figure id="%s"><img src="%s" width="%d" height="%d" alt=""><figcaption>%s %s: %s</figcaption></figure>' % (
                        anchor(f), FIG_DIR + FIG_FILES[f], w, h, "Figure", LABELS["labels"][f], caption(figs_tex[f], mac, M)))
    assert placed == set(FIG_ORDER), placed
    htmls = M.render()
    out = "\n".join(body)
    out = re.sub(r"\x00(\d+)\x00", lambda m: htmls[int(m.group(1))], out)
    assert "\x00" not in out
    css = katex_css(htmls) + STYLE
    return {"html": '<section id="method-paper" class="pm"><div>\n' + out + "\n</div></section>", "css": css,
            "n_math": len(M.items)}


if __name__ == "__main__":
    r = build()
    print(len(r["html"]), len(r["css"]), r["n_math"])
