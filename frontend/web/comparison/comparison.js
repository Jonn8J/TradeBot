"use strict";

const $ = id => document.getElementById(id);
const chart = $("chart");
const ctx = chart.getContext("2d");
const money = new Intl.NumberFormat("ru-RU", {minimumFractionDigits:2, maximumFractionDigits:2});
const count = new Intl.NumberFormat("ru-RU");
const precision = new Intl.NumberFormat("ru-RU", {minimumFractionDigits:6, maximumFractionDigits:6});
const moscow = new Intl.DateTimeFormat("ru-RU", {
  timeZone:"Europe/Moscow", day:"2-digit", month:"2-digit", hour:"2-digit", minute:"2-digit"
});
const time = at => moscow.format(new Date(at));
const num = x => !Number.isFinite(x) ? "—" : money.format(x);
const labels = {BUY:"Купить", SELL:"Продать", HOLD:"Держать", SKIP:"Пропуск"};
const executed = d => ["BUY", "SELL"].includes(d.action);
const letter = r => r < 26 ? String.fromCharCode(65+r) : String(r+1);
const seriesKey = r => ["a","b","c","d","e"][r%5];

// История сделки строится только по исполнениям. HOLD и пропуски позицию не меняют.
let strategy=0, trades=[], tradeIndex=-1;
const signed = n => (n>0?"+":"")+num(n);
const leg = i => data.runs[strategy].decisions[i];
const trade = () => trades[tradeIndex];
function changeStrategy(at) {
  strategy = +$("strategy").value;
  trades=[];
  let open;
  data.runs[strategy].decisions.forEach((d,i)=>{
    if(d.action==="BUY") {open={start:i};trades.push(open);}
    if(d.action==="SELL" && open) {open.end=i;open=null;}
  });
  const selected = trades.findIndex(t=>at<= (t.end??Infinity));
  tradeIndex=selected<0?trades.length-1:selected;
  const list=$("tradeList");
  const head=node("div","","head");
  for(const s of ["№","Вход","Выход","Итог, ₽"]) head.append(node("span",s));
  list.replaceChildren(head);
  trades.forEach((t,n)=>{
    const close=t.end==null?null:leg(t.end);
    const button=node("button","");
    button.append(node("span",n+1),node("span",time(leg(t.start).at)),node("span",close?time(close.at):"Открыта"),
      node("span",close?signed(close.pnl):"—",close?.pnl<0?"down":"up"));
    button.onclick=()=>focusTrade(n);
    list.append(button);
  });
  ticket();
}
function ticket() {
  const panel=$("ticket"), t=trade();
  panel.replaceChildren();
  $("tradeTitle").textContent=t?"Сделка "+(tradeIndex+1)+" из "+trades.length:"Нет сделок";
  $("fit").disabled=!t;
  $("backTrade").disabled=tradeIndex<=0;
  $("nextTrade").disabled=tradeIndex>=trades.length-1;
  $("tradeList").querySelectorAll("button").forEach((el,n)=>{
    el.classList.toggle("chosen",n===tradeIndex);
    if(n===tradeIndex) $("tradeList").scrollTop=Math.max(0,el.offsetTop-85);
  });
  if(!t) return;
  const buy=leg(t.start), sell=t.end==null?null:leg(t.end);
  const fees=buy.commission+(sell?.commission??0);
  const pct=sell?.pnl/(buy.price*buy.quantity+buy.commission)*100;
  const result=node("div","","row");
  result.append(node("b",sell?signed(sell.pnl)+" ₽":"В позиции","amount "+(sell?.pnl<0?"down":"up")));
  if(sell)result.append(node("b",signed(pct)+" %",pct<0?"down":"up"));
  panel.append(result,node("small","После комиссий сделки, без платы за счёт"));
  function fill(i,buying){
    const d=leg(i), b=node("button","","fill");
    b.append(node("b",buying?"Вход":"Выход",buying?"up":"down"),node("span",time(d.at)),node("b",num(d.price)+" ₽"));
    b.onclick=()=>{visible=Math.min(64,data.candles.length); first=clampStart(i-visible/2);select(i);};
    panel.append(b);
  }
  fill(t.start,true);
  if(sell)fill(t.end,false);
  function pair(label,value){
    const p=node("div","","pair");
    p.append(node("span",label),node("b",value));panel.append(p);
  }
  const elapsed=sell?(Date.parse(sell.at)-Date.parse(buy.at))/60000:0;
  pair("Количество",count.format(buy.quantity)+" акций");
  if(sell)pair("В позиции",(elapsed>=1440?Math.floor(elapsed/1440)+" дн. ":"")+(elapsed>=60?Math.floor(elapsed%1440/60)+" ч ":"")+elapsed%60+" мин");
  pair("Комиссии",num(fees)+" ₽");
  const forecast=forecasts.get(buy.at);
  if(forecast){
    const target=data.settings?.model?.roundtrip_bps;
    pair(target==null?"Вероятность BUY":"Рост > "+num(target)+" б.п. за 4 M15",num(forecast.p_buy*100)+" %");
  }
  panel.append(node("div",buy.reason+" → "+(sell?(sell.technical?"Техническое закрытие":sell.reason):"Открыта"),"reason"));
}
function focusTrade(n) {
  if(!trades[n]) return;
  tradeIndex=n;
  const t=trade(), end=t.end??data.candles.length-1;
  visible=Math.min(data.candles.length,Math.max(52,Math.ceil((end-t.start+1)*1.25)));
  first=clampStart((t.start+end-visible)/2);
  ticket();
  select(end);
}
function showSignals(enabled) {
  $("tradeList").hidden=enabled;
  $("signals").hidden=!enabled;
  if(!enabled)ticket();
  $("tradeTab").setAttribute("aria-pressed",String(!enabled));
  $("signalTab").setAttribute("aria-pressed",String(enabled));
}
$("tradeTab").onclick=()=>showSignals(false);
$("signalTab").onclick=()=>showSignals(true);
$("strategy").onchange=()=>{
  changeStrategy(index);
  refreshPanel();
  if(trade() && section==="overview"&&!tab)focusTrade(tradeIndex);else draw();
};
$("backTrade").onclick=()=>focusTrade(tradeIndex-1);
$("nextTrade").onclick=()=>focusTrade(tradeIndex+1);
$("fit").onclick=()=>focusTrade(tradeIndex);
$("expand").onclick=()=>{
  const large=chart.closest("section").classList.toggle("big");
  $("expand").textContent=large?"Свернуть":"Развернуть";
  $("expand").setAttribute("aria-pressed",String(large));
};
document.addEventListener("keydown",e=>{
  if(e.key==="Escape" && chart.closest(".big"))$("expand").click();
});
function sessions(n) {
  // 00:00 относится к последнему бару предыдущего дня.
  const day=i=>new Date(Date.parse(data.candles[i].at)+10800000-1).toISOString().slice(0,10);
  let lo=index, hi=index;
  while(lo>0 && day(lo-1)===day(index))lo--;
  while(hi+1<data.candles.length && day(hi+1)===day(index))hi++;
  while(--n>0){
    if(hi+1<data.candles.length){
      hi++;
      while(hi+1<data.candles.length && day(hi+1)===day(hi))hi++;
    }else if(lo>0){
      lo--;
      while(lo>0 && day(lo-1)===day(lo))lo--;
    }
  }
  first=lo;visible=hi-lo+1;draw();
}
$("session").onclick=()=>sessions(1);
$("week").onclick=()=>sessions(5);

let active = new Set();
let data, index, page, first, visible, matches, differences, warnings = "";
let drag, request = 0, pending = 0, forecasts;
const pageSize = 30;

function node(tag, value, cls) {
  const el = document.createElement(tag);
  el.textContent = value;
  if (cls) el.className = cls;
  return el;
}

// Во всех разделах сохраняем один выбранный пакет и одну стратегию.
const pages = {
  overview:["Обзор","График","Статистика"],
  analysis:["Анализ","Сделки","Расходы"],
  forecast:["Прогнозы","Точность","Модель"],
  compare:["Сравнение","Капитал","Расхождения"],
  experiments:["Прогоны","Паспорт","Параметры"],
  history:["Данные","Свечи","Периоды"],
  layout:["Настройки","Панели"]
};
const icons=[
 "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z",
 "M4 20V4 M4 20h17 M8 16v-5 M13 16V5 M18 16V8",
 "M2 14h5l3-10 4 16 3-10 2 4h3",
 "M3 6h13l4 4 M16 2l4 4-4 4 M21 18H4l4-4 M8 22l-4-4",
 "M6 4h12v17H6z M9 9h6 M9 13h6 M9 17h3",
 "M6 2v5 M3 7h6v9H3z M6 16v6 M17 2v3 M14 5h6v8h-6z M17 13v8",
 "M3 7h5m5 0h8M3 17h9m5 0h4 M8 4h5v6H8z M12 14h5v6h-5z"
];
let section="overview", tab=0;
const comparing=()=>section==="compare" && tab===0;
const layout={width:342, price:440, capital:195, comparison:420, journal:true, folded:false};
// В хранилище остаётся поправка к базовому размеру. При смене монитора
// пересчитываем доступное место, сохраняя пользовательскую настройку.
const defaults={...layout};
function panelPixels(key){
  const room=Math.max(0,innerHeight-940);
  const extra={width:Math.max(0,innerWidth-1440)*.14,
    price:room*.66,capital:room*.31,comparison:room*.8};
  return Math.round(layout[key]+extra[key]);
}
window.addEventListener("resize",applyLayout);
try {
  const saved=JSON.parse(localStorage.getItem("tradebot.layout.v1"));
  for(const key in layout) if(typeof saved?.[key]===typeof layout[key])layout[key]=saved[key];
} catch { /* Автономный просмотр допускает запрет хранилища. */ }
function saveLayout(){
  try{localStorage.setItem("tradebot.layout.v1",JSON.stringify(layout));}catch{}
}
Object.entries(pages).forEach(([key,[name]],i)=>{
  const b=node("button","");
  b.title=name;
  b.setAttribute("aria-label",name);
  b.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="'+icons[i]+'"/></svg>';
  b.append(node("span",name));
  b.onclick=()=>navigate(key,0);
  $("sections").append(b);
});
let priceRange;
function navigate(key,n){
  if(!data)return;
  cancelAnimationFrame(pending);
  const was=comparing();
  if(!was && key==="compare" && n===0)priceRange={first,visible,index};
  section=key;tab=n;
  if(comparing()){first=0;visible=data.candles.length;}
  else if(was && priceRange){
    visible=Math.min(priceRange.visible,data.candles.length);
    first=clampStart(priceRange.first);
    index=Math.min(priceRange.index,data.candles.length-1);
    changeStrategy(index);
  }
  refreshPanel();
  if(!comparing() && was)select(index);
  if(section==="compare" && tab===1){
    showSignals(true);
    if(!$("first").disabled)$("first").click();
  }else if(section==="overview" && !tab)showSignals(false);
  draw();
}
function applyLayout(){
  const root=$("workspace"), solo=comparing(), diff=section==="compare" && tab===1;
  const hide=solo||(!layout.journal&&!diff);
  root.classList.toggle("solo",solo);
  $("heightGrip").setAttribute("aria-valuenow",solo?layout.comparison:layout.capital);
  root.classList.toggle("noLog",hide);
  $("journal").hidden=$("splitX").hidden=hide;
  $("journalToggle").hidden=root.hidden||solo||diff;
  $("journalToggle").textContent=hide?"Показать журнал":"Скрыть журнал";
  $("journalToggle").setAttribute("aria-expanded",String(!hide));
  $("fold").hidden=solo;
  const folded=layout.folded&&!solo;
  $("fold").textContent=(folded?"› ":"⌄ ")+"Капитал, ₽";
  $("fold").setAttribute("aria-expanded",String(!folded));
  $("equityBox").hidden=$("heightGrip").hidden=folded;
  for(const [k,v] of Object.entries(layout))if(typeof v==="number")root.style.setProperty("--"+k,panelPixels(k)+"px");
}
$("fold").onclick=()=>{layout.folded=!layout.folded;applyLayout();saveLayout();draw();};
$("journalToggle").onclick=()=>{layout.journal=!layout.journal;applyLayout();saveLayout();};
$("fitAll").onclick=()=>zoom(data.candles.length);
function divider(id,key,min,max,sign=1){
  const size=()=>id==="heightGrip" && comparing()?"comparison":key;
  const el=$(id),axis=key==="width"?"clientX":"clientY";
  let start,origin;
  function set(v){
    layout[size()]=Math.max(min,Math.min(max,v));
    el.setAttribute("aria-valuenow",layout[size()]);
    applyLayout();
  }
  el.setAttribute("aria-valuemin",min);el.setAttribute("aria-valuemax",max);
  el.setAttribute("aria-valuenow",layout[size()]);
  el.onpointerdown=e=>{el.setPointerCapture(e.pointerId);start=e[axis];origin=layout[size()];};
  el.onpointermove=e=>{if(el.hasPointerCapture(e.pointerId))set(origin+sign*(e[axis]-start));};
  el.onlostpointercapture=saveLayout;
  el.ondblclick=()=>{set(defaults[size()]);saveLayout();};
  el.onkeydown=e=>{
    if(!["ArrowUp","ArrowLeft","ArrowRight","ArrowDown"].includes(e.key))return;
    e.preventDefault();set(layout[size()]+sign*(["ArrowUp","ArrowLeft"].includes(e.key)?-16:16));saveLayout();
  };
}
divider("splitX","width",300,550,-1);
divider("splitY","price",365,960);
divider("heightGrip","capital",155,700);
function refreshPanel(){
  const [name,...tabs]=pages[section];
  $("pageTitle").textContent=section==="overview"?"Обзор стратегии":name;
  [...$("sections").children].forEach(b=>b.setAttribute("aria-pressed",String(b.title===name)));
  $("subnav").replaceChildren(...tabs.map((label,i)=>{
    const b=node("button",label);
    b.setAttribute("aria-pressed",String(i===tab));
    b.onclick=()=>navigate(section,i);return b;
  }));
  const r=data.runs[strategy], m=r.metrics, model=data.settings?.model??{};
  const closed=r.decisions.filter(d=>d.action==="SELL" && d.pnl!=null);
  const wins=closed.filter(d=>d.pnl>0),losses=closed.filter(d=>d.pnl<0);
  const fees=+m.commission_paid + +m.account_fees_paid;
  const kpi=$("kpi");
  kpi.replaceChildren();
  function metric(label,value,cls=""){
    const box=node("div","");box.append(node("span",label),node("strong",value,cls));kpi.append(box);
  }
  metric("Итоговый капитал",num(m.ending_equity)+" ₽");
  metric("Доходность",signed(m.return_percent)+" %",m.return_percent<0?"down":"up");
  metric("Макс. просадка",num(m.max_drawdown_percent)+" %");
  metric("Закрыто сделок",count.format(m.closed_trades??closed.length)+(m.technical_closes?" · "+m.technical_closes+" тех.":""));
  metric("Прибыльных",closed.length?num(100*wins.length/closed.length)+" %":"—");
  metric("Комиссии и плата",Number.isFinite(fees)?num(fees)+" ₽":"—");
  kpi.hidden=!["overview","analysis"].includes(section);
  $("comparison").hidden=!comparing();
  $("workspace").hidden=!(section==="overview"&&!tab || section==="compare");
  $("settingsBlock").hidden=section!=="experiments"||tab!==1;
  if(!$("settingsBlock").hidden)$("settingsBlock").open=true;
  const report=$("report");
  report.replaceChildren();report.hidden=!$("workspace").hidden||!$("settingsBlock").hidden;
  applyLayout();
  if(report.hidden)return;
  const table=node("table",""), body=node("tbody","");
  table.append(body);
  function line(label,value){
    const row=node("tr","");row.append(node("th",label),node("td",value??"—"));body.append(row);
  }
  function title(label){report.append(node("h3",label));}
  const rub=x=>x==null?"—":num(x)+" ₽";
  const sum=items=>items.reduce((s,d)=>s+d.pnl,0);
  if(section==="overview"){
    title(r.name+" · весь период");
    line("Стартовый капитал",rub(data.settings?.execution?.initial_cash));
    line("Оборот",rub(m.turnover));line("Свечей в позиции",m.invested_bars);
    line("Технических закрытий",m.technical_closes);line("Пропущено решений",m.skipped);
    line("Акций в конце",m.ending_shares);
  }else if(section==="analysis"&&!tab){
    title("Сделки после комиссий, без платы за счёт");
    line("Прибыльные / убыточные / без изменения",[wins.length,losses.length,closed.length-wins.length-losses.length].join(" / "));
    line("Средняя прибыль",wins.length?rub(sum(wins)/wins.length):"—");
    line("Средний убыток",losses.length?rub(sum(losses)/losses.length):"—");
    line("Сумма прибылей / сумма убытков",losses.length?num(sum(wins)/-sum(losses)):"—");
    line("Итог закрытых сделок",rub(sum(closed)));line("Из них технических закрытий",m.technical_closes);
  }else if(section==="analysis"){
    title("Стоимость торговли");
    line("Комиссии за исполнения",rub(m.commission_paid));line("Плата за счёт",rub(m.account_fees_paid));
    line("Проскальзывание уже включено в цены",rub(m.slippage_paid));
    line("Оборот",rub(m.turnover));
  }else if(section==="forecast"){
    forecastReport(model,data.forecasts,tab,title,line);
  }else if(section==="history"){
    title(data.symbol+" · "+data.timeframe);
    if(tab){
      const dates=model.dates_msk_end_exclusive;
      line("Инструмент обучения",model.training_symbol??model.symbol??"—");
      line("Инструмент проверки",data.symbol);
      ["Обучение","Валидация","Проверка"].forEach((label,i)=>{
        const end=i===1 ? model.validation_end_msk_exclusive??dates?.[2] : dates?.[i+1];
        line(label+" · конец исключён",dates?dates[i]+" — "+end:"—");
      });
    }else{
      line("Источник",data.source);line("Свечей",count.format(data.candles.length));
      line("Первое закрытие, МСК",time(data.candles[0].at));line("Последнее закрытие, МСК",time(data.candles.at(-1).at));
      line("Прогнозов",count.format(data.forecasts.length));line("Свечей без прогноза",data.candles.length-data.forecasts.length);
      const m=model.metrics;
      if(m?.warmup!=null){
        line("Прогрев окна",m.warmup);
        line("Окон с разрывом",m.gap);
        line("Без полной цели на 1 / 4 свечи",m.unscored_next+" / "+m.unscored_buy);
      }
    }
  }else if(section==="experiments"){
    title(data.title);
    if(model.forecast_id)line("ID прогноза",model.forecast_id);
    if(model.id)line("ID обучения",model.id);
    if(!model.forecasts_sha256)line("Проверка прогноза","Нет контрольной суммы ряда");
    line("Идентификатор",data.id);line("Создано",data.created_at);
    line("Варианты",data.runs.map(r=>r.name).join(" / "));line("SHA-256 прогноза",data.settings?.forecast_sha256);
  }else{
    title("Размеры и видимость панелей");
    report.append(node("p","Потяните за разделитель между графиками или за правую границу рабочей области графиков. Двойной щелчок возвращает исходный размер. Доступны также клавиши со стрелками."));
    const reset=node("button","Вернуть исходное расположение");
    reset.onclick=()=>{Object.assign(layout,defaults);saveLayout();navigate("overview",0);};
    report.append(reset);return;
  }
  report.append(table);
}

// В старых пакетах сохранены сами прогнозы без сводки разброса.
function forecastStats(rows,name){
  if(!rows.length)return null;
  let min=Infinity,max=-Infinity,mean=0,squares=0,n=0;
  for(const row of rows){
    const x=row[name],delta=x-mean;
    n++;
    mean+=delta/n;
    squares+=delta*(x-mean);
    min=Math.min(min,x);max=Math.max(max,x);
  }
  return {min,max,mean,std:Math.sqrt(squares/n)};
}

function entryCounts(rows,[start,end],threshold){
  const clock=new Intl.DateTimeFormat("en-GB",{
    timeZone:"Europe/Moscow",hour:"2-digit",minute:"2-digit",hourCycle:"h23"
  });
  let equal=0,above=0,total=0;
  for(const row of rows){
    const local=clock.format(new Date(row.at));
    if(local<start||local>end)continue;
    total++;
    // Условие BUY включает точное равенство. Сравниваем до округления для показа.
    if(row.p_buy===threshold)equal++;
    else if(row.p_buy>threshold)above++;
  }
  return [equal,above,total];
}

function forecastReport(model,rows,tab,title,line){
  const scores=model.metrics??{};
  const value=x=>x==null?"—":precision.format(x);
  if(tab){
    title(model.model??"Модель");
    line("Свечей на входе",model.lookback);
    line("Признаки",model.features?.join(", "));
    line("Преобразование",model.preprocessing);
    line("Порог BUY",model.entry_threshold==null?"—":num(model.entry_threshold*100)+" %");
    for(const [name,label,loss] of [["p_buy","BUY","Log Loss"],["next_bps","Доходность","MSE, б.п.²"]]){
      const task=model.tasks?.[name];
      if(!task)continue;
      const best=task.best_epoch??task.best_iteration;
      const unit=task.best_epoch!=null?"лучшая эпоха":"лучшая итерация";
      const history=task.history;
      line(label+" · "+unit,history?best+" из "+history.length:best);
      if(history)line(label+" · "+loss+" на валидации",value(history[best-1].validation));
    }
    return;
  }
  title("Прогнозы · чем меньше Brier и MAE, тем лучше");
  const evaluated=n=>n==null?"—":count.format(n)+" из "+count.format(rows.length);
  line("Brier · BUY",value(scores.brier));
  line("Brier · частота на обучении",value(scores.reference_brier));
  line("Оценено прогнозов BUY",evaluated(scores.scored_buy));
  const hours=model.entry_msk;
  if(Array.isArray(hours)&&hours.length===2&&Number.isFinite(model.entry_threshold)&&
      hours.every(t=>typeof t==="string"&&/^([01]\d|2[0-3]):[0-5]\d$/.test(t))&&hours[0]<=hours[1]){
    const counts=entryCounts(rows,hours,model.entry_threshold);
    line("BUY "+hours.join("–")+" МСК · на пороге / выше / всего",
      counts.map(count.format).join(" / ")+" · прогнозы без учёта сделок");
  }
  line("MAE · доходность следующей свечи, б.п.",value(scores.mae_bps));
  line("MAE · без изменения цены, б.п.",value(scores.zero_mae_bps));
  line("Оценено прогнозов доходности",evaluated(scores.scored_next));
  for(const [name,label] of [["p_buy","Вероятность BUY"],["next_bps","Доходность, б.п."]]){
    const stats=scores.distribution?.[name]??forecastStats(rows,name);
    if(!stats)continue;
    const range=stats.min===stats.max?value(stats.min)+" · прогноз не менялся":value(stats.min)+" … "+value(stats.max);
    line(label+" · диапазон всех прогнозов",range);
    line(label+" · среднее / стандартное отклонение",value(stats.mean)+" / "+value(stats.std));
  }
}


const embedded = document.getElementById("snapshot");
const snapshot = embedded ? JSON.parse(embedded.textContent) : null;
if(snapshot) $("refresh").hidden=true;
if(!snapshot) {
  const home=node("a","К стенду");
  home.href="/#page=home";
  home.className="research-return";
  $("pageTitle").before(home);
}
async function load(url) {
  if(snapshot) return url.startsWith("/api/catalog") ? {items:[snapshot]} : snapshot;
  const response = await fetch(url);
  const item = await response.json();
  if (!response.ok) throw Error(item.error);
  return item;
}
function error(message) {
  $("status").textContent = message;
  $("view").hidden = true;
  data = null;
}
async function list(refresh) {
  const ticket = ++request;
  const preferred = snapshot?.id || $("archive").value || location.hash.slice(1);
  $("archive").disabled = true;
  try {
    const catalog = await load("/api/catalog" + (refresh ? "?refresh=1" : ""));
    if (ticket !== request) return;
    warnings = catalog.invalid || catalog.conflicts ?
      "Повреждённых описаний: " + catalog.invalid + ". Конфликтов ID: " + catalog.conflicts + "." : "";
    const items = catalog.items;
    const select = $("archive");
    select.replaceChildren(...items.map(d => new Option(
      [d.symbol, d.timeframe, d.title, d.created_at.slice(0,10), d.id.slice(0,8)].join(" · "), d.id)));
    if (!items.length) return error(warnings + " Добавьте готовый пакет сравнения и обновите список.");
    select.disabled = false;
    if (preferred) {
      select.value = preferred;
      if (!select.value) return error(warnings + " Выбранного ID нет в архиве. Выберите другое сравнение.");
    }
    await choose();
  } catch (e) {
    if (ticket === request) error("Не удалось открыть список. " + e.message);
  }
}
async function choose() {
  cancelAnimationFrame(pending);
  drag=null;
  const ticket = ++request;
  const id = $("archive").value;
  const previous = data && {at:data.candles[index]?.at, visible, first, symbol:data.symbol, tf:data.timeframe};
  error("Открываем сравнение…");
  try {
    const item = await load("/api/comparison?id=" + encodeURIComponent(id));
    if (ticket !== request) return;
    if (item.id !== id || !item.candles.length || item.runs.length < 2 ||
      item.runs.some(run => run.decisions.length !== item.candles.length ||
        run.decisions.some((d,i) => d.at !== item.candles[i].at))) {
      throw Error("Нет двух согласованных рядов. Проверьте время свечей и решений.");
    }
    data = item;
    active = new Set(item.runs.map((_,r)=>r));
    const requested = !snapshot && !previous ? new URLSearchParams(location.search) : new URLSearchParams();
    if (!snapshot) history.replaceState(null, "", location.pathname+"#"+encodeURIComponent(id));
    $("status").textContent = warnings;
    $("symbol").textContent = item.symbol + " · " + item.timeframe;
    // Пакет M15 хранит время закрытия. Полночь завершает предыдущий день.
    const day = new Intl.DateTimeFormat("ru-RU",{timeZone:"Europe/Moscow"});
    const firstDay=day.format(Date.parse(item.candles[0].at)-1);
    const lastDay=day.format(Date.parse(item.candles.at(-1).at)-1);
    $("period").textContent=(firstDay===lastDay?firstDay:firstDay+" — "+lastDay)+" · МСК";
    $("source").textContent = (item.settings?.model?.status==="exploratory"?"Исследовательская проверка · ":"")+item.source;
    $("metrics").replaceChildren();
    for (const [r, run] of item.runs.entries()) {
      const row = document.createElement("tr"), m = run.metrics;
      row.append(node("td",letter(r)+"   "+run.name,seriesKey(r)),
        node("td",num(m.ending_equity)),node("td",num(m.return_percent)+" %", m.return_percent < 0 ? "down":"up"),
        node("td",num(m.max_drawdown_percent)+" %"), node("td",(m.closed_trades??"—")+" / "+(m.technical_closes ?? "—")),
        node("td",num(m.commission_paid==null||m.account_fees_paid==null?null:m.commission_paid+m.account_fees_paid)),node("td",num(m.slippage_paid)));
      const toggle = node("input","");
      toggle.type="checkbox";
      toggle.checked=true;
      toggle.setAttribute("aria-label","Показать на графике "+run.name);
      toggle.onchange=()=>{
        if(!toggle.checked && active.size === 1){toggle.checked=true;return;}
        if(toggle.checked) active.add(r); else active.delete(r);
        row.classList.toggle("muted",!toggle.checked);
        draw();
      };
      row.firstChild.prepend(toggle);
      row.firstChild.onclick=e=>{if(e.target!==toggle)toggle.click();};
      $("metrics").append(row);
    }
    $("settings").textContent = JSON.stringify({
      id, "Условия":item.settings, "Правила":item.runs.map(({name,settings,metrics}) => ({name,settings,metrics}))
    }, null, 2);
    const model = item.settings?.model ?? {}, scores = model.metrics ?? {};
    const meta = $("summary");
    meta.replaceChildren();
    function fact(title,value) {
      const row=node("div","");
      row.append(node("dt",title), node("dd",value));
      meta.append(row);
    }
    const dates=model.dates_msk_end_exclusive;
    if(dates) {
      fact("Обучение · конец исключён",dates[0]+" — "+dates[1]);
      fact("Валидация · конец исключён",dates[1]+" — "+(model.validation_end_msk_exclusive??dates[2]));
      if(model.training_symbol)fact("Обучение → проверка",model.training_symbol+" → "+item.symbol);
    }
    if(model.entry_threshold!=null) fact("Порог входа",num(model.entry_threshold*100)+" %");
    if(model.roundtrip_bps!=null) fact("Цель BUY за четыре M15","Рост более "+num(model.roundtrip_bps)+" б.п.");
    if(scores.brier!=null) fact("Brier · модель / частота",scores.brier.toFixed(5)+" / "+(scores.reference_brier?.toFixed(5)??"—"));
    if(scores.mae_bps!=null) fact("MAE · модель / без изменения",scores.mae_bps.toFixed(5)+" / "+(scores.zero_mae_bps?.toFixed(5)??"—")+" б.п.");
    fact("Прогнозы / свечи",count.format(item.forecasts.length)+" / "+count.format(item.candles.length));
    for (const [i,r] of item.runs.entries()) {
      const m=r.metrics;
      if(m.skipped!=null) fact(letter(i)+" · пропуски / свечи в позиции",count.format(m.skipped)+" / "+count.format(m.invested_bars));
      if(m.account_fees_paid!=null) fact(letter(i)+" · сделки / плата за счёт",num(m.commission_paid)+" ₽ / "+num(m.account_fees_paid)+" ₽");
    }
    forecasts = new Map(item.forecasts.map(f => [f.at, f]));
    differences = item.candles.map((_,i) => {
      const [a,b] = item.runs.map(r => r.decisions[i]);
      return a.action !== b.action || a.signal !== b.signal;
    });
    const diff = differences.indexOf(true);
    $("first").disabled = diff < 0;
    $("first").textContent = diff < 0 ? "Решения совпадают" : "A / B · первое различие · " + time(item.candles[diff].at) + " →";
    visible = Math.min(64, item.candles.length);
    index = diff < 0 ? 0 : diff;
    first = 0;
    if(previous && previous.symbol===item.symbol && previous.tf===item.timeframe) {
      const match=item.candles.findIndex(b=>b.at===previous.at);
      if(match>=0){index=match;visible=Math.min(previous.visible,item.candles.length);first=clampStart(previous.first);}
    }
    const previousRule=$("strategy").selectedOptions[0]?.text;
    $("strategy").replaceChildren(...item.runs.map((r,i)=>new Option(letter(i)+" · "+r.name,i)));
    const same=Array.from($("strategy").options).find(o=>o.text===previousRule);
    if(same)same.selected=true;
    if(requested.has("rule")){
      const selected=item.runs.findIndex(r=>r.name===requested.get("rule"));
      if(selected<0)return error("Выбранного правила нет в пакете. Вернитесь к прогонам.");
      $("strategy").value=String(selected);
    }
    if(requested.get("section")==="analysis"){section="analysis";tab=0;}
    if(requested.has("at")){
      index=item.candles.findIndex(b=>b.at===requested.get("at"));
      if(index<0)return error("Свечи на выбранный момент нет. Вернитесь к сравнению.");
      first=clampStart(index-Math.floor(visible/2));
    }
    $("view").hidden = false;
    changeStrategy(index);
    refreshPanel();
    if(comparing()){priceRange=null;first=0;visible=data.candles.length;}
    filter();
    if(!previous && !requested.has("at") && !comparing() && trade())focusTrade(tradeIndex);else select(index);
    if(!snapshot){
      try {localStorage.setItem("tradebot.research.v1.seen.simulation:"+id,"true");} catch {}
    }
  } catch (e) {
    if (ticket === request) error("Сравнение недоступно. " + e.message);
  }
}

function filter() {
  if (!data) return;
  const mode = $("filter").value;
  matches = data.candles.map((_,i) => i).filter(i =>
    mode === "all" || (mode === "diff" ? differences[i] : data.runs.some(r => executed(r.decisions[i]))));
  page = 0;
  renderPage();
}
function renderPage() {
  const start = page * pageSize;
  const items = $("entries");
  items.replaceChildren();
  matches.slice(start, start + pageSize).forEach(i => {
    const button = node("button",time(data.candles[i].at), i === index ? "chosen" : "");
    for (const [r,run] of data.runs.entries()) {
      const d = run.decisions[i];
      button.append(node("span",letter(r)+" "+d.action, seriesKey(r)));
    }
    button.style.setProperty("--columns",data.runs.length);
    button.onclick = () => select(i);
    items.append(button);
  });
  $("pages").textContent = matches.length ?
    (start + 1) + "–" + Math.min(matches.length,start+pageSize) + " из " + matches.length : "Нет записей";
  $("prev").disabled = !page;
  $("next").disabled = start + pageSize >= matches.length;
}
function describe(i) {
  const bar = data.candles[i], forecast = forecasts.get(bar.at);
  const info = $("decisions");
  info.replaceChildren(node("b",time(bar.at)+" МСК · "+num(bar.close)+" ₽"));
  info.append(node("p",forecast ? "P(роста выше порога) "+num(forecast.p_buy * 100)+" % · Прогноз "+num(forecast.next_bps)+" б.п." : "Без прогноза"));
  data.runs.forEach((run,r) => {
    const d = run.decisions[i];
    const p = node("p","");
    p.append(node("b",letter(r)+"  "+(labels[d.action] || d.action), seriesKey(r)));
    if (executed(d)) p.append(" · "+d.quantity+" × "+num(d.price)+" ₽ · комиссия "+num(d.commission)+" ₽");
    if (d.pnl != null) p.append(node("strong"," · "+(d.pnl>0 ? "+":"")+num(d.pnl)+" ₽",d.pnl<0?"down":"up"));
    p.append(document.createElement("br"),d.reason);
    if(d.account_fee) p.append(" · плата за счёт "+num(d.account_fee)+" ₽");
    if (d.signal !== d.action) p.append(" ("+d.signal+" → "+d.action+")");
    info.append(p);
  });
}
function clampStart(start) {
  return Math.min(data.candles.length-visible,Math.max(0,Math.round(start)));
}
function select(i) {
  if (!data) return;
  index = Math.max(0,Math.min(i,data.candles.length-1));
  if (index < first || index >= first + visible) first = clampStart(index - visible/2);
  const hit=trades.findIndex(t=>t.start<=index && index<=(t.end??Infinity));
  if(hit>=0 && hit!==tradeIndex){tradeIndex=hit;ticket();}
  const n = matches.indexOf(index);
  if (n >= 0) page = Math.floor(n/pageSize);
  const scroll = $("entries").scrollTop;
  renderPage();
  $("entries").scrollTop = scroll;
  const chosen = $("entries").querySelector(".chosen");
  if (chosen) {
    const box = $("entries").getBoundingClientRect(), row = chosen.getBoundingClientRect();
    if (row.top < box.top || row.bottom > box.bottom) $("entries").scrollTop += row.top - box.top;
  }
  describe(index);
  if(!snapshot && data.runs[strategy]){
    const p=new URLSearchParams({section,rule:data.runs[strategy].name,at:data.candles[index].at});
    history.replaceState(null,"",location.pathname+"?"+p+"#"+encodeURIComponent(data.id));
  }
  draw();
}
function zoom(n, relative = 0.5) {
  if (!data) return;
  const old = visible;
  visible = Math.min(data.candles.length, Math.max(5,Math.round(n)));
  first = clampStart(first + (old-visible)*relative);
  draw();
}

const margin = 79;
const equity=$("equity");
function drawEquity(rows,pointer,color){
  const w=equity.clientWidth,h=equity.clientHeight;
  const lines=rows.map((_,r)=>r).filter(r=>comparing()?active.has(r):r===strategy);
  $("legend").replaceChildren(...lines.map(r=>node("b",letter(r)+"  "+num(data.runs[r].decisions[pointer].equity)+" ₽",seriesKey(r))));
  if(!w||!h)return;
  const ratio=window.devicePixelRatio||1;
  equity.width=w*ratio;equity.height=h*ratio;
  const pen=equity.getContext("2d");
  pen.scale(ratio,ratio);pen.font='12px "Segoe UI", sans-serif';
  let low=Infinity,high=-Infinity;
  for(const r of lines)for(const d of rows[r]){low=Math.min(low,d.equity);high=Math.max(high,d.equity);}
  const range=high-low||1;
  const x=i=>(i+.5)*(w-margin)/visible;
  const y=v=>h-29-(v-low)/range*(h-45);
  function stroke(x1,y1,x2,y2,ink){
    pen.beginPath();pen.moveTo(x1,y1);pen.lineTo(x2,y2);pen.strokeStyle=color(ink);pen.stroke();
  }
  pen.fillStyle=color("quiet");
  for(let n=0;n<=2;n++){
    const v=low+range*n/2;
    stroke(0,y(v),w-margin,y(v),"edge");pen.fillText(num(v),w-margin+5,y(v)+4);
  }
  for(const r of lines){
    pen.beginPath();pen.lineWidth=1.8;pen.strokeStyle=color(seriesKey(r));
    rows[r].forEach((d,i)=>pen.lineTo(x(i),y(d.equity)));
    pen.stroke();
    if(rows[r].length===1)stroke(0,y(low),w-margin,y(low),seriesKey(r));
  }
  for(let n=0;n<visible;n+=Math.max(1,Math.ceil(110*visible/(w-margin))))
    pen.fillText(time(data.candles[first+n].at),Math.max(0,x(n)-27),h-6);
  pen.setLineDash([3,3]);pen.lineWidth=1;
  stroke(x(pointer-first),4,x(pointer-first),h-22,"quiet");
  for(const r of lines){
    pen.fillStyle=color(seriesKey(r));pen.beginPath();
    pen.arc(x(pointer-first),y(rows[r][pointer-first].equity),3,0,Math.PI*2);pen.fill();
  }
}

function draw(hover) {
  if (!data || $("view").hidden) return;
  $("tip").hidden=true;
  if($("workspace").hidden)return;
  const width = chart.clientWidth, height = chart.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  chart.width = width * ratio;
  chart.height = height * ratio;
  ctx.scale(ratio,ratio);
  ctx.font = '12px "Segoe UI", sans-serif';
  const style = getComputedStyle(document.documentElement);
  const color = key => style.getPropertyValue("--"+key).trim();
  const bars = data.candles.slice(first,first+visible);
  const rows = data.runs.map(run => run.decisions.slice(first,first+visible));
  const step = Math.max(1,width-margin)/visible;
  const x = n => (n+0.5)*step;
  function line(a,b,c,d,ink) {
    ctx.strokeStyle = ink;
    ctx.beginPath(); ctx.moveTo(a,b);ctx.lineTo(c,d);ctx.stroke();
  }
  function text(value,a,b,key="quiet") {
    ctx.fillStyle = color(key);
    ctx.fillText(value,a,b);
  }
  function scale(values, top, bottom, ticks) {
    let lo = Infinity, hi = -Infinity;
    for (const v of values) {lo=Math.min(lo,v); hi=Math.max(hi,v);}
    const pad = (hi-lo)*0.08 || 0.01;
    lo -= pad; hi += pad;
    const y = v => bottom - (v-lo)/(hi-lo)*(bottom-top);
    for(let n=0;n<=ticks;n++) {
      const val=lo+(hi-lo)*n/ticks;
      line(0,y(val),width-margin,y(val),color("edge"));
      text(num(val),width-margin+5,y(val)+4);
    }
    return y;
  }
  const pointer = hover ?? Math.min(first+visible-1,Math.max(first,index));
  drawEquity(rows,pointer,color);
  if(comparing()){
    $("legend").prepend(node("span","Капитал · "+time(data.candles[pointer].at)+" МСК"));
    return;
  }
  const current = data.candles[pointer];
  $("ohlc").replaceChildren(node("b",time(current.at)+" МСК"),...["open","high","low","close","volume"].map((k,i)=>{
    const part=node("span",["Откр. ","Макс. ","Мин. ","Закр. ","Объём "][i]);
    part.append(node("b",i===4?count.format(current[k]):num(current[k]),i===4?"":current.close>=current.open?"up":"down"));
    return part;
  }));
  $("window").textContent=time(bars[0].at)+" — "+time(bars.at(-1).at);
  const prices = bars.flatMap(b => [b.high,b.low]);
  const selected=rows[strategy];
  for(const d of selected)if(executed(d))prices.push(d.price);
  const y=scale(prices,19,height*.73,5);
  const t=trade();
  if(t){
    const from=Math.max(0,t.start-first),to=Math.min(visible-1,(t.end??Infinity)-first);
    if(from<=to){
      ctx.fillStyle=color(t.end==null?"a":leg(t.end).pnl<0?"down":"up");
      ctx.globalAlpha=.065;
      ctx.fillRect(from*step,7,(to-from+1)*step,height*.73);
      ctx.globalAlpha=1;
    }
  }
  const volume = bars.reduce((m,b) => Math.max(m,b.volume),1);
  bars.forEach((b,n) => {
    const ink = color(b.close>=b.open?"up":"down"), w=Math.max(1,step*0.68);
    line(x(n),y(b.high),x(n),y(b.low),ink);
    ctx.fillStyle=ink;
    ctx.fillRect(x(n)-w/2,y(Math.max(b.open,b.close)),w,Math.max(1,Math.abs(y(b.open)-y(b.close))));
    ctx.globalAlpha=.45;
    ctx.fillRect(x(n)-w/2,height*.88,w,-height*.10*b.volume/volume);
    ctx.globalAlpha=1;
  });
  // Соединяем фактические цены исполнения. Цвет отрезка показывает итог после комиссий.
  if(t && t.end!=null && t.end>=first && t.start<first+visible) {
    ctx.save();ctx.beginPath();ctx.rect(0,0,width-margin,height*.76);ctx.clip();
    ctx.setLineDash([5,4]);ctx.lineWidth=1.6;
    line(x(t.start-first),y(leg(t.start).price),x(t.end-first),y(leg(t.end).price),color(leg(t.end).pnl<0?"down":"up"));
    ctx.restore();
  }
  selected.forEach((d,n)=>{
    if(!executed(d))return;
    const main=t && [t.start,t.end].includes(n+first);
    const dir=d.action==="BUY"?1:-1, ink=d.action==="BUY"?"up":"down";
    const a=x(n), b=y(d.price), size=main?6:step<2?2:4;
    ctx.fillStyle=color(ink);ctx.strokeStyle=color("bg");
    ctx.beginPath();ctx.moveTo(a,b);ctx.lineTo(a-size,b+dir*size*2);ctx.lineTo(a+size,b+dir*size*2);
    ctx.closePath();ctx.fill();ctx.stroke();
    if(main && width>460){
      const label=(dir>0?"Вход ":"Выход ")+num(d.price);
      const w=ctx.measureText(label).width+14;
      const left=Math.max(0,Math.min(width-margin-w,a-w/2));
      const top=Math.max(0,Math.min(height*.74,b+dir*26-10));
      ctx.fillRect(left,top,w,20);text(label,left+7,top+14,"bg");
    }
  });
  if(hover!=null){
    const d=leg(pointer),f=forecasts.get(current.at);
    const tip=$("tip");
    tip.textContent=time(current.at)+" МСК · "+(labels[d.action]||d.action)+"\n"+d.reason;
    if(executed(d))tip.textContent+="\n"+d.quantity+" × "+num(d.price)+" ₽\nКомиссия "+num(d.commission)+" ₽";
    if(d.pnl!=null)tip.textContent+="\nИтог "+signed(d.pnl)+" ₽";
    if(f)tip.textContent+="\nПрогноз "+num(f.next_bps)+" б.п.";
    tip.hidden=false;
    const cursor=x(pointer-first);
    tip.style.left=Math.max(0,Math.min(width-tip.offsetWidth,cursor>width/2?cursor-tip.offsetWidth-12:cursor+12))+"px";
    tip.style.top="16px";
  }
  for(let n=0;n<visible;n+=Math.max(1,Math.ceil(110/step))) {
    text(time(bars[n].at),Math.max(0,x(n)-27),height-6);
  }
  if (pointer >= first && pointer < first+visible) {
    const a = x(pointer-first);
    ctx.setLineDash([3,3]);
    line(a,25,a,height-22,color("quiet"));
  }
}
function bindChart(surface){
  function relative(e) {
    return Math.max(0,Math.min(.99999,(e.clientX-surface.getBoundingClientRect().left)/(surface.clientWidth-margin)));
  }
  function point(e) {
    const pos=relative(e)*visible;
    const radius=Math.min(10,6*visible/Math.max(1,surface.clientWidth-margin));
    let nearest=Math.floor(pos), distance=radius;
    if(comparing() || visible<=surface.clientWidth-margin || !($("signals").hidden))return first+nearest;
    for(let i=Math.max(0,Math.floor(pos-radius));i<Math.min(visible,pos+radius);i++){
      if(executed(leg(first+i)) && Math.abs(i+.5-pos)<distance){
        distance=Math.abs(i+.5-pos); nearest=i;
      }
    }
    return first+nearest;
  }
  surface.onpointerdown = e => {
    surface.setPointerCapture(e.pointerId);
    drag = {x:e.clientX, start:first};
  };
  surface.onpointermove = e => {
    if (!data) return;
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(() => {
      if (!data) return;
      if (drag) {
        first=clampStart(drag.start+(drag.x-e.clientX)*visible/(surface.clientWidth-margin));
        draw();
      } else {
        const i=point(e);describe(i); draw(i);
      }
    });
  };
  surface.onpointerup = e => {
    cancelAnimationFrame(pending);
    if (drag && Math.abs(e.clientX-drag.x)<4) select(point(e));
    drag=null;
  };
  surface.onpointercancel = () => {drag=null;};
  surface.onpointerleave = () => {
    cancelAnimationFrame(pending);
    if (data && !drag) {describe(index);draw();}
  };
  surface.onwheel = e => {e.preventDefault(); zoom(visible*(e.deltaY>0?1.25:.8),relative(e));};
  surface.onkeydown = e => {
    if (["ArrowLeft","ArrowRight"].includes(e.key)) {
      e.preventDefault();select(index+(e.key==="ArrowLeft"?-1:1));
    }
  };
}
bindChart(chart);bindChart(equity);
$("archive").onchange = choose;
$("refresh").onclick = () => list(true);
$("filter").onchange = filter;
$("prev").onclick = () => {page--;renderPage();$("entries").scrollTop=0;};
$("next").onclick = () => {page++;renderPage();$("entries").scrollTop=0;};
$("first").onclick = () => {
  $("filter").value = "diff";filter();visible=Math.min(64,data.candles.length);select(differences.indexOf(true));
};
$("plus").onclick = () => zoom(visible*.75);
$("minus").onclick = () => zoom(visible*1.5);
$("all").onclick = () => zoom(data.candles.length);
function theme(light) {
  document.documentElement.classList.toggle("light",light);
  $("theme").textContent = light ? "Тёмная тема":"Светлая тема";
  draw();
}
$("theme").onclick = () => {
  const light = !document.documentElement.classList.contains("light");
  theme(light);
  try{if(!snapshot)localStorage.setItem("light",String(light));}catch{}
};
try{theme(!snapshot && localStorage.getItem("light")==="true");}catch{theme(false);}
const observer=new ResizeObserver(()=>draw());observer.observe(chart);observer.observe(equity);
list(false);
