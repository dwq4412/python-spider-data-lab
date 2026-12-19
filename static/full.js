const controls = ["source", "year", "topic", "cop", "target"];
const exampleTerms = "data center, data centers, data centre, data centres";
const points = x => x == null ? "—" : (x > 0 ? "+" : "") + (100 * x).toFixed(1);
const sum = values => values.reduce((s, n) => s + n, 0);
const year = () => $("year").value;
const field = id => $(id).selectedOptions[0].text;
let state, data, chart, shareMode = false, byArticle = true, request = 0;

function panel(title, note, css = "") {
  const box = el("article", "", "panel " + css);
  const header = el("div", "", "heading");
  header.append(el("h2", title));
  box.append(header, el("p", note));
  $("panels").append(box);
  return box;
}

function pick(kind, value, name, page = 1) {
  refresh({kind, value, name, page}, true);
}

function choices(items, key = "key") {
  return items.map(t => new Option(t.name, t[key]));
}

async function refresh(changes = {}, jump = false) {
  const id = ++request;
  const view = changes.view || state?.view || "themes";
  const query = new URLSearchParams();
  for (const key of controls) {
    if ($(key).value && (key !== "target" || (view === state?.view && (jump || changes.keep)))) {
      query.set(key, $(key).value);
    }
  }
  const terms = changes.terms ?? state?.query.get("terms");
  if (view === "discovery" && terms) query.set("terms", terms);
  const {kind = "all", value = "", page = 1, name = "入选正文"} = changes;
  $("status").textContent = "";
  try {
    const next = await get("/api/insights", {...Object.fromEntries(query), kind, value, page});
    if (id !== request) return;
    if (!data) {
      $("source").append(...choices(next.sources.filter(s => s.indexed)));
      $("topic").append(...choices(next.topics));
      for (const item of next.sources) sourceNames[item.key] = item.name;
      for (const item of next.topics) topicNames[item.key] = item.name;
    }
    data = next;
    state = {view, query, kind, value, page, name};
    render();
    if (jump) $("articles").scrollIntoView();
  } catch (err) {
    if (id !== request) return;
    if (state) for (const key of controls) $(key).value = state.query.get(key) || "";
    $("status").textContent = "无法更新 · " + err.message;
    $("status").scrollIntoView({block: "center"});
  }
}

function render() {
  chart?.dispose();
  chart = null;
  const c = data.coverage;
  $("total").textContent = data.sources.filter(s => s.indexed).length;
  $("indexed").textContent = number(c.indexed);
  $("count").textContent = number(data.count);
  $("example").hidden = !c.indexed;
  if (!c.indexed) $("status").textContent = "暂无全文索引。补采后请运行 python -m mining，标题可在上方单独检索。";
  else if (!data.count) $("status").textContent = "本年筛选范围没有已分析正文，请切换年份或来源。";
  for (const b of $("tabs").children) b.setAttribute("aria-pressed", b.dataset.view === state.view);
  $("targetRow").hidden = !["model", "voices"].includes(state.view);
  $("target").replaceChildren(new Option("所有对象", ""), ...data.voices.targets.map(x => new Option(x, x)));
  $("target").value = state.query.get("target") || "";
  $("targetHelp").textContent = state.view === "model"
    ? "限定对象时保留句中提到该对象的候选句。模型只预测整句表达，不能推断对该对象的支持率。"
    : "仅改变发言分析。对象确定后，按同一行动比较不同群体。";
  const compare = $("comparison");
  compare.hidden = state.view === "model";
  compare.textContent = data.pairs ? "同站同月对照　" + (year()-1) + " 年 " + data.before +
    " 篇 → " + year() + " 年 " + data.after + " 篇，配对 " + data.pairs +
    " 组，排除未结束月份。" + (Math.min(data.before, data.after) < 30 ? " 样本较少，谨慎解读。" : " 各站供稿比例可能改变。")
    : year() === "2024" ? "2024 年为起始年，无上一年度对照。" : "没有可配对的同站同月正文。";
  $("panels").replaceChildren();
  ({themes, discovery, voices, model})[state.view]();
  evidenceList();
}

// 同一时间轴既可查看月度议题，也可查看按句计数的预测构成。
function timeline(box, rows, labels) {
  const node = el("div", "", "plot");
  node.id = "timeline";
  box.append(node);
  chart = echarts.init(node);
  const lines = labels && byArticle;
  const ratios = lines || (!labels && shareMode);
  const series = lines ? ["按引述句", "按文章平均"].map((name,i) => ({
    type: "line", name, symbol: "circle", symbolSize: 6,
    data: rows.map(m => i ? m.mean : sum(m.counts) ? m.counts[1] / sum(m.counts) : null)
  })) : labels ? labels.map((name, i) => ({
    name, type: "bar", stack: "voices", data: rows.map(m => m.counts[i])
  })) : [{
    type: "line", name: shareMode ? "占比" : "篇数", symbol: "circle", symbolSize: 6,
    data: rows.map(m => !m.total ? null : shareMode ? m.share : m.count),
    lineStyle: {width: 2.5}, areaStyle: {color: new echarts.graphic.LinearGradient(0,0,0,1,[
      {offset: 0, color: "#58af8d77"}, {offset: 1, color: "#64c1a404"}
    ])}
  }];
  chart.setOption({
    animation: false, color: ["#187b68", "#c46337", "#7594a8", "#d6dcd3"],
    legend: {show: !!labels, textStyle: {fontSize: 11}, selectedMode: false},
    grid: {left: 2, right: 18, top: labels ? 58 : 24, bottom: 8, containLabel: true},
    tooltip: {trigger: "axis", renderMode: "richText", confine: true, formatter: ([p]) => {
      const m = rows[p.dataIndex];
      if (lines) return m.key + "　" + m.articles + " 篇，" + sum(m.counts) + " 句\n按引述句　" +
        percent(series[0].data[p.dataIndex]) + "\n按文章平均　" + percent(m.mean);
      if (labels) return m.key + "　" + sum(m.counts) + " 句\n" + labels.map((l,i) => l + "　" + m.counts[i]).join("\n");
      return m.key + "　" + (m.total ? m.count + " / " + m.total + " 篇　" + percent(m.share) : "没有样本");
    }},
    xAxis: {type: "category", data: rows.map(r => r.key), boundaryGap: !!labels && !lines, axisTick: {show: false},
      axisLine: {lineStyle: {color: "#bdcfc6"}}, axisLabel: {interval: node.clientWidth < 480 ? 11 : 5, color: "#597268", margin: 14}},
    yAxis: {type: "value", minInterval: ratios ? 0 : 1,
      axisLabel: {formatter: ratios ? v => Math.round(100*v) + "%" : "{value}"},
      splitLine: {lineStyle: {type: "dashed", color: "#e0e8e0"}}}, series
  });
  chart.getZr().on("click", e => {
    const px = [e.offsetX, e.offsetY];
    if (!chart.containPixel("grid", px)) return;
    const i = Math.round(chart.convertFromPixel({seriesIndex: 0}, px)[0]);
    if (rows[i]) pick(labels ? "model" : "months", rows[i].key, rows[i].key);
  });
}

function ranking(kind, title, subtitle) {
  const box = panel(title, subtitle);
  const list = el("div", "", "ranking");
  for (const item of data[kind]) {
    const row = button(item.name, () => pick(kind, item.key, item.name), "metric");
    const track = el("span"), bar = el("i");
    bar.style.width = percent(item.count / (data.count || 1));
    track.append(bar);
    row.append(track, el("b", number(item.count)), el("small", points(item.delta), item.delta < 0 ? "down" : "up"));
    row.title = "本年 " + item.count + " / " + data.count + " 篇　同期 " +
      item.before + " / " + data.before + " → " + item.after + " / " + data.after + "　站点月份等权 " + points(item.balanced) + " 点";
    row.disabled = !item.count;
    list.append(row);
  }
  box.append(list);
}

function themes() {
  const box = panel("三年月度走势", "点击月份查看正文。断点表示该月缺样本，议题占比分母为当月入选来源与峰会的全部正文。");
  const units = el("div", "", "switch");
  for (const share of [false, true]) {
    const b = button(share ? "占比" : "篇数", () => { shareMode = share; render(); }, share === shareMode ? "active" : "");
    b.disabled = share && !$("topic").value;
    if (b.disabled) b.title = "先在上方选择一个全文议题";
    units.append(b);
  }
  box.firstChild.append(units);
  timeline(box, data.months);
  const top = data.topics.filter(t => t.key !== $("topic").value && t.delta != null)
    .sort((a,b) => Math.abs(b.delta) - Math.abs(a.delta))[0];
  if (top) box.append(el("p", "同期变化最大　" + top.name + "　" + percent(top.before/data.before) + " → " +
    percent(top.after/data.after) + "　" + points(top.delta) + " 个百分点。每个站点月份等权时为 " + points(top.balanced) + " 个百分点。", "finding"));
  ranking("topics", "六类议题", "本年篇数与同期占比变化（百分点）。同篇可命中多类，点击核读命中句。");
  const sites = panel("各站报道构成", "列出三年内有入选正文的网站。保留年份、峰会与议题，可横向比较各站。", "wide");
  for (const s of data.sources) {
    if (!s.indexed) continue;
    const item = button(s.name, () => pick("sources", s.key, s.name), "sourceRow");
    const cells = el("span");
    for (let month = 1; month <= 12; month++) {
      const label = year() + "-" + String(month).padStart(2,"0");
      const cell = el("i", "", s.missing.includes(label) ? "empty" : "");
      cell.title = label + (cell.className ? " 无样本" : " 有正文");
      cells.append(cell);
    }
    item.append(cells, el("small", s.months + " 个月"), el("b", s.count + " / " + s.total + " 篇"),
      el("span", !s.total ? "缺样本" : $("topic").value ? percent(s.count/s.total) + "　" + points(s.delta) + " 点" :
      percent(s.total / sum(data.sources.map(r => r.total))) + " 的样本"));
    item.disabled = !s.count;
    sites.append(item);
  }
}

function checkTerms() {
  const box = panel("合并词形复查", "输入英文词组，用逗号分隔不同写法。任意一个命中即计一篇，忽略大小写，空格也匹配连字符。", "wide");
  const form = el("form");
  const input = el("input");
  input.type = "search";
  input.id = "terms";
  input.maxLength = 160;
  input.setAttribute("aria-label", "待复查的英文词组");
  input.value = state.query.get("terms") || exampleTerms;
  const run = el("button", "复查全文");
  form.append(input, run);
  form.onsubmit = e => {
    e.preventDefault();
    run.disabled = true;
    refresh({terms: input.value.trim()}).finally(() => { run.disabled = false; });
  };
  box.append(form);
  const result = data.terms;
  if (!result) return;
  const buttons = el("div", "", "tags");
  for (const [key, label, total] of [["before", (year()-1) + " 年同期", data.before],
    ["after", year() + " 年同期", data.after], ["current", year() + " 年全部", data.count]]) {
    if (!total) continue;
    const value = result[key];
    const b = button(label + "　" + value + "/" + total + " 篇 · " + percent(value/total),
      () => pick("terms", key, label + " · 合并词形"));
    b.disabled = !value;
    buttons.append(b);
  }
  box.append(buttons);
  if (!data.pairs) return;
  if (result.after) {
    const finding = el("p", "本年同期有 " + result.after + " 篇正文提到这些词，其中 " +
      (result.after - result.body_only) + " 篇的标题也提到了。", "finding");
    if (result.body_only) {
      finding.append(button("查看仅正文命中的 " + result.body_only + " 篇 →",
        () => pick("terms", "body_only", "本年同期 · 仅正文命中"), "termCount"));
    }
    box.append(finding);
  }
  const rows = [];
  for (const s of data.sources) {
    const key = s.key;
    if (!result.totals.before[key]) continue;
    const cell = period => {
      const hits = result.sites[period][key] || 0, n = result.totals[period][key];
      const b = button(hits + "/" + n + " · " + percent(hits/n), () => {
        $("source").value = key;
        pick("terms", period, "合并词形");
      }, "termCount");
      b.disabled = !hits;
      return b;
    };
    const change = (result.sites.after[key] || 0) - (result.sites.before[key] || 0);
    rows.push([s.name, cell("before"), cell("after"), (change > 0 ? "+" : "") + change]);
  }
  box.append(el("p", "各站同期命中篇数 / 可比正文数。点击数字，查看该站这一期的原句。"));
  table(box, ["来源", year()-1 + " 年", year() + " 年", "增减（篇）"], rows);
}

function discovery() {
  checkTerms();
  const groups = panel("全文相似的报道", "全库 TF-IDF 与 K-Means 分组。按本年篇数排序，点击后最接近组中心的报道排在前面。");
  if (!data.clusters.length) groups.append(el("p", "样本或有效词汇不足。", "finding"));
  for (const group of data.clusters) {
    const title = group.terms.slice(0, 3).join(" · ");
    const item = button("", () => pick("clusters", group.key, title), "cluster");
    item.append(el("b", title), el("small", group.count + " 篇"), el("span", group.representative));
    item.title = group.terms.join(" / ");
    groups.append(item);
  }
  const box = panel("出现更频繁的词组", "按同期含词篇数占比增幅排序，至少两篇出现。移除停用词后相邻的两个词，原文中可能有间隔。");
  if (!data.phrases.length) box.append(el("p", "没有满足条件的增长词组。", "finding"));
  for (const p of data.phrases) {
    const row = button(p.name, () => pick("phrases", p.key, p.name + " · 同期正文"), "phrase");
    row.append(el("small", p.before + " → " + p.count + " 篇"), el("b", points(p.delta) + " 点"));
    row.title = percent(p.before/data.before) + " → " + percent(p.count/data.after);
    box.append(row);
  }
}

function table(box, headers, rows) {
  const node = el("table");
  for (const [i, values] of [headers, ...rows].entries()) {
    const row = node.insertRow();
    for (const value of values) {
      const cell = el(i ? "td" : "th");
      cell.append(value);
      row.append(cell);
    }
  }
  box.append(node);
}

function voices() {
  ranking("frames", "报道怎样讲述问题", "按原句中的叙事词归类，可重叠。显示本年篇数与同期占比变动（百分点），不推断记者个人态度。");
  ranking("groups", "报道提及哪些发言者", "按明确归属的主体分类，显示本年篇数与同期占比变动（百分点）。同一篇可引述多类主体。");
  const v = data.voices;
  const box = panel("对具体行动的表态", "本年 " + v.articles + " 篇，共 " + v.total + " 条线索，主体可识别 " +
    v.identified + " 条。每篇同类主体对同一对象的同方向表态计一次。");
  const target = $("target").value;
  const tags = el("div", "", "tags");
  const directions = ["支持", "反对或批评", "有条件支持", "待核"];
  tags.append(button("所有线索 " + v.total, () => pick("voices", "", "发言线索")));
  for (const s of directions) {
    if (s !== "待核" && !target) continue;
    const count = v.directions[s] || 0;
    const b = button(s + " " + count, () => pick("voices", s, s));
    b.disabled = !count;
    tags.append(b);
  }
  box.append(tags);
  const compare = panel("按年核对发言", "按自然年计线索数，含未结束月份，样本有缺口。不同年度的来源构成可能不同。");
  if (!target || target === "对象待核") {
    box.append(el("p", "请先选择具体对象，再查看各类发言者的态度。", "finding"));
    for (const t of v.targets.filter(t => t !== "对象待核").slice(0,5)) {
      compare.append(button(t, () => { $("target").value = t; refresh({keep: true}); }, "ghost suggestion"));
    }
    if (!v.targets.length) compare.append(el("p", "暂无可识别的对象。"));
    return;
  }
  const cells = counts => directions.map(d => counts ? counts[d] || 0 : "—");
  const head = ["支持", "批评", "条件", "待核"];
  table(box, ["主体", ...head], Object.entries(v.actors).map(([name,c]) => [name, ...cells(c)]));
  table(compare, ["年份", ...head], ["2024","2025","2026"].map(y => [y, ...cells(v.annual[y])]));
  compare.append(el("p", "破折号表示缺少该对象的发言记录。主体、对象、否定或态度无法明确时归入待核。"));
}

function model() {
  const m = data.model;
  if (!m?.matrix) {
    panel("暂未训练分类器", m?.message || "运行 python -m stance 标注本地候选句，再运行 python -m mining。", "wide");
    return;
  }
  const box = panel(byArticle ? "批评句占比" : "月度表达构成", "三年合计 " + number(sum(m.months.map(r => sum(r.counts)))) +
    " 个候选句。点击月份读原句。模型最高分低于 " + m.threshold + " 的句子单列待核。");
  const units = el("div", "", "switch");
  for (const isRatio of [true, false]) {
    units.append(button(isRatio ? "占比" : "句数", () => {
      byArticle = isRatio;
      render();
    }, byArticle === isRatio ? "active" : ""));
  }
  box.firstChild.append(units);
  if (byArticle) box.append(el("p", "按引述句统计时，长文影响更大。按文章平均时，先算各篇批评句占比，再对有候选句的报道取平均。", "finding"));
  timeline(box, m.months, m.labels);
  const annual = m.months.filter(r => r.key.startsWith(year()));
  const totals = m.labels.map((_, i) => sum(annual.map(r => r.counts[i])));
  box.append(el("p", year() + " 年共 " + number(sum(totals)) + " 句　·　" +
    m.labels.map((name,i) => name + " " + number(totals[i])).join("　")));
  const validation = panel("留出验证", "全库初标 " + m.labeled + " 句，按文章分组，训练 " + m.train +
    " 句，验证 " + m.articles + " 篇 " + m.test + " 句。验证按最高分类分数统计。");
  validation.firstChild.append(el("span", "探索性结果", "flag"));
  table(validation, ["指标", "逻辑回归", "多数类基线"], [
    ["准确率", percent(m.accuracy), percent(m.baseline)],
    ["宏平均 F1", m.macro_f1.toFixed(3), m.base_f1.toFixed(3)]
  ]);
  validation.append(el("p", "混淆矩阵　行是初标，列是模型预测。"));
  const names = ["倡议", "批评", "陈述"];
  table(validation, ["初标 ↓", ...names], m.matrix.map((row, i) => [names[i], ...row]));
  validation.append(el("p", "批评表达容易漏判。初标未经双人复核，曲线来自全部标注重训的模型，只能用于挑选原句。", "fine"));
  const changes = panel("批评表达的变化", "对比连续两段各三个月的批评句占比，分母含待核。每月均须有数据，每段至少 10 句，排除未结束月份。列出绝对变化最大的三组，选择末月核对样本。", "wide");
  const windows = m.months.map((row,i) => ({...row, i})).filter(r => r.delta != null)
    .sort((a,b) => Math.abs(b.delta) - Math.abs(a.delta)).slice(0,3);
  if (!windows.length) changes.append(el("p", "当前数据不足以比较两个连续窗口。", "finding"));
  for (const w of windows) {
    const summary = start => {
      const part = m.months.slice(start, start+3);
      const total = sum(part.map(r => sum(r.counts)));
      const negative = sum(part.map(r => r.counts[1]));
      return part[0].key + " 至 " + part[2].key + "　" + negative + "/" + total + " 句（" + percent(negative/total) + "）";
    };
    const b = button("", () => pick("model", w.key, w.key + " · 窗口末月"), "window");
    b.append(el("span", summary(w.i-5)), el("span", summary(w.i-2)), el("b", points(w.delta) + " 个百分点 ↗"));
    changes.append(b);
  }
  changes.append(el("p", "同一篇长文可能包含很多候选句，结果也会受来源和话题更替影响。窗口重叠，大小排序不代表统计显著性。"));
}

function evidenceList() {
  const {page, name, kind, value} = state;
  const {count, items} = data.list;
  const unit = ["voices","model"].includes(kind) ? " 条" : " 篇";
  $("selection").textContent = name + "　" + number(count) + unit;
  const labels = [kind === "sources" ? sourceNames[value] : field("source"),
    ["months","model"].includes(kind) ? value.slice(0,7) : kind === "terms" && value === "before" ? year()-1 : year(), field("topic"), field("cop")];
  if (["voices","model"].includes(kind)) labels.push(field("target"));
  if (kind === "terms") labels.push(state.query.get("terms"));
  $("context").textContent = labels.join("　/　") + "　·　点击报道查看离线全文及出处";
  $("list").replaceChildren();
  if (kind === "model" && count) {
    const month = value.slice(0,7);
    const row = data.model.months.find(m => m.key === month);
    const tags = el("div","","tags");
    tags.append(button("整月 " + sum(row.counts), () => pick(kind, month, month)));
    row.counts.forEach((n, i) => {
      const label = data.model.labels[i];
      tags.append(button(label + " " + n, () => pick(kind, month + "/" + i, month + " · " + label)));
    });
    $("list").append(tags);
  }
  for (const r of items) {
    const item = button("", () => showArticle(r.id, r), "evidence");
    const line = [r.published, sourceNames[r.source]];
    const v = r.voice;
    if (v?.group) line.push(v.group, v.target, "规则 " + v.position);
    if (v?.prediction && !v.group) line.push(v.target, "主体待核");
    if (v?.prediction) line.push("模型 " + v.prediction + " " + percent(v.confidence));
    const sample = el("div", r.prefix || "");
    sample.append(el("mark", r.quote), r.suffix || "");
    item.append(el("span", line.join("　·　"), "byline"), el("b", r.title), sample);
    $("list").append(item);
  }
  if (!count) $("list").append(el("p", "这个范围还没有可查的证据。"));
  const pages = Math.max(1, Math.ceil(count/8));
  $("page").textContent = page + " / " + pages;
  $("prev").disabled = page <= 1;
  $("next").disabled = page >= pages;
}

function gapNote(s, count, cause = {}) {
  const notes = [];
  if (cause.robots === 403) notes.push("读取采集规则时收到 403，程序已停止访问该站");
  if (cause["404"]) notes.push(cause["404"] + " 个链接返回 404");
  if (cause.empty) notes.push(cause.empty + " 页未提取到标题或正文");
  return s.name + " 有 " + number(count) + " 篇只有标题或摘要。" +
    (notes.length ? notes.join("，") + "。" : "本地暂无对应的失败记录。");
}

$("coverage").onclick = async () => {
  if (!data) return;
  const version = ++articleRequest;
  const box = openDetail(), c = data.coverage;
  box.append(el("h2", "哪些文章进入了全文分析？"),
    el("p", "收录 " + number(c.total) + " 个标题，取得 " + number(c.bodies) +
      " 篇正文，纳入 " + number(c.indexed) + " 篇。只有标题或摘要的记录保留在标题检索中。"));
  const missing = data.sources.filter(s => c.sites[s.key]?.total > c.sites[s.key]?.bodies);
  if (missing.length) {
    const section = el("section", "", "reason");
    box.append(section);
    const gaps = await get("/api/gaps").catch(() => ({}));
    if (version !== articleRequest) return;
    for (const s of missing) {
      const site = c.sites[s.key];
      section.append(el("p", gapNote(s, site.total - site.bodies, gaps[s.key])));
    }
  }
  if (c.excluded) box.append(el("p", c.excluded + " 篇网页首发早于 2024 年，保留离线副本，仅供阅读。"));
  if (c.damaged) box.append(el("p", c.damaged + " 篇正文校验异常，未纳入分析。"));
  if (c.bodies > c.indexed + c.excluded + c.damaged) {
    box.append(el("p", "有新正文等待分析，运行 python -m mining 后刷新页面。"));
  }
  const active = data.sources.filter(s => s.indexed);
  if (active.length) {
    table(box, ["正文来源", "三年入选", year() + " 年", "缺样本的月份"],
      active.map(s => [s.name, number(s.indexed), s.total, s.missing.map(m => Number(m.slice(5))).join("、") || "无"]));
    box.append(el("p", "年度列仅保留峰会限制。缺月表示本库没有样本，不能据此推断网站没有发稿。"));
  }
  if (c.updated) box.append(el("p", "上次分析 " + c.updated.replace("T", " ") + "，使用 " + number(c.unique) + " 份不同正文。"));
  const link = el("a", "查看标题检索与全库来源 →");
  link.href = "/titles";
  box.append(link);
};

for (const key of controls) $(key).onchange = () => {
  if (key === "topic") shareMode = Boolean($("topic").value);
  refresh({keep: key === "target"});
};
for (const b of $("tabs").children) b.onclick = () => refresh({view: b.dataset.view});
function resetFilters() {
  for (const key of controls) $(key).selectedIndex = 0;
  shareMode = false;
}
$("reset").onclick = () => {
  resetFilters();
  refresh({terms: ""});
};
$("example").onclick = () => {
  resetFilters();
  refresh({view: "discovery", terms: exampleTerms});
};
$("clear").onclick = () => pick("all", "", "入选正文");
$("prev").onclick = () => pick(state.kind, state.value, state.name, state.page-1);
$("next").onclick = () => pick(state.kind, state.value, state.name, state.page+1);
window.addEventListener("resize", () => chart?.resize());
refresh();
