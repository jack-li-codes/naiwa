import {t,toggleLanguage} from './i18n.js';
function title(){document.title=t('Privacy & terms')+' / 奶蛙';}
document.querySelector('#language').onclick=()=>{toggleLanguage();title();};title();
