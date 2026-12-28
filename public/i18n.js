const dictionaries = await fetch('/locales.json').then(r => {if(!r.ok)throw new Error('Language resources unavailable');return r.json();});
let saved;
try { saved=localStorage.getItem('naiwa-language'); } catch {}
const requested=new URLSearchParams(location.search).get('lang');
export let language = (requested || saved) === 'zh' ? 'zh' : 'en';
// Consume the email language hint once so subsequent toggles survive reload.
if(requested){const url=new URL(location.href);url.searchParams.delete('lang');history.replaceState(null,'',url.pathname+url.search+url.hash);}
export function t(key, values={}) {
  const template=language==='zh' ? dictionaries[key] || key : key;
  return template.replace(/\{(\w+)\}/g,(_,name)=>String(values[name] ?? `{${name}}`));
}
export function localized(record, key) {return language==='zh' ? record[key+'Zh'] || record[key] : record[key];}
export function applyLanguage(){
  document.documentElement.lang=language==='zh'?'zh-Hans':'en';
  document.querySelectorAll('[data-i18n-aria]').forEach(el=>el.setAttribute('aria-label',t(el.dataset.i18nAria)));
  document.querySelectorAll('[data-i18n]').forEach(el=>el.textContent=t(el.dataset.i18n));
  const button=document.querySelector('#language');
  if(button){button.textContent=language==='en'?'中文':'EN';button.setAttribute('aria-label',language==='en'?'切换到中文':'Switch to English');}
  try{localStorage.setItem('naiwa-language',language);}catch{}
}
export function toggleLanguage(){language=language==='en'?'zh':'en';applyLanguage();}
applyLanguage();
