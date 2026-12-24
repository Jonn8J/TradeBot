// Сохранённые снимки, самостоятельные отчёты B00 и явное чтение PostgreSQL.
(() => {
  "use strict";
  const el = (tag, cls = "", text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  function group(cls, ...nodes) {
    const node = el("div", cls);
    node.append(...nodes);
    return node;
  }
  const note = text => el("p", "muted", text);
  const warn = text => el("p", "warn", text);
  const title = text => el("h3", "", text);
  const panel = (...nodes) => group("panel stack", ...nodes);
  function btn(label, onClick, active = false) {
    const node = el("button", active ? "active" : "", label);
    node.type = "button";
    node.onclick = onClick;
    return node;
  }
  function select(label, choices, value, onChange) {
    const node = el("select");
    node.setAttribute("aria-label", label);
    for (const [id, text] of choices) node.add(new Option(text, id));
    node.value = value;
    if (onChange) node.onchange = () => onChange(node.value);
    return node;
  }
  const format = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 6});
  const num = n => Number.isFinite(n) ? format.format(n) : "—";
  const date = new Intl.DateTimeFormat("ru-RU", {
    timeZone:"Europe/Moscow", year:"numeric", month:"2-digit", day:"2-digit",
    hour:"2-digit", minute:"2-digit"
  });
  const time = stamp => date.format(Date.parse(stamp));
  // Полночь — закрытие последней свечи предыдущего дня.
  const day = stamp => new Date(Date.parse(stamp) + 10800000 - 1).toISOString().slice(0, 10);
  function table(head, rows) {
    const t = el("table");
    const h = t.createTHead().insertRow(), body = t.createTBody();
    for (const label of head) h.append(el("th", "", label));
    for (const cells of rows) {
      const tr = body.insertRow();
      for (const cell of cells) tr.insertCell().append(cell ?? "—");
    }
    return group("tablewrap md-table", t);
  }
  async function get(url) {
    const response = await fetch(url);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Данные недоступны.");
    return result;
  }
  function features(data) {
    const scale = data.scaler, names = scale?.names ?? data.features ?? [];
    if (!names.length) return note("В этом результате отсутствует описание признаков.");
    return panel(
      title("Преобразования входных признаков"),
      note("Шкала · " + (scale?.scaling ?? "не указана") + "   ·   Строк обучения для шкалы · " +
           num(scale?.rows) + "   ·   Окно · " + num(data.lookback)),
      table(["Признак", "Смещение", "Делитель"], names.map((name,i) =>
        [name, num(scale?.offset?.[i]), num(scale?.scale?.[i])])),
      note("Показаны сохранённые параметры шкалы. Значения входных окон и индикаторов заново не вычисляются.")
    );
  }
  const labels = ["Обучение", "Валидация", "Проверка"];
  function quality(data) {
    const m = data.metrics ?? {}, dates = data.dates || [], out = panel(title("Периоды и покрытие"));
    if (dates.length === 4) {
      out.append(table(["Выборка", "Начало", "Конец не включён"], labels.map((name,i) =>
        [name, dates[i], i === 1 ? data.validation_end_msk_exclusive || dates[2] : dates[i+1]])),
      note("Границы по началу свечи, МСК. Плановый период не доказывает наличие наблюдений."));
    }
    if (m.bars != null || data.forecasts?.length) {
      out.append(table(["Показатель", "Количество"], [
        ["Свечи", num(m.bars ?? data.candles?.length)],
        ["Доступные прогнозы", num(m.decisions ?? data.forecasts?.length)],
        ["Прогрев", num(m.warmup)], ["Окна с разрывами или перерывами", num(m.gap)],
        ["Оценено · событие роста за 4 свечи", num(m.scored_buy)],
        ["Оценено · доходность следующей свечи", num(m.scored_next)]
      ]), note("Для разных горизонтов число известных исходов различается. Прогноз без созревшего факта сохраняется."));
    } else {
      out.append(note("Сводки готовых прогнозов здесь нет. Прочерк означает отсутствие сведений."));
    }
    return out;
  }
  function vector(tag, attrs, parent, text) {
    const g = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name,val] of Object.entries(attrs)) g.setAttribute(name,val);
    if (text !== undefined) g.textContent = text;
    if (parent) parent.append(g);
    return g;
  }
  function plot(label, height) {
    return vector("svg", {viewBox:"0 0 960 " + height, role:"img", "aria-label":label, class:"md-plot"});
  }
  function statistics(candles, minutes) {
    const out = panel(title("Распределение доходностей"));
    const returns = [];
    for (let i=1; i<candles.length; i++) {
      const a = candles[i-1], b = candles[i];
      if (day(a.at) === day(b.at) && Date.parse(b.at) - Date.parse(a.at) === minutes * 60000) {
        returns.push((b.close / a.close - 1) * 10000);
      }
    }
    out.append(note("По всей открытой выборке, независимо от масштаба графика. Изменение от закрытия к закрытию в б.п. Только соседние свечи одного торгового дня без пропусков."));
    if (!returns.length) {
      out.append(note("Нет непрерывных пар свечей для расчёта."));
      return out;
    }
    const mean = returns.reduce((a,b) => a+b,0)/returns.length;
    const sd = Math.sqrt(returns.reduce((a,b) => a + (b-mean)**2,0)/returns.length);
    returns.sort((a,b) => a-b);
    const min = returns[0], max = returns.at(-1), median = (returns[Math.floor((returns.length-1)/2)] + returns[Math.floor(returns.length/2)])/2;
    out.append(table(["Пар", "Исключено", "Среднее", "Медиана", "Ст. отклонение", "Мин.", "Макс."],
      [[returns.length,candles.length-1-returns.length,mean,median,sd,min,max].map(num)]));
    const bins = Array(min === max ? 1 : Math.min(32, Math.ceil(Math.sqrt(returns.length)))).fill(0);
    const step = (max-min)/bins.length || 1;
    for (const n of returns) bins[Math.min(bins.length-1,Math.floor((n-min)/step))]++;
    const svg = plot("Частота доходностей в базисных пунктах", 222);
    const width = 864/bins.length, peak = Math.max(...bins);
    bins.forEach((n,i) => {
      const h = 146*n/peak;
      const bar = vector("rect",{x:48+width*i,y:184-h,width:width-2,height:h,fill:"var(--a)"},svg);
      vector("title",{},bar,num(min+step*i)+" … "+num(Math.min(max,min+step*(i+1)))+" б.п. · "+num(n)+" пар");
    });
    vector("text",{x:48,y:24},svg,"Максимальная частота · "+num(peak));
    vector("text",{x:48,y:207},svg,num(min)+" б.п.");
    vector("text",{x:912,y:207,"text-anchor":"end"},svg,num(max)+" б.п.");
    out.append(svg);
    return out;
  }
  function candleChart(slice, at, choose) {
    const chart = plot("Свечи и объёмы. Для перехода к свече используйте таблицу.", 352);
    const max = Math.max(...slice.map(c=>c.high)), min = Math.min(...slice.map(c=>c.low));
    const volume = Math.max(1,...slice.map(c=>c.volume)), width = 860/slice.length;
    const y = value => max===min ? 126 : 232-212*(value-min)/(max-min);
    for (let i=0;i<5;i++) {
      const left = 20 + i*53;
      vector("line",{x1:0,x2:860,y1:left,y2:left,stroke:"var(--edge)"},chart);
      vector("text",{x:873,y:left+4},chart,num(max-i*(max-min)/4));
    }
    slice.forEach((c,i) => {
      const x = width*(i+.5), size = Math.min(20,width*.72);
      const color = c.close >= c.open ? "var(--up)" : "var(--down)";
      const g = vector("g",{class:"md-bar"},chart);
      vector("title",{},g,time(c.at)+" · "+[c.open,c.high,c.low,c.close,c.volume].map(num).join(" / "));
      vector("rect",{x:x-width/2,y:4,width,height:314,fill:c.at===at ? "var(--soft)" : "transparent"},g);
      vector("line",{x1:x,x2:x,y1:y(c.low),y2:y(c.high),stroke:color},g);
      vector("rect",{x:x-size/2,y:y(Math.max(c.open,c.close)),width:size,height:Math.max(1,Math.abs(y(c.open)-y(c.close))),fill:color},g);
      const h = 61*c.volume/volume;
      vector("rect",{x:x-size/2,y:315-h,width:size,height:h,fill:color,opacity:.65},g);
      if (i && day(c.at)!==day(slice[i-1].at)) {
        vector("line",{x1:x-width/2,x2:x-width/2,y1:8,y2:316,stroke:"var(--quiet)","stroke-dasharray":"3 5"},g);
      }
      g.onclick = () => choose(c.at);
    });
    vector("text",{x:873,y:269},chart,"Объём");
    vector("text",{x:0,y:342},chart,time(slice[0].at));
    vector("text",{x:860,y:342,"text-anchor":"end"},chart,time(slice.at(-1).at));
    return chart;
  }
  function candlesPanel(candles, state, go) {
    const root = panel(), count = [24,48,96,192].includes(+state.bars) ? +state.bars : 48;
    const i = state.at ? candles.findIndex(c=>Date.parse(c.at)===Date.parse(state.at)) : 0;
    const offset = Math.floor(Math.max(0,i)/count)*count;
    const slice = candles.slice(offset,offset+count);
    const selectTime = at => go({at});
    const earlier = btn("Раньше",()=>selectTime(candles[Math.max(0,offset-count)].at));
    const later = btn("Позже",()=>selectTime(candles[offset+count].at));
    earlier.disabled = offset === 0;
    later.disabled = offset+count>=candles.length;
    const sizes = select("Свечей на графике",[24,48,96,192].map(n=>[n,n+" св."]),count,bars=>go({bars}));
    const find = el("input"), advice=note("");
    find.type="date";
    find.setAttribute("aria-label","Торговый день, МСК");
    find.min=day(candles[0].at);
    find.max=day(candles.at(-1).at);
    if (i>=0) find.value=day(candles[i].at);
    find.onchange=()=>{
      const match = candles.find(c=>day(c.at)===find.value);
      if (!match) advice.textContent="За этот день нет свечей. Выбранная точка сохранена.";
      else selectTime(match.at);
    };
    root.append(group("actions row",earlier,later,sizes,find,note((offset+1)+"–"+(offset+slice.length)+" из "+num(candles.length))),advice);
    if (i<0) root.append(warn("Закрытие по ссылке отсутствует. Показано начало выборки без подстановки соседней свечи."));
    else {
      const c=candles[i];
      root.append(el("strong","",time(c.at)+" МСК   ·   O "+num(c.open)+"   H "+num(c.high)+"   L "+num(c.low)+"   C "+num(c.close)+"   ·   Объём "+num(c.volume)));
    }
    root.append(candleChart(slice,candles[i]?.at,selectTime),
      note("Шкала по порядку свечей. Пунктир разделяет торговые дни. Закрытие в 00:00 относится к предыдущему дню."),
      table(["Закрытие, МСК","Открытие","Максимум","Минимум","Закрытие","Объём"],slice.map(c=>[
        btn(time(c.at),()=>selectTime(c.at),c.at===candles[i]?.at),...[c.open,c.high,c.low,c.close,c.volume].map(num)
      ])));
    return root;
  }
  function snapshot(root, data, state, go, fromDb=false) {
    const candles = data.candles || [];
    const options = [];
    if (candles.length) {
      options.push(["candles","Свечи"],["stats","Статистика"]);
      root.append(note([data.symbol,data.timeframe,data.source || "Источник не указан",
        time(candles[0].at)+" — "+time(candles.at(-1).at)+" МСК · по закрытию"].filter(Boolean).join(" · ")));
    } else {
      root.append(note(fromDb ? "В выбранном периоде нет свечей." :
        "В этом результате нет сохранённых свечей. Текущие котировки вместо них не подставляются."));
    }
    if (!fromDb) options.push(["quality","Периоды и качество"],["features","Признаки"]);
    if (!options.length) return;
    const selected = options.some(([id])=>id===state.tab) ? state.tab : options[0][0];
    root.append(group("tabs row", ...options.map(([id,text])=>btn(text,()=>go({tab:id}),id===selected))));
    if (selected==="quality") root.append(quality(data));
    if (selected==="features") root.append(features(data));
    if (selected==="stats") root.append(statistics(candles,Number((data.timeframe || "M15").slice(1))));
    if (selected==="candles") root.append(candlesPanel(candles,state,go));
  }
  async function reports({state,go}, root) {
    const {items,invalid} = await get("/api/preparations");
    if (invalid) root.append(warn("Не удалось прочитать отчёты · "+invalid));
    if (!items.length) {
      root.append(note("В этом хранилище нет доступных отчётов B00. Можно открыть сохранённый результат запуска."));
      return;
    }
    const report = items.find(r=>r.id===state.prep);
    const picker = select("Отчёт B00", [["","Выберите отчёт подготовки"], ...items.map(r=>
      [r.id, [r.symbol,r.source,r.id,"шагов · "+r.folds.length].join(" · ")])],
      report?.id || "", prep=>go({prep,fold:"0"}));
    root.append(group("row",picker),note("Самостоятельный отчёт B00. Совпадение периода не подтверждает связь с конкретным обучением."));
    if (!report) {
      if (state.prep) root.append(warn("Отчёт по ссылке не найден."));
      return;
    }
    const index = Number(state.fold || 0), fold = report.folds[index];
    root.append(group("row",select("Шаг разбиения",report.folds.map((f,i)=>
      [i,"Шаг "+(i+1)+" · проверка "+f.dates[2]+" — "+f.dates[3]]), index, next=>go({fold:next}))));
    if (!fold) {
      root.append(warn("Выбранный шаг отсутствует."));
      return;
    }
    const intervals = fold.intervals, unresolved = fold.unresolved;
    const summary = panel(title("Покрытие выборок · M15"),
      note("Даты по началу свечи, МСК. Правая граница исключена. В последних столбцах число окон с известным исходом."),
      table(["Выборка","С","До","Свечей","Окон","Прогрев","Перерыв","Разрыв","Цель 1","Цель 4"],
        ["train","validation","test"].map((key,i)=>{
          const s = fold.sets[key];
          return [labels[i],fold.dates[i],fold.dates[i+1],
            ...[s.bars,s.ready,s.warmup+s.history,s.break,s.gap+s.indicator_gap,s.scored_1,s.scored_4].map(num)];
        })),
      note("Смен дня · "+num(intervals.day_change || 0)+"   ·   Известных перерывов · "+num(intervals.break || 0)+
           "   ·   Необъяснённых интервалов · "+num(unresolved.length)));
    if (unresolved.length) summary.append(table(["Начало свечи до разрыва, МСК","Следующее начало, МСК"],
      unresolved.map(gap=>[time(gap.from),time(gap.to)])));
    summary.append(note("SHA-256 истории шага · "+fold.history_sha256));
    root.append(summary, features({...fold,lookback:report.lookback}));
  }
  function database(root) {
    const controls = group("stack"), content = group("stack");
    const connect = btn("Открыть список инструментов", async () => {
      connect.disabled = true;
      controls.replaceChildren(note("Читаем список инструментов…"));
      content.replaceChildren();
      try {
        const {items} = await get("/api/market");
        if (!items.length) {
          controls.replaceChildren(note("В базе нет доступных рядов."));
          return;
        }
        const instrument = select("Ряд свечей",items.map((s,i)=>[i,
          [s.symbol,"M"+s.timeframe,s.source,num(s.count)+" св."].join(" · ")]),0);
        const start = el("input"), end = el("input"), limits = note("");
        start.type = end.type = "date";
        const from = el("label","","С "), to = el("label","","До, не включая ");
        from.append(start);
        to.append(end);
        let revision = 0;
        function choose() {
          revision++;
          const s = items[instrument.value];
          start.min = s.first;
          start.max = s.last;
          start.value = end.value = "";
          content.replaceChildren();
          limits.textContent="Доступно с "+s.first+" по "+s.last+" по началу свечи, МСК. Выберите период явно, чтобы не открыть отложенные данные.";
        }
        instrument.onchange = choose;
        start.onchange = end.onchange = () => { revision++; content.replaceChildren(); };
        choose();
        const read = btn("Показать свечи",async ()=>{
          if (!start.value || !end.value || end.value<=start.value || !start.validity.valid) {
            content.replaceChildren(warn("Задайте начало в доступной истории и более позднюю дату окончания."));
            return;
          }
          const ticket = ++revision;
          const {symbol,timeframe,source} = items[instrument.value];
          const params = new URLSearchParams({symbol,timeframe,source,start:start.value,end:end.value});
          content.replaceChildren(note("Читаем свечи…"));
          try {
            const data = await get("/api/market?"+params);
            const state = {};
            function render(change) {
              if (ticket!==revision) return;
              content.replaceChildren();
              snapshot(content,data,Object.assign(state,change),render,true);
            }
            render({});
          } catch (e) {
            if (ticket===revision) content.replaceChildren(warn(e.message));
          }
        });
        controls.replaceChildren(group("row",instrument,from,to,read),limits);
      } catch {
        controls.replaceChildren(warn("Каталог PostgreSQL недоступен. Проверьте подключение TRADEBOT_DATABASE_URL и запуск B04 со стандартным хранилищем."));
      } finally {
        connect.disabled=false;
      }
    });
    root.append(panel(title("История из PostgreSQL"),note("Только чтение. При переходе к базе запросов к Finam нет. Эти котировки не заменяют снимки экспериментов."),
      group("row",connect),controls),content);
  }
  // Переключение свечей работает с одним снимком. При обновлении каталога
  // меняется объект item и данные снова проходят проверку на сервере.
  let currentSnapshot;
  async function runData({state,items,go,openRun},root) {
    const kinds = {train:"Обучение",forecast:"Прогноз",simulation:"Симуляция"};
    const item = items.find(x=>x.key===state.key);
    const choices = items.map(x=>[x.key,
      [kinds[x.type],x.symbol,x.timeframe,x.algorithm,x.scaling,x.id.slice(0,8)].filter(Boolean).join(" · ")]);
    const picker = select("Сохранённый запуск",[["","Выберите запуск"], ...choices],item?.key || "",
      key=>go({key,tab:"",at:""}));
    const controls = group("row",picker);
    root.append(controls);
    if (!item) {
      if (state.key) root.append(warn("Выбранный запуск недоступен. Проверьте каталог."));
      root.append(note("Для графика и статистики выберите прогноз или симуляцию. У обучения доступны параметры выборок и преобразований."));
      return;
    }
    controls.append(btn("Открыть паспорт",()=>openRun(item.key)));
    if (currentSnapshot?.item !== item) {
      const request = get("/api/run-data?key="+encodeURIComponent(item.key));
      currentSnapshot = {item,request};
      request.catch(()=>{if (currentSnapshot?.request===request) currentSnapshot=null;});
    }
    const result = await currentSnapshot.request;
    snapshot(root,{symbol:item.symbol,timeframe:item.timeframe,dates:item.dates,...result},state,go);
  }
  window.renderMarketData = async ctx=>{
    const mode = ctx.state.source || "run", root = group("stack md-data");
    const choices=[["run","Данные запуска"],["prep","Отчёты B00"],["db","База данных"]];
    ctx.root.replaceChildren(group("row", ...choices.map(([source,label])=>btn(label,
      ()=>ctx.go({source,key:"",at:"",tab:"",prep:"",fold:""}),source===mode))),root);
    try {
      if (mode==="db") database(root);
      else if (mode==="prep") await reports(ctx,root);
      else await runData(ctx,root);
    } catch (e) {
      if(mode==="run") throw e;
      root.append(warn("Не удалось открыть данные. "+e.message));
    }
  };
})();
