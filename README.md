# 气候报道观察室

用英文气候新闻准备选题时，可以先比较各站对同一议题的报道比例，再核对发言者和原句。研究范围为 2024 年 1 月 1 日至 2026 年采集日，包含 COP29、COP30 和 COP31。已有工作库时可断网浏览。

## 快速运行

在项目根目录打开 PowerShell。**本机已有 `.venv` 和 `var/news.sqlite` 时，只运行这一行。**

```powershell
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 [气候报道观察室](http://127.0.0.1:8000/)，按 Ctrl+C 停止。浏览已有数据无需 Redis、API 密钥或联网。若端口被占用，将命令和网址中的 8000 一起改成 8001。

更新代码后重启服务并刷新页面。网页会按脚本和样式的文件内容生成版本号，避免浏览器继续使用旧版文件。

### 试查一条选题

在首页点击“试一试”，查看哪些媒体更关注数据中心。示例会重置筛选，比较 2025 和 2026 年的可比月份。用自己的词组时，从“新热点”进入。

1. 同一篇出现多种拼写只计一次。先对照各站命中篇数和占比，点击表中数字查看该站的命中句。
2. 点击“查看仅正文命中”的篇数，查找标题没写检索词的报道。打开详情，点击“定位文中证据”跳到原段。数据不足两期时，只显示可用结果。
3. “数据覆盖”说明标题、离线正文和分析样本的区别。全文筛选只列三年内有入选正文的站点。只有标题或摘要的来源仍可在[标题检索](http://127.0.0.1:8000/titles)中查询。

### 首次安装

使用 Python 3.11。下载仓库后在同一 PowerShell 窗口运行以下命令。若已有环境，只需重新设置第二行的 `$py`。

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
```

### 选择数据来源

仓库只提供程序与运行资源。原始工作簿、采集结果和新闻全文保留在本地。以下三种方式任选其一，完成后执行顶部的启动命令。

**有工作库。** 将完整的 SQLite 工作库放到 `var/news.sqlite`。从其他电脑复制前请停止写库，若有配套的 `-wal` 文件，应同时带上。已建索引的数据库可以直接演示。重新训练需要在同目录放置 `labels.csv`。如需保留其他文件名，在启动前设置 `$env:NEWS_DB` 指向该文件。

**有原始 Excel。** 按本机位置修改参数。新闻表使用 Date、Title、Subtitle、URL，清单使用 Website scraped 和 Link。

```powershell
& $py -m ingest --results ../results --tasks ../../my_task.xlsx
```

导入后生成 `var/baseline.sqlite`、`var/import.json` 和 `var/sources.csv`。首次没有工作库时会自动复制基准库。后续导入保留现有工作库。需要直接查看新基准时，在启动前运行 `$env:NEWS_DB = "var/baseline.sqlite"`。旧表只提供标题、出处和部分摘要。

**只有公开仓库。** 先按下节启动 Redis，再用一篇公开报道建库。看到 `inserted` 后运行分析，再启动网页。此时只有一条数据，完整的五站统计需要原始表格。网页可用性与采集规则以运行时为准。

```powershell
& $py -m collect --source reality --url https://www.climaterealityproject.org/blog/why-cop-31-fell-short
& $py -m mining
```

## 联网补采

仅此功能需要 Redis。Common Dreams 的全量遍历还需要本机 Chrome 以及 `& $py -m pip install playwright==1.66.1`。可按 [Redis 安装文档](https://redis.io/docs/latest/operate/oss_and_stack/install/) 准备本机服务。在 WSL 中打开单独的终端，并在项目专用数据目录运行以下命令。已启动兼容服务时，可跳过这步。

```sh
redis-server --bind 127.0.0.1 --port 16379 --protected-mode yes --appendonly yes
```

默认连接 `redis://127.0.0.1:16379/0`，可用 `REDIS_URL` 修改。回到 PowerShell，选择以下命令之一。采集默认写入 `var/news.sqlite`，写入其他库请显式传 `--db`。

```powershell
# 遍历一个站的栏目并补齐历史链接，按来源逐站运行
& $py -m collect --source reality --all

# 只重查指定的 Carbon Brief 专题，并补采该站已有记录中缺少的正文
& $py -m collect --source carbonbrief --all --section food-farming national-policy ocean global-temperature

# 读取两页，优先补齐历史库里的峰会报道，最多尝试五篇
& $py -m collect --source reality --pages 2 --limit 5

# 使用已安装的 Chrome 处理滚动和“加载更多”，动态模式及 dreams 全栏目遍历需要 Playwright
& $py -m pip install playwright==1.66.1
& $py -m collect --source dreams --dynamic --pages 3 --limit 5

# 将文件名替换为实际运行记录，重放同一批候选
& $py -m collect --replay var/runs/实际运行编号.json
```

| 来源参数 | 网站 |
|---|---|
| `reality` | Climate Reality Project |
| `dreams` | Common Dreams |
| `conservation` | Conservation International |
| `carbonbrief` | Carbon Brief |
| `ccn` | Climate Change News |

- `--all` 取消示例批次上限，按来源使用清单对应的栏目、分页或站点地图。只对同一网站启动一个任务。栏目结束原因见运行记录中的 `sections`，另查 `errors` 和 `short`。重复页、空列表、访问失败或网站未提供后续导航时，不能据此确认已覆盖全站。重新运行会跳过已有正文。
- 每次先核查 robots.txt，规则无法确认时停止。Carbon Brief 原文重定向到其独立交互专题子域时，另查子域规则。仅该子域明确返回 404 时按 [RFC 9309 第 2.3.1.3 节](https://www.rfc-editor.org/rfc/rfc9309.html#section-2.3.1.3) 处理，403、429 或网络异常时停止访问该子域。指定文章须使用同站 HTTPS 地址。自动翻页需要可识别的下一页链接。动态列表连续两轮无新增时停止。Common Dreams 全量遍历每批保留网址，发生网络中断可用 `& $py -m collect --replay var/dreams-links.json` 下载已发现的链接。
- Redis 记录短时锁、完成标记和超期链接。已有全文及已知超期链接不占新批次的名额。如有反复失败的链接，用 `--offset 5` 跳过前五条待采链接。
- 采集结果见 `var/runs/`。要随库迁移缺失原因，请保留数据库同目录的 `runs/` 记录。缺少记录时仍可查阅统计和全文。栏目发现数量、下载量、入库量分别统计。无更新时先查日期、站点响应码和页面结构。普通采集识别新闻卡片和下一页链接，短于 300 个字符的正文写入复核清单。
- 同一规范网址只保存一篇文章，栏目、原始网址和行号可回查。网页日期有变化时，保留首次收录的日期，差异在详情中注明。若旧表网址、标题与网页完全匹配，但网页首发早于 2024 年，仅保留阅读副本，全文分析时排除该篇。有效正文用 zlib 逐篇压缩，按清洗后文本的 SHA-256 去重。只保存正文文本，详情页按需解压，无自动淘汰。

## 从数据到原句

补采完成后运行 `& $py -m mining` 并刷新首页。点击“数据覆盖”查看各站三年入选数、缺失原因和所选年份缺月。建索引只需在数据、标注或分析代码有变化时执行。只有标题时，请先打开[标题检索](http://127.0.0.1:8000/titles)。

- **议题变化**　筛选年份、来源、全文议题和标题中的峰会编号。趋势图始终展示三年。排名显示所选年份，点击行或月份查看命中原句。悬停查看每个站点月份等权时的变化。
- **新热点**　从全文分组找代表报道，或按两个年度中含词篇数占比的变化查看词组。两个词之间可能有被过滤的虚词。用“合并词形复查”输入英文词组，以英文逗号分隔，如 `data center, data centers, data centre, data centres`，同一篇只计一次。
- **叙事与发言者**　对照风险、应对、进展与障碍。选定评价对象，核对不同群体的表态、待核量及年度线索数。
- **立场实验**　按句数或每篇等权对比月度批评表达，切换到句数查看全部类别。点击月份、类别和文章，定位原句。变化表比较两段连续的三个月，每月都需有数据，每段至少十句。窗口可以重叠，排名不代表统计显著性。

### 标题与峰会

1. 在“采集覆盖”查看日期范围和缺月。切换月度篇数或占比，点击月份查看对应报道。
2. 选 Climate Change News，点击 COP29 对应的 `finance`。2024 年起的原表基准有 46 篇标题提及该届峰会，14 篇命中该词。下方可核读草案与最终目标的报道。
3. 选择关键词会替换上次检索，保留其他条件。检索支持去除停用词后的英文单词和双词组。勾选“只看离线全文”，点击标题即可阅读。
4. [接口文档](http://127.0.0.1:8000/docs) 和 [明细示例](http://127.0.0.1:8000/api/articles?source=ccn&cop=29&exact=finance) 可在服务启动后查看。运行 `& $py -m analysis --db var/baseline.sqlite --check` 可将统计导出到同目录的 `analysis.json`。

月占比以对应来源当月全部标题为分母。峰会分组按标题中的大会编号，包含会前和会后。精确词与 [六类主题词表](topics.json) 分开计算，一篇可命中多类。TF-IDF 在全库拟合后按所选组的平均权重排序。图表使用本地 [Apache ECharts 5.6.0](static/vendor/NOTICE)，许可见 [LICENSE](static/vendor/LICENSE)。

## 可选的观点提取

三条 COP29 案例按网址匹配本地报道，未收录的案例不会显示。所引观点属于报道中的发言者，无法据此推算公众支持率。

如需 DeepSeek，请在本机环境中配置 `DEEPSEEK_API_KEY` 和 `CLIMATE_ENABLE_AI=1` 后再启动服务，勿将密钥写入代码。可用 `DEEPSEEK_MODEL` 覆盖默认模型 `deepseek-flash`。仅在详情中主动点击时发送公开新闻片段。全文证据取所选位置附近最多 1300 个字符，标题检索页最多 3000 个字符，调用可能产生费用。单进程最多发起 5 次未缓存调用。引文通过逐字核对后仍需人工核查发言者和语境。

## 正文里的观点线索

正文分析保留六类主题和风险、应对、进展、障碍四种叙事的命中句位置。提及某种风险不能直接视为记者的个人态度。引语和转述按主体类别、行动对象和表态方向区分，存在否定、多个对象或归属不明确时优先留待核查。规则命中是阅读线索，请结合前后文判断。

在补采后运行 `& $py -m mining`，按清洗文本的摘要值和分析版本复用已经计算的标签，重新拟合全库 TF-IDF 与 K-Means。相同文本只参与一次聚类，文章数按不同网址计。索引仅保存短标签、短语编号、分组和证据位置。按分组代表性阅读文章时，请留意分组会随新增样本变化。

正文的同比只配对两年同一网站、同一月份均有有效正文的样本，排除未结束月份。变化用百分点表示，缺少可比数据时保留空值。未配对的当年总数仍可查阅。接口示例见[全文分析](http://127.0.0.1:8000/api/insights?year=2026)。

## 引述立场实验

已有标注时，`& $py -m mining` 会同步训练和验证。初次从仓库运行时，可用 `& $py -m stance` 逐句标注默认工作库，按 q 退出。标注文件 `var/labels.csv` 只保留句子哈希和类别，需与本机正文配套。没有标注时，主题、聚类与规则分析仍可用。

模型使用 TF-IDF 和逻辑回归，按文章分组留出约四分之一验证，共用同一标注句的文章在同一组，训练集内部做四折分组比较以选择是否加入语言特征。月度统计基于引语或转述候选句，最高分低于 0.55 的预测单列待核。训练材料只代表新闻中的表达。批评可能漏判，预测仅用于选取值得核读的文本，无法估计公众支持率。
