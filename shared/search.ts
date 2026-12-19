import topics from '../config/topics.json' with {type:'json'};
import {InputError} from './model.ts';
type Token={value:string;term:boolean};
export function compileSearch(input:string,expand=true): {sql:string; values:string[]; expansions:string[]} {
 if(input.length>500)throw new InputError('Запит обмежено 500 символами.');
 const tokens:Token[]=[]; const expansions:string[]=[]; const values:string[]=[];
 // Only fixed SQL operators are generated. All user terms are bound parameters.
 const term=(s:string)=>{values.push(s);return `phraseto_tsquery('simple', $${values.length}::text)`;};
 const translations=topics.translations as Record<string,string[]>;
 const re=/\s+|"([^"\n]+)"|([()])|([^\s()"]+)/gy; let pos=0;
 while(pos<input.length){re.lastIndex=pos;const m=re.exec(input);if(!m)throw new InputError('Закрийте лапки у пошуковому запиті.');pos=re.lastIndex;if(/^\s+$/.test(m[0]))continue;const value=m[1]??m[2]??m[3];tokens.push({value,term:!!m[1]||!['AND','OR','NOT','(',')'].includes(value)});}
 if(!tokens.length)return {sql:'',values,expansions}; if(tokens.length>100)throw new InputError('Забагато частин запиту.');
 // Merge adjacent Ukrainian words when they match a configured phrase.
 if(expand)for(let i=0;i<tokens.length;i++){for(const key of Object.keys(translations).sort((a,b)=>b.length-a.length)){const n=key.split(' ').length;if(n>1&&tokens.slice(i,i+n).length===n&&tokens.slice(i,i+n).every(t=>t.term)&&tokens.slice(i,i+n).map(t=>t.value).join(' ').toLowerCase()===key){tokens.splice(i,n,{value:key,term:true});break;}}}
 let at=0;
 function atom():string {
  const t=tokens[at++];if(!t)throw new InputError('Очікується слово після оператора.');
  if(t.value==='('&&!t.term){const s=or();const close=tokens[at++];if(close?.value!==')'||close.term)throw new InputError('Закрийте дужку.');return '('+s+')';}
  if(!t.term)throw new InputError('Очікується слово або фраза. NOT використовується між двома виразами.');
  const extra=expand?translations[t.value.toLowerCase()]:undefined;
  if(extra){expansions.push(`${t.value} → ${extra.join(', ')}`);return '('+[t.value,...extra].map(term).join(' || ')+')';}
  return term(t.value);
 }
 function and():string {
  let s=atom();while(at<tokens.length){const t=tokens[at];if(!t.term&&[')', 'OR'].includes(t.value))break;
   const negate=!t.term&&t.value==='NOT';if(!t.term&&['AND','NOT'].includes(t.value))at++;
   const rhs=atom();s=`(${s} && ${negate?`!!(${rhs})`:rhs})`;
  }return s;
 }
 function or():string{let s=and();while(tokens[at]?.value==='OR'&&!tokens[at].term){at++;s='('+s+' || '+and()+')';}return s;}
 const sql=or();if(at!==tokens.length)throw new InputError('Зайва дужка або оператор.');return {sql,values,expansions:[...new Set(expansions)]};
}
