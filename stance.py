"""面向新闻引语的探索性分类。标注和模型输出留在本机，验证按原文分组。"""

import csv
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
    "倡议": r"\b(must|need to|needs to|should|urg\w*|call\w* for|demand\w*|recommend\w*)\b",
    "赞同": r"\b(approv\w*|prais\w*|welcome\w*|applaud\w*|victory|support\w*|hope\w*|endorse\w*|benefit\w*|essential|indispensable|we can|important)\b",
    "批评": r"\b(oppos\w*|denounc\w*|condemn\w*|rejec\w*|critici\w*|outrag\w*|disgrace\w*|reckless|weak\w*|irresponsible|abuse|betray\w*|failure|wrong|bad|shame\w*|cynical|inadequate|unacceptable)\b",
    "行为后果": r"\b(destroy\w*|destruct\w*|threat\w*|undermin\w*|attack\w*|harm\w*|pollut\w*|dangerous|disaster\w*|devastat\w*|fail\w*)\b",
    "否定": r"\b(no|not|never|cannot|instead|against)\b|n['’]t\b",
    "陈述": r"\b(according|data|analysis|study|studies|research\w*|scientist\w*|could|may|might|percent|results?|report)\b|\d+%",
}
PATTERNS = {k: re.compile(v, re.I) for k, v in CUES.items()}


def cues(text):
    return ["sentence"] + [key for key, pattern in PATTERNS.items() if pattern.search(text)]


def classifier(extra=False):
    features = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
    if extra:
        features = FeatureUnion([("words", features),
                                 ("cues", TfidfVectorizer(analyzer=cues, use_idf=False))])
    return make_pipeline(features, LogisticRegression(C=5, class_weight="balanced", max_iter=600, random_state=42))


def validate(data):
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
    summary = dict(
        cv=scores, extra=extra, train=len(train), test=len(test), articles=len(set(groups[test])),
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


def predict(texts, features, path):
    annotations = labels(path)
    if not annotations:
        return {}
    examples, seen, records = [], set(), []
    for i, text in enumerate(texts):
        for start, end in candidates(text):
            line = text[start:end]
            key = fingerprint(line)
            if key in annotations and key not in seen:
                seen.add(key)
                examples.append((i, line, annotations[key]))
            records.append((i, start, end, line))
    examples.sort(key=lambda x: fingerprint(x[1]))
    if len(set(g for g, _, _ in examples)) < 12 or min(np.bincount(
            [y for _, _, y in examples], minlength=3)) < 4:
        return {"message": "需要至少 12 篇不同文章，每类至少 4 个标注。"}
    try:
        model, info = validate(examples)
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
