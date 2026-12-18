const $ = id => document.getElementById(id);
const sourceNames = {};
const topicNames = {};
const number = n => n.toLocaleString("zh-CN");
const percent = n => n == null ? "缺样本" : (100 * n).toFixed(1) + "%";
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

function openDetail() {
  const box = $("detail");
  box.replaceChildren();
  $("drawer").showModal();
  $("drawer").scrollTop = 0;
  return box;
}

let examples = [], articleRequest = 0;

function viewpoint(item, title) {
  const section = el("section");
  section.append(el("h3", title), el("p", item.speaker + " · " + item.target),
    el("b", item.stance), el("blockquote", item.quote));
  return section;
}

function offerAI(box, id, start) {
  const messages = {
    disabled: "未启用模型", limit: "本次服务已用完 5 次调用额度", error: "接口异常，请核读原文",
    unverified: "未找到可验证的逐字引文", damaged: "正文损坏", missing: "未找到报道"
  };
  const area = el("section");
  const run = button("用 DeepSeek 提取观点", async () => {
    run.disabled = true;
    try {
      const result = await get("/api/articles/" + id + "/evidence", start == null ? {} : {start},
        {method: "POST", headers: {"X-Climate-Action": "extract"}});
      if (result.status === "matched") {
        area.replaceChildren(viewpoint(result, "模型提取 · " + result.model + (result.cached ? " · 缓存" : "")),
          el("p", "仅核实引文存在，发言者与态度仍需人工复核。"));
      } else area.replaceChildren(el("p", messages[result.status]));
    } catch (err) { area.replaceChildren(el("p", err.message)); }
  });
  area.append(run, el("p", "点击将发送最多 " + (start == null ? 3000 : 1300) + " 字符的公开新闻片段至 DeepSeek，可能产生费用。"));
  box.append(area);
}

async function showArticle(id, evidence) {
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
    if (terms.length) box.append(el("p", "标题议题　" + terms.join("　")));
    if (r.summary) box.append(el("p", r.summary));
    const sources = el("details");
    sources.append(el("summary", "查看出处（" + r.origins.length + "）"));
    for (const item of r.origins) sources.append(el("div", item.locator));
    for (const other of r.conflicts || []) {
      sources.append(el("p", "另一记录　" + other.published + " · " + other.title));
      if (other.published < "2024-01-01") {
        box.append(el("p", "网页首发于 " + other.published + "，此处保留原表标题和离线阅读副本，正文未纳入趋势分析。"));
      } else if (other.published !== r.published) {
        box.append(el("p", "其他出处日期为 " + other.published + "，统计沿用首次收录的 " + r.published + "。"));
      }
    }
    box.append(sources);
    const annotation = examples.find(c => c.id === id);
    if (annotation) box.append(viewpoint(annotation, "案例解读 · " + annotation.stage));
    if (evidence?.quote) {
      box.append(el("h3", "原句与上下文"));
      const excerpt = el("blockquote", evidence.prefix);
      excerpt.append(el("mark", evidence.quote), evidence.suffix || "");
      box.append(excerpt);
    }
    if (r.ai) offerAI(box, id, evidence?.start);
    if (!r.body) {
      box.append(el("p", r.warning || "尚无离线全文，可联网打开网站原文。"));
      return;
    }
    const full = el("div", r.body, "text");
    box.append(el("h3", "离线全文"), full);
    // Python 的位置按字符计，不能直接用 JS 的 UTF-16 下标。
    if (evidence?.start != null) {
      const chars = Array.from(r.body);
      const start = evidence.start, end = start + Array.from(evidence.quote).length;
      if (chars.slice(start, end).join("") === evidence.quote) {
        const match = el("mark", evidence.quote);
        full.replaceChildren(chars.slice(0, start).join(""), match, chars.slice(end).join(""));
        box.insertBefore(button("定位文中证据 ↓", () => match.scrollIntoView({block: "center"}), "ghost"), full);
      }
    }
  } catch (err) {
    if (version === articleRequest) box.textContent = err.message;
  }
}

$("close").onclick = () => $("drawer").close();
$("drawer").onclose = () => ++articleRequest;
