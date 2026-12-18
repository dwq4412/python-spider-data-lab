"""把正文分析做成一次本地批处理。读者打开网页时只读标签和证据位置。"""

import argparse
import json
import os
import re
import zlib
from collections import Counter
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

import numpy as np
from sklearn.cluster import KMeans
from sklearn.feature_extraction.text import TfidfVectorizer
from threadpoolctl import threadpool_limits

from analysis import STOP
from store import DATA, ROOT, connect, read_body
from text_mining import inspect_text
from stance import predict

VERSION = sha256(b"".join((ROOT / f).read_bytes() for f in ("text_mining.py", "topics.json", "analysis.py", "mining.py"))).hexdigest()
NAMES = re.compile(r"conservation international|carbon brief|common dreams|climate reality project|climate change news", re.I)
NOISE = STOP | set("said told year years people climate change like says say time world global million billion".split())


def title_key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def analysis_text(text, titles):
    # 过滤中间的订阅栏时保留字符数，证据仍可在压缩原文中按位置查找。
    text = re.split(r"\n\n(?:[^\n]*Want to read more stories like this\?|"
                    r"(?:Further reading:?|Article information|related)\n)", text, flags=re.I)[0]
    text = re.sub(r"(?im)^(?:free (?:weekly|fortnightly) newsletter|join today . and connect with our community)$",
                  lambda m: " " * len(m[0]), text)
    # 有些站点不带 related 标记，仅在文尾逐行列出本站其他文章标题。
    parts = text.rstrip().split("\n\n")
    while len(parts) > 1 and len(parts[-1]) >= 25 and title_key(parts[-1]) in titles:
        parts.pop()
    return "\n\n".join(parts)


def cluster(texts, features):
    """在同一空间给各年文章分组，保留双词组编号和文章到组中心的距离。"""
    if len(texts) < 6:
        return [], []
    model = TfidfVectorizer(stop_words=sorted(NOISE), min_df=2, max_features=12000,
                            token_pattern=r"(?u)\b[a-z]{3,}\b", ngram_range=(1, 2),
                            dtype=np.float32, sublinear_tf=True)
    try:
        # 媒体自称常重复出现，聚类前剔除站名，证据仍取自原始正文。
        matrix = model.fit_transform(NAMES.sub(" ", t) for t in texts)
    except ValueError as exc:
        if "empty vocabulary" in str(exc) or "no terms remain" in str(exc):
            return [], []
        raise
    words = model.get_feature_names_out()
    bigrams = [i for i, w in enumerate(words) if " " in w]
    ids = {n: i for i, n in enumerate(bigrams)}
    distinct = {hash((r.indices.tobytes(), r.data.tobytes())) for r in matrix}
    n = min(8, len(distinct), max(2, len(texts) // 30))
    if n < 2:
        return [], []
    with threadpool_limits(limits=1):
        km = KMeans(n_clusters=n, n_init=8, random_state=42)
        distances = km.fit_transform(matrix)
    clusters = []
    for label in sorted(set(map(int, km.labels_))):
        center = km.cluster_centers_[label]
        top = [str(words[i]) for i in center.argsort()[::-1][:6] if center[i] > 0]
        if top:
            clusters.append(dict(id=label, terms=top))
    for i, item in enumerate(features):
        indices = matrix[i].indices
        if len(indices):
            label = int(km.labels_[i])
            item.update(cluster=label, distance=round(float(distances[i, label]), 6),
                        pairs=sorted(ids[k] for k in indices if k in ids))
    return clusters, words[bigrams].tolist()


def pack(data):
    return zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())


@lru_cache(maxsize=5000)
def unpack(blob):
    return json.loads(zlib.decompress(blob))


def build(db, labels_path=None):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS features (
            digest BLOB PRIMARY KEY, version TEXT NOT NULL, payload BLOB NOT NULL
        ) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS index_info (id INTEGER PRIMARY KEY, payload BLOB);
    """)
    previous = dict(db.execute("SELECT digest, payload FROM features WHERE version=?", (VERSION,)))
    titles = {title_key(r[0]) for r in db.execute("SELECT title FROM articles")}
    texts, features, keys = [], [], []
    damaged = computed = valid = 0
    # 网页首发过早时只提供阅读。相同正文可能另有合格的文章，按文章编号排除。
    excluded = {r[0] for r in db.execute("SELECT article_id FROM conflicts WHERE published < '2024-01-01'")}
    rows = db.execute("SELECT id, body_id FROM articles WHERE body_id IS NOT NULL ORDER BY body_id")
    counts = Counter(digest for key, digest in rows if key not in excluded)
    for digest, copies in counts.items():
        try:
            text = read_body(db, digest)
        except ValueError:
            damaged += copies
            continue
        text = analysis_text(text, titles)
        cached = unpack(previous[digest]) if digest in previous else {}
        # 新标题可能让文尾的推荐区可以识别，此时要重算该篇。
        if cached.get("length") == len(text):
            item = {key: cached[key] for key in ("topics", "frames", "voices")}
        else:
            item = inspect_text(text)
            computed += 1
        item['length'] = len(text)
        texts.append(text)
        features.append(item)
        keys.append(digest)
        valid += copies

    groups, vocabulary = cluster(texts, features)
    metrics = predict(texts, features, labels_path) if labels_path else {}
    meta = dict(model=metrics, updated=datetime.now().isoformat(timespec="seconds"), valid=valid, unique=len(keys),
                damaged=damaged, excluded=sorted(excluded), computed=computed, clusters=groups, vocabulary=vocabulary)
    records = [(key, VERSION, pack(item)) for key, item in zip(keys, features)]
    # 文本分析完成后一次替换，读者不会看到新聚类配上旧词表。
    with db:
        db.execute("DELETE FROM features")
        db.executemany("INSERT INTO features VALUES(?,?,?)", records)
        db.execute("INSERT OR REPLACE INTO index_info VALUES(1,?)", (pack(meta),))
    return meta


def read_index(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='index_info'").fetchone():
        return [], {}
    with db:
        if not db.in_transaction:
            db.execute("BEGIN")
        record = db.execute("SELECT payload FROM index_info WHERE id=1").fetchone()
        if not record:
            return [], {}
        meta = unpack(record[0])
        rows = db.execute("""SELECT a.id, a.source, a.title, a.published, f.payload
                             FROM articles a JOIN features f ON a.body_id=f.digest
                             ORDER BY a.published DESC, a.id""")
        docs = [dict(id=i, source=s, title=t, published=p, **unpack(blob)) for i, s, t, p, blob in rows
                if i not in meta.get("excluded", ())]
    return docs, meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.getenv("NEWS_DB", DATA / "news.sqlite")))
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error("请先建库")
    with closing(connect(args.db)) as db:
        meta = build(db, args.db.with_name('labels.csv'))
    print({k: v for k, v in meta.items() if k != "vocabulary"})


if __name__ == "__main__":
    main()
