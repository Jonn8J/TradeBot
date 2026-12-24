"use strict";
(() => {
  const tabs={passport:"Паспорт",params:"Параметры",data:"Данные",links:"Связи",results:"Результаты",files:"Файлы",checks:"Проверки"};
  const statuses={completed:"Завершён",unknown:"Неизвестно",interrupted:"Прерван",running:"Выполняется",error:"Ошибка"};
  const fields={mae_bps:"MAE, б.п.",zero_mae_bps:"MAE нулевого прогноза",brier:"Brier",reference_brier:"Brier ориентира",
    decisions:"Прогнозов",scored_next:"Оценено доходностей",scored_buy:"Оценено событий роста",bars:"Свечей",warmup:"Прогрев",gap:"Разрывы",
    unscored_buy:"Без факта роста",unscored_next:"Без факта доходности",fit_seconds:"Последний запуск B01, с",predict_seconds:"Прогнозирование, с",
    history_count:"Свечей истории",history_sha256:"SHA-256 истории",test_sha256:"SHA-256 проверки",return_percent:"Доходность, %",
    max_drawdown_percent:"Просадка, %",closed_trades:"Закрыто позиций",technical_closes:"Технических закрытий",commission_paid:"Комиссии, ₽",
    slippage_paid:"Проскальзывание, ₽",entry_threshold:"Порог BUY",training_symbol:"Инструмент обучения",training_id:"ID обучения",
    forecast_id:"ID прогноза",algorithm:"Алгоритм",lookback:"Входное окно",symbol:"Инструмент",timeframe:"Таймфрейм",source:"Источник",
    best_epoch:"Лучшая эпоха",best_iteration:"Лучшая итерация",features:"Признаки",scaling:"Шкала",seed:"Seed",research_status:"Тип проверки"};
  const fmt=x=>x==null||x===""?"Нет сведений":typeof x==="number"?x.toLocaleString("ru-RU",{maximumFractionDigits:8}):
    Array.isArray(x)?x.join(", ")||"Нет сведений":typeof x==="boolean"?(x?"Да":"Нет"):String(x);
  const title=i=>i.id.slice(0,8);
  const runState=(key,tab)=>({page:"runs",key,tab});
  function helpers(c) {
    const {el,group,button,link,items,notice}=c;
    function props(obj) {
      const dl=el("dl",null,"props");
      for(const [k,v] of Object.entries(obj))dl.append(el("dt",fields[k]||k),el("dd",fmt(v)));
      return dl;
    }
    function table(headers,rows,cls) {
      const t=el("table",null,cls),head=t.createTHead().insertRow(),body=t.createTBody();
      for(const header of headers){
        const cell=el("th");cell.append(header);head.append(cell);
      }
      for(const cells of rows) {
        const tr=body.insertRow();
        for(const v of cells)tr.insertCell().append(v instanceof Node?v:fmt(v));
      }
      return group("tablewrap",t);
    }
    function raw(label,obj){
      const d=el("details");d.append(el("summary",label),el("pre",JSON.stringify(obj,null,2)));return d;
    }
    function select(label,values,value,fn){
      const s=el("select");s.setAttribute("aria-label",label);
      for(const [v,t] of values)s.add(new Option(t,v));
      s.value=value||"";s.onchange=()=>fn(s.value);return s;
    }
    function copy(text) {
      navigator.clipboard.writeText(text).then(()=>notice("Скопировано.")).catch(()=>notice("Разрешите копирование в браузере."));
    }
    return {props,table,raw,select,copy,children:i=>items.filter(j=>j.parent===i.key),
      ref:i=>link(c.name(i)+" · "+title(i),runState(i.key)),
      action:(i)=>button("К сравнению",()=>c.add(i.key))};
  }
  function catalog(c,h) {
    const {root,items,state:s,el,group,link,button,go,unread,types,scale,byKey,related,isFavorite}=c;
    const mode={training:"train",forecasts:"forecast",overview:"simulation",analysis:"simulation"}[s.page];
    const type=mode||s.type;
    const filters=group("row");
    const q=el("input",null,"fill");q.type="search";q.placeholder="ID, эксперимент, модель, тикер или параметр";q.value=s.q||"";
    q.setAttribute("aria-label","Поиск прогонов");
    const area=group("stack"), selected=new Set();
    function pick(name,caption,options,parent=filters){
      const list=Object.entries(options);
      parent.append(h.select(caption,[["",caption],...list],s[name],v=>go({[name]:v})));
    }
    const unique=k=>Object.fromEntries([...new Set(items.map(i=>i[k]).filter(x=>x!=null))].map(x=>[x,x]));
    if(!mode){
      const t=group("tabs runTabs");
      for(const [k,label] of Object.entries({"":"Все",...types})){
        const n=items.filter(i=>!k||i.type===k).length;
        t.append(button(label+" · "+n,()=>go({type:k}),k===(type||"")?"active":""));
      }
      root.append(t);
    }
    filters.append(q);
    pick("model","Все модели",unique("algorithm"));
    pick("study","Все исследования",Object.fromEntries(c.studies.items.filter(r=>r.runs.length).map(r=>[r.id,"Опыт "+r.id])));
    pick("view","Все записи",{unread:"Непросмотренные",pins:"Избранное",warnings:"С предупреждениями",tree:"По цепочкам"});
    const more=el("details");more.append(el("summary","Дополнительные фильтры"));
    const extra=group("row");more.append(extra);
    for(const [k,label] of [["symbol","Инструмент"],["timeframe","Таймфрейм"],["source","Источник"],["seed","Seed"],["lookback","Окно"],["training_symbol","Обучение на"]])
      pick(k,label,unique(k),extra);
    pick("scaling","Шкала",Object.fromEntries(Object.keys(unique("scaling")).map(k=>[k,scale(k)])),extra);
    pick("status","Состояние",statuses,extra);
    pick("links","Связи",{orphan:"Без исследования",leaf:"Без последующих запусков",standalone:"Нет исходного запуска"},extra);
    pick("feature","Признак",Object.fromEntries(items.flatMap(i=>i.features||[]).map(v=>[v,v])),extra);
    pick("period","Период",Object.fromEntries(items.flatMap(i=>[0,1,2].map(n=>interval(i,n))).filter(Boolean).map(v=>[v,v])),extra);
    function interval(i,n){
      if(!i.dates?.[n+1] || i.type==="train"&&n===2)return "";
      return ["Обучение","Валидация","Проверка"][n]+" · "+i.dates[n]+" — "+(n===1&&i.validation_end||i.dates[n+1]);
    }
    pick("variant","Стратегия",Object.fromEntries(items.flatMap(i=>i.variants).map(v=>[v,v])),extra);
    pick("sort","Сортировка",{created_at:"Дата создания ↓",algorithm:"Алгоритм",type:"Операция",fit_seconds:"Длительность обучения ↓",mae_bps:"MAE ↑",brier:"Brier ↑"},extra);
    filters.append(link("Сбросить",{page:s.page}));
    root.append(group("panel stack",filters,more),area);
    function draw(){
      const term=q.value.trim().toLowerCase();
      const list=items.filter(i=>{
        if(type && i.type!==type || s.model && i.algorithm!==s.model || s.study && !related(i).some(r=>r.id===s.study))return false;
        if(["symbol","timeframe","source","seed","lookback","training_symbol","scaling","status"].some(k=>s[k]&&String(i[k])!==s[k]))return false;
        if(s.view==="unread"&&!unread(i)||s.view==="pins"&&!isFavorite(runState(i.key))||s.view==="warnings"&&!i.warnings.length)return false;
        if(s.links==="orphan"&&related(i).length||s.links==="leaf"&&h.children(i).length||s.variant&&!i.variants.includes(s.variant))return false;
        if(s.links==="standalone"&&i.parent || s.feature&&!i.features?.includes(s.feature) || s.period&&![0,1,2].some(n=>interval(i,n)===s.period))return false;
        return !term || [i.id,i.label,types[i.type],i.algorithm,i.symbol,i.scaling,i.source,...i.dates,...i.features,...i.variants,
          ...related(i).map(r=>r.id+" "+r.title)].join(" ").toLowerCase().includes(term);
      });
      const order=i=>i.type==="train"?[i.key]:i.type==="forecast"?[i.parent||i.key,i.key]:[byKey(i.parent)?.parent||i.parent||i.key,i.parent,i.key];
      list.sort((a,b)=>{
        if(s.view==="tree")return order(a).join("/").localeCompare(order(b).join("/"));
        if(["fit_seconds","mae_bps","brier"].includes(s.sort)){
          const d=s.sort==="fit_seconds"?-1:1;
          const value=i=>i.metrics[s.sort]==null?Infinity:d*i.metrics[s.sort];
          return value(a)-value(b);
        }
        if(["type","algorithm"].includes(s.sort))return String(a[s.sort]).localeCompare(String(b[s.sort]));
        return (b.created_at||"").localeCompare(a.created_at||"") || c.name(a).localeCompare(c.name(b));
      });
      area.replaceChildren();selected.clear();
      const info=group("row",el("strong","Найдено "+list.length+" из "+items.length,"fill"),el("span","Непросмотренные · "+list.filter(unread).length,"muted"));
      area.append(info);
      if(!list.length){area.append(el("p","Подходящих запусков нет. Измените условия или обновите каталог.","muted"));return;}
      const actions=group("row");actions.hidden=true;
      const all=el("input");all.type="checkbox";all.setAttribute("aria-label","Выбрать все найденные");
      const boxes=[];
      function update(){
        actions.replaceChildren();
        all.checked=selected.size===list.length;
        all.indeterminate=selected.size>0&&!all.checked;
        actions.hidden=!selected.size;
        if(!selected.size)return;
        const keys=[...selected];
        const pin=()=>{for(const k of keys)if(!isFavorite(runState(k)))c.favorite(runState(k),c.name(byKey(k))+" · "+title(byKey(k)));draw();};
        actions.append(el("strong","Выбрано "+keys.length),button("К сравнению",()=>{c.setCart([...c.cart(),...keys]);c.notice("Подборка обновлена.");}),
          button("Просмотрено",()=>{c.mark(keys,true);draw();}),button("Не просмотрено",()=>{c.mark(keys,false);draw();}),
          button("Закрепить",pin),button("Копировать ID",()=>h.copy(keys.map(k=>byKey(k).id).join("\n"))));
      }
      all.onchange=()=>{selected.clear();for(const b of boxes){b.checked=all.checked;if(b.checked)selected.add(b.value);}update();};
      const rows=list.map(i=>{
        const cb=el("input");cb.type="checkbox";cb.value=i.key;cb.setAttribute("aria-label","Выбрать "+title(i));boxes.push(cb);
        cb.onchange=()=>{if(cb.checked)selected.add(i.key);else selected.delete(i.key);update();};
        const loc=mode==="simulation"?{...runState(i.key,"results"),section:s.page}:runState(i.key);
        const a=link(types[i.type]+(i.label?" · "+i.label:""),loc);
        if(unread(i)){const dot=el("span",null,"unread");dot.title="Не просмотрено";a.prepend(dot);}
        a.append(el("small",title(i)));
        const indent=s.view==="tree"?"　".repeat(order(i).length-1):"";
        if(s.view==="tree"&&i.parent)a.append(el("small","Из "+i.parent.split(":")[1].slice(0,8)));
        const model=group("",el("strong",i.algorithm||"—"),el("small",scale(i.scaling)));
        const time=i.created_at?new Date(i.created_at).toLocaleString("ru-RU",{timeZone:"Europe/Moscow",dateStyle:"short",timeStyle:"short"}):"—";
        return [cb,group("",indent,a),model,i.symbol+" · "+i.timeframe,related(i).map(r=>r.id).join(", ")||"—",
          group("",statuses[i.status]||"Неизвестно",i.warnings.length?el("small","Есть замечания","warn"):null),time,h.action(i)];
      });
      area.append(actions,group("panel",h.table([all,"Операция / ID","Модель","Данные","Опыт","Состояние","Создано · МСК",""],rows,"runlist")));
    }
    q.oninput=()=>{s.q=q.value;history.replaceState(null,"",c.hash(s));draw();};
    draw();
  }
  function results(c,h,i,d,target){
    const {button,group,el,openView,state}=c;
    if(i.type==="simulation"){
      target.append(h.table(["Правило","Доходность, %","Просадка, %","Сделки","Технические","Комиссии, ₽","Проскальзывание, ₽"],
        Object.entries(d.results).map(([rule,m])=>[button(rule,()=>openView(i.key,rule,state.section==="analysis"?"analysis":"overview",state.at),"minilink"),
          m.return_percent,m.max_drawdown_percent,m.closed_trades,m.technical_closes,m.commission_paid,m.slippage_paid])));
      target.append(el("p","Выберите правило, чтобы открыть его в B04. Проскальзывание уже учтено в цене.","muted"));
    }else if(i.type==="train"){
      for(const [task,obj] of Object.entries(d.results)){
        target.append(el("h3",task==="p_buy"?"Вероятность роста · Log loss":"Следующая доходность · MSE"),
          h.props({"Выбранный шаг":obj.best_epoch??obj.best_iteration,"Шагов":obj.history?.length,"Размер весов, байт":obj.weights_bytes}));
        if(obj.history?.length)target.append(h.raw("История обучения и валидации",obj.history));
      }
      if(!Object.keys(d.results).length)target.append(el("p","Итоговые сведения по задачам отсутствуют.","muted"));
    }else{
      target.append(h.props(i.metrics),h.raw("Статистика по задачам",d.results));
    }
  }
  async function detail(c,h) {
    const {root,state:s,group,el,button,link,byKey,go}=c;
    const d=await c.get("/api/run?key="+encodeURIComponent(s.key)),i=d.item;
    const tab=Object.hasOwn(tabs,s.tab)?s.tab:"passport";
    const actions=group("actions",link("Все прогоны",{page:"runs"},"btn"),button("Копировать ID",()=>h.copy(i.id)),
      button("Ссылка",()=>h.copy(location.href)),h.action(i),button("К данным",()=>c.openData(i.key)));
    const heading=group("panel stack",el("h2",c.name(i)),el("p",[c.scale(i.scaling),statuses[i.status],i.id].join(" · "),"muted"),actions);
    for(const w of i.warnings)heading.append(el("p",w,"warn"));
    const nav=group("tabs runTabs");
    for(const [k,t] of Object.entries(tabs))nav.append(button(t,()=>go({tab:k}),tab===k?"active":""));
    const target=group("panel stack");root.append(heading,nav,target);
    const parent=byKey(i.parent),children=h.children(i),studies=c.related(i);
    const links=group("stack");
    if(parent)links.append(group("row",el("span","Источник","muted"),h.ref(parent)));
    for(const child of children)links.append(group("row",el("span","Результат","muted"),h.ref(child)));
    for(const st of studies)links.append(link(st.id+" · "+st.title,{page:"studies",study:st.id}));
    if(!links.childElementCount)links.append(el("p","Подтверждённых связей в каталоге нет.","muted"));
    if(tab==="passport"){
      target.append(h.props({"Состояние":statuses[i.status],"Создано":i.created_at,"Источник":i.source,"Инструмент обучения":i.training_symbol,
        "Окно, свечей":i.lookback,seed:i.seed,"Версия кода":d.parameters.training_code?.commit,
        "Границы периодов, МСК":i.dates,"Задачи или правила":i.type==="simulation"?i.variants:Object.keys(d.parameters.targets||{}),
        "Время операции, с":i.type==="train"?i.metrics.fit_seconds:i.type==="forecast"?i.metrics.predict_seconds:null}),links);
      if(i.variants.length)target.append(button("Выбрать стратегию",()=>go({tab:"results"})));
    }else if(tab==="params"){
      target.append(h.props({algorithm:i.algorithm,features:i.features,scaling:i.scaling,lookback:i.lookback,seed:i.seed,entry_threshold:i.entry_threshold}));
      for(const [k,label] of [["parameters","Обучение"],["execution","Симуляция"],["targets","Цели"],["scaler","Преобразования"]])
        if(d.parameters[k])target.append(h.raw(label,d.parameters[k]));
      target.append(h.raw("Сохранённые настройки JSON",d.parameters));
    }else if(tab==="data"){
      target.append(h.props({source:i.source,training_symbol:i.training_symbol,symbol:i.symbol,timeframe:i.timeframe,
        "Начало обучения":i.dates[0],"Валидация с":i.dates[1],"Конец валидации, исключая":i.validation_end||i.dates[2],
        "Проверка с":i.dates[2],"Конец, исключая":i.dates[3],features:i.features,history_sha256:i.history_sha256,test_sha256:i.test_sha256,...i.metrics}),
        button("Открыть в «Данных»",()=>c.openData(i.key)));
    }else if(tab==="links"){
      target.append(links);
      if(!children.length&&i.type!=="simulation")target.append(el("p","Связанные "+(i.type==="train"?"прогнозы":"симуляции")+" в каталоге не найдены.","muted"));
      for(const f of c.read("favorites",[]))if(new URLSearchParams(f.href.slice(1)).get("pair")?.split(",").includes(i.key))
        target.append(link(f.label,Object.fromEntries(new URLSearchParams(f.href.slice(1)))));
    }else if(tab==="results")results(c,h,i,d,target);
    else if(tab==="files"){
      const fileType=n=>n.endsWith(".md")?"Сводка":n.endsWith(".ckpt")?"Состояние для продолжения":n.endsWith(".pt")||n.endsWith(".txt")?"Веса":
        ({"run.json":"Паспорт запуска","model.json":"Обученная модель","comparison.json":"Результаты стратегий","metrics.json":"Метрики","config.yaml":"Параметры","evaluation.json":"Факты и ошибки","forecast.json":"Прогнозы","manifest.json":"Описание пакета"})[n]||"Материалы запуска";
      target.append(h.table(["Файл","Назначение","Размер, байт"],d.files.map(f=>[f.name,fileType(f.name),f.size])),
        el("p","Файлы этой операции · "+fmt(d.files.reduce((a,f)=>a+f.size,0))+" байт. Связанные запуски учитываются отдельно.","muted"),
        h.props(Object.fromEntries(d.checks.map(v=>[v.label,v.value]))));
    }else{
      target.append(el("h3","Целостность и происхождение"),h.props(Object.fromEntries(d.checks.map(v=>[v.label,v.value]))),
        h.props({"Источник запуска":parent?parent.id:i.parent?"Недоступен":i.type==="train"?"Исходное обучение":"Связь не подтверждена",
          "Просмотр":"Паспорт доступен","Повтор симуляции":i.type==="forecast"||parent?.type==="forecast"?"Набор прогнозов найден":"Набор отдельно не проверен",
          "Повтор прогноза":"Для повторения нужны веса и соответствующая история","Повтор обучения":"Нужны исходная история, конфигурация и окружение",
          "Повтор в этом просмотре":"Не выполнялся"}));
      if(studies.some(r=>r.period_previously_used==="true"))target.append(el("p","Период уже изучался. Это не независимая проверка.","warn"));
    }
  }
  async function compare(c,h) {
    const {root,state:s,group,el,link,button,go,byKey}=c;
    const keys=s.pair?s.pair.split(","):c.cart();
    if(!s.pair&&keys.length){s.pair=keys.join(",");history.replaceState(null,"",c.hash(s));}
    const list=keys.map(byKey);
    function replace(next){c.setCart(next);go({pair:next.join(","),at:"",rule:""});}
    root.append(group("row",el("h2","Рабочая подборка · "+keys.length,"fill"),link("Добавить из прогонов",{page:"runs"},"btn")));
    if(!keys.length){root.append(el("p","Добавьте результаты в подборку из каталога или исследования.","muted"));return;}
    const entries=group("panel stack");
    for(const [n,i] of list.entries())entries.append(group("row",group("fill",i?h.ref(i):el("span","Недоступно · "+keys[n],"warn"),
      i?el("div",c.scale(i.scaling),"muted"):null),button("Убрать",()=>replace(keys.filter(k=>k!==keys[n])))));
    root.append(entries);
    if(c.cart().join(",")!==s.pair)entries.append(button("Сделать рабочей подборкой",()=>{c.setCart(keys);c.render();}));
    entries.append(button("Сохранить подборку под именем",()=>{
      const label=prompt("Название подборки");
      if(label?.trim()){
        const obj={page:"compare",pair:s.pair,label:label.trim()};
        if(!c.isFavorite(obj))c.favorite(obj,label.trim());
        c.notice("Подборка доступна в избранном на «Главной».");
      }
    }));
    if(list.some(i=>!i))return;
    if(list.length===1){entries.append(el("p","Добавьте ещё один запуск для сопоставления.","muted"));return;}
    const params=h.table(["Параметр",...list.map(title)],
      ["algorithm","scaling","symbol","timeframe","lookback","seed","entry_threshold"].map(k=>[fields[k],...list.map(i=>i[k])]));
    const more=el("details",null,"panel");
    more.append(el("summary","Параметры участников"),params);
    more.open=!s.rule;
    root.append(more);
    if(!list.every(i=>i.type==="simulation"))return;
    const rules=list[0].variants.filter(v=>list.every(i=>i.variants.includes(v)));
    if(!rules.length){root.append(el("p","Совпадающих правил нет.","warn"));return;}
    root.append(group("row",h.select("Правило",[["","Выберите общее правило"],...rules.map(r=>[r,r])],s.rule,v=>go({rule:v,at:""}))));
    if(!rules.includes(s.rule))return;
    if(!list.every(i=>i.symbol===list[0].symbol&&i.timeframe===list[0].timeframe)){
      root.append(el("p","Разные инструменты или таймфреймы. Сопоставление свечей недоступно.","warn"));return;
    }
    if(!list.every(i=>i.test_sha256 && i.test_sha256===list[0].test_sha256))
      root.append(el("p","Совпадение истории не подтверждено. Показаны наблюдения по времени без расчёта разницы.","warn"));
    const docs=await Promise.all(list.map(i=>c.get("/api/comparison?id="+encodeURIComponent(i.id))));
    const slices=docs.map(d=>({rule:d.runs.find(r=>r.name===s.rule),forecast:new Map(d.forecasts.map(f=>[f.at,f]))}));
    const rows=slices.map(x=>new Map(x.rule.decisions.map(d=>[d.at,d])));
    const changes=[...new Set(rows.flatMap(r=>[...r.keys()]))].sort().filter(t=>new Set(rows.map(r=>r.get(t)?.action)).size>1);
    const at=s.at||changes[0];
    if(!at){root.append(el("p","Расхождений в действиях нет.","muted"));return;}
    if(!s.at){s.at=at;if(root.isConnected)history.replaceState(null,"",c.hash(s));}
    const ix=changes.indexOf(at);
    const pager=group("row",el("h2","Расхождения · "+changes.length,"fill"),el("strong",at.slice(0,16).replace("T"," ")+" МСК"));
    for(const [step,label] of [[-1,"Назад"],[1,"Далее"]]){
      const b=button(label,()=>go({at:changes[ix+step]}));b.disabled=!changes[ix+step];pager.append(b);
    }
    root.append(group("panel stack",pager,h.table(["Модель","Вероятность","Порог BUY","Действие","Причина",""],
      list.map((i,n)=>{
        const d=rows[n].get(at),f=slices[n].forecast.get(at);
        return [title(i),f?.p_buy,i.entry_threshold,d?.action??"Пропуск",d?.reason,
          d?button("К свече",()=>c.openView(i.key,s.rule,"overview",at)):"—"];
      }))));
  }
  window.renderRuns=async c=>{
    const h=helpers(c);
    if(c.state.page==="compare")return compare(c,h);
    if(c.state.key)return detail(c,h);
    return catalog(c,h);
  };
})();
