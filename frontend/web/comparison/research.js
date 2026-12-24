"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const el = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  function group(cls, ...nodes) {
    const n = el("div", null, cls);
    n.append(...nodes.filter(node => node != null));
    return n;
  }
  function button(label, fn, cls) {
    const n = el("button", label, cls);
    n.onclick = fn;
    return n;
  }
  const pages = {
    home:["Главная","M3 10 12 3 21 10V21H14V14H10V21H3Z"],
    studies:["Исследования","M3 4H9Q12 4 12 7Q12 4 15 4H21V20H15Q12 20 12 22Q12 20 9 20H3ZM12 7V21"],
    runs:["Прогоны","M8 5H21M8 12H21M8 19H21M3 5H4M3 12H4M3 19H4"],
    data:["Данные","M3 6C3 1 21 1 21 6S3 11 3 6V18C3 23 21 23 21 18V6M3 12C3 17 21 17 21 12"],
    training:["Обучение","M2 9 12 4 22 9 12 14ZM6 12V17L12 20 18 17V12M22 9V16"],
    forecasts:["Прогнозы","M3 4V20H21M5 16 10 10 14 13 21 5M16 5H21V10"],
    overview:["Обзор стратегии","M5 3V7M3 7H7V14H3ZM5 14V19M12 6V12M10 12H14V18H10ZM12 18V22M19 2V5M17 5H21V11H17ZM19 11V16"],
    analysis:["Анализ стратегии","M3 20H21M6 16V10M12 16V4M18 16V8"],
    compare:["Сравнение","M3 7H20L16 3M21 17H4L8 21"],
    settings:["Настройки","M3 6H8M12 6H21M3 12H14M18 12H21M3 18H6M10 18H21M8 4H12V8H8ZM14 10H18V14H14ZM6 16H10V20H6Z"]
  };
  const labels = {home:"Исследования",data:"Данные и модели",overview:"Торговля",compare:"Аналитика",settings:"Система"};
  const types = {train:"Обучение",forecast:"Прогноз",simulation:"Симуляция"};
  const scale = v => ({standard:"Стандартизация",none:"Исходная шкала",minmax:"Min–max"})[v] || "Шкала неизвестна";
  const name = i => [types[i.type],i.algorithm,i.label,i.symbol,i.timeframe].filter(Boolean).join(" · ");
  const prefix = "tradebot.research.v1.";
  const notice = text => { $("notice").textContent = text; };
  function read(k, def) {
    try { return JSON.parse(localStorage.getItem(prefix+k)) ?? def; } catch { return def; }
  }
  function write(k, v) {
    try { localStorage.setItem(prefix+k,JSON.stringify(v)); }
    catch { notice("Браузер не сохранил изменения. Проверьте доступность локального хранилища."); }
  }
  const hash = obj => {
    const p = new URLSearchParams();
    for (const [k,v] of Object.entries(obj).sort()) if(v !== "" && v != null) p.set(k,v);
    return "#" + p;
  };
  const parse = h => Object.fromEntries(new URLSearchParams(h.slice(1)));
  function link(label, obj, cls) {
    const a=el("a",label,cls);
    a.href=hash(obj);
    return a;
  }
  async function get(url) {
    const res=await fetch(url);
    const value=await res.json();
    if (!res.ok) throw Error(value.error || "Данные недоступны.");
    return value;
  }
  let items=[], studies={items:[]}, warnings=[], state={}, serial=0, updated="";
  const byKey=k => items.find(i=>i.key===k);
  const studyBy=id => studies.items.find(i=>i.id===id);
  const related=i => studies.items.filter(s=>s.runs.includes(i.key) || (i.type==="simulation" && s.runs.includes(i.parent)));
  const runState=key=>({page:"runs",key});
  const unread=i=>i.status==="completed" && !read("seen."+i.key,false);
  function mark(keys,seen) {
    for(const k of keys) write("seen."+k,seen);
    badges();
  }
  function remember(kind,id) {
    write(kind,[id,...read(kind,[]).filter(s=>s!==id)].slice(0,20));
  }
  function favorites() {return read("favorites",[]);}
  const isFavorite = o => favorites().some(f=>f.href===hash(o));
  function favorite(obj,label) {
    const href=hash(obj), old=favorites(), found=isFavorite(obj);
    write("favorites",found ? old.filter(f=>f.href!==href) : [{href,label},...old]);
    badges();
    return !found;
  }
  let temporaryCart=[];
  const cart=()=> {
    try {
      const result = JSON.parse(sessionStorage.getItem(prefix+"cart") || "[]");
      return Array.isArray(result) ? result : [];
    } catch {return temporaryCart;}
  };
  function setCart(keys) {
    temporaryCart=[...new Set(keys)];
    try {sessionStorage.setItem(prefix+"cart",JSON.stringify(temporaryCart));}
    catch {notice("Браузер ограничил хранение подборки.");}
    badges();
  }
  function add(key) {
    if(!byKey(key))return;
    const existing=cart();
    setCart([...existing,key]);
    notice(existing.includes(key) ? "Уже в подборке." : "Результат добавлен в подборку.");
  }
  function describe(s) {
    const i=byKey(s.key), st=studyBy(s.study);
    return [pages[s.page]?.[0],st && st.id+" · "+st.title,i && name(i),i && scale(i.scaling),i?.id.slice(0,8),
      s.page==="compare" && (s.pair||"").split(",").map(k=>byKey(k)?.label || byKey(k)?.id.slice(0,8)).filter(Boolean).join(" / "),
      s.rule,s.at?.replace("T"," ").slice(0,16)].filter(Boolean).join(" · ");
  }
  const go = obj => {location.hash=hash(obj.page && obj.page!==state.page ? obj : {...state,...obj});};
  const openRun=key=>{location.hash=hash(runState(key));};
  function openView(key,rule,section="overview",at) {
    const i=byKey(key);
    if(!i || i.type!=="simulation")return;
    if(!rule && i.variants.length!==1) {
      location.hash=hash({page:"runs",key,tab:"results",section});
      return;
    }
    const p=new URLSearchParams({section,rule:rule||i.variants[0]});
    if(at)p.set("at",at);
    location.href="/viewer?"+p+"#"+encodeURIComponent(i.id);
  }
  function badges() {
    const n=items.filter(unread).length;
    $("count").textContent=n||"";
    $("cart").textContent="Подборка ("+cart().length+")";
    $("pin").textContent=isFavorite(state)?"Убрать из избранного":"В избранное";
    $("pin").hidden=["home","settings"].includes(state.page);
    $("clock").textContent="Локальный стенд · МСК"+(updated?" · "+updated:"");
  }
  function buildMenu() {
    for(const [id,[title,d]] of Object.entries(pages)) {
      if(labels[id])$("menu").append(el("small",labels[id]));
      const a=link(title,{page:id});
      a.dataset.page=id;
      const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
      const path=document.createElementNS(svg.namespaceURI,"path");
      svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");
      path.setAttribute("d",d);svg.append(path);a.prepend(svg);
      if(id==="runs"){const b=el("b");b.id="count";a.append(b);}
      $("menu").append(a);
    }
  }
  function home(root) {
    const last=read("last",null), s=last && parse(last.href);
    const missing=s && ((s.key && !byKey(s.key)) || (s.study && !studyBy(s.study)) ||
      (s.pair && s.pair.split(",").some(k=>!byKey(k))));
    const lead=group("panel continue");
    if(missing)root.append(el("p","Часть предыдущего просмотра недоступна. Проверьте каталог или верните исходные файлы.","warn"));
    const studiesLink=s?.study || (s?.key && byKey(s.key) && related(byKey(s.key))[0]?.id);
    const desc=group("fill",el("small",s?"Последний просмотр":"Рабочее пространство"),
      el("h2",s?last.label:"С чего начать исследование"),
      el("p",s?"Сохранены выбранный раздел и параметры просмотра.":"Откройте вопрос из журнала или выберите готовый результат.","muted"));
    lead.append(desc,group("actions",s?link("Продолжить",s,"btn primary"):link("Открыть исследования",{page:"studies"},"btn primary"),
       link(s?(studiesLink?"Открыть исследование":"Исследования"):"Все прогоны",s?{page:"studies",study:studiesLink||""}:{page:"runs"},"btn")));
    root.append(lead);
    const left=group("stack"),right=group("stack");
    root.append(group("homeGrid",left,right));
    function block(parent,title,all) {
      const n=group("panel",group("row",el("h2",title,"fill"),all && link("Все",{page:all})));
      parent.append(n);return n;
    }
    function line(parent,title,subtitle,obj) {
      const l=link(title,obj);
      if(subtitle)l.append(el("small",subtitle));
      parent.append(group("homeLine",l));
    }
    const recent=read("studies",[]).map(studyBy).filter(Boolean);
    const ss=block(left,recent.length?"Недавние исследования":"Журнал исследований","studies");
    for(const st of (recent.length?recent:studies.items).slice(0,4))
      line(ss,st.id+" · "+st.title,[st.direction,st.period].filter(Boolean).join(" · "),{page:"studies",study:st.id});
    if(!studies.items.length)ss.append(el("p",studies.warnings?.[0]||"Записи пока не найдены.","muted"));
    const rr=block(left,"Недавние прогоны","runs");
    const opened=read("runs",[]).map(byKey).filter(Boolean).slice(0,5);
    for(const i of opened)line(rr,name(i),scale(i.scaling)+" · "+i.id.slice(0,8),runState(i.key));
    if(!opened.length) {
      rr.append(el("p","Открытые прогоны появятся здесь. В каталоге доступны","muted"));
      for(const [t,label] of Object.entries(types))line(rr,label+" · "+items.filter(i=>i.type===t).length,"",{page:"runs",type:t});
    }
    const tr=block(right,"Текущее обучение","training");
    const active=items.filter(i=>i.type==="train" && i.status!=="completed");
    for(const i of active) {
      const stamp=i.updated_at && new Date(i.updated_at).toLocaleString("ru-RU",{timeZone:"Europe/Moscow"});
      line(tr,name(i),[i.status==="running"?"Выполняется":"Состояние не подтверждено",
        i.updated_artifact,stamp].filter(Boolean).join(" · "),runState(i.key));
    }
    if(!active.length)tr.append(el("p","Незавершённых обучений в каталоге нет.","muted"));
    const ww=block(right,"Предупреждения");
    const seen=new Set();
    for(const msg of warnings)ww.append(el("p",msg,"warn"));
    for(const i of items)for(const msg of i.warnings){
      const id=(i.forecast_id || i.key)+msg;
      if(seen.has(id)||seen.size>=4)continue;
      seen.add(id);line(ww,msg,name(i)+" · "+i.id.slice(0,8),{...runState(i.key),tab:"checks"});
    }
    if(!seen.size&&!warnings.length)ww.append(el("p","В каталоге нет предупреждений.","muted"));
    const ff=block(right,"Избранное");
    for(const f of favorites()){
      const obj=parse(f.href);
      ff.append(group("homeLine",link(f.label,obj),button("Убрать",()=>{favorite(obj,f.label);render();})));
    }
    if(!favorites().length)ff.append(el("p","Закрепите исследование, прогон или выбранную точку с помощью кнопки «В избранное».","muted"));
  }
  function settings(root) {
    const check=el("input");check.type="checkbox";check.checked=read("resume",false);
    check.onchange=()=>write("resume",check.checked);
    const l=el("label");l.append(check," Открывать последний просмотр при запуске");
    root.append(group("panel stack",el("h2","Начало работы"),l,el("p","История и отметки хранятся в этом браузере для текущего адреса. У каждой вкладки своя подборка.","muted"),
      link("Настройки графиков в B04",{page:"overview"})));
  }
  let loading;
  async function refresh() {
    if(loading)return loading;
    $("refresh").disabled=true;
    loading=Promise.all([get("/api/runs"),get("/api/studies")]).then(([r,s])=>{
      items=r.items;studies=s;warnings=[...r.warnings,...s.warnings];
      updated=new Date().toLocaleTimeString("ru-RU",{timeZone:"Europe/Moscow",hour:"2-digit",minute:"2-digit"});
    }).finally(()=>{loading=null;$("refresh").disabled=false;});
    return loading;
  }
  async function render() {
    const token=++serial;
    const raw=parse(location.hash);
    const page=Object.hasOwn(pages,raw.page)?raw.page:"home";
    state={...raw,page};
    const s=state;
    $("page").textContent=pages[page][0];document.title="TradeBot · "+pages[page][0];
    for(const a of $("menu").children)if(a.dataset.page){
      if(a.dataset.page===page)a.setAttribute("aria-current","page");else a.removeAttribute("aria-current");
    }
    const root=group("stack");$("content").replaceChildren(root);
    notice("");badges();
    try {
      if(loading){root.textContent="Читаем локальный каталог…";await loading;if(token!==serial)return;root.replaceChildren();badges();}
      const ctx={root,state:s,items,studies,go,add,isFavorite,favorite,openRun,openView,byKey,related,cart,setCart,notice,
        openData:(key,at)=>{location.hash=hash({page:"data",key,at});},types,scale,name,mark,unread,render,get,el,group,button,link,hash,read,write};
      if(s.study && !studyBy(s.study))throw Error("Запись исследования недоступна. Обновите каталог.");
      if(s.key && !byKey(s.key))throw Error("Выбранный результат недоступен. Обновите каталог или проверьте хранилище.");
      if(page==="home")home(root);
      else if(page==="settings")settings(root);
      else if(page==="studies")await window.renderStudies(ctx);
      else if(page==="data")await window.renderMarketData(ctx);
      else await window.renderRuns(ctx);
      if(token!==serial)return;
      if(page==="studies"&&s.study)remember("studies",s.study);
      if(s.key && ["runs","training","forecasts","data"].includes(page)){
        remember("runs",s.key);
        if(byKey(s.key).status==="completed")mark([s.key],true);
      }
      if(!["home","settings"].includes(page))write("last",{href:hash(s),label:describe(s)});
      badges();
    } catch (e) {
      root.replaceChildren(group("panel stack",el("h2","Не удалось открыть просмотр"),el("p",e.message,"warn"),
        group("actions",button("Обновить каталог",reload),link("К прогонам",{page:"runs"}))));
    }
  }
  function reload(){refresh();render();}
  $("refresh").onclick=reload;
  $("pin").onclick=()=>{favorite(state,describe(state));if(state.page==="studies")render();};
  function theme(light) {
    document.documentElement.classList.toggle("light",light);
    $("theme").textContent=light?"Тёмная тема":"Светлая тема";
  }
  $("theme").onclick=()=>{
    const light=!document.documentElement.classList.contains("light");theme(light);localStorage.setItem("light",String(light));
  };
  theme(localStorage.getItem("light")==="true");
  if(/^#[a-f0-9]{32}$/i.test(location.hash)){location.replace("/viewer"+location.hash);return;}
  if(!location.hash && read("resume",false) && read("last",null))
    history.replaceState(null,"",read("last").href);
  buildMenu();
  window.addEventListener("hashchange",render);
  window.addEventListener("storage",badges);
  // Перечитываем только сводки на Главной. Не сбрасываем прокрутку и выбор без изменений.
  setInterval(async ()=>{
    if(document.hidden || state.page!=="home" || loading)return;
    const token=serial;
    try {
      const r=await get("/api/runs");
      if(token!==serial || loading)return;
      if(JSON.stringify(r.items)!==JSON.stringify(items) ||
        JSON.stringify([...r.warnings,...studies.warnings])!==JSON.stringify(warnings)){
        items=r.items;warnings=[...r.warnings,...studies.warnings];
        updated=new Date().toLocaleTimeString("ru-RU",{timeZone:"Europe/Moscow",hour:"2-digit",minute:"2-digit"});
        render();
      }
    } catch {if(token===serial)notice("Нет связи с каталогом. Показаны последние доступные сведения.");}
  },15000);
  reload();
})();
