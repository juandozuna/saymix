"""Builds docs/index.html from content.json (all text, English and Spanish) and template.html.

Run: python3 site/build.py
"""
import json
import pathlib
import re

H = pathlib.Path(__file__).parent
C = json.loads((H / "content.json").read_text(encoding="utf-8"))

def flat(d, p=""):
    o = {}
    for k, v in d.items():
        if isinstance(v, dict): o.update(flat(v, p + k + "."))
        else: o[p + k] = v
    return o
D = {l: flat(C[l]) for l in C}
EN = D["en"]
assert set(D["en"]) == set(D["es"]), set(D["en"]) ^ set(D["es"])

SITE = "https://juandozuna.github.io/x32-mcp/"
REPO = "https://github.com/juandozuna/x32-mcp"
ZIP = "https://github.com/juandozuna/x32-mcp/releases/latest/download/x32-mcp.zip"
JSON_CFG = '{\n  "mcpServers": {\n    "x32": {\n      "command": "x32-mcp",\n      "env": { "X32_HOST": "192.168.1.50" }\n    }\n  }\n}'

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

def lang():
    return ('<div class="lang" role="group" data-i-aria="ui.lang">'
            '<button type="button" data-lang="en" lang="en" aria-pressed="true" data-i-aria="ui.lang_en" data-i-title="ui.lang_en">EN</button>'
            '<button type="button" data-lang="es" lang="es" aria-pressed="false" data-i-aria="ui.lang_es" data-i-title="ui.lang_es">ES</button></div>')

def lis(prefix, n, cls=""):
    c = f' class="{cls}"' if cls else ""
    return "\n".join(f'<li{c}><span data-i="{prefix}{i}"></span></li>' for i in range(n))

MACROS = {
 "{{FAQ}}": lambda: details("faq", 12, "qa"),
 "{{HELP}}": lambda: details("help", 4, "qa"),
 "{{PROMPTS}}": lambda: prompts("prompt"),
 "{{LIMITS}}": lambda: lis("limits.l", 9),
 "{{TRAVELS}}": lambda: lis("reorder.t", 6),
 "{{JSON}}": lambda: code("cfg", JSON_CFG),
 "{{REMOVE_MAC}}": lambda: code("rm", "~/.local/bin/x32-mcp setup --remove\nuv tool uninstall x32-mcp"),
 "{{REMOVE_WIN}}": lambda: code("rw", '& "$env:USERPROFILE\\.local\\bin\\x32-mcp.exe" setup --remove\nuv tool uninstall x32-mcp'),
 "{{WINCMD}}": lambda: code("wc", "powershell -ExecutionPolicy Bypass -File install-windows.ps1"),
 "{{DEVCMD}}": lambda: code("dv", "uv tool install git+https://github.com/juandozuna/x32-mcp"),
 "{{SITE}}": lambda: SITE,
 "{{MACCMD}}": lambda: code("mc", "bash "),
 "{{HELLO}}": lambda: f'<div class="code"><pre id="hi" tabindex="0"><code data-i="install.s5p"></code></pre>{copybtn("hi")}</div>',
 "{{LANG}}": lang,
 "{{ZIP}}": lambda: ZIP, "{{REPO}}": lambda: REPO,
 "{{ENV}}": lambda: '<dl class="env"><dt><code>X32_HOST</code></dt><dd data-i="install.env_host"></dd><dt><code>X32_PORT</code></dt><dd data-i="install.env_port"></dd><dt><code>X32_DATA_DIR</code></dt><dd data-i="install.env_dir"></dd><dt><code>X32_ALLOW_DESTRUCTIVE</code></dt><dd data-i="install.env_destr"></dd></dl>',
 "{{LIVE}}": lambda: '<div id="live" class="sr" role="status" aria-live="polite"></div>',
}

COMMON = r"""
const D=__DICT__;
let LANG='en';
const $=(s,r=document)=>r.querySelector(s), $$=(s,r=document)=>[...r.querySelectorAll(s)];
const RM=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
function pickLang(){try{const s=localStorage.getItem('x32lang');if(s==='en'||s==='es')return s}catch(e){}
 const l=((navigator.languages&&navigator.languages[0])||navigator.language||'en').toLowerCase();return l.startsWith('es')?'es':'en'}
function t(k,o){let s=(D[LANG]&&D[LANG][k])??D.en[k]??k;if(o)for(const x in o)s=s.replace('{'+x+'}',o[x]);return s}
function applyLang(){
 document.documentElement.lang=LANG;
 $$('[data-i]').forEach(e=>{e.innerHTML=t(e.dataset.i)});
 $$('[data-i-aria]').forEach(e=>e.setAttribute('aria-label',t(e.dataset.iAria)));
 $$('[data-i-title]').forEach(e=>e.setAttribute('title',t(e.dataset.iTitle)));
 document.title=t('meta.title');
 const m=$('meta[name=description]');if(m)m.content=t('meta.desc');
 $$('[data-lang]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.lang===LANG)));
 document.dispatchEvent(new CustomEvent('langchange'));
}
function setLang(l){LANG=l;try{localStorage.setItem('x32lang',l)}catch(e){}applyLang()}
function say(msg){const l=$('#live');if(l){l.textContent='';setTimeout(()=>l.textContent=msg,30)}}
function copyText(txt){
 if(navigator.clipboard&&window.isSecureContext)return navigator.clipboard.writeText(txt);
 return new Promise((res,rej)=>{const a=document.createElement('textarea');a.value=txt;a.setAttribute('readonly','');a.style.cssText='position:fixed;top:0;left:0;opacity:0';document.body.appendChild(a);a.select();let ok=false;try{ok=document.execCommand('copy')}catch(e){}a.remove();ok?res():rej()})}
document.addEventListener('click',e=>{
 const lb=e.target.closest('[data-lang]');if(lb){setLang(lb.dataset.lang);return}
 const cb=e.target.closest('[data-copy]');if(cb){
  const el=document.getElementById(cb.dataset.copy);const txt=el.textContent;
  const lab=$('[data-i]',cb);
  copyText(txt).then(()=>{cb.classList.add('done');lab.dataset.i='ui.copied';lab.textContent=t('ui.copied');say(t('ui.copied'));
   setTimeout(()=>{cb.classList.remove('done');lab.dataset.i='ui.copy';lab.textContent=t('ui.copy')},1600)}).catch(()=>{const r=document.createRange();r.selectNodeContents(el);const s=getSelection();s.removeAllRanges();s.addRange(r)});
 }});
LANG=pickLang();
"""

def build():
    src = (H / "template.html").read_text()
    for k, f in MACROS.items():
        src = src.replace(k, f())
    src = src.replace("/*COMMON_JS*/", COMMON.replace("__DICT__", json.dumps(D, ensure_ascii=False)))
    def fill(m):
        k = m.group(3)
        if k not in EN: raise KeyError(k)
        return f'<{m.group(1)}{m.group(2)}>{EN[k]}</{m.group(1)}>'
    src = re.sub(r'<(\w+)([^<>]*?\sdata-i="([\w.]+)"[^<>]*)></\1>', fill, src)
    def attrs(m):
        tag = m.group(0); add = ""
        for a, h in (("aria", "aria-label"), ("title", "title")):
            mm = re.search(rf'data-i-{a}="([^"]+)"', tag)
            if mm: add += f' {h}="{EN[mm.group(1)]}"'
        return tag[:-1] + add + ">"
    src = re.sub(r'<[a-zA-Z][^<>]*data-i-(?:aria|title)="[^"]+"[^<>]*>', attrs, src)
    src = src.replace("__TITLE__", EN["meta.title"]).replace("__DESC__", EN["meta.desc"])
    out = H.parent / "docs" / "index.html"
    out.write_text(src)
    print(f"{out}: {len(src)} characters")

build()
