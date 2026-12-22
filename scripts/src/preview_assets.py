"""Static CSS and JS of the `preview` page (offline, classic scripts, works over file://)."""

CSS = r"""
*{box-sizing:border-box}
html,body{margin:0;height:100%}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;font-size:14px;color:#1d1d1f;background:#f4f4f5}
#bar{position:fixed;top:0;left:0;right:0;height:44px;display:flex;gap:.2rem;align-items:center;padding:0 .25rem;background:#fff;border-bottom:1px solid #ddd;z-index:20;white-space:nowrap;overflow-x:auto}
#bar .pid{font-weight:700;margin-right:.1rem}
.badge{display:inline-block;padding:.12rem .32rem;border-radius:4px;color:#fff;font-weight:600;font-size:12px;text-decoration:none}
.badge.ok{background:#1a7f37}.badge.bad{background:#c00}.badge.warn{background:#b26a00}.badge.none{background:#888}.badge.neutral{background:#3b4a5a}
#bar button,#pdfbar button{border:1px solid #bbb;background:#fff;border-radius:4px;padding:.2rem .4rem;cursor:pointer;font-size:12.5px}
#bar button.on{background:#c00;color:#fff;border-color:#c00}
#bar a.lnk{color:#0b57d0;font-size:12.5px}
#main{position:fixed;top:44px;bottom:0;left:0;right:0;display:grid;grid-template-columns:240px 1fr 1fr}
body.navoff #main{grid-template-columns:0 1fr 1fr}
#nav{overflow:auto;background:#fafafa;border-right:1px solid #ddd;padding:.5rem .4rem;font-size:12.5px}
#nav h4{margin:.6rem .2rem .2rem;font-size:11.5px;text-transform:uppercase;color:#666}
#nav a{display:block;padding:.12rem .3rem;color:#1d1d1f;text-decoration:none;border-radius:3px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#nav a:hover{background:#e8eefc}
#left{overflow:auto;background:#fff;padding:0 1.6rem 40vh;position:relative}
#findbar{display:inline-flex;align-items:center;gap:.15rem;flex:none}
#q{font-size:12.5px;padding:.15rem .35rem;border:1px solid #bbb;border-radius:4px;min-width:9rem;width:9rem}
#q.nohit{background:#fff0f0;border-color:#c00}
#fcount{font-size:12.5px;color:#444;flex:none}
#fwhere{font-size:12.5px;color:#444;display:inline-block;max-width:7.5rem;overflow:hidden;text-overflow:ellipsis;vertical-align:middle;flex:none}
#fcount.muted{color:#888}
#ahol{position:absolute;left:0;top:0;right:0;pointer-events:none;z-index:5}
#ahol i{position:absolute;background:rgba(255,200,0,.35);outline:1px solid #f0a000}
#ahol i.cur{background:rgba(255,150,50,.45);outline:2px solid #e07000}
::highlight(find-all){background:#ffe08a}
::highlight(find-cur){background:#ff9632;color:#000}
#right{overflow:hidden;display:flex;flex-direction:column;border-left:1px solid #ccc;background:#525659}
#pdfbar{display:flex;gap:.4rem;align-items:center;padding:.25rem .5rem;background:#333;color:#eee;font-size:12.5px}
#pdfbar input{width:3.2rem}
#pdf{flex:1;overflow:auto;position:relative;padding-bottom:85vh}
.pg{position:relative;margin:8px auto;background:#fff;box-shadow:0 1px 4px rgba(0,0,0,.4)}
.pg canvas{display:block;width:100%;height:100%}
.pg .pno{position:absolute;right:4px;bottom:2px;font-size:10px;color:#999}
.hl{position:absolute;background:rgba(255,200,0,.35);outline:2px solid #f0a000;pointer-events:none;transition:opacity .6s}
.hl.cur{background:rgba(255,150,50,.45);outline:2px solid #e07000;transition:none}
.hl.all{background:rgba(255,224,138,.45);outline:1px solid #e0b000;transition:none}
#nopdf{color:#eee;padding:2rem}
article#jats{max-width:52rem;margin:0 auto;line-height:1.55;font-family:Georgia,"Times New Roman",serif;font-size:15.5px}
article#jats h1{font-size:1.6rem;line-height:1.25;margin:1.2rem 0 .6rem}
article#jats .meta{font-family:system-ui,sans-serif;font-size:12px;color:#666;margin-top:1rem}
.contribs{font-family:system-ui,sans-serif}.contrib .email{color:#666;font-size:.85em}
.aff,.date,.kwd,.permissions,.author-notes,.funding{font-size:13px;color:#444;font-family:system-ui,sans-serif}
.funding ul.awards{margin:.3rem 0 .5rem;padding-left:1.3rem}.funding .funding-statement{margin:.4rem 0}
.abstract{background:#f7f7f9;padding:.4rem 1rem;border-radius:4px;margin:1rem 0}
section h2,section h3,section h4,section h5,section h6{font-family:system-ui,sans-serif;line-height:1.3}
.label{font-weight:700}
.disp{display:flex;align-items:center;margin:.6rem 0;position:relative}
.disp .eq{flex:1;overflow-x:auto;text-align:center}.eqlabel{min-width:4rem;text-align:right;font-family:system-ui,sans-serif}
figure.fig{margin:1rem 0;padding:.5rem;border:1px solid #eee;border-radius:4px;position:relative}
figure.fig img{max-width:100%;height:auto;cursor:zoom-in;display:block;margin:.3rem auto}
figure.fig-group .panels{display:flex;flex-wrap:wrap;gap:.6rem;justify-content:center;align-items:flex-start}
figure.fig-group figure.subfig{flex:1 1 0;min-width:10rem;margin:0;padding:.3rem;border:0}
figure.subfig figcaption{font-size:.9em;text-align:center}
#lightbox{display:none;position:fixed;inset:0;background:rgba(0,0,0,.8);z-index:9999;cursor:zoom-out;align-items:center;justify-content:center}
#lightbox img{max-width:95vw;max-height:95vh;background:#fff}
img.inline-graphic{max-width:100%}
figcaption{font-size:13.5px;font-family:system-ui,sans-serif}
.table-wrap{margin:1rem 0;position:relative}.tcap{font-size:13.5px;font-family:system-ui,sans-serif;margin-bottom:.3rem}
.table-group .tpanels{display:flex;flex-wrap:wrap;gap:1rem;align-items:flex-start}.table-group .tpanels .table-wrap{margin:.3rem 0}
.tscroll{overflow-x:auto}.table-wrap table{border-collapse:collapse;font-size:13px;font-family:system-ui,sans-serif}
.table-wrap td,.table-wrap th{border:1px solid #ccc;padding:.2rem .45rem;vertical-align:top}
.ref-list ol.refs{padding-left:1.5rem;font-size:13.5px}.ref .label{display:none}
.fn{font-size:13px;color:#333;border-top:1px dotted #ccc;margin-top:.4rem}
a.xref{color:#0b57d0;text-decoration:none}
.sc{font-variant:small-caps}.missing-img{padding:1rem;border:2px dashed #c00;color:#c00}
.unknown{background:#fff6d6}code.tex-only{background:#fde;padding:0 .2rem}
#review{display:none;margin:.8rem 0;padding:.5rem .8rem;border:2px solid #c00;border-radius:6px;background:#fff5f5;font-family:system-ui,sans-serif;font-size:13px}
body.ov #review{display:block}
#review summary{cursor:pointer;font-weight:700;color:#c00}
#review li{margin:.2rem 0}#review li.info{color:#555}#review pre{white-space:pre-wrap;font-size:11.5px;margin:.1rem 0 .3rem;max-height:12rem;overflow:auto}
body.ov .flag{outline:2px solid #c00;outline-offset:2px;position:relative}
body.ov .flag::after{content:"!";position:absolute;top:-.6rem;right:-.6rem;background:#c00;color:#fff;font:700 10px system-ui;border-radius:50%;width:14px;height:14px;text-align:center;line-height:14px}
body.ov a.xref.flag{background:#ffe0e0}
.focus{animation:fl 1.6s}@keyframes fl{0%{background:#fff3b0}100%{background:transparent}}
"""

JS = r"""
(function(){
'use strict';
var D = window.PREVIEW_DATA, $ = function(s,r){return (r||document).querySelector(s);};
var left = $('#left'), pdfBox = $('#pdf');
var lockRight = 0;

/* ---------- top bar */
function badge(txt, cls, href, title){
  var a = document.createElement(href ? 'a' : 'span'); a.className = 'badge ' + cls; a.textContent = txt;
  if (href){ a.href = href; a.target = '_blank'; } if (title) a.title = title; return a;
}
var bar = $('#badges'), S = D.status;
if (S.fidelity.missing) bar.appendChild(badge('fidelity: not run','none'));
else { var f = S.fidelity, n = f.checks.length, bad = f.failed_checks.length;
  bar.appendChild(badge(bad ? 'fidelity ✘ ' + bad + ' failed' : 'fidelity ✔ ' + n + '/' + n, bad ? 'bad' : 'ok', f.href,
    f.checks.map(function(c){return (c.ok?'✔ ':'✘ ')+c.check+': '+c.detail;}).join('\n'))); }
if (S.schema.missing) bar.appendChild(badge('schema: not run','none'));
else bar.appendChild(badge(S.schema.valid ? 'schema valid' : 'schema ' + S.schema.errors + ' errors', S.schema.valid ? 'ok' : 'bad', S.schema.href));
if (S.pmc.missing) bar.appendChild(badge('PMC: not run','none'));
else { var p = S.pmc; bar.appendChild(badge('PMC ' + p.errors + ' errors · ' + p.accepted + ' accepted · ' + p.warnings + ' warnings',
  p.errors ? 'bad' : (p.warnings ? 'warn' : 'ok'), p.href, p.version ? 'checker ' + p.version : '')); }
var c = S.cost; bar.appendChild(badge(c.usd === null || c.usd === undefined ? 'cost: no calls' : 'cost $' + c.usd.toFixed(4), 'neutral', c.has_report ? c.href : null, c.error || ''));

/* ---------- review overlays */
var items = (D.review && D.review.items) || [], byId = {};
items.forEach(function(it){ if (it.id && it.severity === 'red') (byId[it.id] = byId[it.id] || []).push(it); });
Object.keys(byId).forEach(function(id){ var el = document.getElementById(id); if (!el) return;
  el.classList.add('flag'); el.title = byId[id].map(function(i){return i.title + (i.detail ? ': ' + i.detail : '');}).join('\n'); });
var ovBtn = $('#ovbtn'), red = items.filter(function(i){return i.severity==='red';}).length;
ovBtn.textContent = 'Review (' + red + ') off';
ovBtn.onclick = function(){ var on = document.body.classList.toggle('ov'); ovBtn.classList.toggle('on', on);
  ovBtn.textContent = 'Review (' + red + ') ' + (on ? 'on' : 'off'); };
var rv = $('#review'), ul = document.createElement('ul');
items.forEach(function(it){ var li = document.createElement('li'); li.className = it.severity;
  var t = document.createElement(it.id ? 'a' : 'b'); t.textContent = (it.severity==='red'?'● ':'○ ') + '[' + it.kind + '] ' + it.title;
  if (it.id){ t.href = '#'; t.onclick = function(e){ e.preventDefault(); go(it.id, true); }; }
  li.appendChild(t); if (it.detail){ var pre = document.createElement('pre'); pre.textContent = it.detail; li.appendChild(pre); } ul.appendChild(li); });
if (!items.length){ var li0 = document.createElement('li'); li0.textContent = 'nothing to review'; ul.appendChild(li0); }
rv.appendChild(ul);

/* ---------- left nav */
var nav = $('#nav');
function navGroup(title, list){ var h = document.createElement('h4'); h.textContent = title + ' (' + list.length + ')'; nav.appendChild(h);
  list.forEach(function(n){ var a = document.createElement('a'); a.href = '#' + n.id;
    a.style.paddingLeft = (0.3 + Math.max(0,(n.level||1)-1)*0.8) + 'rem';
    a.textContent = ((n.label ? n.label + ' ' : '') + (n.title || '')).trim() || n.id;
    a.title = a.textContent;
    a.onclick = function(e){ e.preventDefault(); go(n.id, true); }; nav.appendChild(a); }); }
navGroup('Sections', D.nav.filter(function(n){return n.kind==='sec';}));
navGroup('Figures', D.nav.filter(function(n){return n.kind==='fig';}));
navGroup('Tables', D.nav.filter(function(n){return n.kind==='table';}));
$('#navbtn').onclick = function(){ document.body.classList.toggle('navoff'); };

/* ---------- PDF. pdf.js 6 is ESM only and Chrome refuses module loads from file:// (opaque origin), so
   preview.py ships both modules as text (assets/vendor/pdfjs-lib.js, pdfjs-worker.js): the library is
   imported from a blob: URL, the worker started from a data: URL (a blob: module worker is refused there). */
var pages = [], scale = 1, pdfDoc = null, zoom = 1;
function b64ToBytes(b){ var s = atob(b), n = s.length, u = new Uint8Array(n); for (var i=0;i<n;i++) u[i] = s.charCodeAt(i); return u; }
function startPdf(lib){
  lib.GlobalWorkerOptions.workerPort = new Worker('data:text/javascript;charset=utf-8,' + encodeURIComponent(window.PDFJS_WORKER_SRC), {type: 'module'});
  lib.getDocument({data: b64ToBytes(window.PDF_B64), isEvalSupported: false, enableScripting: false, useSystemFonts: true}).promise.then(function(doc){
    pdfDoc = doc; $('#pcount').textContent = '/ ' + doc.numPages; var jobs = [];
    for (var i=1;i<=doc.numPages;i++) jobs.push(doc.getPage(i));
    return Promise.all(jobs);
  }).then(function(list){
    list.forEach(function(page, i){ var d = document.createElement('div'); d.className = 'pg'; d.dataset.n = i+1;
      var no = document.createElement('span'); no.className='pno'; no.textContent = i+1; d.appendChild(no);
      pdfBox.appendChild(d); pages.push({page: page, div: d, rendered: 0}); });
    layout(); window.__previewPdfReady = true;
    if (window.__onPreviewPdfReady) window.__onPreviewPdfReady();
  }).catch(function(e){ pdfBox.innerHTML = '<div id="nopdf">PDF could not be opened: ' + String(e).replace(/</g,'&lt;') + '</div>'; });
}
if (!window.PDF_B64){ pdfBox.innerHTML = '<div id="nopdf">no arXiv PDF in data/input/ for this paper</div>'; }
else if (!window.PDFJS_LIB_SRC || !window.PDFJS_WORKER_SRC){ pdfBox.innerHTML = '<div id="nopdf">PDF library missing (assets/vendor/pdfjs-*.js)</div>'; }
else {
  import(URL.createObjectURL(new Blob([window.PDFJS_LIB_SRC], {type: 'text/javascript'}))).then(function(mod){ startPdf(mod); }).catch(function(e){
    pdfBox.innerHTML = '<div id="nopdf">PDF library could not be loaded: ' + String(e).replace(/</g,'&lt;') + '</div>';
  });
}
function layout(){
  var w = (pdfBox.clientWidth - 24) * zoom;
  pages.forEach(function(p){ var v = p.page.getViewport({scale:1}); p.vw = v.width; p.vh = v.height;
    p.scale = w / v.width; p.div.style.width = w + 'px';
    p.div.style.height = (v.height * p.scale) + 'px'; p.rendered = 0; var c = p.div.querySelector('canvas'); if (c) c.remove(); });
  renderVisible();
  if (window.__onPreviewPdfLayout) window.__onPreviewPdfLayout();
}
function renderPage(p){
  if (p.rendered) return; p.rendered = 1;
  var dpr = window.devicePixelRatio || 1, v = p.page.getViewport({scale: p.scale * dpr});
  var cv = document.createElement('canvas'); cv.width = v.width; cv.height = v.height; p.div.insertBefore(cv, p.div.firstChild);
  p.page.render({canvasContext: cv.getContext('2d'), viewport: v});
}
function currentPage(){ var top = pdfBox.scrollTop, best = 0;
  for (var i=0;i<pages.length;i++){ if (pages[i].div.offsetTop - 12 <= top) best = i; else break; } return best; }
function renderVisible(){ if (!pages.length) return; var i = currentPage(), h = pdfBox.clientHeight, top = pdfBox.scrollTop;
  for (var k=Math.max(0,i-1); k<pages.length; k++){ if (pages[k].div.offsetTop > top + h + 200 && k > i+1) break; renderPage(pages[k]); }
  $('#pno').value = i+1; }
var rt = 0; pdfBox.addEventListener('scroll', function(){ clearTimeout(rt); rt = setTimeout(renderVisible, 60); });
window.addEventListener('resize', function(){ clearTimeout(rt); rt = setTimeout(layout, 200); });
$('#zin').onclick = function(){ zoom = Math.min(3, zoom*1.2); layout(); };
$('#zout').onclick = function(){ zoom = Math.max(0.4, zoom/1.2); layout(); };
$('#pno').onchange = function(){ var n = parseInt(this.value,10)-1; if (pages[n]){ lockRight = Date.now(); pdfBox.scrollTop = pages[n].div.offsetTop - 8; } };

function go(id, scrollHtml){
  var el = document.getElementById(id);
  if (scrollHtml && el){ left.scrollTop = el.getBoundingClientRect().top - left.getBoundingClientRect().top + left.scrollTop - 20;
    el.classList.remove('focus'); void el.offsetWidth; el.classList.add('focus'); }
}

/* ---------- search (article + PDF text) */
var PS = window.PreviewSearch, qBox = $('#q');
var fcount = $('#fcount'), fprev = $('#fprev'), fnext = $('#fnext'), fwhere = $('#fwhere');
var artCache = null, hits = [], cur = -1, searchT = 0, artHl = 0;
var ahol = document.createElement('div'); ahol.id = 'ahol'; left.appendChild(ahol);
var useHL = !!(window.CSS && CSS.highlights);
var hlAll = null, hlCur = null;
function skipMath(el){
  if (!el || el.nodeType !== 1) return false;
  var tn = (el.tagName || '').toLowerCase();
  if (tn === 'math' || tn === 'mjx-container' || tn === 'mjx-assistive-mml' || tn === 'script' || tn === 'style') return true;
  if (el.classList && (el.classList.contains('mjx-container') || el.classList.contains('MJX_Assistive_MathML') || el.classList.contains('mjx-assistive-mml'))) return true;
  return false;
}
function isHidden(el){
  if (!el || el.nodeType !== 1) return false;
  var st = window.getComputedStyle ? getComputedStyle(el) : null;
  if (st && (st.display === 'none' || st.visibility === 'hidden')) return true;
  var det = el.closest && el.closest('details');
  if (det && !det.open) return true;
  return false;
}
function blockText(el){
  var parts = [], nodes = [];
  function walk(n){
    if (n.nodeType === 3){ parts.push(n.data); nodes.push(n); return; }
    if (n.nodeType !== 1 || skipMath(n)) return;
    if (n !== el && isHidden(n)) return;
    for (var c = n.firstChild; c; c = c.nextSibling) walk(c);
  }
  walk(el);
  return {text: parts.join(''), nodes: nodes, parts: parts};
}
function articleIndex(){
  if (artCache) return artCache;
  var sel = '#jats p, #jats li, #jats h1, #jats h2, #jats h3, #jats h4, #jats h5, #jats h6, #jats figcaption, #jats td, #jats th, #jats dt, #jats dd, #jats .ref, #jats .award, #jats .funding-statement, #jats .article-title, #jats .kwd, #jats .aff, #jats .fn, #jats .tcap';
  var list = document.querySelectorAll(sel), blocks = [];
  for (var i = 0; i < list.length; i++){
    var el = list[i], nested = false;
    for (var j = 0; j < list.length; j++){ if (list[j] !== el && el.contains(list[j])){ nested = true; break; } }
    if (nested) continue;
    if (isHidden(el)) continue;
    var bt = blockText(el);
    if (!bt.text.trim()) continue;
    var ix = PS.indexBlock(bt.text);
    blocks.push({el: el, text: bt.text, nodes: bt.nodes, parts: bt.parts, ix: ix});
  }
  artCache = blocks;
  return blocks;
}
function dropArticleIndex(){ artCache = null; }
if (window.MutationObserver){
  var jats = document.getElementById('jats');
  if (jats) new MutationObserver(function(){ dropArticleIndex(); }).observe(jats, {childList: true, subtree: true, characterData: true});
}
function whereArticle(el){
  var sec = el.closest && el.closest('section, .abstract, .funding');
  var h = sec && sec.querySelector('h2, h3, h4, h5, h6, .sec-title, .article-title');
  var t = h ? h.textContent.replace(/\s+/g, ' ').trim() : '';
  if (t.length > 40) t = t.slice(0, 37) + '…';
  return t ? ('Article · ' + t) : 'Article';
}
function utf16Of(str, cp){
  var n = 0, i = 0, arr = Array.from(str);
  for (var k = 0; k < arr.length; k++){
    if (n >= cp) return i;
    i += arr[k].length; n += 1;
  }
  return i;
}
function rangesForHit(b, start, end){
  var rng = PS.hitSourceRange(b.ix, start, end);
  var from = rng[0], to = rng[1], pos = 0, out = [];
  for (var i = 0; i < b.nodes.length; i++){
    var n = b.nodes[i], cps = Array.from(n.data), nlen = cps.length;
    var a = Math.max(0, from - pos), z = Math.min(nlen, to - pos);
    if (z > a){
      var r = document.createRange();
      r.setStart(n, utf16Of(n.data, a)); r.setEnd(n, utf16Of(n.data, z));
      out.push(r);
    }
    pos += nlen;
  }
  return out;
}
function clearHol(){ ahol.innerHTML = ''; }
function clearPdfSearch(){
  var boxes = pdfBox.querySelectorAll('.hl.cur, .hl.all');
  for (var i = 0; i < boxes.length; i++) boxes[i].remove();
}
function dropHighlights(){
  if (useHL && CSS.highlights){
    CSS.highlights.delete('find-all');
    CSS.highlights.delete('find-cur');
  }
  hlAll = null; hlCur = null;
  clearHol();
  clearPdfSearch();
  artHl = 0;
}
function pdfAvailable(){
  var P = window.PDF_TEXT && window.PDF_TEXT.pages;
  if (!P || !P.length) return false;
  for (var i = 0; i < P.length; i++) if (P[i].t) return true;
  return false;
}
function setButtons(on){
  if (fprev) fprev.disabled = !on;
  if (fnext) fnext.disabled = !on;
}
function setWhere(text){
  if (!fwhere) return;
  var t = text || '';
  fwhere.textContent = t;
  if (t) fwhere.setAttribute('title', t);
  else fwhere.removeAttribute('title');
}
function hideBarBits(){
  if (fcount){ fcount.hidden = true; fcount.setAttribute('hidden', ''); fcount.textContent = '0 / 0';
    fcount.removeAttribute('data-i'); fcount.removeAttribute('data-n'); fcount.removeAttribute('data-kind');
    fcount.removeAttribute('data-page'); fcount.removeAttribute('data-hl'); fcount.removeAttribute('title');
    fcount.classList.remove('muted'); }
  if (fwhere){ fwhere.hidden = true; fwhere.setAttribute('hidden', ''); setWhere(''); }
  setButtons(false);
}
function showBarBits(){
  if (fcount){ fcount.hidden = false; fcount.removeAttribute('hidden'); }
  if (fwhere){ fwhere.hidden = false; fwhere.removeAttribute('hidden'); }
}
function addPdfBox(p, x0, y0, x1, y1, cls){
  if (!p || p.vw <= 0 || p.vh <= 0) return;
  var h = document.createElement('div'); h.className = 'hl ' + cls;
  h.style.left = (x0 / p.vw * 100) + '%';
  h.style.top = (y0 / p.vh * 100) + '%';
  h.style.width = ((x1 - x0) / p.vw * 100) + '%';
  h.style.height = ((y1 - y0) / p.vh * 100) + '%';
  p.div.appendChild(h);
}
function drawPdfHits(it){
  clearPdfSearch();
  if (!it || it.kind !== 'pdf' || !pages.length) return;
  var pno = it.page, p = pages[pno - 1]; if (!p) return;
  var wr = PS.wordsOf(it.pg, it.start, it.end), lo = wr.lo, hi = wr.hi, b = it.pg.b || [];
  var i, x0, y0, x1, y1, nbox = 0;
  for (i = 0; i < hits.length; i++){
    var o = hits[i];
    if (o.kind !== 'pdf' || o.page !== pno || i === cur) continue;
    var w2 = PS.wordsOf(o.pg, o.start, o.end), a = w2.lo, z = w2.hi, bb = o.pg.b || [];
    for (var j = a; j < z && nbox < 300; j++){
      x0 = bb[4*j]; y0 = bb[4*j+1]; x1 = bb[4*j+2]; y1 = bb[4*j+3];
      if (x0 === undefined) continue;
      addPdfBox(p, x0, y0, x1, y1, 'all'); nbox++;
    }
  }
  for (i = lo; i < hi; i++){
    x0 = b[4*i]; y0 = b[4*i+1]; x1 = b[4*i+2]; y1 = b[4*i+3];
    if (x0 === undefined) continue;
    addPdfBox(p, x0, y0, x1, y1, 'cur');
  }
  if (lo < hi && b[4*lo] !== undefined){
    lockRight = Date.now();
    pdfBox.scrollTop = p.div.offsetTop + Math.max(0, b[4*lo+1] * p.scale - 40);
    var pn = $('#pno'); if (pn) pn.value = pno;
  }
}
function scrollArticleTo(range){
  if (!range) return;
  var rects = range.getClientRects();
  if (!rects.length) return;
  var rc = rects[0], lr = left.getBoundingClientRect(), margin = 60;
  if (rc.top >= lr.top + margin && rc.bottom <= lr.bottom - margin) return;
  left.scrollTop = Math.max(0, rc.top - lr.top + left.scrollTop - 0.35 * left.clientHeight);
}
function paintArticleAll(){
  artHl = 0;
  if (useHL){
    hlAll = new Highlight(); hlCur = new Highlight(); hlCur.priority = 1;
    CSS.highlights.set('find-all', hlAll); CSS.highlights.set('find-cur', hlCur);
  }
  for (var i = 0; i < hits.length; i++){
    var it = hits[i];
    if (it.kind !== 'article') continue;
    it.ranges = rangesForHit(it.b, it.start, it.end);
    if (useHL){
      for (var k = 0; k < it.ranges.length; k++){ hlAll.add(it.ranges[k]); artHl++; }
    } else if (it.ranges.length) artHl++;
  }
}
function paintArticleFallback(it){
  clearHol();
  if (!it || it.kind !== 'article') return;
  var lr = left.getBoundingClientRect(), ranges = it.ranges || [];
  for (var i = 0; i < ranges.length; i++){
    var rects = ranges[i].getClientRects();
    for (var k = 0; k < rects.length; k++){
      var rc = rects[k], box = document.createElement('i');
      box.className = 'cur';
      box.style.left = (rc.left - lr.left + left.scrollLeft) + 'px';
      box.style.top = (rc.top - lr.top + left.scrollTop) + 'px';
      box.style.width = rc.width + 'px'; box.style.height = rc.height + 'px';
      ahol.appendChild(box);
    }
  }
}
function showCurrent(){
  if (cur < 0 || cur >= hits.length) return;
  var it = hits[cur], n = hits.length, na = 0, np = 0, i;
  for (i = 0; i < n; i++){ if (hits[i].kind === 'article') na++; else np++; }
  showBarBits();
  fcount.classList.remove('muted');
  fcount.textContent = PS.counterText(cur, n);
  fcount.setAttribute('data-i', String(cur + 1));
  fcount.setAttribute('data-n', String(n));
  fcount.setAttribute('data-kind', it.kind);
  fcount.setAttribute('data-page', it.kind === 'pdf' ? String(it.page) : '');
  fcount.setAttribute('data-hl', String(artHl));
  fcount.title = na + ' in article · ' + np + ' in PDF';
  if (it.kind === 'article') setWhere(whereArticle(it.b.el));
  else setWhere('PDF · p' + it.page);
  setButtons(true);
  if (useHL && hlCur){
    hlCur.clear();
    if (it.kind === 'article' && it.ranges){
      for (i = 0; i < it.ranges.length; i++) hlCur.add(it.ranges[i]);
    }
    clearHol();
  } else paintArticleFallback(it.kind === 'article' ? it : null);
  if (it.kind === 'pdf') drawPdfHits(it);
  else clearPdfSearch();
  if (it.kind === 'article' && it.ranges && it.ranges.length) scrollArticleTo(it.ranges[0]);
}
function idleState(){
  hits = []; cur = -1;
  dropHighlights();
  if (qBox) qBox.classList.remove('nohit');
  hideBarBits();
}
function runSearch(q, wantHit){
  if (!PS) return;
  q = q || '';
  var ql = PS.letters(q);
  idleState();
  if (!q) return;
  if (ql.length < 3){
    showBarBits();
    if (fwhere){ fwhere.hidden = true; fwhere.setAttribute('hidden', ''); }
    fcount.textContent = 'min 3'; fcount.classList.add('muted');
    setButtons(false);
    return;
  }
  var art = articleIndex(), aHits = [], pHits = [];
  for (var i = 0; i < art.length; i++){
    var found = PS.findBlock(art[i].ix, q);
    for (var k = 0; k < found.length; k++) aHits.push({kind: 'article', b: art[i], start: found[k].start, end: found[k].end});
  }
  var P = (window.PDF_TEXT && window.PDF_TEXT.pages) || [];
  for (var p = 0; p < P.length; p++){
    var ff = PS.find(P[p], q);
    for (var u = 0; u < ff.length; u++) pHits.push({kind: 'pdf', pg: P[p], start: ff[u].start, end: ff[u].end, page: p+1});
  }
  hits = PS.orderHits(aHits, pHits);
  if (!hits.length){
    showBarBits();
    if (fwhere){ fwhere.hidden = true; fwhere.setAttribute('hidden', ''); }
    fcount.textContent = '0 / 0';
    if (qBox) qBox.classList.add('nohit');
    fcount.title = pdfAvailable() ? '0 in article · 0 in PDF' : 'PDF text not available';
    setButtons(false);
    return;
  }
  var n = hits.length, w = wantHit | 0;
  if (w < 1) w = 1;
  if (w > n) w = n;
  cur = w - 1;
  paintArticleAll();
  showCurrent();
}
function stepFind(dir){
  if (!hits.length) return;
  cur = PS.navStep(cur, hits.length, dir);
  try { showCurrent(); } catch (e) {}
}
function flushSearch(wantHit){
  clearTimeout(searchT); searchT = 0;
  runSearch(qBox ? qBox.value : '', wantHit);
}
if (qBox){
  qBox.addEventListener('input', function(){ clearTimeout(searchT); var v = qBox.value; searchT = setTimeout(function(){ runSearch(v, 1); }, 150); });
  qBox.addEventListener('keydown', function(e){
    if (e.key === 'Enter'){
      e.preventDefault();
      if (searchT){ flushSearch(1); return; }
      if (hits.length) stepFind(e.shiftKey ? -1 : 1);
    } else if (e.key === 'ArrowDown'){ e.preventDefault(); if (searchT){ flushSearch(1); return; } if (hits.length) stepFind(1); }
    else if (e.key === 'ArrowUp'){ e.preventDefault(); if (searchT){ flushSearch(1); return; } if (hits.length) stepFind(-1); }
    else if (e.key === 'Escape'){
      if (!qBox.value && !hits.length) return;
      qBox.value = ''; idleState();
    }
  });
}
function bindNavBtn(el, dir){
  if (!el) return;
  el.addEventListener('mousedown', function(e){ e.preventDefault(); });
  el.addEventListener('click', function(){ if (searchT) flushSearch(1); if (hits.length) stepFind(dir); });
}
bindNavBtn(fprev, -1); bindNavBtn(fnext, 1);
window.__previewFindNav = stepFind;
window.__previewFindKey = function(key, shift){
  if (key === 'Enter') stepFind(shift ? -1 : 1);
  else if (key === 'Escape'){ if (qBox) qBox.value = ''; idleState(); }
};
window.__previewBarSize = function(){
  var b = document.getElementById('bar');
  if (!b) return {sw: 0, cw: 0};
  return {sw: b.scrollWidth, cw: b.clientWidth};
};
window.addEventListener('resize', function(){
  if (!useHL && hits.length && cur >= 0 && hits[cur].kind === 'article') paintArticleFallback(hits[cur]);
});
window.__onPreviewPdfReady = function(){ if (hits.length && cur >= 0) showCurrent(); };
window.__onPreviewPdfLayout = function(){ if (hits.length && cur >= 0 && hits[cur].kind === 'pdf') drawPdfHits(hits[cur]); };
function bootSearch(){
  var parsed = PS.parseHash(location.hash);
  if (!parsed.q) return;
  function goBoot(){ if (qBox){ qBox.value = parsed.q; runSearch(parsed.q, parsed.hit); } }
  if (!window.PDF_B64 || window.__previewPdfReady || document.getElementById('nopdf')) goBoot();
  else {
    var ntry = 0, t = setInterval(function(){
      ntry++;
      if (window.__previewPdfReady || document.getElementById('nopdf') || ntry > 400){ clearInterval(t); goBoot(); }
    }, 50);
  }
}
function afterMath(fn){
  var M = window.MathJax, p = M && M.startup && M.startup.promise;
  if (p && p.then) p.then(fn); else fn();
}
afterMath(bootSearch);
})();
(function(){ var lb = document.createElement('div'); lb.id = 'lightbox'; var im = document.createElement('img'); lb.appendChild(im); document.body.appendChild(lb);
document.addEventListener('click', function(e){ var t = e.target; if (t.tagName === 'IMG' && t.closest && t.closest('figure.fig')) { im.src = t.src; lb.style.display = 'flex'; } });
lb.addEventListener('click', function(){ lb.style.display = 'none'; });
document.addEventListener('keydown', function(e){ if (e.key === 'Escape') lb.style.display = 'none'; }); })();
"""

SEARCH_CORE_JS = r"""
var PreviewSearch = (function(){
'use strict';
function letters(s){
  s = String(s || '').normalize('NFKD');
  s = s.replace(/\p{M}/gu, '');
  s = s.toLowerCase();
  return Array.from(s).filter(function(ch){ return /[\p{L}\p{N}]/u.test(ch); }).join('');
}
function indexBlock(text){
  text = String(text || '');
  if (/<math[\s>]/i.test(text) || /<mml:/i.test(text)) return {t:'', s:[], src:[]};
  var cps = Array.from(text), pieces = [], i;
  for (i = 0; i < cps.length; i++){
    var nfkd = cps[i].normalize('NFKD').replace(/\p{M}/gu, '');
    pieces.push({i: i, piece: nfkd});
  }
  var concat = pieces.map(function(p){ return p.piece; }).join('');
  var lowered = concat.toLowerCase();
  var oneToOne = lowered.length === concat.length;
  var t = [], s = [], src = [], pos = 0, prevLN = false, atBegin = true;
  for (i = 0; i < pieces.length; i++){
    var n = pieces[i].piece.length;
    var low = oneToOne ? lowered.slice(pos, pos + n) : pieces[i].piece.toLowerCase();
    pos += n;
    var kept = Array.from(low).filter(function(ch){ return /[\p{L}\p{N}]/u.test(ch); });
    if (kept.length){
      if (atBegin || !prevLN) s.push(t.length);
      for (var j = 0; j < kept.length; j++){ t.push(kept[j]); src.push(pieces[i].i); }
      prevLN = true; atBegin = false;
    } else prevLN = false;
  }
  return {t: t.join(''), s: s, src: src};
}
function find(page, q){
  q = letters(q);
  if (q.length < 3) return [];
  var t = (page && page.t) || '', starts = (page && page.s) || [], out = [], from = 0, idx;
  var set = Object.create(null);
  for (var i = 0; i < starts.length; i++) set[starts[i]] = 1;
  while ((idx = t.indexOf(q, from)) !== -1){
    if (set[idx]) out.push({start: idx, end: idx + q.length});
    from = idx + 1;
  }
  return out;
}
function findBlock(indexed, q){ return find(indexed, q); }
function wordsOf(page, start, end){
  var e = (page && page.e) || [], a = 0, b = -1, i;
  for (i = 0; i < e.length; i++){
    var w0 = i ? e[i-1] : 0, w1 = e[i];
    if (w1 > start && w0 < end){ if (b < 0) a = i; b = i + 1; }
  }
  return {lo: a, hi: b < 0 ? a : b};
}
function hitSourceRange(indexed, start, end){
  var src = (indexed && indexed.src) || [];
  if (start >= end || !src.length || start >= src.length) return [0, 0];
  var last = src[Math.min(end, src.length) - 1];
  return [src[start], last + 1];
}
function navStep(cur, n, dir){
  n = n | 0; dir = dir | 0; cur = cur | 0;
  if (n === 0) return -1;
  if (cur < 0) return dir > 0 ? 0 : n - 1;
  var x = (cur + dir) % n;
  return x < 0 ? x + n : x;
}
function counterText(cur, n){
  n = n | 0; cur = cur | 0;
  if (n === 0) return '0 / 0';
  return (cur + 1) + ' / ' + n;
}
function parseHash(hash){
  hash = String(hash || '').replace(/^#/, '');
  var q = '', hit = 0, seenQ = false, seenH = false;
  if (!hash) return {q: q, hit: hit};
  var parts = hash.split('&');
  for (var i = 0; i < parts.length; i++){
    var eq = parts[i].indexOf('='), k, v;
    if (eq < 0){ k = parts[i]; v = ''; }
    else { k = parts[i].slice(0, eq); v = parts[i].slice(eq + 1); }
    try { k = decodeURIComponent(k.replace(/\+/g, ' ')); } catch (e1) {}
    try { v = decodeURIComponent(v.replace(/\+/g, ' ')); } catch (e2) {}
    if (k === 'q' && !seenQ){ q = v; seenQ = true; }
    else if (k === 'hit' && !seenH){
      var num = parseInt(v, 10);
      hit = (num !== num) ? 0 : num;
      seenH = true;
    }
  }
  return {q: q, hit: hit};
}
function orderHits(aHits, pHits){
  var a = (aHits || []).slice();
  var p = (pHits || []).slice();
  p.sort(function(x, y){
    var px = (x.page != null ? x.page : x.pno) || 0;
    var py = (y.page != null ? y.page : y.pno) || 0;
    if (px !== py) return px - py;
    return (x.start || 0) - (y.start || 0);
  });
  return a.concat(p);
}
return {letters: letters, find: find, findBlock: findBlock, wordsOf: wordsOf,
        indexBlock: indexBlock, hitSourceRange: hitSourceRange, MIN: 3,
        navStep: navStep, counterText: counterText, parseHash: parseHash, orderHits: orderHits};
})();
"""
