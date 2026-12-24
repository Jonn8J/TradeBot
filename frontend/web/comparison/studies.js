// Локальный журнал. Markdown и пользовательские параметры выводим только как текст.
(() => {
  "use strict";
  const kinds = new Map(Object.entries({
    technical: "Техническая проверка", exploratory: "Разведочный опыт",
    research: "Исследовательский опыт", archive: "Архив", planned: "План"
  }));
  const statuses = new Map(Object.entries({
    planned: "Запланировано", completed: "Выполнено", in_progress: "В работе",
    deferred: "Отложено"
  }));
  const views = {overview:"Обзор",protocol:"Протокол",runs:"Прогоны",results:"Результаты",findings:"Выводы",history:"История"};
  const kind = r => kinds.get(r.type) || r.type;
  const status = r => statuses.get(r.status) || r.status;
  const phase = r => r.period_previously_used === "true" ? "Период уже изучен" :
    r.period_previously_used === "false" ? "Ранее не использован по записи" : "";
  const planned = r => [r.type, r.status].includes("planned");
  const dest = r => ({page:"studies",study:r.id});
  const label = r => r.id + " · " + r.title;
  const join = values => values.filter(Boolean).join(" · ");
  function el(tag, cls, ...children) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    n.append(...children.filter(c => c != null && c !== false));
    return n;
  }
  const muted = text => el("span","muted",text);
  const row = (...children) => el("div","row",...children);
  const heading = name => el("h3","",name);
  function button(label, fn, cls = "") {
    const btn = el("button",cls,label);
    btn.type = "button";
    btn.onclick = fn;
    return btn;
  }
  function table(headers, rows) {
    const cells = (tag, values) => el("tr","", ...values.map(v => el(tag,"",v)));
    return el("div","tablewrap",el("table","",el("thead","",cells("th",headers)),
      el("tbody","",...rows.map(values => cells("td",values)))));
  }
  function favorite(ctx, r) {
    const obj = dest(r);
    return button(ctx.isFavorite(obj) ? "Убрать запись из избранного" : "Запись в избранное", () => {
      ctx.favorite(obj,label(r));
      ctx.render();
    });
  }
  function connections(r, items) {
    const keys = new Set(r.runs);
    for (const item of items) {
      // Одни и те же прогнозы могут участвовать в других опытах. Показываем
      // прямые зависимости отдельно от перечисленных автором ID.
      if (item.type === "simulation" && r.runs.includes(item.parent)) keys.add(item.key);
    }
    return [...keys].map(key => items.find(i => i.key === key) || {key, missing:true});
  }
  function catalog(ctx, library, box) {
    const {state:s,go,items} = ctx;
    const records = library.items;
    const groups = [["all","Все эксперименты"],["directions","По направлениям"],["ideas","Гипотезы"],["pinned","Избранное"]];
    const query = el("input");
    query.type = "search";
    query.placeholder = "Номер, вопрос, модель или текст записи";
    query.setAttribute("aria-label","Найти исследование");
    query.value = s.query || "";
    const filter = el("form","study-filter");
    const find = el("button","primary","Найти");
    filter.onsubmit = e => { e.preventDefault(); go({query:query.value.trim()}); };
    filter.append(query,find);
    const facets = [
      ["kind","Тип",kind],["status","Статус",r => [status(r),r.hypothesis_status]],
      ["topic","Направление",r => r.direction],["tag","Тег",r => r.tags],
      ["model","Модель",r => r.models],["symbol","Актив",r => r.symbols],
      ["tf","Интервал",r => r.timeframe],["period","Период",r => r.period],
      ["use","Статус данных",phase]
    ];
    const values = (r,get) => [get(r)].flat().filter(Boolean);
    for (const [key,name,get] of facets) {
      const field = el("select");
      field.setAttribute("aria-label",name);
      field.add(new Option(name,""));
      const options = new Set(records.flatMap(r => values(r,get)));
      if (!options.size && !s[key]) continue;
      for (const val of [...options].sort()) field.add(new Option(val,val));
      field.value = s[key] || "";
      field.onchange = () => go({[key]:field.value, query:query.value.trim()});
      filter.append(field);
    }
    filter.append(button("Сбросить",() => go(Object.fromEntries(["query",...facets.map(f=>f[0])].map(k=>[k,""])))));
    const list = records.filter(r =>
      (s.group !== "pinned" || ctx.isFavorite(dest(r))) &&
      (s.group !== "ideas" || r.hypothesis || r.hypotheses.length || planned(r) || /^## Гипотез/m.test(r.text)) &&
      facets.every(([key,,get]) => !s[key] || values(r,get).includes(s[key])) &&
      [label(r),r.text,r.question,r.hypothesis,...r.hypotheses,...r.tags,...r.models,...r.symbols,...r.runs]
        .join(" ").toLowerCase().includes((s.query||"").toLowerCase()));
    const missing = list.filter(r => connections(r,items).some(i=>i.missing)).length;
    box.append(el("div","tabs",...groups.map(([id,text])=>button(text,()=>go({group:id}),
      (s.group||"all")===id?"active":""))),filter,
      muted(join(["Записей " + list.length, "Технических проверок " + list.filter(r=>r.type==="technical").length,
        "Запланировано " + list.filter(planned).length, "С недоступными ссылками на прогоны " + missing])));
    if (!list.length) box.append(el("p","",s.group==="ideas"?
      "Нет подходящих записей с явно указанной гипотезой или планом. Добавьте их в шапку Markdown.":
      "Записей не найдено. Проверьте фильтры и каталог docs/experiments."));
    const grouped = new Map();
    for (const r of list) {
      const name = s.group==="directions"?r.direction||"Без направления":"";
      if (!grouped.has(name)) grouped.set(name,[]);
      grouped.get(name).push(r);
    }
    for (const [name,records] of grouped) {
      if (name) box.append(heading(name));
      const rows = records.map(r => el("div","study-entry",
        el("div","",button(label(r),()=>go({study:r.id,tab:"overview"}),"study-link"),
          el("div","muted",join([r.question||r.hypothesis,...r.symbols,r.timeframe,r.period,...r.models,...r.tags]))),
        el("div","",kind(r),el("div","muted",join([status(r),r.hypothesis_status,phase(r)]))),favorite(ctx,r)));
      box.append(el("div","panel study-list",...rows));
    }
  }

  // Поддерживаем заголовки, таблицы, абзацы, команды и проверенные локальные
  // переходы. Из текста записи не создаём внешние запросы, HTML и скрипты.
  const cells = line => line.trim().slice(1,-1).split("|").map(x=>x.trim());
  function markdown(text, open) {
    const lines = text.split("\n");
    const out = el("article","study-text");
    let pre = null;
    for (let i=0;i<lines.length;i++) {
      const line = lines[i].trimEnd();
      if (line.startsWith("```")) {
        pre = pre ? null : el("pre");
        if (pre) out.append(pre);
      } else if (pre) pre.append(line+"\n");
      else if (line.startsWith("|") && /^\|\s*:?-+/.test(lines[i+1])) {
        const rows = [];
        i++;
        const headers = cells(line);
        while (lines[i+1]?.startsWith("|")) rows.push(cells(lines[++i]));
        out.append(table(headers,rows));
      } else if (line && !line.startsWith("# ")) {
        const p = el(/^#{2,3} /.test(line)?"h3":"p");
        let offset = 0;
        const clean = line.replace(/^#{2,3} /,"");
        for (const m of clean.matchAll(/\[([^\]]+)\]\(([^)]+)\)|\*\*(.+?)\*\*|\x60([^\x60]+)\x60/g)) {
          p.append(clean.slice(offset,m.index));
          const ref = m[2]?.match(/^(?:\.\/)?(\d{3,})-[\w-]+\.md(?:#.*)?$/);
          if (ref) p.append(button(m[1],()=>open(ref[1]),"study-link"));
          else p.append(m[1]||el(m[3]?"strong":"code","",m[3]||m[4]));
          offset = m.index + m[0].length;
        }
        p.append(clean.slice(offset));
        out.append(p);
      }
    }
    return out;
  }

  function parts(r) {
    const pieces = r.text.split(/(?=^## )/m);
    const intro = pieces.shift().replace(/^# .+\n?/,"").trim();
    const protocol = [], results = [], history = [], findings = [];
    for (const part of pieces) {
      if (/^## (?:Протокол|Контролируемые|Гипотез|Условия|Настройки|Данные|Периоды|Вопрос)/i.test(part)) protocol.push(part);
      else if (/^## (?:История|Повтор|Воспроизведение|Как повторить|Связь с)/i.test(part)) history.push(part);
      else if (/^## (?:Вывод|Заключение|Ограничения)/i.test(part)) findings.push(part);
      else results.push(part);
    }
    return {intro,protocol:protocol.join("\n"),results:results.join("\n"),history:history.join("\n"),findings:findings.join("\n")};
  }
  function runs(ctx, record, links) {
    if (!links.length) return muted(planned(record)?
      "Проверка запланирована. Запуски пока не требуются.":
      "В записи нет подтверждённых ссылок на прогоны. Сверьте сведения в полном тексте.");
    const types = {train:"Обучение",forecast:"Прогноз",simulation:"Симуляция"};
    // Собираем цепочки исключительно по родительским ID. Повторные симуляции
    // остаются разными строками, недоступные записи не скрываем.
    const ordered = [];
    const seen = new Set();
    function append(item) {
      if (seen.has(item.key)) return;
      seen.add(item.key);
      ordered.push(item);
      for (const child of links) if (child.parent === item.key) append(child);
    }
    for (const item of links) append(item);
    const objects = ordered.map(i=>{
      if (i.missing) return [i.key.slice(i.key.indexOf(":")+1).slice(0,8),"Недоступно",i.key,muted("Проверьте хранилище")];
      const actions = row(button("Данные",()=>ctx.openData(i.key)),button("К сравнению",()=>ctx.add(i.key)));
      for (const rule of i.variants||[]) actions.append(button(rule,()=>ctx.openView(i.key,rule)));
      const open = button(i.id.slice(0,8),()=>ctx.openRun(i.key),"study-link");
      open.title = "Открыть паспорт "+i.id;
      return [open, types[i.type], el("div","",join([i.algorithm,ctx.scale(i.scaling)]),
        el("div","muted",join([i.symbol,i.timeframe,i.parent && "из "+i.parent.split(":")[1]?.slice(0,8)]))),actions];
    });
    return el("div","stack study-runs", muted("Нажмите ID, чтобы открыть паспорт. По каждому прогнозу показаны все найденные симуляции, включая возможные повторы."),
      table(["ID","Запуск","Условия","Переходы"],objects));
  }

  function periods(links) {
    // У позднего выпуска B02 проверка может начинаться позже конца валидации.
    // Учитываем сохранённую границу, не заполняя интервал автоматически.
    const rows = new Map();
    for (const i of links) {
      if (i.type!=="forecast" || i.dates?.length!==4 || !i.validation_end) continue;
      const [a,b,c,d] = i.dates;
      const key = JSON.stringify([a,b,i.validation_end,c,d]);
      if (!rows.has(key)) rows.set(key, [
        a+" — "+b, b+" — "+i.validation_end, c+" — "+d, []
      ]);
      rows.get(key)[3].push(i.id.slice(0,8));
    }
    if (!rows.size) return null;
    return el("section","panel",heading("Периоды по сохранённым прогнозам"),
      muted("Границы в МСК. Правая дата каждого интервала исключена."),
      table(["Обучение","Валидация","Проверка","ID прогнозов"],
        [...rows.values()].map(([train,valid,test,ids])=>[train,valid,test,ids.join(", ")])));
  }

  // Извлекаем значения из авторской таблицы. Без ориентира и сопоставимых
  // строк не достраиваем критерии по косвенным признакам.
  function evidence(r) {
    const lines = r.text.split("\n");
    const start = lines.findIndex(l=>l.startsWith("|") && l.includes("Brier") && l.includes("MAE,"));
    if (start < 0) return null;
    const heads = cells(lines[start]);
    const cols = ["Алгоритм","Brier","MAE,"].map(label=>heads.findIndex(x=>x.startsWith(label)));
    if (cols.some(x=>x<0)) return null;
    const points = [];
    for (let i=start+2; lines[i]?.startsWith("|"); i++) {
      const row = cells(lines[i]);
      const [name,brier,mae] = cols.map(col=>row[col]);
      if (!name || ![brier,mae].every(n=>/^\d+,\d+$/.test(n))) return null;
      points.push({name,brier,mae});
    }
    if (points.length<2 || !points[0].name.includes("нулевая доходность")) return null;
    return {points,titles:[heads[cols[1]],heads[cols[2]]]};
  }
  const decimal = value => Number(value.replace(",","."));
  function chart({points,titles}) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns,"svg");
    const height = 88+points.length*36;
    svg.setAttribute("viewBox","0 0 840 "+height);
    svg.setAttribute("role","img");
    svg.setAttribute("aria-label","Разница ошибок с ориентиром. Отрицательные значения означают меньшую ошибку.");
    const shape = (tag,attrs,content) => {
      const n = document.createElementNS(ns,tag);
      for (const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
      if (content) n.textContent = content;
      svg.append(n);
    };
    const text = (x,y,t,weight=400)=>shape("text",{x,y,"font-family":"Segoe UI, sans-serif","font-size":15,"font-weight":weight,fill:"#1d3249"},t);
    shape("rect",{x:0,y:0,width:840,height,fill:"#f6f9fc"});
    text(18,26,"Ошибка минус ориентир по округлённым данным таблицы. Левее нуля — лучше",600);
    ["brier","mae"].forEach((metric,k)=>{
      const x = 265 + 340*k;
      const diff = points.map(p=>decimal(p[metric])-decimal(points[0][metric]));
      const scale = 116 / (Math.max(...diff.map(Math.abs)) || 1);
      text(x-116,58,titles[k],600);
      shape("line",{x1:x,x2:x,y1:69,y2:height-16,stroke:"#748594"});
      diff.forEach((value,i)=>{
        const y = 93+i*36;
        if (!k) text(18,y,i?points[i].name.slice(0,15):"Ориентир");
        shape("rect",{x:x+Math.min(0,value*scale),y:y-13,width:Math.abs(value*scale),
          height:14,fill:value>0?"#a75026":"#18726b"});
        text(x+124,y,(value>0?"+":"")+value.toFixed(6).replace(".",","));
      });
    });
    return svg;
  }
  function criteria(r, data) {
    const rows = r.criteria.map((criterion,i)=>[criterion,r.findings[i]||"Нет оценки в записи"]);
    if (data) {
      const [ref,...models] = data.points;
      for (const p of models) {
        const base = models.find(a=>a.name===p.name.replace(/ B$/," A"));
        for (const field of ["brier","mae"]) {
          const metric = field==="brier"?"Brier":"MAE, б.п.";
          function compare(q,name) {
            rows.push([p.name+" · "+metric+" ниже "+name,
              (decimal(p[field])===decimal(q[field])?"Равны после округления":
                decimal(p[field])<decimal(q[field])?"Да":"Нет")+" · "+p[field]+" против "+q[field]]);
          }
          if (base && p!==base) compare(base,"варианта A");
          compare(ref,"ориентира");
        }
      }
    }
    return rows;
  }
  function checklist(r, sections, links) {
    const checks = [["Вопрос",r.question||r.hypothesis||/вопрос|гипотез/i.test(r.text)]];
    if (!planned(r)) {
      checks.push(["Данные",/данные|история|истории|выборк/i.test(r.text)],
        ["Прогоны по ID",links.length && !links.some(l=>l.missing)],
        ["Результаты",sections.results],["Ограничения",/ограничен|ранее|уже изуч|изучал|один seed/i.test(r.text)]);
      if (r.type!=="technical") checks.push(["Критерии",r.criteria.length||/критер|ожидани/i.test(r.text)],
        ["Ориентиры",/ориентир|базов|Buy & Hold/i.test(r.text)]);
      checks.push(["Выводы",r.conclusion||sections.findings||/вывод|ожидания .*выполнены/i.test(r.text)]);
    }
    return el("details","panel",el("summary","","Проверка записи · "+checks.filter(x=>x[1]).length+" из "+checks.length),
      muted("Проверяются поля, упоминания в тексте и доступность ссылок. Научный вывод делает автор."),
      ...checks.map(([name,ok])=>el("p",ok?"":"warn",name+" — "+(ok?"найдено":"проверьте вручную"))));
  }
  function fileDownload(name, text, type) {
    const url = URL.createObjectURL(new Blob([text],{type}));
    const a = el("a");
    a.href = url; a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  function reportPanel(r, data, sections, links) {
    const preview = el("pre","study-preview");
    const basename = "tradebot-"+r.id;
    const blocks = [
      ["Протокол",sections.protocol],["Результаты",sections.results],
      ["Критерии и наблюдения",criteria(r,data).map(([q,a])=>"- "+q+" — "+a).join("\n")],
      ["Выводы",[sections.findings,r.conclusion,...r.observations].filter(Boolean).join("\n\n")],
      ["Воспроизведение",sections.history],
      ["Ссылки на запуски",links.map(i=>"- "+i.key+(i.missing?" (недоступно)":
        !r.runs.includes(i.key)?" (связано по прогнозу, возможен повтор)":"")).join("\n")],
      ["График",data && "!["+"Разница ошибок с ориентиром]("+basename+".svg)"]
    ].filter(x=>x[1]);
    const options = row();
    const update = () => {
      const intro = ["# "+label(r),join([kind(r),status(r),r.period,phase(r)]),
        join([r.direction,...r.tags,...r.symbols,r.timeframe,...r.models]),
        r.question,r.hypothesis,...r.hypotheses,sections.intro];
      preview.textContent = [...intro,...blocks.filter(b=>b[2].checked).map(([name,value])=>
        value.startsWith("## ")?value:"## "+name+"\n\n"+value)].filter(Boolean).join("\n\n")+"\n";
    };
    for (const b of blocks) {
      const input = el("input");
      input.type = "checkbox"; input.checked = true; input.onchange = update;
      b.push(input); options.append(el("label","",input," "+b[0]));
    }
    update();
    return el("details","panel",el("summary","","Сформировать отчёт"),options,preview,
      row(button("Скачать Markdown",()=>fileDownload(basename+".md",preview.textContent,"text/markdown;charset=utf-8"),"primary"),
        data && button("Скачать график SVG",()=>fileDownload(basename+".svg",new XMLSerializer().serializeToString(chart(data)),"image/svg+xml"))),
      muted(data?"Сохраните оба файла в одной папке. Проверьте относительные ссылки на исходные документы при переносе.":"Проверьте относительные ссылки на исходные документы при переносе."));
  }

  function detail(ctx,library,box) {
    const {state:s,go,items} = ctx;
    const r = library.items.find(item=>item.id===s.study);
    const open = id => go({study:id,tab:"overview"});
    const tab = id => go({tab:id});
    box.append(button("Все исследования",()=>go({study:"",tab:""}),"study-link"));
    if (!r) {
      box.append(el("p","warn","Запись недоступна. Проверьте номер и папку docs/experiments."));
      return;
    }
    const sections = parts(r);
    const data = evidence(r);
    const links = connections(r,items);
    const relations = [...new Set([...r.related_experiments,
      ...library.items.filter(i=>i.related_experiments.includes(r.id)).map(i=>i.id)])];
    const related = () => row(...relations.map(id=>{
      const other = library.items.find(item=>item.id===id);
      return other?button(label(other),()=>open(id),"study-link"):muted(id+" · нет записи");
    }));
    const current = Object.hasOwn(views,s.tab)?s.tab:"overview";
    const md = text => markdown(text,open);
    const source = el("details","panel",el("summary","","Полная запись "+r.id),md(r.text));
    box.append(row(el("h2","",label(r)),favorite(ctx,r)),
      row(el("span","badge",kind(r)),join([status(r),...r.symbols,r.timeframe,r.period,...r.models]),
        phase(r) && el("span","warn",phase(r))),
      el("div","tabs",...Object.entries(views).map(([id,name])=>
        button(name,()=>tab(id),current===id?"active":""))));
    if (current==="overview") {
      const first = sections.protocol.split("\n").find(x=>x && !x.startsWith("#"));
      const summary = sections.results.split("\n").find(x=>x && !/^[#|]/.test(x));
      box.append(el("section","panel",heading("Вопрос и основание"),
        md(r.question || r.hypothesis || sections.intro || first || "См. полную запись."),
        r.hypothesis_status && muted("Статус гипотезы · "+r.hypothesis_status),
        ...r.hypotheses.map(h=>el("p","","Дополнительная гипотеза · "+h)),
        relations.length>0 && related()),
        row(button("Открыть протокол",()=>tab("protocol")),
          button("Связанные прогоны · "+links.filter(l=>!l.missing).length,()=>tab("runs"))));
      if (r.conclusion || summary) box.append(el("section","panel",heading("Из записи автора"),
        md(r.conclusion||summary),button("К результатам",()=>tab("results"),"study-link")));
      box.append(checklist(r,sections,links));
    } else if (current==="protocol") {
      const timeline = periods(links);
      if (timeline) box.append(timeline);
      box.append(md(sections.protocol||sections.intro||"Протокол отдельно не выделен. Откройте полную запись."),
        ...r.criteria.map(c=>el("p","",c)),checklist(r,sections,links));
    } else if (current==="runs") {
      box.append(runs(ctx,r,links));
    } else if (current==="results") {
      if (data) box.append(el("div","study-chart",chart(data)));
      box.append(md(sections.results||"Отдельного раздела с результатами нет. Проверьте полную запись."),
        button("К выводам",()=>tab("findings")));
    } else if (current==="findings") {
      const rows = criteria(r,data);
      if (rows.length) box.append(heading("Критерии и наблюдения"),table(["Проверка","Доказательство"],rows));
      const author = r.conclusion || sections.findings;
      box.append(heading("Вывод автора"),md(author||"Отдельный вывод не выделен. См. полную запись."),
        ...r.observations.map(x=>el("p","","Наблюдение после проверки · "+x)),
        button("Проверить по таблицам",()=>tab("results")));

    } else {
      box.append(heading("Связанные записи"),related(),muted(join(r.journal)||"Отдельные номера решений не указаны."),
        md(sections.history||"Команды повторения и историю см. в полной записи."));
    }
    box.append(source,reportPanel(r,data,sections,links));
  }
  window.renderStudies = async ctx => {
    const box = el("div","stack study");
    ctx.root.replaceChildren(box);
    const library = ctx.studies?.items ? ctx.studies : await (await fetch("/api/studies")).json();
    for (const warning of library.warnings||[]) box.append(el("div","warn",warning));
    if (ctx.state.study) detail(ctx,library,box);
    else catalog(ctx,library,box);
  };
})();
