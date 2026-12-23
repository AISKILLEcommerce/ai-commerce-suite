'use strict'
const shop=document.body.dataset.mode==='shop', $=id=>document.getElementById(id)
const target='9000000000000000120'
document.querySelector('main').innerHTML=`
<header><strong>豆奶　/　Studio</strong><span>Lokale Simulation · Keine Übertragung</span></header>
<h1>${shop?'Produktvideo · 橱窗号':'Video ohne Link · 白号'}</h1>
<section><div class="line"><b>01　Video hochladen</b><button id="load">Testvideo auswählen</button></div><output id="media">Keine Datei ausgewählt</output></section>
<article><div><section><h2>02　Einzelheiten</h2>
<label>Beschreibung<textarea id="text" rows="3">Jetzt Details entdecken. #Wohnideen</textarea></label>
<label>Cover　<select id="cover"><option>Erstes Bild</option><option>Vorschaubild 2</option></select></label>
${shop?'<hr><h2>Link hinzufügen</h2><div class="highlight">PB180-WHITE · '+target+' · 79,00 €</div><label>Quelle　<select id="source"><option>Mein Shop</option><option>Produkte im Schaufenster</option></select></label><button id="link" disabled>Hinzufügen</button><output id="attached"></output>':''}</section>
<section><h2>03　Überprüfungen</h2>
<label><input type="checkbox" id="quick" checked> Kurze Inhaltsprüfung</label>
<button id="check">Prüfung simulieren</button><output id="checked">Noch nicht geprüft</output><small>Keine finale Freigabe. Produktqualität separat prüfen.</small></section></div>
<aside><h2>Einstellungen</h2>
<label><input id="hd" type="checkbox" checked> Uploads von hoher Qualität</label>
<label><input id="comments" type="checkbox" checked> Kommentare</label>
<label><input id="ai" type="checkbox" checked> KI-generierter Inhalt</label>
<label><input id="ad" type="checkbox" checked> Beitragsinhalt offenlegen</label>
<small>Dieses Beispiel enthält Werbung und realistische KI-Inhalte, auch ohne Produktlink.</small>
<h2>Wann veröffentlichen</h2>
<label><select id="method"><option>Zeitplan</option><option>Jetzt</option><option>Entwurf speichern</option></select></label>
<label>Europe/Berlin　<select id="slot"><option>09:40</option><option>13:40</option><option>18:40</option></select></label>
<p class="muted">14.12.2026 · Historisches Beispiel</p>
<button class="primary" id="send">Nur lokal simulieren</button>
<output id="result"></output></aside></article>
<dialog id="modal"></dialog>`
let uploaded=false,attached=false,passed=false,done=false
function reset(){passed=false;$('checked').textContent='Noch nicht geprüft'}
document.querySelector('main').addEventListener('input',e=>{if(!e.target.closest('dialog'))reset()})
$('load').onclick=()=>{
  reset();uploaded=false;attached=false;$('media').textContent='Hochgeladen · Verarbeitung läuft'
  if(shop){$('attached').textContent='';$('link').disabled=true}
  setTimeout(()=>{uploaded=true;$('media').textContent='Hochgeladen · Verarbeitung abgeschlossen';if(shop)$('link').disabled=false},350)
}
$('check').onclick=()=>{
  passed=uploaded&&$('quick').checked
  $('checked').textContent=passed?'Keine Probleme gefunden.':'Prüfung nicht bestätigt'
}
const modal=$('modal')
if(shop){
 $('source').onchange=()=>{attached=false;$('attached').textContent='';reset()}
 $('link').onclick=()=>{
    attached=false;reset();$('attached').textContent=''
    modal.innerHTML='<h2>Link hinzufügen</h2><label>Link-Typ　<select><option>Produkte</option></select></label><footer><button id="back">Abbrechen</button><button id="next" class="primary">Weiter</button></footer>'
    modal.showModal();$('back').onclick=()=>modal.close();$('next').onclick=()=>catalog(1)
 }
}
function catalog(page){
 const src=$('source').value
 modal.innerHTML=`<h2>Produktlinks hinzufügen</h2>
 <div class="line"><div><button id="mine">Mein Shop</button> <button id="shelf">Produkte im Schaufenster</button></div>
 <input id="query" placeholder="Produkte suchen"></div>
 <p class="highlight">Auftrag · ${src} · PB180-WHITE · ${target}</p>
 <small>Suche nach Namen. ID-Suche auf der Plattform ungeprüft.</small>
 <table><thead><tr><th></th><th>Produktname</th><th>Produktnummer</th><th>Preis</th><th>Bestand</th><th>Status</th></tr></thead><tbody id="rows"></tbody></table>
 <button id="one">1</button> <button id="two">2</button>　Seite ${page} / 2
 <output id="hint"></output><footer><button id="back">Abbrechen</button><button id="next" class="primary" disabled>Weiter</button></footer>`
 const items=[['9000000000000000121','Olivenbaum · Korb'],[target,'Strelitzie · Weiß']]
 let selected=''
 function draw(){
  const row=items[page-1];selected='';$('next').disabled=true
  $('rows').innerHTML=row[1].toLowerCase().includes($('query').value.toLowerCase())?`<tr><td><input id="pick" type="radio"></td><td>${row[1]}</td><td>${row[0]}</td><td>79,00 €</td><td>24</td><td>Aktiv</td></tr>`:''
  if($('pick'))$('pick').onchange=()=>{
    const valid=row[0]===target&&active===src
    $('hint').textContent=valid?'SKU und ID stimmen überein':'Falsche ID oder Quelle'
    selected=valid?row[0]:'';$('next').disabled=!valid
  }
 }
 let active='Mein Shop'
 function choose(idx){
    active=$('source').options[idx].value
    $('mine').className=idx?'':'primary';$('shelf').className=idx?'primary':'';draw()
 }
 $('mine').onclick=()=>choose(0);$('shelf').onclick=()=>choose(1)
 $('one').onclick=()=>{catalog(1);$(active==='Mein Shop'?'mine':'shelf').click()}
 $('two').onclick=()=>{catalog(2);$(active==='Mein Shop'?'mine':'shelf').click()}
 $('back').onclick=()=>modal.close();$('query').oninput=draw
 $('next').onclick=()=>{
    if(selected!==target||active!==src)return
    modal.innerHTML=`<h2>Nur Simulation · Bestätigung nicht verifiziert</h2><p>${src} · PB180-WHITE · ${target} · 79,00 €</p><button id="confirm" class="primary">Testlink bestätigen</button>`
    $('confirm').onclick=()=>{attached=true;$('attached').textContent='Simulation · '+target;modal.close();reset()}
 }
 choose(0)
}
$('send').onclick=()=>{
 if(done)return
 const ok=uploaded&&(!shop||attached)&&$('ai').checked&&$('ad').checked&&passed&&$('quick').checked&&$('text').value.trim()
 if(!ok){$('result').textContent='Angehalten · Nachweise fehlen';return}
 const method=$('method').selectedIndex
 $('result').textContent=['Geplant · '+$('slot').value+' Berlin · Nicht veröffentlicht','In Prüfung','Entwurf gespeichert'][method]
 done=true;document.querySelectorAll('input,textarea,select,button').forEach(x=>x.disabled=true)
}
