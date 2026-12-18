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
