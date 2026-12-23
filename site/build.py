"""Builds the website in docs/ from content.json (all text) and template.html.

One page per language (docs/index.html, docs/es/index.html) so search engines can index both, plus sitemap.xml and
llms.txt. Run: uv run python site/build.py
"""
import datetime
import html
import json
import pathlib
import re
import sys
import tomllib

H = pathlib.Path(__file__).parent
sys.path.insert(0, str(H.parent / "src"))
from x32_mcp.band import RECIPES, OwnRel

C = json.loads((H / "content.json").read_text(encoding="utf-8"))

def flat(d, p=""):
    o = {}
    for k, v in d.items():
        if isinstance(v, dict): o.update(flat(v, p + k + "."))
        else: o[p + k] = v
    return o
D = {l: flat(C[l]) for l in C}
assert set(D["en"]) == set(D["es"]), set(D["en"]) ^ set(D["es"])

SITE = "https://juandozuna.github.io/saymix/"
URLS = {"en": SITE, "es": SITE + "es/"}
VERSION = tomllib.loads((H.parent / "pyproject.toml").read_text())["project"]["version"]
REPO = "https://github.com/juandozuna/saymix"
ZIP = "https://github.com/juandozuna/saymix/releases/latest/download/saymix.zip"
JSON_CFG = '{\n  "mcpServers": {\n    "x32": {\n      "command": "saymix",\n      "env": { "X32_HOST": "192.168.1.50" }\n    }\n  }\n}'

def copybtn(target, cls="copy"):
    return (f'<button type="button" class="{cls}" data-copy="{target}" data-i-aria="ui.copy_aria" data-i-title="ui.copy_aria">'
            f'<span data-i="ui.copy"></span></button>')

def details(prefix, n, cls):
    return "\n".join(
        f'<details class="{cls}"><summary><span data-i="{prefix}.q{i}"></span></summary><div class="ans" data-i="{prefix}.a{i}"></div></details>'
        for i in range(n))

def prompts(cls):
    return "\n".join(
        f'<li class="{cls}"><span class="ptext" id="pr{i}" data-i="prompts.p{i}"></span>{copybtn(f"pr{i}")}</li>' for i in range(10))

def code(id, text, cls="code"):
    esc = text.replace("&", "&amp;").replace("<", "&lt;")
    return f'<div class="{cls}"><pre id="{id}" tabindex="0"><code>{esc}</code></pre>{copybtn(id)}</div>'

def lang(code):
    links = "".join(f'<a href="{URLS[c]}" hreflang="{c}" lang="{c}" data-lang="{c}" title="{name}" aria-label="{name}"'
                    f'{" aria-current=page" if c == code else ""}>{c.upper()}</a>' for c, name in (("en", "English"), ("es", "Español")))
    return f'<div class="lang" role="group" data-i-aria="ui.lang">{links}</div>'

def lis(prefix, n, cls=""):
    c = f' class="{cls}"' if cls else ""
    return "\n".join(f'<li{c}><span data-i="{prefix}{i}"></span></li>' for i in range(n))

MACROS = {
 "{{FAQ}}": lambda: details("faq", 17, "qa"),
 "{{HELP}}": lambda: details("help", 4, "qa"),
 "{{PROMPTS}}": lambda: prompts("prompt"),
 "{{LIMITS}}": lambda: lis("limits.l", 9),
 "{{TRAVELS}}": lambda: lis("reorder.t", 6),
 "{{JSON}}": lambda: code("cfg", JSON_CFG),
 "{{REMOVE_MAC}}": lambda: code("rm", "~/.local/bin/saymix setup --remove\nuv tool uninstall saymix"),
 "{{REMOVE_WIN}}": lambda: code("rw", '& "$env:USERPROFILE\\.local\\bin\\saymix.exe" setup --remove\nuv tool uninstall saymix'),
 "{{WINCMD}}": lambda: code("wc", "powershell -ExecutionPolicy Bypass -File install-windows.ps1"),
 "{{DEVCMD}}": lambda: code("dv", "uv tool install git+https://github.com/juandozuna/saymix"),

 "{{MACCMD}}": lambda: code("mc", "bash "),
 "{{HELLO}}": lambda: f'<div class="code"><pre id="hi" tabindex="0"><code data-i="install.s5p"></code></pre>{copybtn("hi")}</div>',
 "{{ZIP}}": lambda: ZIP, "{{REPO}}": lambda: REPO,
 "{{ENV}}": lambda: '<dl class="env"><dt><code>X32_HOST</code></dt><dd data-i="install.env_host"></dd><dt><code>X32_PORT</code></dt><dd data-i="install.env_port"></dd><dt><code>X32_DATA_DIR</code></dt><dd data-i="install.env_dir"></dd><dt><code>X32_ALLOW_DESTRUCTIVE</code></dt><dd data-i="install.env_destr"></dd></dl>',
 "{{LIVE}}": lambda: '<div id="live" class="sr" role="status" aria-live="polite"></div>',
}

COMMON = r"""
const D=__DICT__;
const $=(s,r=document)=>r.querySelector(s), $$=(s,r=document)=>[...r.querySelectorAll(s)];
const RM=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
function t(k,o){let s=D[k]??k;if(o)for(const x in o)s=s.replace('{'+x+'}',o[x]);return s}
function say(msg){const l=$('#live');if(l){l.textContent='';setTimeout(()=>l.textContent=msg,30)}}
function copyText(txt){
 if(navigator.clipboard&&window.isSecureContext)return navigator.clipboard.writeText(txt);
 return new Promise((res,rej)=>{const a=document.createElement('textarea');a.value=txt;a.setAttribute('readonly','');a.style.cssText='position:fixed;top:0;left:0;opacity:0';document.body.appendChild(a);a.select();let ok=false;try{ok=document.execCommand('copy')}catch(e){}a.remove();ok?res():rej()})}
document.addEventListener('click',e=>{
 const lb=e.target.closest('[data-lang],#other a');if(lb){try{localStorage.setItem('x32lang',lb.hreflang)}catch(e){}return}
 const cb=e.target.closest('[data-copy]');if(cb){
  const el=document.getElementById(cb.dataset.copy);const txt=el.textContent;
  const lab=$('[data-i]',cb);
  copyText(txt).then(()=>{cb.classList.add('done');lab.dataset.i='ui.copied';lab.textContent=t('ui.copied');say(t('ui.copied'));
   setTimeout(()=>{cb.classList.remove('done');lab.dataset.i='ui.copy';lab.textContent=t('ui.copy')},1600)}).catch(()=>{const r=document.createRange();r.selectNodeContents(el);const s=getSelection();s.removeAllRanges();s.addRange(r)});
 }});
/* offer the other language, never redirect: search engines and shared links must land where they point */
{let saved;try{saved=localStorage.getItem('x32lang')}catch(e){}
 const mine=document.documentElement.lang,want=(navigator.language||'en').toLowerCase().startsWith('es')?'es':'en';
 if(!saved&&want!==mine)$('#other').hidden=false}
"""

def ears():
    """What each player hears, from the real recipes, in dB from their own instrument."""
    rows = {"voice": "voice", "guitar": "guitar", "keys": "keys", "bass": "bass", "drums": "kick", "overheads": "overheads",
            "tracks": "tracks", "click": "click"}
    own = {"guitarist": "guitar", "singer": "voice", "drummer": "drums", "bassist": "bass", "keys": "keys"}
    out = {}
    for player, mine in own.items():
        recipe = RECIPES[player]
        level = {row: 0 if row == mine else recipe[key].delta if isinstance(recipe[key], OwnRel) else recipe[key] - recipe["own"]
                 for row, key in rows.items()}
        out[player] = {"own": mine, "level": level}
    return json.dumps(out)


def structured_data(code, text):
    app = {
        "@type": "SoftwareApplication", "@id": SITE + "#app", "name": "Saymix", "description": text["hero.what"],
        "url": URLS[code], "image": SITE + "og.png", "applicationCategory": "MultimediaApplication",
        "operatingSystem": "macOS, Windows", "softwareVersion": VERSION, "downloadUrl": ZIP, "isAccessibleForFree": True,
        "offers": {"@type": "Offer", "price": 0, "priceCurrency": "USD"},
        "license": "https://opensource.org/license/mit", "sameAs": REPO, "inLanguage": ["en", "es"],
        "featureList": [text["reorder.h"], text["ears.h"], text["trust.tools"], text["safe.i2t"], text["safe.i3t"]],
        "author": {"@type": "Person", "name": "Juan Ozuna", "url": "https://github.com/juandozuna"},
    }
    faq = {"@type": "FAQPage", "url": URLS[code] + "#faq", "inLanguage": code, "mainEntity": [
        {"@type": "Question", "name": text[f"faq.q{i}"], "acceptedAnswer": {"@type": "Answer", "text": text[f"faq.a{i}"]}}
        for i in range(17)]}
    return json.dumps({"@context": "https://schema.org", "@graph": [app, faq]}, ensure_ascii=False).replace("<", "\\u003c")


def build(code):
    text, other = D[code], "es" if code == "en" else "en"
    page = {"LANG": lang(code), "LANGCODE": code, "LOCALE": {"en": "en_US", "es": "es_ES"}[code], "SITE": SITE, "URL": URLS[code],
            "OTHERCODE": other, "OTHERURL": URLS[other], "OGALT": html.escape(text["meta.og_alt"]),
            "JSONLD": structured_data(code, text)}
    src = (H / "template.html").read_text(encoding="utf-8")
    for key, make in MACROS.items():
        src = src.replace(key, make())
    for key, value in page.items():
        src = src.replace("{{" + key + "}}", value)
    used = {k: v for k, v in text.items() if k.startswith(("demo.", "ears.")) or k in ("ui.copy", "ui.copied")}
    src = src.replace("__EARS__", ears()).replace("/*COMMON_JS*/", COMMON.replace("__DICT__", json.dumps(used, ensure_ascii=False)))
    src = re.sub(r'<(\w+)([^<>]*?\sdata-i="([\w.]+)"[^<>]*)></\1>', lambda m: f"<{m[1]}{m[2]}>{text[m[3]]}</{m[1]}>", src)

    def attributes(m):
        tag = m[0]
        for data, name in (("aria", "aria-label"), ("title", "title")):
            if key := re.search(rf'data-i-{data}="([^"]+)"', tag):
                tag = tag[:-1] + f' {name}="{text[key[1]]}">'
        return tag
    src = re.sub(r'<[a-zA-Z][^<>]*data-i-(?:aria|title)="[^"]+"[^<>]*>', attributes, src)
    src = src.replace("__TITLE__", text["meta.title"]).replace("__DESC__", html.escape(text["meta.desc"]))
    assert "{{" not in src, src[src.index("{{"):][:40]
    out = H.parent / "docs" / ("index.html" if code == "en" else f"{code}/index.html")
    out.parent.mkdir(exist_ok=True)
    out.write_text(src, encoding="utf-8")
    print(f"{out}: {len(src)} characters")


def build_sitemap():
    links = "".join(f'<xhtml:link rel="alternate" hreflang="{c}" href="{u}"/>' for c, u in [*URLS.items(), ("x-default", SITE)])
    today = datetime.date.today().isoformat()
    urls = "".join(f"<url><loc>{u}</loc><lastmod>{today}</lastmod>{links}</url>\n" for u in URLS.values())
    (H.parent / "docs" / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        f'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n{urls}</urlset>\n', encoding="utf-8")


def build_llms():
    text = D["en"]
    section = lambda prefix, n: "\n".join(f"- {text[f'{prefix}{i}']}" for i in range(n))
    faq = "\n\n".join(f"### {text[f'faq.q{i}']}\n{text[f'faq.a{i}']}" for i in range(17))
    (H.parent / "docs" / "llms.txt").write_text(f"""# Saymix

> {text['hero.what']}

- Website: {SITE} (Spanish: {URLS['es']})
- Code: {REPO}
- Download, version {VERSION}: {ZIP}
- Install guide: {REPO}/blob/main/scripts/bundle/INSTALL.md

## {text['reorder.h']}
{text['reorder.p']} {text['reorder.proof']} {text['reorder.proof_note']}

## {text['ears.h']}
{text['ears.p']} {text['ears.n1']} {text['ears.n2']} {text['ears.note']}

## Limits
{section('limits.l', 9)}

## Questions
{faq}
""", encoding="utf-8")


for language in URLS:
    build(language)
build_sitemap()
build_llms()
