# 气候报道观察室

从五家英文网站的报道出发，比较 2023 至 2025 年的气候议题与 COP28、COP29、COP30 报道。研究对象是媒体标题与文中引述的观点。

## 环境

使用 Python 3.11。在仓库根目录打开 PowerShell。

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
& $py -m pip check
```

只有联网补采需要 Redis。已验证的环境为 WSL2 Ubuntu 20.04 与 Redis 7.2.17。可参考 [Redis 安装文档](https://redis.io/docs/latest/operate/oss_and_stack/install/) 准备服务，在 WSL 的项目专用数据目录执行以下命令。

```sh
redis-server --bind 127.0.0.1 --port 16379 --protected-mode yes --appendonly yes
```

连接地址默认是 `redis://127.0.0.1:16379/0`，可用环境变量 `REDIS_URL` 修改。

## 数据库

SQLite 数据库保存在本机 `var/`。同一规范网址只保存一篇文章，原链接、栏目和行号分别保留。补采只填空字段，新正文用 zlib 逐篇压缩，以清洗后文本的 SHA-256 去重。详情按需解压，列表不读取正文。

## 导入

原始数据保留在本地。新闻工作簿使用 Date、Title、Subtitle、URL 四列，清单含 Website scraped 与 Link。根据本机文件位置修改参数。

```powershell
& $py -m ingest --results ../results --tasks ../../my_task.xlsx
```

查看 `var/import.json` 和 `var/sources.csv`。首次运行将基准库 `baseline.sqlite` 复制为工作库 `news.sqlite`，后续导入不覆盖工作库。旧表不提供可靠正文。

## 补采全文

启动 Redis，在 PowerShell 中运行。工作库有旧表时优先补齐峰会报道。没有旧表时从公开栏目发现链接，已完成和已识别为超期的链接不占下一批名额。用 `--offset 5` 可跳过前五条待采链接。

```powershell
& $py -m collect --source reality --url https://www.climaterealityproject.org/blog/how-think-about-cop-28
& $py -m collect --source reality --pages 2 --limit 5
& $py -m collect --replay var/runs/实际运行编号.json
```

可选来源有 `reality`、`dreams`、`carbonbrief`、`conservation` 和 `ccn`。指定文章须同站并使用 HTTPS。每轮核查 robots.txt，规则无法读取时停止。Redis 保存任务锁和完成标记，重放沿用原候选链接，成功任务无需再次下载。运行记录见 `var/runs/`。

部分栏目使用滚动或按钮加载。可选安装 `& $py -m pip install playwright==1.66.1`，使用本机 Chrome 运行 `& $py -m collect --source dreams --dynamic --pages 3 --limit 5`。连续两次无新增即停止。网站可能改版，发现链接数与实际补齐的篇数分开记录。

## 标题分析

`& $py -m analysis --db var/baseline.sqlite --check` 按来源输出大会编号、标题总数、finance 和 fossil fuel(s) 命中篇数，完整结果写入同目录下的 `analysis.json`。

标题按词边界匹配。一个词在同篇文章出现多次只计一篇。月趋势以所选来源当月全部标题为分母，峰会对照按标题中的大会编号分组，包含会前与会后。六类主题词组见 `topics.json`，同篇可命中多个主题。TF-IDF 以全库拟合，按筛选组内的平均权重排序。

## 查询服务

`& $py -m uvicorn app:app --host 127.0.0.1 --port 8000` 启动后，可打开 [接口文档](http://127.0.0.1:8000/docs) 或 [COP29 资金报道示例](http://127.0.0.1:8000/api/articles?source=ccn&cop=29&exact=finance)。按 Ctrl+C 停止。默认使用 `var/news.sqlite`，可用 `NEWS_DB` 指定数据库路径。

## 交互页面

打开 [气候报道观察室](http://127.0.0.1:8000/)。点击月份、词条或峰会单元格查看对应报道。点击关键词将替换上次搜索，其他条件保留。右上角可看各站日期范围与缺月。勾选“只看离线全文”后点标题，断网也能阅读全文。可视化使用本地 [Apache ECharts 5.6.0](static/vendor/NOTICE)，许可见 [LICENSE](static/vendor/LICENSE)。

## 观点证据

峰会对照下的 COP29 案例按原网址关联三条报道。案例解读不依赖模型。若本机库未收录相应文章，对应案例不显示。

可选配置 `DEEPSEEK_API_KEY` 和 `CLIMATE_ENABLE_AI=1`，再启动服务。模型名可用 `DEEPSEEK_MODEL` 调整。在文章详情主动点击后才发送不超过 3000 字符的公开片段。单个服务进程最多发起 5 次未缓存请求。命中原文只表示引文存在，发言者和态度仍需人工核对。密钥仅保存在本机环境中。
