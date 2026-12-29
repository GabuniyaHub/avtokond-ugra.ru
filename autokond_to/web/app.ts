type Profile = {id:number;username:string;roles:string[];csrf:string};
const $ = <T extends HTMLElement = HTMLElement>(id:string) => document.getElementById(id) as T;
let profile:Profile, currentDoc:number|null, poll:number|undefined, requestKey:string;
const labels:Record<string,string> = {vin:'VIN (если указан)',reg_number:'Государственный номер',brand:'Марка',model:'Модель',category:'Категория (например D/M3)',owner:'Собственник'};
function notice(text:string){$('notice').textContent=text;}
async function api(url:string, options:RequestInit={}) {
 const headers=new Headers(options.headers);
 if(profile)headers.set('x-csrf-token',profile.csrf);
 if(options.body&&!(options.body instanceof FormData))headers.set('content-type','application/json');
 const controller=new AbortController();
 const timer=setTimeout(()=>controller.abort(),options.body instanceof FormData?120000:20000);
 try {
  const response=await fetch('/api'+url,{...options,headers,signal:controller.signal});
  const data=await response.json();
  if(!response.ok){const error=new Error(typeof data.detail==='string'?data.detail:'Проверьте заполненные поля');Object.assign(error,{status:response.status,detail:data.detail});throw error;}
  return data;
 } catch(error) {
  if(controller.signal.aborted)throw new Error('Сервер долго не отвечает. Проверьте соединение и повторите попытку.');
  throw error;
 } finally {clearTimeout(timer);}
}
function row(text:string,button?:string,action?:()=>void){const r=document.createElement('div');r.className='row';const span=document.createElement('span');span.textContent=text;r.append(span);if(button){const b=document.createElement('button');b.textContent=button;b.onclick=action!;r.append(b);}return r;}
function tab(id:string){if(poll)clearTimeout(poll);for(const n of ['documents','review','history','vehicle-card','admin'])$(n).hidden=n!==id;document.querySelectorAll<HTMLButtonElement>('[data-tab]').forEach(b=>{const active=b.dataset.tab===(id==='review'?'documents':id==='vehicle-card'?'history':id);b.classList.toggle('active',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');});$('section-name').textContent=({documents:'Документы',review:'Проверка документа',history:'Транспорт и осмотры','vehicle-card':'Карточка транспорта',admin:'Управление'} as Record<string,string>)[id];}
let documents:any[]=[], documentFilter='all';
function renderDocuments(){
 const term=$<HTMLInputElement>('document-search').value.trim().toLowerCase();
 const docs=documents.filter(d=>(documentFilter==='all'||(documentFilter==='busy'?['queued','processing'].includes(d.status):d.status===documentFilter))&&String(d.id).includes(term));
 $('document-count').textContent=String(documents.length);
 const box=$('document-list');box.replaceChildren();
 if(!docs.length){const empty=document.createElement('div');empty.className='empty';empty.textContent=documents.length?'По вашему запросу документы не найдены':'Документы пока не загружены. Добавьте первый файл выше.';box.append(empty);return;}
 const wrapper=document.createElement('div');wrapper.className='table-scroll';const table=document.createElement('table');const head=table.createTHead().insertRow();for(const title of ['Документ','Загружен','Статус','Действие']){const th=document.createElement('th');th.scope='col';th.textContent=title;head.append(th);}const body=table.createTBody();
 for(const d of docs){const tr=body.insertRow();tr.insertCell().textContent='Документ № '+d.id;tr.insertCell().textContent=d.created_at;const badge=document.createElement('span');badge.className='badge '+d.status;badge.textContent=({queued:'В очереди',processing:'Распознаётся',confirmed:'Подтверждён',completed:'На проверке',failed:'Нужен ручной ввод'} as Record<string,string>)[d.status]||d.status;tr.insertCell().append(badge);const button=document.createElement('button');button.textContent='Открыть →';button.onclick=()=>safe(()=>open(d.id));tr.insertCell().append(button);}
 wrapper.append(table);box.append(wrapper);
}
async function refresh(){documents=await api('/documents');renderDocuments();}
async function enter(){profile=await api('/me'); if(profile.roles.includes('organization')){location.replace('/fleet.html');return;} $('fleet-link').hidden=!profile.roles.includes('manager');$('login').hidden=true;$('workspace').hidden=false;$('logout').hidden=false;$('identity').textContent=profile.username+' · '+profile.roles.map(r=>r==='manager'?'Ответственный сотрудник':'Механик').join(', ');$('admin-tab').hidden=!profile.roles.includes('manager');$('upload-box').hidden=!profile.roles.includes('mechanic');tab('documents');await refresh();}
async function safe(action:()=>Promise<any>){try{await action();}catch(e){notice((e as Error).message);}}
async function open(id:number|null){reviewReady=false;scheduleReady=false;updateSaveButton();currentDoc=id;requestKey=crypto.randomUUID();tab('review');$('doc-number').textContent=String(id);if(id!==null)$<HTMLImageElement>('original').src=`/api/documents/${id}/original`;$('confirm-form').querySelectorAll('input,textarea,select').forEach(e=>(e as HTMLInputElement).disabled=false);$<HTMLFormElement>('confirm-form').reset();$('fields').replaceChildren();for(const [name,title] of Object.entries(labels)){const label=document.createElement('label');label.textContent=title;const input=document.createElement('input');input.name=name;input.required=['reg_number','brand','model','category','owner'].includes(name);input.maxLength=name==='owner'?400:200;input.oninput=()=>{input.dataset.edited='1';};label.append(input);$('fields').append(label);}setupReviewMode(id===null);await state(true);await loadSchedule();}
async function state(fill=false){if(currentDoc===null){$("job-state").textContent="Ручной ввод — документ не требуется";reviewReady=profile.roles.includes("mechanic");updateSaveButton();return;}const requestedDoc=currentDoc;const data=await api(`/documents/${requestedDoc}/recognition`);if(currentDoc!==requestedDoc)return;renderReviewImages(data.images||[]);const j=data.job;const busy=j&&['queued','processing'].includes(j.status);$('job-state').textContent=(j?({queued:'Ожидание обработчика',processing:'Распознавание',completed:'Черновик готов — сверьте каждое поле',failed:'Распознавание не удалось. Доступен ручной ввод.'} as any)[j.status]:'Ручной ввод')+(j?.error?' · '+j.error:'')+(data.warnings?.length?' · '+data.warnings.join(' '):'')+(data.inspection_id?' · Запись уже сохранена № '+data.inspection_id:'');$('raw-text').textContent=j?.raw_text||'Текст пока отсутствует';$<HTMLButtonElement>('retry').disabled=busy||!!data.inspection_id;$('retry').hidden=!profile.roles.includes('mechanic');reviewReady=!busy&&!data.inspection_id&&profile.roles.includes('mechanic');updateSaveButton();if(fill||!busy&&$('fields').dataset.pending==='1'){for(const field of data.fields){const input=$<HTMLFormElement>('confirm-form').elements.namedItem(field.name) as HTMLInputElement;if(input&&!input.dataset.edited)input.value=field.verified_value??field.original_value??'';}}$('fields').dataset.pending=busy?'1':'0';if(busy)poll=window.setTimeout(()=>safe(()=>state()),2000);}
$<HTMLFormElement>('login-form').onsubmit=e=>{e.preventDefault();const button=(e.target as HTMLFormElement).querySelector('button')!;if(button.disabled)return;button.disabled=true;button.textContent='Входим…';notice('Проверяем данные входа…');safe(async()=>{try{const f=new FormData(e.target as HTMLFormElement);await api('/login',{method:'POST',body:JSON.stringify(Object.fromEntries(f))});await enter();notice('');}finally{button.disabled=false;button.textContent='Войти';}});};
$('logout').onclick=()=>safe(async()=>{await api('/logout',{method:'POST'});location.reload();});
$<HTMLFormElement>('upload-form').onsubmit=e=>{e.preventDefault();safe(async()=>{const button=(e.target as HTMLFormElement).querySelector('button')!;button.disabled=true;try{const result=await api('/documents',{method:'POST',body:new FormData(e.target as HTMLFormElement)});notice(result.duplicate?'Этот комплект СТС уже загружен':'Фотографии СТС загружены');await open(result.id);}finally{button.disabled=false;}});};
$('refresh').onclick=()=>safe(refresh);$('back').onclick=()=>safe(async()=>{tab('documents');await refresh();});
$('retry').onclick=()=>safe(async()=>{await api(`/documents/${currentDoc}/retry`,{method:'POST'});$('fields').querySelectorAll<HTMLInputElement>('input').forEach(input=>{if(!input.value.trim())delete input.dataset.edited;});await state(true);});
$<HTMLFormElement>('confirm-form').onsubmit=e=>{
 e.preventDefault();safe(async()=>{
  const form=e.target as HTMLFormElement;const f=new FormData(form);
  const values=Object.fromEntries(Object.keys(labels).map(k=>[k,String(f.get(k)||'')]));
  const body={request_key:requestKey,values,datetime:f.get('datetime'),result:f.get('result')||null,remarks:f.get('remarks')||'',conclusion:f.get('conclusion')||null};
  $<HTMLButtonElement>('confirm-button').disabled=true;
  try{
   const result=await api(currentDoc===null?'/inspections/manual':`/documents/${currentDoc}/confirm`,{method:'POST',body:JSON.stringify(body)});
   notice('Запись № '+result.id+' сохранена');
   if(currentDoc===null){tab('history');await history();}else await state();
  }catch(error){
   const detail=(error as Error&{detail?:any}).detail;
   if(detail?.appointment){applyAppointment(detail.appointment);requestKey=crypto.randomUUID();}
   throw error;
  }finally{updateSaveButton();}
 });
};
let reviewReady=false,scheduleReady=false,scheduleGeneration=0;
function updateSaveButton(){$<HTMLButtonElement>('confirm-button').disabled=!reviewReady||!scheduleReady;}
function applyAppointment(data:any){
 $<HTMLInputElement>('schedule-date').min=data.today;$<HTMLInputElement>('schedule-date').value=data.date;
 $<HTMLInputElement>('schedule-time').value=data.time;
 ($<HTMLFormElement>('confirm-form').elements.namedItem('datetime') as HTMLInputElement).value=data.datetime;
 $('schedule-info').textContent=(data.moved?'На выбранную дату свободного времени нет. Предложен следующий четверг. ':'')+'Свободных мест в этот день: '+data.free_slots+' из '+data.capacity+'. Время назначается по порядку.';
 $('schedule-error').hidden=true;scheduleReady=true;updateSaveButton();
}
async function loadSchedule(date?:string){
 const generation=++scheduleGeneration;scheduleReady=false;updateSaveButton();$('schedule-info').textContent='Проверяем свободное время…';$('schedule-error').hidden=true;
 try{const data=await api('/schedule'+(date?'?date='+encodeURIComponent(date):''));if(generation===scheduleGeneration)applyAppointment(data);}
 catch(error){if(generation===scheduleGeneration){$('schedule-info').textContent='';$('schedule-error').textContent=(error as Error).message;$('schedule-error').hidden=false;}throw error;}
}
$('schedule-date').onchange=()=>safe(()=>loadSchedule($<HTMLInputElement>('schedule-date').value));
$('schedule-refresh').onclick=()=>safe(()=>loadSchedule($<HTMLInputElement>('schedule-date').value));

async function history(q=''){
 const [vehicles,inspections]=await Promise.all([api('/vehicles?q='+encodeURIComponent(q)),api('/inspections?q='+encodeURIComponent(q))]);
 const name=(v:any)=>[v.brand,v.model].filter(Boolean).join(' ');
 const badge=(text:string,kind='')=>{const el=document.createElement('span');el.className='badge '+kind;el.textContent=text;return el;};
 registryTable('vehicle-list',['Госномер','Марка и модель','Категория','Собственник','VIN','Карточка'],vehicles.map((v:any)=>{
 const link=document.createElement('button');link.textContent='Открыть →';link.setAttribute('aria-label','Открыть карточку '+v.reg_number);link.onclick=()=>safe(()=>openVehicle(String(v.id)));
 const plate=document.createElement('button');plate.className='vehicle-plate';plate.textContent=v.reg_number;plate.onclick=()=>safe(()=>openVehicle(String(v.id)));
 return [plate,name(v),badge(v.category),v.owner,v.vin||'Не указан',link];
 }));
 registryTable('inspection-list',['Дата и время','Транспорт','Собственник','Результат','Заключение','Документ'],inspections.map((i:any)=>{
  const date=String(i.datetime).match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
  const transport=document.createElement('div');const plate=document.createElement('strong');plate.textContent=i.reg_number;const model=document.createElement('small');model.textContent=name(i);transport.append(plate,model);
  const action=document.createElement('button');action.textContent='Открыть →';action.onclick=()=>safe(()=>open(i.document_id));
  return [date?`${date[3]}.${date[2]}.${date[1]}, ${date[4]}`:i.datetime,transport,i.owner,
   !i.result?badge(i.status==='scheduled'?'Запланировано':'Не указан'):badge(i.result==='passed'?'Соответствует':'Не соответствует',i.result==='passed'?'confirmed':'failed'),
   i.conclusion||'—',i.document_id?action:'Не прикреплён'];
 }));
}
function registryTable(id:string,headers:string[],rows:(string|HTMLElement)[][]){
 const box=$(id);box.replaceChildren();if(!rows.length){box.append(row('Записи не найдены'));return;}
 const wrap=document.createElement('div');wrap.className='table-card registry-table';const scroll=document.createElement('div');scroll.className='table-scroll';const table=document.createElement('table');const head=table.createTHead().insertRow();headers.forEach(title=>{const th=document.createElement('th');th.scope='col';th.textContent=title;head.append(th);});const body=table.createTBody();rows.forEach(values=>{const tr=body.insertRow();values.forEach((value,index)=>{const td=tr.insertCell();td.dataset.label=headers[index];if(value instanceof HTMLElement)td.append(value);else td.textContent=value;});});scroll.append(table);wrap.append(scroll);box.append(wrap);
}
$<HTMLFormElement>('search-form').onsubmit=e=>{e.preventDefault();safe(()=>history(String(new FormData(e.target as HTMLFormElement).get('q')||'')));};
async function admin(){const [users,dictionary]=await Promise.all([api('/users'),api('/dictionaries')]);($<HTMLFormElement>('dictionary-form').elements.namedItem('categories') as HTMLInputElement).value=dictionary.categories.join(', ');$('user-list').replaceChildren(...users.map((u:any)=>{const r=row(`${u.username} · ${u.roles} · ${u.active?'Активен':'Отключён'}`);if(u.id!==profile.id){for(const [text,change] of [['Включить / отключить',{active:!u.active}],['Только механик',{roles:['mechanic']}],['Только ответственный',{roles:['manager']}],['Обе роли',{roles:['mechanic','manager']}]] as [string,object][]){const b=document.createElement('button');b.textContent=text;b.onclick=()=>safe(async()=>{await api('/users/'+u.id,{method:'PUT',body:JSON.stringify({active:!!u.active,roles:u.roles.split(','),...change})});await admin();});r.append(b);}}return r;}));}
$<HTMLFormElement>('user-form').onsubmit=e=>{e.preventDefault();safe(async()=>{const f=new FormData(e.target as HTMLFormElement);await api('/users',{method:'POST',body:JSON.stringify({username:f.get('username'),password:f.get('password'),roles:['mechanic','manager'].filter(r=>f.has(r))})});(e.target as HTMLFormElement).reset();notice('Пользователь создан');await admin();});};
$<HTMLFormElement>('dictionary-form').onsubmit=e=>{e.preventDefault();safe(async()=>{const values=String(new FormData(e.target as HTMLFormElement).get('categories')).split(',').map(s=>s.trim());await api('/dictionaries/categories',{method:'PUT',body:JSON.stringify(values)});notice('Справочник сохранён');});};
document.querySelectorAll<HTMLButtonElement>('[data-tab]').forEach(b=>b.onclick=()=>safe(async()=>{tab(b.dataset.tab!);if(b.dataset.tab==='history')await history();if(b.dataset.tab==='admin')await admin();if(b.dataset.tab==='documents')await refresh();}));
$('document-search').oninput=renderDocuments;document.querySelectorAll<HTMLButtonElement>('[data-filter]').forEach(b=>b.onclick=()=>{documentFilter=b.dataset.filter!;document.querySelectorAll('[data-filter]').forEach(x=>x.classList.toggle('active',x===b));renderDocuments();});
for(const [name,title,preview] of [['file','file-name','file-preview'],['owner_file','owner-file-name','owner-file-preview']]){
 const input=document.querySelector<HTMLInputElement>(`#upload-form input[name="${name}"]`)!;let url='';
 input.onchange=()=>{if(url)URL.revokeObjectURL(url);const file=input.files?.[0];input.setCustomValidity(file&&file.size>10*1024*1024?'Размер каждой фотографии должен быть не более 10 МБ':'');$(title).textContent=file?.name||(name==='file'?'Выбрать фотографию':'Выбрать вторую фотографию (необязательно)');const image=$<HTMLImageElement>(preview);image.hidden=!file;if(file){url=URL.createObjectURL(file);image.src=url;}else image.removeAttribute('src');};
}
function renderReviewImages(images:any[]){
 const box=$('review-photo-tabs');const key=images.map(p=>p.id+':'+p.label).join('|');if(box.dataset.key===key)return;box.dataset.key=key;box.replaceChildren();
 const selected=$<HTMLImageElement>('original').getAttribute('src');
 const choose=(photo:any)=>{$<HTMLImageElement>('original').src=photo.url;$<HTMLImageElement>('original').alt=photo.label;box.querySelectorAll<HTMLButtonElement>('button').forEach(b=>b.classList.toggle('active',b.dataset.url===photo.url));};
 for(const photo of images){const button=document.createElement('button');button.type='button';button.textContent=photo.label;button.dataset.url=photo.url;button.onclick=()=>choose(photo);box.append(button);}
 if(images.length)choose(images.find(p=>p.url===selected)||images[0]);
}
const manualButton=document.createElement('button');manualButton.type='button';manualButton.className='secondary manual-button';manualButton.textContent='＋ Добавить вручную без документа';manualButton.onclick=()=>safe(()=>open(null));$('upload-box').append(manualButton);
function setupReviewMode(manual:boolean){
 const review=document.querySelector<HTMLElement>('.review')!;review.classList.toggle('manual-mode',manual);(review.firstElementChild as HTMLElement).hidden=manual;$('retry').hidden=manual;
 $('doc-number').textContent=manual?'— ручной ввод':String(currentDoc);
 const checkbox=document.querySelector<HTMLInputElement>('#confirm-form input[type=checkbox]')!;
 if(checkbox.parentElement?.lastChild)checkbox.parentElement.lastChild.textContent=manual?'Я проверил введённые реквизиты':'Я сверил реквизиты с фотографиями СТС';
}
safe(async()=>{try{await enter();}catch{ $('login').hidden=false; }});

let vehicleCard:any;
const vehicleLabels:Record<string,string> = {reg_number:'Государственный номер',brand:'Марка',model:'Модель',category:'Категория',owner:'Собственник',vin:'VIN'};
async function openVehicle(id:string){
 const data=await api('/vehicles/'+encodeURIComponent(id));vehicleCard=data;notice('');tab('vehicle-card');renderVehicle();
}
function renderVehicle(){
 const v=vehicleCard.vehicle;
 $('vehicle-title').textContent=v.reg_number;
 $('vehicle-subtitle').textContent=[v.brand,v.model].filter(Boolean).join(' ');
 $('vehicle-form').hidden=true;$('vehicle-values').hidden=false;$('vehicle-edit').hidden=false;
 $('vehicle-fields-heading').textContent='Реквизиты транспорта';
 const list=$('vehicle-values');list.replaceChildren();
 for(const [key,title] of Object.entries(vehicleLabels)){
  if(key==='brand'&&v.source==='legacy')continue;
  const term=document.createElement('dt');term.textContent=title;
  const value=document.createElement('dd');value.textContent=v[key]||'Не указан';list.append(term,value);
 }
 renderVehiclePhoto();
 registryTable('vehicle-inspections',['Дата и время','Результат','Заключение'],vehicleCard.inspections.map((i:any)=>{
  const date=String(i.datetime).match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/);
  return [date?`${date[3]}.${date[2]}.${date[1]}, ${date[4]}`:i.datetime,i.result?i.result==='passed'?'Соответствует':'Не соответствует':'Не указан',i.conclusion||'—'];
 }));
}
function renderVehiclePhoto(){
 const box=$('vehicle-photo');box.replaceChildren();
 const empty=()=>{box.replaceChildren();const state=document.createElement('div');state.className='vehicle-photo-empty';const title=document.createElement('strong');title.textContent='Фотография не прикреплена';const text=document.createElement('p');text.textContent=vehicleCard.photo_state==='legacy'?'Запись добавлена в прежнем реестре. Фотография СТС для неё не сохранилась.':'Для этой записи нет доступной фотографии СТС. Документ мог быть не прикреплён или не сохранился.';state.append(title,text);box.append(state);};
 if(!vehicleCard.photos.length){empty();return;}
 const frame=document.createElement('button');frame.type='button';frame.className='vehicle-photo-button';frame.setAttribute('aria-label','Увеличить фотографию СТС');
 const img=document.createElement('img');img.alt='Фотография СТС';img.onerror=empty;frame.append(img);
 const hint=document.createElement('p');hint.textContent='Нажмите на фото, чтобы увеличить';box.append(frame,hint);
 let selected=vehicleCard.photos[0];
 const show=(photo:any)=>{selected=photo;img.src=photo.url;};show(selected);
 frame.onclick=()=>{$<HTMLImageElement>('photo-large').src=selected.url;$<HTMLDialogElement>('photo-dialog').showModal();};
 if(vehicleCard.photos.length>1){const select=document.createElement('select');select.setAttribute('aria-label','Выберите фотографию документа');for(const photo of vehicleCard.photos){const option=document.createElement('option');option.value=String(photo.id);option.textContent=photo.label||'Документ № '+photo.document_id;select.append(option);}select.onchange=()=>show(vehicleCard.photos.find((p:any)=>String(p.id)===select.value));box.append(select);}
}
$('photo-close').onclick=()=>$<HTMLDialogElement>('photo-dialog').close();
$('vehicle-back').onclick=()=>safe(async()=>{tab('history');await history($<HTMLInputElement>('search-form').querySelector<HTMLInputElement>('input')!.value);});
$('vehicle-delete').onclick=()=>{
 const card=vehicleCard;
 if(!confirm(`Удалить карточку ${card.vehicle.reg_number} и все связанные записи осмотров?\nЗанятое время освободится. Загруженные документы сохранятся в разделе «Документы».`))return;
 const button=$<HTMLButtonElement>('vehicle-delete');button.disabled=true;
 safe(async()=>{try{
  await api('/vehicles/'+encodeURIComponent(card.vehicle.id),{method:'DELETE',body:JSON.stringify({version:card.version})});
  vehicleCard=undefined;tab('history');await history('');notice('Запись удалена. Время в расписании освобождено');
 }finally{button.disabled=false;}});
};
$('vehicle-edit').onclick=()=>{
 const v=vehicleCard.vehicle;const fields=$('vehicle-fields');fields.replaceChildren();
 for(const [name,title] of Object.entries(vehicleLabels)){
  if(name==='brand'&&v.source==='legacy')continue;
  const label=document.createElement('label');label.textContent=name==='model'&&v.source==='legacy'?'Марка и модель':title;
  const input=name==='owner'?document.createElement('textarea'):document.createElement('input');input.name=name;input.value=v[name]||'';input.maxLength=name==='owner'?400:200;input.required=['reg_number','model','category','owner'].includes(name);label.append(input);fields.append(label);
 }
 $('vehicle-values').hidden=true;$('vehicle-form').hidden=false;$('vehicle-edit').hidden=true;$('vehicle-error').hidden=true;$('vehicle-fields-heading').textContent='Редактирование реквизитов';fields.querySelector<HTMLInputElement>('input')?.focus();
};
$('vehicle-cancel').onclick=renderVehicle;
$<HTMLFormElement>('vehicle-form').onsubmit=e=>{
 e.preventDefault();const button=$<HTMLButtonElement>('vehicle-save');button.disabled=true;$('vehicle-error').hidden=true;
 const values=Object.fromEntries(new FormData(e.target as HTMLFormElement));
 if(vehicleCard.vehicle.source==='legacy')values.brand=vehicleCard.vehicle.brand||'';
 api('/vehicles/'+encodeURIComponent(vehicleCard.vehicle.id),{method:'PUT',body:JSON.stringify({version:vehicleCard.version,values})}).then(data=>{vehicleCard=data;renderVehicle();notice('Изменения сохранены');}).catch((error:Error)=>{$('vehicle-error').textContent=error.message;$('vehicle-error').hidden=false;$('vehicle-error').scrollIntoView({block:'nearest'});}).finally(()=>{button.disabled=false;});
};

export {};
