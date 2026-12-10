/* Trusted controls only. No provider credentials, remote embeds, or model code. */
(() => {
  'use strict';
  const root = el('section', 'section-card'); root.id = 'information-provider-settings';
  root.innerHTML = '<h3>Information providers</h3><p class="note">Web-enabled turns include public weather forecasts, daily currency references and image discovery. Add your own provider for market quotes, football, business search, product discovery or calculated routes.</p><label>Optional provider<select id="information-provider"><option value="finnhub">Finnhub markets</option><option value="football">football-data.org</option><option value="brave">Brave Search</option><option value="openrouteservice">HeiGIT openrouteservice routes</option></select></label><div class="section-row"><button id="information-provider-connect">Connect securely</button><button id="information-provider-disconnect">Disconnect</button><button id="information-provider-status">Stored status</button><button id="information-provider-check">Check provider now</button><button id="information-provider-docs">Provider setup docs</button></div><p class="caption">Each connected-provider lookup shows a native review of the request and may use your separately billed provider allowance. No polling or automatic retries. Opening settings makes no provider request. Keys are entered only in the native secure field.</p><p id="information-provider-result" class="note" role="status"></p>';
  $('connections-dialog').querySelector('.settings-form').insertBefore(root, $('connections-close'));
  const docs = {finnhub:'https://finnhub.io/docs/api/quote', football:'https://docs.football-data.org/general/v4/competition.html', brave:'https://api-dashboard.search.brave.com/documentation/services/place-search', openrouteservice:'https://playground.heigit.org/'};
  let owner = null, generation = 0, pending = false;
  const selected = () => $('information-provider').value;
  const isCurrent = (saved, provider) => saved === generation && state.connected && selected() === provider;
  const productViews = new Map();
  const productStyle = el('style');
  productStyle.textContent='.product-controls{display:flex;gap:10px;align-items:end;flex-wrap:wrap;margin:14px 0}.product-controls label{display:flex;flex-direction:column;gap:4px;max-width:210px}.product-controls input,.product-controls select{max-width:100%}.product-compare-choice{display:flex;gap:7px;align-items:center;margin:8px 0}.product-cards>article[hidden]{display:none}.data-presentation>.data-view-chart>.rich-card,.data-presentation>.data-view-table>.rich-card{margin:10px 0;border:0;padding:0}';
  document.head.append(productStyle);
  function paint() {
    for (const id of ['information-provider','information-provider-connect','information-provider-disconnect','information-provider-status','information-provider-check','information-provider-docs']) $(id).disabled = !state.connected || localBusy || pending;
  }
  async function run(method, format) {
    if (pending) return;
    const saved = generation, provider = selected(); pending = true; paint();
    try {
      const result = await readAction(() => method(provider));
      if (result && isCurrent(saved, provider)) $('information-provider-result').textContent = format(result, provider);
    } finally { pending = false; paint(); }
  }
  $('information-provider-connect').onclick = () => run(provider => api().info_provider_connect(provider), result => result.note || 'Provider connected.');
  $('information-provider-disconnect').onclick = () => run(provider => api().info_provider_disconnect(provider), () => 'Provider disconnected.');
  $('information-provider-status').onclick = () => run(() => api().info_provider_status(), (result, provider) => {
    const row = (result.providers || []).find(value => value.provider === provider);
    if (!row) return 'Provider status unavailable.';
    return [row.connected ? 'Credential stored; live availability is checked only when requested.' : row.problem || 'Not connected.', row.scope,
      row.last_check ? row.last_check.note + '\nLast check: ' + new Date(row.last_check.checked_at).toLocaleString() : 'No provider check in this app session.', result.note].join('\n\n');
  });
  $('information-provider-check').onclick = () => run(provider => api().info_provider_check(provider), result => result.note + (result.checked_at ? '\nChecked ' + new Date(result.checked_at).toLocaleString() : ''));
  $('information-provider-docs').onclick = () => action(() => api().open_link(docs[selected()]));
  $('information-provider').onchange = () => { $('information-provider-result').textContent = ''; };
  document.addEventListener('april:state', () => {
    const next = state.connected ? capabilities().account_scope || state.email : null;
    if (next !== owner) { owner = next; generation++; productViews.clear(); $('information-provider-result').textContent = ''; }
    paint();
  });

  function decorateProducts(section, message, index) {
    const query=section.querySelector('.product-query'),currency=section.querySelector('.product-currency'),budget=section.querySelector('.product-budget'),sort=section.querySelector('.product-sort'),reset=section.querySelector('.product-reset'),note=section.querySelector('.product-filter-note');
    const cards=[...section.querySelectorAll('.product-cards>article')],container=section.querySelector('.product-cards'),comparison=section.querySelector('.product-comparison');
    if(!query||!currency||!budget||!sort||!cards.length)return;
    const key=(capabilities().account_scope||state.email)+':'+current+':'+message.id+':'+index+':'+cards.map(card=>[card.dataset.productName,card.dataset.productPrice,card.dataset.productCurrency].join('|')).join('\n');
    const currencies=[...new Set(cards.map(card=>card.dataset.productCurrency).filter(Boolean))].sort();
    for(const code of currencies){const option=el('option','',code);option.value=code;currency.append(option);}
    const saved=productViews.get(key);
    if(saved){query.value=saved.query;currency.value=saved.currency;budget.value=saved.budget;sort.value=saved.sort;for(const card of cards)card.querySelector('.product-select').checked=saved.selection.includes(card.dataset.productIndex);}
    function update(){
      budget.disabled=!currency.value;
      for(const option of sort.querySelectorAll('option'))if(option.value.startsWith('price'))option.disabled=!currency.value;
      if(!currency.value&&sort.value.startsWith('price'))sort.value='source';
      const usingBudget=!!currency.value&&budget.value.trim()!=='';
      if(usingBudget&&(!budget.checkValidity()||!Number.isFinite(Number(budget.value)))){note.textContent='Enter a finite maximum price from zero to 1,000,000,000,000 in the chosen currency.';return;}
      const terms=query.value.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean),maximum=usingBudget?Number(budget.value):null;
      const selected=new Set();let visible=0;
      for(const card of cards){
        const amount=card.dataset.productPrice===''?null:Number(card.dataset.productPrice),matches=terms.every(term=>card.dataset.productSearch.toLocaleLowerCase().includes(term))&&(!currency.value||card.dataset.productCurrency===currency.value)&&(maximum===null||(amount!==null&&amount<=maximum));
        card.hidden=!matches;if(matches){visible++;if(card.querySelector('.product-select').checked)selected.add(card.dataset.productIndex);}
      }
      const ordered=[...cards].sort((a,b)=>{
        if(sort.value==='name')return a.dataset.productName.localeCompare(b.dataset.productName);
        if(sort.value.startsWith('price')){
          const av=a.dataset.productPrice===''?Infinity:Number(a.dataset.productPrice),bv=b.dataset.productPrice===''?Infinity:Number(b.dataset.productPrice);
          if(!Number.isFinite(av)||!Number.isFinite(bv))return (Number.isFinite(bv)?1:0)-(Number.isFinite(av)?1:0);
          return (av-bv)*(sort.value==='price-desc'?-1:1);
        }
        return Number(a.dataset.productIndex)-Number(b.dataset.productIndex);
      });
      for(const card of ordered)container.append(card);
      if(comparison){
        comparison.hidden=selected.size<2;
        for(const row of comparison.querySelectorAll('tr')){
          const cells=new Map([...row.querySelectorAll('[data-product-index]')].map(cell=>[cell.dataset.productIndex,cell]));
          for(const card of ordered){const cell=cells.get(card.dataset.productIndex);if(cell){cell.hidden=!selected.has(card.dataset.productIndex);row.append(cell);}}
        }
      }
      note.textContent=visible+' of '+cards.length+' supplied products match. '+selected.size+' visible products selected for comparison. '+(selected.size<2?'Select at least two to compare. ':'')+(!currency.value?'Choose one currency for price filters or price ordering. ':'Prices use '+currency.value+'; missing prices and other currencies are excluded. ')+'These controls make no provider requests.';
      if(productViews.size>=150&&!productViews.has(key))productViews.delete(productViews.keys().next().value);
      productViews.set(key,{query:query.value,currency:currency.value,budget:budget.value,sort:sort.value,selection:cards.filter(card=>card.querySelector('.product-select').checked).map(card=>card.dataset.productIndex)});
    }
    query.oninput=budget.oninput=update;currency.onchange=sort.onchange=update;
    for(const card of cards)card.querySelector('.product-select').onchange=update;
    reset.onclick=()=>{query.value=currency.value=budget.value='';sort.value='source';for(const card of cards)card.querySelector('.product-select').checked=true;update();};update();
  }
  const previousDecorate=window.aprilDecorateResponse;
  window.aprilDecorateResponse=(root,message)=>{if(previousDecorate)previousDecorate(root,message);[...root.querySelectorAll('.information-products')].forEach((section,index)=>decorateProducts(section,message,index));};

  // Geometry is generated natively from bounded coordinates. These controls
  // adjust only an SVG viewBox; there are no external map loads or URLs here.
  document.addEventListener('click', event => {
    const button = event.target.closest('button[data-coordinate-action]');
    if (!button) return;
    const plot = button.closest('.information-coordinate-overview'), svg = plot?.querySelector('svg');
    if (!svg) return;
    const parts = svg.getAttribute('viewBox').split(' ').map(Number);
    if (parts.length !== 4 || parts.some(v => !Number.isFinite(v))) return;
    let [x,y,w,h] = parts;
    const actionName = button.dataset.coordinateAction;
    if (actionName === 'reset') [x,y,w,h] = [0,0,600,280];
    else if (actionName === 'in' || actionName === 'out') {
      const factor = actionName === 'in' ? .75 : 1.3333333333333333;
      const nw = Math.max(75, Math.min(2400, w * factor)), nh = nw * 280 / 600;
      x += (w-nw)/2; y += (h-nh)/2; w=nw; h=nh;
    } else if (actionName === 'left') x -= w*.2;
    else if (actionName === 'right') x += w*.2;
    else if (actionName === 'up') y -= h*.2;
    else if (actionName === 'down') y += h*.2;
    else return;
    x = Math.max(-2400, Math.min(2400,x)); y = Math.max(-1120,Math.min(1120,y));
    svg.setAttribute('viewBox', [x,y,w,h].map(v => v.toFixed(4)).join(' '));
  });
})();
