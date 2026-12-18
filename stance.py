"""面向新闻引语的探索性分类。标注和模型输出留在本机，验证按原文分组。"""

import csv
from collections import Counter
import re
from hashlib import sha256

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import GroupShuffleSplit, GroupKFold, cross_val_score
from sklearn.pipeline import FeatureUnion, make_pipeline

from store import read_body
from text_mining import REPORT, SENTENCE, target

LABELS = ["支持或倡议", "反对或批评", "陈述或不明", "低置信待核"]
MIN_SCORE = 0.55


def candidates(text):
    """保留引号或转述动词所在的完整句子，短标签和过长段落不纳入。"""
    return [m.span() for m in SENTENCE.finditer(text)
            if 35 <= len(m.group()) <= 420 and (REPORT.search(m.group()) or re.search('[“”"]', m.group()))]


def fingerprint(text):
    return sha256(" ".join(text.lower().split()).encode()).hexdigest()


# 先验语言特征与正文词向量并用。是否采用这些特征，只用训练折的宏平均 F1 选择。
CUES = {
    "倡议": (r"must|needs? to|have to|should|urg\w*|call\w* (?:for|on)|demand\w*|recommend\w*|"
           r"implor\w*|entreat\w*|we need|we ask|let us|time to|time for|required to|we cannot afford"),
    "赞同": (r"approv\w*|prais\w*|welcome\w*|applaud\w*|victory|support\w*|hope\w*|endorse\w*|"
           r"benefit\w*|essential|indispensable|we can|important|commend\w*|hail\w*|in favour|"
           r"key to|crucial|critical that|solution|breakthrough|milestone|celebrat\w*"),
    "批评": (r"oppos\w*|denounc\w*|condemn\w*|rejec\w*|critici\w*|outrag\w*|disgrace\w*|"
           r"reckless|weak\w*|irresponsible|abuse|betray\w*|fail\w*|wrong|bad\w*|shame\w*|"
           r"cynical|inadequate|unacceptable|blast\w*|stupid\w*|absurd|stymi\w*|deceiv\w*|"
           r"mislead\w*|lie[sd]?|lying|refus\w*|gut(?:s|ted|ting)?|distort\w*|sabotag\w*|"
           r"reckon\w*|unrealistic|short of|too little|too small|too late|misinformation|"
           r"hypocr\w*|greenwash\w*|dishonest|profiteer\w*|insufficient|disappoint\w*|appall\w*"),
    "行为后果": (r"destroy\w*|destruct\w*|threat\w*|undermin\w*|attack\w*|harm\w*|pollut\w*|"
             r"dangerous|disaster\w*|devastat\w*|endanger\w*|jeopard\w*|exacerbat\w*|roll\w* back"),
    "否定": r"no|not|never|cannot|instead|against|\w+n['’]t",
    "陈述": (r"according|data|analysis|study|studies|research\w*|scientist\w*|could|may|might|"
           r"percent|results?|report|scenario|estimate\w*|known as|described as|findings?|shows?"),
}
PATTERNS = {k: re.compile(r"\b(?:" + v + r")\b", re.I) for k, v in CUES.items()}


def cues(text):
    return ["sentence"] + [key for key, pattern in PATTERNS.items() if pattern.search(text)]


def classifier(extra=False):
    features = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    if extra:
        features = FeatureUnion([("words", features),
                                 ("cues", TfidfVectorizer(analyzer=cues, use_idf=False))])
    return make_pipeline(features, LogisticRegression(C=5, class_weight="balanced", max_iter=600, random_state=42))


def validate(data, sizes=None):
    groups, lines, y = map(np.asarray, zip(*data))
    split = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
    train, test = next(split.split(lines, y, groups))
    if any(len(set(groups[train][y[train] == label])) < 2 for label in range(3)):
        raise ValueError("当前划分后某一类训练文章不足，请补充不同来源的标注")
    scores = [float(cross_val_score(classifier(flag), lines[train], y[train],
                                    groups=groups[train], cv=GroupKFold(4), scoring="f1_macro").mean())
              for flag in (False, True)]
    extra = scores[1] > scores[0]
    trained = classifier(extra).fit(lines[train], y[train])
    pred = trained.predict(lines[test])
    baseline = np.full(len(test), np.bincount(y[train]).argmax())
    actual = y[test]
    held = set(groups[test])
    summary = dict(
        cv=scores, extra=extra, train=len(train), test=len(test),
        articles=sum(sizes[g] for g in held) if sizes else len(held),
        overlap=len(set(groups[test]) & set(groups[train])),
        matrix=confusion_matrix(actual, pred, labels=[0, 1, 2]).tolist(),
        accuracy=float(accuracy_score(actual, pred)), baseline=float(accuracy_score(actual, baseline)),
        macro_f1=float(f1_score(actual, pred, labels=[0, 1, 2], average="macro", zero_division=0)),
        base_f1=float(f1_score(actual, baseline, labels=[0, 1, 2], average="macro", zero_division=0)))
    # 验证结束后才用全部标签重拟合，供页面探索。
    return classifier(extra).fit(lines, y), summary


def shifts(counts):
    """两段连续三个月的批评候选占比差。分母包含低置信样本，缺月不比较。"""
    result = [None] * len(counts)
    for i in range(5, len(counts)):
        window = counts[i-5:i+1]
        if any(sum(row) == 0 for row in window):
            continue
        old, new = (np.sum(part, axis=0) for part in (window[:3], window[3:]))
        if min(old.sum(), new.sum()) >= 10:
            result[i] = float(new[1] / new.sum() - old[1] / old.sum())
    return result


def annotate(db, path):
    """在本机终端逐条标注。文件只写哈希与类别，原句仍在压缩库。"""
    existing = labels(path)
    with path.open("a", encoding="utf8", newline="") as out:
        writer = csv.writer(out)
        if not out.tell():
            writer.writerow(["hash", "label"])
        for r in db.execute("SELECT digest FROM bodies ORDER BY digest"):
            text = read_body(db, r[0])
            for start, end in candidates(text):
                line = text[start:end]
                key = fingerprint(line)
                if key in existing:
                    continue
                print(line)
                choice = input("0 支持或倡议 / 1 反对或批评 / 2 陈述或不明 / 回车跳过 / q 退出 > ")
                if choice == "q":
                    return
                if choice in ("0", "1", "2"):
                    writer.writerow([key, choice])
                    existing[key] = int(choice)
                    out.flush()


def labels(path):
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        return {r["hash"]: int(r["label"]) for r in csv.DictReader(f) if r["label"] in ("0", "1", "2")}


def training_samples(records, annotations):
    """共享标注句的报道必须在同一侧。以组内最小句子哈希命名，避免采集顺序改变划分。"""
    parent, lines, first = {}, {}, {}

    def root(key):
        while parent[key] != key:
            key = parent[key]
        return key

    for doc, _, _, line in records:
        key = fingerprint(line)
        if key not in annotations:
            continue
        lines.setdefault(key, line)
        parent.setdefault(key, key)
        a, b = root(key), root(first.setdefault(doc, key))
        parent[max(a, b)] = min(a, b)
    sizes = Counter(root(key) for key in first.values())
    samples = [(root(k), lines[k], annotations[k]) for k in sorted(lines)]
    return samples, sizes


def predict(texts, features, path):
    annotations = labels(path)
    if not annotations:
        return {}
    records = [(i, a, b, text[a:b]) for i, text in enumerate(texts) for a, b in candidates(text)]
    examples, sizes = training_samples(records, annotations)
    if len(sizes) < 12 or min(np.bincount(
            [y for _, _, y in examples], minlength=3)) < 4:
        return {"message": "需要至少 12 篇不同文章，每类至少 4 个标注。"}
    try:
        model, info = validate(examples, sizes)
    except ValueError as exc:
        return {"message": str(exc)}
    probabilities = model.predict_proba([r[3] for r in records])
    for (i, start, end, line), p in zip(records, probabilities):
        confidence = float(p.max())
        label = int(p.argmax()) if confidence >= MIN_SCORE else 3
        features[i].setdefault("predictions", []).append([start, end, label, round(confidence, 3), target(line)])
    return dict(info, threshold=MIN_SCORE, labeled=len(examples))


if __name__ == "__main__":
    from contextlib import closing
    from store import DATA, connect

    with closing(connect(DATA / "news.sqlite")) as db:
        annotate(db, DATA / "labels.csv")
