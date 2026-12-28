const $=id=>document.getElementById(id)
let me, edit, data
async function api(path,body){
 const file=body instanceof FormData
 const res=await fetch('/api/'+path,body?{method:'POST',headers:{'x-csrf-token':me.csrf,...(file?{}:{'Content-Type':'application/json'})},body:file?body:JSON.stringify(body)}:{cache:'no-store'})
 if(res.status===401)location.replace('/')
 const result=await res.json()
 if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:'Проверьте заполнение полей')
 return result
}
function run(fn){return async e=>{
 e?.preventDefault()
 $('error').textContent=''
 try{await fn()}catch(err){$('error').textContent=err.message; $('error').scrollIntoView()}
}}
function add(parent,tag,text){
 const node=document.createElement(tag)
 node.textContent=text
 parent.append(node)
 return node
}
function button(parent,label,fn){add(parent,'button',label).onclick=run(fn)}
const fields={reg_number:'Госномер',vin:'VIN',brand:'Марка',model:'Модель',category:'Категория',owner:'Собственник'}
async function load(){
 const day=$('day').value
 if(!day)throw Error('Выберите четверг')
 const [result,docs]=await Promise.all([api('fleet?day='+day),api('documents')])
 if(day!==$('day').value)return
 data=result
 const staff=!data.org
 $('account').hidden=$('back').hidden=!staff
 $('org').readOnly=!staff
 $('org').value=data.org||edit?.org||$('org').value
 $('calendar').textContent='Свободно мест — '+data.free.length+' · '+data.free.map(t=>t.slice(11)).join(' ')
 if(!data.free.length)button($('calendar'),'Следующий четверг с местами · '+data.next,()=>{$('day').value=data.next;return load()})
 const selected=edit?edit.items.map(i=>i.doc):Array.from(document.querySelectorAll('#docs :checked'),x=>+x.value)
 $('docs').replaceChildren()
 const fleet=new Map()
 const counts={}
 $('list').replaceChildren()
 for(const r of data.requests){
  counts[r.state]=(counts[r.state]||0)+1
  const box=add($('list'),'article','')
  add(box,'strong','#'+r.id+' · '+r.org+' · '+r.day+' · '+r.state)
  const act=async(action,extra={})=>{
   await api('fleet/'+r.id,{action,revision:r.revision,...extra})
   await load()
  }
  for(const i of r.items){
   if(i.reg_number)fleet.set(i.doc,i.reg_number)
   add(box,'p',['СТС №'+i.doc,i.reg_number,i.brand,i.model,i.time?.replace('T',' ')].filter(Boolean).join(' · '))
  }
  for(const e of r.events)add(box,'small',e.created+' UTC · '+e.message)
  if(r.state==='Уточнение'&&(!staff||r.uid===me.id))button(box,'Исправить заявку',async()=>{
   edit=r;$('org').value=r.org;$('send').querySelector('strong').textContent='Уточнение №'+r.id
   await load();$('send').scrollIntoView()
  })
  if(r.state==='Предложено место'){
   add(box,'p','Предложено '+r.items[0].offer.replace('T',' ')+'. Место проверяется повторно при подтверждении.')
   if(!staff)button(box,'Принять предложение',()=>act('accept'))
   button(box,'Вернуть в ожидание',()=>act('decline'))
  }
  if(!staff)continue
  function reason(action){const reason=prompt('Укажите причину');if(reason)return act(action,{reason})}
  if(r.state==='На проверке'){
   button(box,'Вернуть на уточнение',()=>reason('clarify'))
   if(me.roles.includes('mechanic'))button(box,'Сверить СТС',async()=>{
    const review=document.createElement('div')
    const rows=[]
    for(const i of r.items){
     const result=await api('documents/'+i.doc+'/recognition')
     const section=add(review,'article','СТС №'+i.doc)
     add(section,'p','Откройте фотографию для увеличения')
     for(const image of result.images){
      const a=add(section,'a','');a.href=image.url;a.target='_blank';add(a,'img','').src=image.url
     }
     const inputs={}
     for(const [key,title] of Object.entries(fields)){
      const field=result.fields.find(f=>f.name===key)
      const input=inputs[key]=add(add(section,'label',title),'input','')
      input.value=field?.verified_value||field?.original_value||''
     }
     const match=add(section,'p','')
     const lookup=async()=>{
      const vin=inputs.vin.value.trim().toUpperCase()
      if(!/^[A-HJ-NPR-Z0-9]{17}$/.test(vin)){match.textContent='Для поиска укажите VIN';return}
      const vehicles=await api('vehicles?q='+encodeURIComponent(vin))
      const found=vehicles.find(v=>v.vin===vin)
      match.textContent=found?'По VIN найдено ТС · '+[found.reg_number,found.brand,found.model,found.owner].join(' · '):'Совпадений по VIN в поиске нет'
     }
     inputs.vin.onchange=run(lookup)
     await lookup()
     rows.push(()=>({doc:i.doc,...Object.fromEntries(Object.entries(inputs).map(([k,v])=>[k,v.value]))}))
    }
    button(review,'Подтвердить реквизиты всех ТС',()=>act('verify',{items:rows.map(f=>f())}))
    box.append(review)
   })
  }
  if(r.state==='Согласована')button(box,'В лист ожидания',()=>act('wait'))
  if(['Согласована','Лист ожидания','Записана'].includes(r.state)){
   const moving=r.state==='Записана'
   const select=add(box,'select','')
   const free=new Set(data.free)
   if(moving&&r.day===day)r.items.forEach(i=>free.add(i.time))
   for(const t of [...free].sort()){
    if(r.items.every((_,j)=>free.has(new Date(Date.parse(t+'Z')+j*1800000).toISOString().slice(0,16)))){
     add(select,'option',t.replace('T',' ')).value=t
    }
   }
   if(select.length)button(box,moving?'Перенести':'Записать группу',()=>{
    const reason=moving?prompt('Причина переноса'):''
    if(moving&&!reason)return
    if(confirm('Назначить '+r.items.length+' ТС с '+select.value.replace('T',' ')+'?'))return act(moving?'move':'book',{start:select.value,reason})
   })
   else add(box,'p','Нет мест подряд. Выберите другой четверг вверху страницы.')
   if(select.length&&r.state==='Лист ожидания'&&r.uid!==me.id)button(box,'Предложить организации',()=>act('offer',{start:select.value}))
   if(moving){
    button(box,'Отменить запись',()=>reason('cancel'))
    button(box,'Завершить визит',()=>{if(confirm('Завершить визит всей группы?'))return act('finish')})
   }
  }
 }
 $('stats').textContent=Object.entries(counts).map(([k,v])=>k+' — '+v).join(' · ')||'Заявок пока нет'
 for(const d of docs){
  const label=add($('docs'),'label',(fleet.get(d.id)||'СТС')+' №'+d.id+' · '+d.created_at)
  const input=add(label,'input','');input.type='checkbox';input.value=d.id;input.checked=selected.includes(d.id)
 }
}
$('exit').onclick=run(async()=>{await api('logout',{});location.replace('/')})
$('refresh').onclick=$('day').onchange=run(load)
$('create').onsubmit=run(async()=>{await api('fleet/accounts',Object.fromEntries(new FormData($('create'))));$('create').reset();alert('Кабинет создан')})
$('upload').onsubmit=run(async()=>{
 const f=new FormData($('upload'));if(!f.get('owner_file').size)f.delete('owner_file')
 const d=await api('documents',f);$('upload').reset();await load()
 $('docs').querySelector('[value="'+d.id+'"]').checked=true
})
$('send').onsubmit=run(async()=>{
 const items=Array.from(document.querySelectorAll('#docs :checked'),x=>({doc:+x.value}))
 await api('fleet/'+(edit?.id||0),{action:'submit',items,org:$('org').value,day:$('day').value,revision:edit?.revision||0})
 location.reload()
})
run(async()=>{me=await api('me');$('day').value=(await api('schedule')).date;await load()})()

$('csv').onclick=run(()=>{
 const rows=[['Организация','Заявка','Дата','Время','Госномер','СТС','Статус']]
 for(const r of data.requests){
  if(($('from').value&&r.day<$('from').value)||($('to').value&&r.day>$('to').value))continue
  for(const i of r.items)rows.push([r.org,r.id,r.day,i.time?.slice(11)||'',i.reg_number||'',i.doc,r.state])
 }
 const quote=v=>'"'+String(v).replace(/^[\s]*[=+@-]/,m=>"'"+m).replaceAll('"','""')+'"'
 const url=URL.createObjectURL(new Blob(['\ufeff',rows.map(row=>row.map(quote).join(';')).join('\r\n')],{type:'text/csv;charset=utf-8'}))
 const a=document.createElement('a');a.href=url;a.download='fleet.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
})
