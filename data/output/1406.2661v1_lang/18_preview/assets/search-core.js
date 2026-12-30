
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
