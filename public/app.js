import {language,t,localized,applyLanguage,toggleLanguage} from './i18n.js';
const $=s=>document.querySelector(s);
const money=cents=>new Intl.NumberFormat(language==='zh'?'zh-CN':'en-CA',{style:'currency',currency:'CAD'}).format(cents/100);
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const active=['verified','reconfirmed','confirmed','flagged'];
let catalog,user,orders=[],dashboard,editing=null,currentQuote=null,quoteSequence=0,fulfillOrder=null,detailId=null;
let bag=[],submissionKey=crypto.randomUUID();
try{const saved=JSON.parse(localStorage.getItem('naiwa-demo-bag'));if(saved&&Array.isArray(saved.items)){bag=saved.items;submissionKey=saved.key||submissionKey;}}catch{}
const variant=id=>catalog.variants.find(v=>v.id===id);
const image=id=>`/assets/catalog/${id}.svg`;
const name=v=>localized(v,'name');
const isFounderPage=document.body.dataset.page==='founder';
async function api(path,method='GET',body,headers={}){
  let response;
  try{response=await fetch('/api'+path,{method,credentials:'same-origin',headers:{'Accept-Language':isFounderPage?'en':language,...(body?{'Content-Type':'application/json'}:{}),...headers},...(body?{body:JSON.stringify(body)}:{})});}
  catch{throw new Error(t('Connection failed. Check the local server and try again.'));}
  const value=await response.json();if(!response.ok)throw new Error(value.error||t('Request failed. Please try again.'));return value;
}
let toastTimer;
function toast(message,error=false){if($('#product-dialog')?.open){$('#detail-error').textContent=message;return;}const box=$('#toast');box.textContent=message;box.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.hidden=true,error?14000:10000);}
async function busy(button,work){button.disabled=true;try{await work();}catch(error){toast(error.message,true);}finally{button.disabled=button.id==='reserve'?!currentQuote||(catalog.drop.status!=='reservations_open'||catalog.reservationsEnabled===false):false;}}
function installImageFallbacks(){document.querySelectorAll('img[src^="/assets/catalog/"]').forEach(img=>{img.onerror=()=>{img.onerror=null;img.src='/assets/catalog/nw-00.svg';};});}
function saveBag(){submissionKey=crypto.randomUUID();try{localStorage.setItem('naiwa-demo-bag',JSON.stringify({items:bag,key:submissionKey}));}catch{toast(t('Browser storage is unavailable. Keep this page open to retain your bag.'),true);}}
function quantity(id,type){return bag.find(i=>i.variantId===id&&i.type===type)?.quantity||0;}
function products(){
  $('#products').innerHTML=catalog.variants.map(v=>`<article class="product-card"><a class="product-link" href="#product/${v.id}" aria-label="${esc(t('View {name}',{name:name(v)}))}"><span class="product-image" aria-hidden="true">${['pin','sticker'].filter(type=>v[type]).map(type=>`<span class="${type}"><img src="${image(v.id)}" alt="" width="960" height="960" ${Number(v.id.slice(3))>4?'loading="lazy"':''}></span>`).join('')}</span><span class="product-id">${v.id.toUpperCase()}</span></a></article>`).join('');installImageFallbacks();
}
let previewType='sticker';
function selectPreview(type){
 const v=variant(detailId);
 previewType=type;
 $('#detail-product').className=type;
 $('#detail-image').alt=name(v)+' / '+t(type==='sticker'?'Sticker':'Button pin');
 for(const button of document.querySelectorAll('#detail-options [data-preview]')){
  button.setAttribute('aria-pressed',String(button.dataset.preview===type));
 }
}
function setupPreview(){
 const preview=$('.preview');
 const toggle=()=>selectPreview(previewType==='pin'?'sticker':'pin');
 for(const button of preview.querySelectorAll('button'))button.onclick=toggle;
 let start;
 preview.onpointerdown=e=>{
  if(!e.isPrimary||e.pointerType==='mouse'||e.target.closest('button'))return;
  preview.setPointerCapture(e.pointerId);
  start=e;
 };
 preview.onpointercancel=()=>{start=null;};
 preview.onpointerup=e=>{
  if(!start||e.pointerId!==start.pointerId)return;
  const dx=Math.abs(e.clientX-start.clientX),dy=Math.abs(e.clientY-start.clientY);
  start=null;
  if(dx>36&&dx>dy*1.5)toggle();
 };
}
function detail(){
 const focused=document.activeElement?.closest('#detail-options [data-quantity]');
 const focusType=focused?.dataset.type, focusStep=focused?.dataset.quantity;
 $('#detail-error').textContent='';
 const v=variant(detailId);if(!v)return;
 $('#detail-id').textContent=v.id.toUpperCase()+' / DROP 001';$('#detail-title').textContent=name(v);$('#detail-description').textContent=localized(v,'description');$('#detail-image').src=image(v.id);
 $('#detail-options').innerHTML=['sticker','pin'].map(type=>`<div class="quantity-row"><button class="kind" data-preview="${type}">${t(type==='sticker'?'Sticker':'Button pin')}<small>${v[type]?money(catalog.pricing[type].unitCents)+' / '+t('each'):t('Unavailable')}</small></button><div class="stepper"><button data-quantity="-1" data-type="${type}" aria-label="${esc(t('Remove one {type}',{type:t(type==='sticker'?'sticker':'pin')}))}" ${!v[type]||!quantity(v.id,type)?'disabled':''}>−</button><output aria-label="${esc(t('Quantity of {type}',{type:t(type==='sticker'?'sticker':'pin')}))}">${quantity(v.id,type)}</output><button data-quantity="1" data-type="${type}" aria-label="${esc(t('Add one {type}',{type:t(type==='sticker'?'sticker':'pin')}))}" ${!v[type]?'disabled':''}>+</button></div></div>`).join('');
 selectPreview(previewType);
 $('#detail-selection').textContent=t('In bag: {count}',{count:quantity(v.id,'sticker')+quantity(v.id,'pin')});installImageFallbacks();
 if(focusType){const next=$(`#detail-options [data-type="${focusType}"][data-quantity="${focusStep}"]`);if(next&&!next.disabled)next.focus();else $(`#detail-options [data-type="${focusType}"][data-quantity="1"]`)?.focus();}
}
function updateCounters(){if(detailId)detail();}
function closeProduct(){if($('#product-dialog')?.open)$('#product-dialog').close();detailId=null;if(location.hash.startsWith('#product/'))history.replaceState(null,'','#catalog');}
function productRoute(){const match=location.hash.match(/^#product\/(nw-\d{2})$/);if(match&&variant(match[1])){if(detailId!==match[1]){
 detailId=match[1];
 previewType=!quantity(detailId,'sticker')&&(quantity(detailId,'pin')||!variant(detailId).sticker)?'pin':'sticker';
}detail();if(!$('#product-dialog').open)$('#product-dialog').showModal();}else closeProduct();}
async function renderCart(){
 const sequence=++quoteSequence;$('#bag-count').textContent=bag.reduce((n,i)=>n+i.quantity,0);
 $('#cart-items').innerHTML=bag.length?bag.map(i=>`<div class="cart-line"><img src="${image(i.variantId)}" alt="" width="64" height="64"><div><strong>${esc(name(variant(i.variantId)))}</strong><span>${i.quantity} × ${t(i.type==='pin'?'Button pin':'Sticker')}</span></div><button data-remove="${i.variantId}" data-type="${i.type}" aria-label="${esc(t('Remove {name}',{name:name(variant(i.variantId))}))}">×</button></div>`).join(''):`<div class="empty-cart">${t('Your bag is empty.')}</div>`;
 $('#quote').innerHTML='';$('#cart-error').textContent='';currentQuote=null;$('#reserve').disabled=true;$('#stop-edit').hidden=!editing;$('#reserve').textContent=t(editing?'Save reservation changes':'Reserve for free');installImageFallbacks();if(!bag.length)return;
 try{const result=await api('/quote','POST',{items:bag});if(sequence!==quoteSequence)return;currentQuote=result;
 $('#quote').innerHTML=`<div class="cart-total"><span>${t('At pickup')}</span><span>${money(result.totalCents)}</span></div><p class="small">${t('CAD / Demo pricing')}</p>${result.savingsCents?`<p class="savings">${t('Bundle savings: {amount}',{amount:money(result.savingsCents)})}</p>`:`<p class="small">${t('Mix variants for automatic bundle savings.')}</p>`}`;
 $('#reserve').disabled=(catalog.drop.status!=='reservations_open'||catalog.reservationsEnabled===false);if((catalog.drop.status!=='reservations_open'||catalog.reservationsEnabled===false))$('#cart-error').textContent=t('Reservations and item changes are paused. You can still browse or manage an existing reservation.');
 }catch(error){if(sequence===quoteSequence)$('#cart-error').textContent=error.message;}
}
function describeItems(order){return order.quote.items.map(i=>`<div class="cart-line"><img src="${image(i.variantId)}" width="64" height="64" alt="${esc(name(variant(i.variantId)))}"><span>${i.quantity} × ${esc(name(variant(i.variantId)))} / ${t(i.type==='pin'?'Button pin':'Sticker')}</span></div>`).join('');}
function statusTags(order){return `<span class="status">${t(order.status)}</span> ${order.channel==='demo'?`<span class="status">${t('Demo')}</span>`:''} ${order.stale?`<span class="status">${t('Terms changed')}</span>`:''}`;}
async function refreshAccount(){
 try{user=await api('/session');}catch{user=null;}
 $('#email-form').hidden=user?.role==='customer';
 $('#demo-link').hidden=true;
 $('#account').innerHTML=user?`<div class="account-info"><span><strong>${user.role==='founder'?t('Founder session'):esc(user.principal)}</strong><br><span class="small">${t(user.channel==='demo'?'Local demo sign-in / No inbox ownership verified':user.role==='founder'?'Sign out to use customer reservations.':'Email verified')}</span></span><button id="customer-logout" class="text-button">${t('Sign out')}</button></div>`:'';
 $('#customer-logout')?.addEventListener('click',e=>busy(e.currentTarget,async()=>{await api('/logout','POST',{});bag=[];editing=null;saveBag();updateCounters();await refreshAccount();await renderCart();}));
 orders=user?.role==='customer'?await api('/orders'):[];
 $('#orders').innerHTML=orders.map(o=>`<article class="order-card"><h3>${esc(o.id)}</h3>${statusTags(o)}${describeItems(o)}<p><strong>${o.status==='fulfilled'?money(o.quote.totalCents)+' '+t('recorded at pickup'):['cancelled','expired'].includes(o.status)?t('No payment due'):money(o.quote.totalCents)+' '+t('due at pickup')}</strong></p><p class="small">${esc(localized(catalog,'pickupTerms'))}</p>${o.stale&&active.includes(o.status)?`<p class="error">${t('Catalog terms changed. Review the latest price before reconfirming. Locked orders need a founder to reopen them.')}</p>`:''}<div class="actions">${['verified','reconfirmed'].includes(o.status)?`<button class="button light" data-edit="${o.id}">${t('Edit items')}</button><button class="button dark" data-reconfirm="${o.id}">${t('Review & reconfirm')}</button>`:''}${active.includes(o.status)?`<button class="text-button" data-cancel="${o.id}">${t('Cancel reservation')}</button>`:''}</div></article>`).join('');installImageFallbacks();
}
async function changeOrder(order,action,extra={}){return api('/orders/'+order.id,'PATCH',{action,revision:order.revision,...extra});}
function renderCopy(){applyLanguage();$('#price-summary').textContent=t('Stickers {sticker} / Pins {pin}',{sticker:money(catalog.pricing.sticker.unitCents),pin:money(catalog.pricing.pin.unitCents)});$('#limits-copy').textContent=t('Up to {variant} stickers per variant, {stickers} stickers and {pins} pins per customer across this drop, including collected items. Maximum unpaid value: {amount}. One active reservation per email. No bulk unpaid orders.',{variant:catalog.limits.stickersPerVariant,stickers:catalog.limits.stickersPerCustomer,pins:catalog.limits.pinsPerCustomer,amount:money(catalog.limits.unpaidCents)});renderNotice();renderDrop();renderCommunity();}
async function setupCatalog(){
 bag=bag.filter(i=>i&&variant(i.variantId)&&['sticker','pin'].includes(i.type)&&Number.isInteger(i.quantity)&&i.quantity>0&&i.quantity<=15);
 products();renderCopy();await refreshAccount();await renderCart();productRoute();
 $('#language').onclick=e=>busy(e.currentTarget,async()=>{toggleLanguage();$('#toast').hidden=true;renderCopy();products();updateCounters();await refreshAccount();await renderCart();});
 $('#bag-link').onclick=()=>$('#bag').scrollIntoView();$('#close-product').onclick=closeProduct;$('#product-dialog').addEventListener('cancel',closeProduct);$('#detail-bag').onclick=()=>{closeProduct();$('#bag').scrollIntoView();};
 setupPreview();
 $('#detail-options').onclick=e=>{
 const option=e.target.closest('[data-preview]');
 if(option)return selectPreview(option.dataset.preview);
 const b=e.target.closest('[data-quantity]');if(!b)return;const type=b.dataset.type;selectPreview(type);const next=quantity(detailId,type)+Number(b.dataset.quantity);const cap=type==='sticker'?catalog.limits.stickersPerVariant:catalog.limits.pinsPerCustomer;
 if(next>cap)return toast(t(type==='sticker'?'Maximum {count} stickers per variant.':'Maximum {count} pins per customer.',{count:cap}),true);
 bag=bag.filter(i=>!(i.variantId===detailId&&i.type===type));if(next>0)bag.push({variantId:detailId,type,quantity:next});saveBag();updateCounters();renderCart();};
 $('#cart-items').onclick=e=>{const b=e.target.closest('[data-remove]');if(!b)return;bag=bag.filter(i=>!(i.variantId===b.dataset.remove&&i.type===b.dataset.type));saveBag();updateCounters();renderCart();};
 $('#stop-edit').onclick=()=>{editing=null;bag=[];saveBag();updateCounters();renderCart();};
 $('#reserve').onclick=e=>busy(e.currentTarget,async()=>{
 if(!user||user.role!=='customer'){$('#reservation').scrollIntoView();$('#email').focus({preventScroll:true});return toast(t('Verify your email first. Your cart is saved.'));}
 if(!currentQuote)throw new Error(t('Review your cart before reserving.'));
 if(editing)await changeOrder(editing,'edit',{items:bag,version:catalog.version});else await api('/orders','POST',{items:bag,version:catalog.version},{'Idempotency-Key':submissionKey});
 bag=[];editing=null;saveBag();updateCounters();await renderCart();await refreshAccount();$('#reservation').scrollIntoView();toast(t('Reservation saved. No payment has been taken. Review and reconfirm when ready.'));
 });
 $('#email-form').onsubmit=e=>{
   e.preventDefault();
   busy(e.submitter, async()=>{
     const result=await api('/auth/request','POST',{email:$('#email').value,language});
     const link=$('#demo-link');
     link.href=result.demoLink;
     link.hidden=false;
     link.focus();
     toast(result.message);
   });
 };
 $('#orders').onclick=e=>{const b=e.target.closest('button');if(!b)return;const id=b.dataset.edit||b.dataset.cancel||b.dataset.reconfirm;const order=orders.find(o=>o.id===id);if(!order)return;busy(b,async()=>{
 if(b.dataset.edit){editing=order;bag=structuredClone(order.quote.items);saveBag();updateCounters();await renderCart();$('#bag').scrollIntoView();toast(t('Editing your reservation. Save changes to apply them; edits clear reconfirmation.'));}
 if(b.dataset.cancel){if(!confirm(t('Cancel this reservation? No payment has been taken.')))return;await changeOrder(order,'cancel');if(editing?.id===order.id){editing=null;bag=[];saveBag();updateCounters();await renderCart();}await refreshAccount();toast(t('Reservation cancelled.'));}
 if(b.dataset.reconfirm){const q=await api('/quote','POST',{items:order.quote.items});if(!confirm(t('Reconfirm these items at {amount} CAD?',{amount:money(q.totalCents)})+'\n\n'+localized(catalog,'pickupTerms')+'\n\n'+t('Demo prices; no payment now.')))return;await changeOrder(order,'reconfirm',{version:catalog.version,acceptedTotalCents:q.totalCents});await refreshAccount();toast(t('Reconfirmed. Production still requires founder approval.'));}
 });};
}
async function refreshDashboard() {
  dashboard = await api('/founder/dashboard');
  $('#drop-status-input').value=dashboard.drop.status;
  $('#drop-message').value=dashboard.drop.announcement;
  $('#drop-message-zh').value=dashboard.drop.announcementZh;
  [...$('#status-filter').options].forEach(option=>{const value=option.value;option.value=value;option.textContent=value==='all'?`All statuses (${dashboard.orders.length})`:`${value} (${dashboard.counts[value]||0})`;});
  $('#founder-form').hidden=true;$('#dashboard-content').hidden=false;$('#logout').hidden=false;
  $('#metrics').innerHTML=[['Projected, active',dashboard.projectedCents],['Reconfirmed, incl. demo',dashboard.reconfirmedCents],['Pickup receipts, incl. demo',dashboard.collectedCents]].map(([label,value])=>`<div class="metric"><strong>${money(value)}</strong><span>${label}</span></div>`).join('');
  $('#demand-note').textContent=dashboard.note;
  $('#demand').innerHTML=dashboard.demand.map(d=>`<tr><td><img class="demand-image" src="${image(d.variantId)}" alt="" width="48" height="48"> ${d.variantId} · ${esc(d.name)}</td><td>${d.type}</td><td>${d.verified}</td><td>${d.reconfirmed}</td><td>${d.demoRecommended}</td></tr>`).join('');
  renderFounderOrders();installImageFallbacks();
}
function renderFounderOrders() {
  const status=$('#status-filter').value;
  const list=dashboard.orders.filter(o=>status==='all'||o.status===status);
  $('#founder-orders').innerHTML=list.length?list.map(o=>`<article class="order-card"><h3>${esc(o.id)}</h3>${statusTags(o)}<p style="margin-top:12px">${esc(o.email)}</p><p>${describeItems(o)}</p><p><strong>${money(o.quote.totalCents)}</strong> · Revision ${o.revision}</p><p class="small">${o.channel==='demo'?'Simulated inbox verification':'Email inbox verification'}</p><div class="actions">${o.status==='reconfirmed'&&!o.stale?`<button class="button dark" data-action="confirm" data-order="${o.id}">Confirm order</button>`:''}${o.status==='confirmed'&&!o.stale?`<button class="button dark" data-action="fulfill" data-order="${o.id}">Record pickup</button>`:''}${active.includes(o.status)?`<button class="button light" data-action="reopen" data-order="${o.id}">Reopen</button><button class="button light" data-action="flag" data-order="${o.id}">Flag for review</button><button class="text-button" data-action="cancel" data-order="${o.id}">Cancel</button>`:''}</div></article>`).join(''):'<div class="empty-cart">No reservations in this status yet.</div>';
}
async function setupFounder() {
  $('#drop-status-input').innerHTML=Object.entries(catalog.dropStatuses).map(([value,label])=>`<option value="${value}">${esc(label)}</option>`).join('');
  $('#drop-form').onsubmit=e=>{e.preventDefault();busy(e.submitter,async()=>{const result=await api('/founder/drop','PATCH',{status:$('#drop-status-input').value,announcement:$('#drop-message').value,announcementZh:$('#drop-message-zh').value,revision:dashboard.drop.revision});dashboard.drop=result;$('#drop-save-status').textContent='Saved. The storefront will pick up this update within 30 seconds or on refresh.';await refreshDashboard();toast('Drop status and announcement saved.');});};
  $('#founder-form').onsubmit=e=>{e.preventDefault();busy(e.submitter,async()=>{await api('/founder/login','POST',{password:$('#password').value});$('#password').value='';await refreshDashboard();});};
  $('#logout').onclick=e=>busy(e.currentTarget,async()=>{await api('/logout','POST',{});bag=[];saveBag();location.reload();});
  $('#refresh').onclick=e=>busy(e.currentTarget,refreshDashboard);
  $('#status-filter').onchange=renderFounderOrders;
  $('#founder-orders').addEventListener('click',e=>{
    const b=e.target.closest('[data-action]');if(!b)return;
    const order=dashboard.orders.find(o=>o.id===b.dataset.order);
    if(b.dataset.action==='fulfill'){fulfillOrder=order;$('#fulfill-summary').textContent=`${order.id}: ${money(order.quote.totalCents)} CAD due. ${order.channel==='demo'?'This is a demo order.':''}`;$('#paid').value='';$('#handoff').checked=false;$('#fulfill-dialog').showModal();return;}
    busy(b,async()=>{if(b.dataset.action==='cancel'&&!confirm('Cancel this reservation?'))return;await changeOrder(order,b.dataset.action);await refreshDashboard();toast('Reservation updated.');});
  });
  $('#close-fulfill').onclick=()=>$('#fulfill-dialog').close();
  $('#fulfill-form').onsubmit=e=>{e.preventDefault();busy(e.submitter,async()=>{const raw=$('#paid').value;if(!/^\d+(\.\d{1,2})?$/.test(raw))throw new Error('Enter a CAD amount with at most two decimal places.');const [dollars,decimals='']=raw.split('.');const cents=Number(dollars)*100+Number(decimals.padEnd(2,'0'));await changeOrder(fulfillOrder,'fulfill',{paidCents:cents,handoff:$('#handoff').checked});$('#fulfill-dialog').close();await refreshDashboard();toast('Pickup recorded.');});};
  try {await refreshDashboard();} catch { /* Login form stays visible. */ }
}
let verifying=false;
function renderNotice(){$('#mode-notice').textContent=t('Local demo · All orders are fictional. No email or payments.');}
function renderDrop(){$('#drop-status').textContent=t(catalog.dropStatuses[catalog.drop.status]);$('#drop-announcement').textContent=localized(catalog.drop,'announcement');if($('#reserve'))$('#reserve').disabled=!currentQuote||(catalog.drop.status!=='reservations_open'||catalog.reservationsEnabled===false);}
function renderCommunity(){const{instagram,discord,wechat}=catalog.community;const parts=[];if(instagram.url&&instagram.handle)parts.push(`<a class="social-link" href="${esc(instagram.url)}" target="_blank" rel="noopener noreferrer"><strong>Instagram</strong><span>@${esc(instagram.handle)}</span></a>`);if(discord.inviteUrl)parts.push(`<a class="social-link" href="${esc(discord.inviteUrl)}" target="_blank" rel="noopener noreferrer"><strong>Discord</strong><span>${t('Join the community')}</span></a>`);if(wechat.qrImage)parts.push(`<div class="wechat-card"><strong>${t('WeChat')}</strong><img src="${esc(wechat.qrImage)}" alt="${t('Founder-supplied WeChat community QR code')}"><span>${t('Scan in WeChat to join')}</span></div>`);$('#community-channels').innerHTML=parts.join('');$('#community').hidden=!parts.length;}
async function consumeVerification(){if(verifying)return;if(location.hash.startsWith('#verify=')){verifying=true;const token=location.hash.slice(8);history.replaceState(null,'',location.pathname+'#reservation');try{await api('/auth/verify','POST',{token});toast(t(catalog.emailMode==='demo'?'Demo sign-in complete. No real inbox ownership was verified.':'Your email is verified.'));}catch(error){toast(error.message,true);}finally{verifying=false;}}}
window.addEventListener('hashchange',async()=>{if(!catalog||isFounderPage)return;try{if(location.hash.startsWith('#verify=')){await consumeVerification();await refreshAccount();await renderCart();}else productRoute();}catch(error){toast(error.message,true);}});
async function boot(){catalog=await api('/catalog');renderNotice();await consumeVerification();if(isFounderPage)await setupFounder();else{await setupCatalog();setInterval(async()=>{if(document.hidden)return;try{const next=await api('/drop');if(next.revision!==catalog.drop.revision){catalog.drop=next;renderDrop();await renderCart();}}catch{}},30000);}}
boot().catch(error=>toast(t('Unable to load the app: {error}',{error:error.message}),true));
