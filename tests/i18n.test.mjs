import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const source=readFileSync(new URL('../public/i18n.js',import.meta.url),'utf8');
const dictionary=JSON.parse(readFileSync(new URL('../public/locales.json',import.meta.url),'utf8'));
let serial=0;
async function boot(url,saved){
 const storage=new Map(saved?[['naiwa-language',saved]]:[]);
 globalThis.localStorage={getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)};
 globalThis.location=new URL(url);
 globalThis.history={replaceState:(_state,_title,path)=>{globalThis.location=new URL(path,globalThis.location);}};
 globalThis.document={documentElement:{lang:''},querySelectorAll:()=>[],querySelector:()=>null};
 globalThis.fetch=async()=>({ok:true,json:async()=>dictionary});
 const module=await import('data:text/javascript;base64,'+Buffer.from(source+'\n//'+serial++).toString('base64'));
 return {module,storage};
}
test('email language persists; toggling survives reload; token stays in fragment',async()=>{
 const first=await boot('http://127.0.0.1:8000/?lang=zh#verify=synthetic-token','en');
 assert.equal(first.module.language,'zh');assert.equal(document.documentElement.lang,'zh-Hans');
 assert.equal(location.search,'');assert.equal(location.hash,'#verify=synthetic-token');
 assert.equal(first.module.t('Maximum {count} pins per customer.',{count:5}),'每位顾客最多 5 个徽章。');
 first.module.toggleLanguage();assert.equal(first.storage.get('naiwa-language'),'en');
 const second=await boot(location.href,first.storage.get('naiwa-language'));assert.equal(second.module.language,'en');
});
test('localized metadata falls back only when translated authored text is absent',async()=>{
 const {module}=await boot('http://127.0.0.1:8000/','zh');
 assert.equal(module.localized({name:'Mathematics',nameZh:'数学奶蛙'},'name'),'数学奶蛙');
 assert.equal(module.localized({announcement:'Founder text',announcementZh:''},'announcement'),'Founder text');
 assert.equal(module.t('Privacy & terms'),'隐私与条款');
});
test('unsupported language is normalized to English',async()=>{
 const {module}=await boot('http://127.0.0.1:8000/?lang=invalid','zh');assert.equal(module.language,'en');
});
test('cancelled/expired reservations show "No payment due" with no amount; active and fulfilled keep the money line (D-004-UI-01)',async()=>{
 // Mirrors public/app.js: money() formatter and the refreshAccount amount-line expression.
 const money=(lang,cents)=>new Intl.NumberFormat(lang==='zh'?'zh-CN':'en-CA',{style:'currency',currency:'CAD'}).format(cents/100);
 const amountLine=(module,lang,status,totalCents)=>status==='fulfilled'?money(lang,totalCents)+' '+module.t('recorded at pickup'):['cancelled','expired'].includes(status)?module.t('No payment due'):money(lang,totalCents)+' '+module.t('due at pickup');
 assert.equal(dictionary['No payment due'],'无需付款');
 for(const [lang,noPay,recorded,due] of [['en','No payment due','recorded at pickup','due at pickup'],['zh','无需付款','已记录取货付款','取货时应付']]){
  const {module}=await boot('http://127.0.0.1:8000/?lang='+lang,lang);
  assert.equal(module.t('No payment due'),noPay);
  const amount=money(lang,200);
  for(const status of ['cancelled','expired']){
   const line=amountLine(module,lang,status,200);
   assert.equal(line,noPay);
   assert.ok(!line.includes(amount)&&!line.includes(due),status+' line must omit the amount and "due at pickup"');
  }
  assert.equal(amountLine(module,lang,'fulfilled',200),amount+' '+recorded);
  for(const status of ['verified','reconfirmed','confirmed','flagged'])assert.equal(amountLine(module,lang,status,200),amount+' '+due);
 }
 // Guard against silent regression of the production expression.
 const app=readFileSync(new URL('../public/app.js',import.meta.url),'utf8');
 assert.match(app,/\['cancelled','expired'\]\.includes\(o\.status\)\?t\('No payment due'\)/);
});
