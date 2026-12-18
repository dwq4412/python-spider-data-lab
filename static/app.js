const $ = id => document.getElementById(id);
const sourceNames = {};
const topicNames = {};
const trend = echarts.init($("trend"));
const number = n => n.toLocaleString("zh-CN");
const percent = n => n == null ? "缺样本" : (100 * n).toFixed(1) + "%";
let filters = {}, displayed = {}, data, page = 1, byShare = false, byWeight = false;
let requestId = 0, articleRequest = 0;

function el(tag, text = "", css = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = css;
  return node;
}

function button(text, action, css = "") {
  const node = el("button", text, css);
  node.onclick = action;
  return node;
}

async function get(path, params = {}, options = {}) {
  const res = await fetch(path + "?" + new URLSearchParams(params), options);
  const result = await res.json();
  if (!res.ok) throw Error(typeof result.detail === "string" ? result.detail : "请检查筛选条件");
  return result;
}

function syncFilters() {
  for (const key of ["source", "month", "cop", "keyword"]) $(key).value = filters[key] || "";
  $("topic").value = filters.exact ? ":" + filters.exact : filters.topic || "";
  $("offline").checked = Boolean(filters.offline);
  const names = ["source", "month", "cop", "topic"].map(key => $(key).selectedOptions[0]?.text);
  if (filters.keyword) names.push(filters.keyword);
  if (filters.offline) names.push("有离线全文");
  $("conditions").textContent = names.filter(Boolean).join(" / ");
}

async function refresh(changes = {}, targetPage = 1, jump = false) {
  const id = ++requestId;
  const next = {...filters, ...changes};
  filters = Object.fromEntries(Object.entries(next).filter(([, value]) => value));
  syncFilters();
  $("status").textContent = "";
  try {
    const [overview, list] = await Promise.all([
      get("/api/overview", filters), get("/api/articles", {...filters, page: targetPage})
    ]);
    // 快速换条件时，已经过期的响应不能覆盖较新的筛选。
    if (id !== requestId) return;
    page = targetPage;
    if (!data) {
      for (const s of overview.coverage) {
        sourceNames[s.source] = s.name;
        $("source").add(new Option(s.name, s.source));
      }
      for (const m of overview.monthly) $("month").add(new Option(m.month, m.month));
      for (const t of overview.topics) {
        topicNames[t.key] = t.name;
        $("topic").add(new Option(t.name, t.key));
      }
    }
    data = overview;
    displayed = filters;
    syncFilters();
    $("sample").hidden = data.mode !== "sample";
    for (const key of ["total", "count", "bodies"]) $(key).textContent = number(data[key]);
    drawTrend();
    drawTopics();
    drawSummits();
    drawWords();
    drawList(list);
    if (jump) $("articles").scrollIntoView();
  } catch (err) {
    if (id === requestId) {
      filters = displayed;
      syncFilters();
      $("status").textContent = "无法更新 · " + err.message;
      $("status").scrollIntoView({block: "center"});
    }
  }
}

function drawTrend() {
  const points = data.monthly;
  const color = "#167661";
  trend.setOption({
    animation: false,
    grid: {left: 8, right: 16, top: 32, bottom: 12, containLabel: true},
    tooltip: {
      trigger: "axis", renderMode: "richText", confine: true,
      formatter: ([p]) => {
        const m = points[p.dataIndex];
        return m.month + "   " + (m.total ? m.hits + " / " + m.total + " 篇   " + percent(m.share) : "缺少样本");
      }
    },
    xAxis: {
      type: "category", data: points.map(m => m.month), boundaryGap: false,
      axisLabel: {color: "#63766d", interval: trend.getWidth() < 500 ? 8 : 5, margin: 14},
      axisLine: {lineStyle: {color: "#cbdad3"}}, axisTick: {show: false}
    },
    yAxis: {
      type: "value", minInterval: byShare ? 0 : 1,
      axisLabel: {color: "#63766d", formatter: byShare ? v => Math.round(v * 100) + "%" : v => v},
      splitLine: {lineStyle: {color: "#e6ede7", type: "dashed"}}
    },
    series: [{
      type: "line", symbol: "circle", symbolSize: 6, smooth: 0.18,
      data: points.map(m => ({
        value: !m.total ? null : byShare ? m.share : m.hits,
        symbolSize: filters.month === m.month ? 12 : 6,
        itemStyle: {color: filters.month === m.month ? "#c36b24" : color}
      })),
      lineStyle: {width: 2.5, color},
      areaStyle: {color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
        {offset: 0, color: "#64c1a48c"}, {offset: 1, color: "#64c1a407"}
      ])}
    }]
  }, true);
}

function drawTopics() {
  const topics = [...data.topics].sort((a, b) => b.hits - a.hits);
  $("topics").replaceChildren(...topics.map(t => {
    const row = button(t.name, () => refresh({topic: t.key, exact: ""}),
                       "bar" + (filters.topic === t.key ? " chosen" : ""));
    row.title = t.terms.join(", ");
    const track = el("span"), fill = el("i");
    fill.style.width = (100 * t.hits / (topics[0].hits || 1)) + "%";
    track.append(fill);
    const value = el("b", t.hits + " ");
    value.append(el("small", percent(t.share)));
    row.append(track, value);
    return row;
  }));
}

function drawSummits() {
  const grid = $("matrix");
  grid.replaceChildren(el("span", "标题提及"));
  for (const s of data.summits) {
    grid.append(button("COP" + s.cop + " · " + s.total, () =>
      refresh({cop: s.cop, topic: "", exact: "", keyword: "", offline: false}, 1, true)));
  }
  const indicators = [["finance", "finance"], ["fossil", "fossil fuel(s)"]];
  if (filters.topic || filters.keyword || filters.offline) indicators.push(["hits", "当前筛选"]);
  for (const [key, label] of indicators) {
    grid.append(el("span", label));
    for (const s of data.summits) {
      const value = s.total ? s[key] / s.total : null;
      const picked = Number(filters.cop) === s.cop && (key === "hits" || key === filters.exact);
      const cell = button("", () => {
        const metric = key === "hits" ? {} : {exact: key, topic: ""};
        refresh({...metric, cop: s.cop}, 1, true);
      }, picked ? "chosen" : "");
      cell.append(el("b", percent(value)), el("small", s[key] + " / " + s.total + " 篇"));
      cell.disabled = !s.total;
      cell.dataset.cell = key + s.cop;
      cell.style.background = "rgba(73, 164, 131," + (0.06 + Math.min(0.45, value * 1.3)) + ")";
      grid.append(cell);
    }
  }
}

function drawWords() {
  const words = byWeight ? data.keywords.tfidf : data.keywords.counts;
  $("wordHint").textContent = byWeight ? "按其他条件筛选后取平均权重，点击替换词条。" : "按含词篇数排序，点击将替换当前词条。";
  $("words").replaceChildren(...words.map(k => {
    const btn = button(k.word, () => refresh({keyword: k.word}, 1, true),
                       k.word === filters.keyword ? "chosen" : "");
    btn.append(el("span", byWeight ? k.score.toFixed(3) : k.count));
    return btn;
  }));
  if (!words.length) $("words").textContent = "当前没有可用词条";
}

function drawList(list) {
  $("resultCount").textContent = number(list.count) + " 篇";
  const pages = Math.max(1, Math.ceil(list.count / 20));
  $("page").textContent = page + " / " + pages;
  $("prev").disabled = page === 1;
  $("next").disabled = page >= pages;
  $("list").replaceChildren(...list.items.map(r => {
    const row = button("", () => showArticle(r.id), "entry");
    row.append(el("time", r.published), el("span", sourceNames[r.source], "site"), el("b", r.title));
    if (r.has_body) row.append(el("span", "离线全文", "pill"));
    return row;
  }));
  if (!list.count) $("list").textContent = "没有匹配的报道，可调整筛选条件。";
}

function openDetail() {
  const box = $("detail");
  box.replaceChildren();
  $("drawer").showModal();
  $("drawer").scrollTop = 0;
  return box;
}

let examples = [];

function viewpoint(item, title) {
  const section = el("section");
  section.append(el("h3", title), el("p", item.speaker + " · " + item.target),
    el("b", item.stance), el("blockquote", item.quote));
  return section;
}

async function loadCases() {
  examples = await get("/api/cases");
  if (!examples.length) return;
  $("case").replaceChildren(button("COP29 资金争议 · 从草案到最终目标　→", () => {
    ++articleRequest;
    const box = openDetail();
    box.append(el("div", "COP29　/　案例解读", "byline"),
      el("h2", "同一场谈判，两份资金方案"),
      el("p", "按报道日期排序。发言者的态度针对当时的方案，不代表媒体或公众的立场。"));
    for (const item of examples) {
      box.append(viewpoint(item, item.date + "　" + item.stage),
        el("p", item.matched ? "已核对本地摘要" : "引文来自存档摘要，当前库缺少对应文本"),
        button(sourceNames[item.source] + " · 查看报道 ↗", () => showArticle(item.id), "ghost"));
    }
    const link = el("a", "联合国气候变化框架公约秘书处 · 会议结果 ↗");
    link.href = "https://unfccc.int/news/cop29-un-climate-conference-agrees-to-triple-finance-to-developing-countries-protecting-lives-and";
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    box.append(el("h3", "目标的时间与单位"),
      el("p", "正式目标为到 2035 年每年向发展中国家提供至少 3000 亿美元。这里的数字是年度目标，不是已支付的总额。"), link);
  }));
}

function offerAI(box, id) {
  const messages = {
    disabled: "未启用模型", limit: "本次服务已用完 5 次调用额度", error: "接口异常，请核读原文",
    unverified: "未找到可验证的逐字引文", damaged: "正文损坏", missing: "未找到报道"
  };
  const area = el("section");
  const run = button("用 DeepSeek 提取观点", async () => {
    run.disabled = true;
    try {
      const result = await get("/api/articles/" + id + "/evidence", {},
        {method: "POST", headers: {"X-Climate-Action": "extract"}});
      if (result.status === "matched") {
        area.replaceChildren(viewpoint(result, "模型提取 · " + result.model + (result.cached ? " · 缓存" : "")),
          el("p", "仅核实引文存在，发言者与态度仍需人工复核。"));
      } else area.replaceChildren(el("p", messages[result.status]));
    } catch (err) { area.replaceChildren(el("p", err.message)); }
  });
  area.append(run, el("p", "点击将发送最多 3000 字符的公开新闻文本至 DeepSeek，可能产生费用。"));
  box.append(area);
}

async function showArticle(id) {
  const version = ++articleRequest;
  const box = openDetail();
  box.textContent = "正在加载…";
  try {
    const r = await get("/api/articles/" + id);
    if (version !== articleRequest) return;
    const link = el("a", "查看网站原文 ↗");
    link.href = r.url;
    link.rel = "noopener noreferrer";
    link.target = "_blank";
    box.replaceChildren(el("div", sourceNames[r.source] + " / " + r.published, "byline"), el("h2", r.title), link);
    const terms = Object.entries(r.topics).map(([k, values]) => topicNames[k] + " · " + values.join(", "));
    if (terms.length) box.append(el("p", terms.join("　")));
    if (r.summary) box.append(el("p", r.summary));
    const sources = el("details");
    sources.append(el("summary", "查看出处（" + r.origins.length + "）"));
    for (const item of r.origins) sources.append(el("div", item.locator));
    box.append(sources);
    const annotation = examples.find(c => c.id === id);
    if (annotation) box.append(viewpoint(annotation, "案例解读 · " + annotation.stage));
    if (r.ai) offerAI(box, id);
    if (r.body) box.append(el("h3", "离线全文"), el("div", r.body, "text"));
    else box.append(el("p", r.warning || "尚无离线全文，可联网打开网站原文。"));
  } catch (err) {
    if (version === articleRequest) box.textContent = err.message;
  }
}

$("coverage").onclick = () => {
  if (!data) return;
  ++articleRequest;
  const box = openDetail();
  box.append(el("h2", "采集覆盖"), el("p", "有样本的月份也可能存在缺口，不能据此推断全站发稿量。"));
  for (const s of data.coverage) {
    box.append(el("h3", s.name), el("p", "沿用当前其他筛选条件，本站命中 " + s.hits + " 篇"), el("p", s.total ? s.start + " 至 " + s.end : "缺少样本"),
      el("p", s.total + " 篇 · 离线全文 " + s.bodies + " 篇 · 缺月 " + s.missing.length),
      el("small", s.missing.join("、")),
      button("查看该站", () => { $("drawer").close(); refresh({source: s.source}); }));
  }
};
$("close").onclick = () => $("drawer").close();
$("drawer").onclose = () => ++articleRequest;
for (const key of ["source", "month", "cop"]) $(key).onchange = () => refresh({[key]: $(key).value});
$("topic").onchange = () => {
  const key = $("topic").value;
  refresh(key.startsWith(":") ? {exact: key.slice(1), topic: ""} : {topic: key, exact: ""});
};
$("offline").onchange = () => refresh({offline: $("offline").checked});
$("reset").onclick = () => { filters = {}; refresh(); };
$("search").onsubmit = e => { e.preventDefault(); refresh({keyword: $("keyword").value.trim()}, 1, true); };
$("prev").onclick = () => refresh({}, page - 1, true);
$("next").onclick = () => refresh({}, page + 1, true);
for (const key of ["units", "rank"]) {
  const buttons = Array.from($(key).children);
  buttons.forEach((b, i) => b.onclick = () => {
    if (!data) return;
    buttons.forEach(other => other.classList.toggle("active", b === other));
    if (key === "units") { byShare = Boolean(i); drawTrend(); }
    else { byWeight = Boolean(i); drawWords(); }
  });
}
trend.getZr().on("click", e => {
  const point = [e.offsetX, e.offsetY];
  if (data && trend.containPixel("grid", point)) {
    const [i] = trend.convertFromPixel({seriesIndex: 0}, point);
    refresh({month: data.monthly[Math.round(i)].month});
  }
});
window.addEventListener("resize", () => { trend.resize(); if (data) drawTrend(); });
refresh().then(loadCases).catch(() => { $("case").textContent = "案例暂不可用"; });
