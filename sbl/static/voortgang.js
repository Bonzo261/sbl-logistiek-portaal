/* Voortgangstellers (gemeld / opgehaald / aangekomen) met een venster dat laat zien welke stembureaus al geteld zijn. */
var SBLVoortgang = (function () {
  var NAMEN = [['gemeld', 'Gemeld'], ['opgehaald', 'Opgehaald'], ['aangekomen', 'Aangekomen op centrale locatie']];
  var laatste = null, open = null;
  function esc(t) { var d = document.createElement('div'); d.textContent = t == null ? '' : t; return d.innerHTML; }
  function stijl() {
    if (document.getElementById('vg-stijl')) return;
    var s = document.createElement('style'); s.id = 'vg-stijl';
    s.textContent =
      '.vg{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center;justify-content:center;padding:.4rem 1rem}' +
      '.vg button{font:inherit;font-size:.85rem;cursor:pointer;color:inherit;background:transparent;border:1px solid rgba(128,128,128,.45);' +
      'border-radius:999px;padding:.25rem .8rem;display:inline-flex;gap:.45rem;align-items:baseline;opacity:.85;position:relative;overflow:hidden}' +
      '.vg button:hover{opacity:1;border-color:#ff7a1a}.vg b{font-weight:700}' +
      '.vg button i{position:absolute;left:0;bottom:0;height:2px;background:#ff7a1a}' +
      '#vg-pop{position:fixed;inset:0;background:rgba(0,0,0,.55);display:none;align-items:center;justify-content:center;z-index:50;padding:1rem}' +
      '#vg-pop .vg-kaart{background:#fff;color:#111827;border-radius:14px;max-width:760px;width:100%;max-height:85vh;overflow:auto;padding:1rem 1.2rem;box-shadow:0 10px 40px rgba(0,0,0,.4)}' +
      '#vg-pop h3{margin:0 0 .6rem;color:#0b2a5b}#vg-pop h4{margin:.8rem 0 .3rem;font-size:.95rem}' +
      '#vg-pop .vg-lijst{display:flex;flex-wrap:wrap;gap:.35rem}' +
      '#vg-pop .vg-lijst span{border-radius:8px;padding:.15rem .55rem;font-size:.9rem;background:#dcfce7;color:#14532d}' +
      '#vg-pop .vg-nog span{background:#fee2e2;color:#7f1d1d}' +
      '#vg-pop .vg-sluit{float:right;font:inherit;border:0;background:#e5e7eb;border-radius:8px;padding:.2rem .7rem;cursor:pointer}';
    document.head.appendChild(s);
    var p = document.createElement('div'); p.id = 'vg-pop';
    p.onclick = function (e) { if (e.target === p) sluit(); };
    document.body.appendChild(p);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') sluit(); });
  }
  function chips(lijst) { return lijst.map(function (s) { return '<span>' + esc(s.nr) + (s.naam ? ' ' + esc(s.naam) : '') + '</span>'; }).join('') || '<em>geen</em>'; }
  function toon(sleutel) {
    open = sleutel; stijl();
    var v = laatste, l = v.lijsten[sleutel], naam = NAMEN.filter(function (n) { return n[0] === sleutel; })[0][1];
    var p = document.getElementById('vg-pop');
    p.innerHTML = '<div class="vg-kaart"><button class="vg-sluit" type="button" onclick="SBLVoortgang.sluit()">Sluiten</button>' +
      '<h3>' + esc(naam) + ': ' + v[sleutel] + ' van ' + v.totaal + '</h3>' +
      '<h4>Al geteld (' + l.gedaan.length + ')</h4><div class="vg-lijst">' + chips(l.gedaan) + '</div>' +
      '<h4>Nog niet (' + l.nog.length + ')</h4><div class="vg-lijst vg-nog">' + chips(l.nog) + '</div></div>';
    p.style.display = 'flex';
  }
  function sluit() { open = null; var p = document.getElementById('vg-pop'); if (p) p.style.display = 'none'; }
  function render(el, v) {
    stijl(); laatste = v;
    el.className = 'vg';
    el.innerHTML = NAMEN.filter(function (n) { return v[n[0]] !== null && v[n[0]] !== undefined; }).map(function (n) {
      var pct = v.totaal ? Math.round(100 * v[n[0]] / v.totaal) : 0;
      return '<button type="button" data-v="' + n[0] + '" title="Toon welke stembureaus">' + n[1] + ' <b>' + v[n[0]] + ' / ' + v.totaal + '</b><i style="width:' + pct + '%"></i></button>';
    }).join('');
    Array.prototype.forEach.call(el.querySelectorAll('button'), function (b) { b.onclick = function () { toon(b.getAttribute('data-v')); }; });
    if (open && document.getElementById('vg-pop').style.display === 'flex') toon(open);  // venster blijft actueel
  }
  return { render: render, sluit: sluit };
})();
