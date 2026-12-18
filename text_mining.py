"""规则识别可追溯的原句。句子位置使用 Python 字符偏移，切片时保留原始标点。"""

import re

from analysis import PATTERNS, cop_ids

FRAMES = {
    "risk": ("风险与损失", r"threat\w*|risk\w*|damage\w*|disaster\w*|loss(?:es)?|deadly|devastat\w*"),
    "response": ("应对办法", r"solution\w*|adaptation|mitigation|resilien\w*|protect\w*|prevent\w*|strateg(?:y|ies)"),
    "progress": ("行动进展", r"achieved|adopted|approved|launched|passed|implemented|deployed|restored|agreed to"),
    "barrier": ("行动障碍", r"barrier\w*|obstacle\w*|delay\w*|deadlock|setback\w*|stalled|fail(?:ed|ure|s)|shortfall"),
}
GROUPS = {
    "公益组织与活动人士": r"greenpeace|oxfam|conservation international|union of concerned scientists|amnesty international|activists?|campaigners?|environmentalists?|350\.org|advocates?|sierra club|friends of the earth|earthjustice",
    "政府与谈判方": r"government|minister|president|senator|governor|delegates?|negotiators?|white house|administration|lawmakers?|congress|democrats?|republicans?",
    "专家与研究机构": r"scientists?|researchers?|professor|experts?|university|economists?|analysts?|institute|study authors?",
    "企业与行业": r"companies|company|industry|corporations?|businesses|firms?|ceo|executives?|investors?|banks?",
    "社区与劳动者": r"indigenous|communities|local residents|farmers?|workers?|unions?|fishers?",
}
ACTIONS = {
    "逐步淘汰化石燃料": r"(?:phas(?:e|ing)[ -]?out|transition(?:ing)? away from|end(?:ing)?) (?:of |the )?fossil fuels?|fossil[ -]fuels? phase[ -]?out",
    "扩大化石能源开发": r"(?:expan(?:sion of|ding)|new|more) (?:offshore )?(?:coal|gas|oil|fossil fuels?)|(?:oil|gas|fossil fuels?) (?:expansion|development|drilling)",
    "发展可再生能源": r"renewable energy|renewables|wind power|solar power|wind farms?|clean energy",
    "削减排放": r"(?:cut|reduce|lower|cutting|reducing) (?:carbon |greenhouse gas )?emissions|emissions? (?:cuts|reductions?)",
    "《巴黎协定》": r"paris (?:climate )?agreement",
    "净零目标": r"net[ -]zero",
    "液化天然气出口": r"lng exports?|liquefied natural gas exports?",
    "碳定价": r"carbon (?:tax|pricing|price)",
    "森林保护": r"forest conservation|protect(?:ing)? (?:the )?forests|end(?:ing)? deforestation",
    "美国《通胀削减法案》": r"inflation reduction act",
    "美国《大而美法案》": r"(?:one )?big beautiful bill",
    "气候资金安排": r"climate finance|climate funding|finance (?:target|goal|deal)|loss and damage fund",
}
STANCES = {
    "支持": r"supports?|supported|backs|backed|calling for|call(?:s|ed)? for|pledged to|committed to|advocat(?:es?|ing) for|in support of|welcomes?|welcomed|endorses?|endorsed|praises?|praised|applaud(?:s|ed)?|in favour of|in favor of",
    "反对或批评": r"oppos(?:e|es|ed)|reject(?:s|ed)?|criticis(?:e|ed|es)|criticiz(?:e|es|ed)|condemn(?:s|ed)?|denounc(?:e|ed|es)|unacceptable|unwilling|opposition to|withdr(?:ew|aw|awn|awing) from|pull(?:ed|s)? out of|abandon(?:ed|s)?|scrapped",
    "有条件支持": r"only if|provided that|on condition that",
}


def patterns(items):
    return {key: re.compile(r"\b(?:" + expr + r")\b", re.I) for key, expr in items.items()}


FRAME_PATTERNS = patterns({key: value[1] for key, value in FRAMES.items()})
ACTORS, OBJECTS, VIEWS = map(patterns, (GROUPS, ACTIONS, STANCES))
REPORT = re.compile(r"\b(said|says?|told|warned|argued|stated|urged|added|called for|wrote|insisted|claimed)\b", re.I)
UNCERTAIN = re.compile(r"\b(not|never|no|without|may|might|could|would|should|if|denied|unless)\b|n['’]t\b", re.I)
INDIRECT = re.compile(
    r"\b(countries|report|program|others|supposed|groups|campaign|agenda|opponents|repeated|earlier|"
    r"led|lobbied|warned|needs? to|must|gutted|cut|removed|slashed|ended|there is)\b|[;:]", re.I)
REVERSED = re.compile(
    r"\b(ban|halt|pause|stop|against|cancel|weaken|block|cutting|end|scrap|rolling back|roll back|among)\b|[,;]", re.I)
# 常见缩写里的句点不截断后面的谓语或说话人，直接匹配原始字符串以保留位置。
SENTENCE = re.compile(
    r'\S.*?(?:(?:[!?]|(?<!\b[A-Z]\.[A-Z])(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bSen)(?<!\bRep)\.)'
    r'[”"]?(?=\s|$)|(?=\n|$))'
)


def match_keys(rules, text):
    return [key for key, regex in rules.items() if regex.search(text)]


def target(text):
    objects = match_keys(OBJECTS, text)
    if len(objects) != 1 or len(cop_ids(text)) > 1:
        return "对象待核"
    action = objects[0]
    cops = cop_ids(text)
    if not cops:
        return action
    summit = f"COP{next(iter(cops))} "
    if action != "气候资金安排":
        return summit + action
    draft = re.search(r"\bdraft\b|\$250\s*(bn|billion)", text, re.I)
    final = re.search(r"\bfinal\b|\$300\s*(bn|billion)", text, re.I)
    if bool(draft) == bool(final):
        return "对象待核"
    return summit + ("资金草案" if draft else "资金目标")


def voice(line):
    # 报道中的一般描述不等于某个主体表达了立场。
    positions = match_keys(VIEWS, line)
    verb = REPORT.search(line)
    quoted = '"' in line or "“" in line or "”" in line
    if not verb and not positions:
        return
    if not verb and not quoted:
        first = min(m.start() for r in VIEWS.values() if (m := r.search(line)))
        speaker = line[:first]
    elif verb and re.search(r'["”]\s*$', line[:verb.start()]):
        speaker = line[verb.end():]
    else:
        speaker = re.split(r'["“”]', line[:verb.start()] if verb else line)[-1]
    groups = match_keys(ACTORS, speaker)
    if not groups and not verb and not quoted:
        return
    group = groups[0] if len(groups) == 1 else "主体待核"
    obj, position = target(line), "待核"
    if group != "主体待核" and obj != "对象待核" and len(positions) == 1:
        view = VIEWS[positions[0]].search(line)
        subject = next(m for r in OBJECTS.values() if (m := r.search(line)))
        gap = line[view.end():subject.start()]
        actor = list(ACTORS[group].finditer(speaker))[-1]
        attribution_after_quote = verb and verb.start() > view.start() and quoted
        bridge = line[actor.end():view.start()] if not attribution_after_quote else ""
        # 排除被动归属、对第三方的要求，以及对“暂停某行动”的支持。
        ambiguous = (
            len(bridge) > 54 or UNCERTAIN.search(line) or "?" in line
            or re.search(r"\b(agenda|report|bill|campaign|project)\b", speaker, re.I)
            or INDIRECT.search(bridge) or REVERSED.search(gap)
            or re.match(r"\s+by\b", line[view.end():], re.I)
        )
        if (not ambiguous and 0 <= subject.start() - view.end() <= 60
                and (not verb or verb.start() < view.start() or attribution_after_quote)):
            position = positions[0]
    return group, obj, position


def inspect_text(text):
    topics, frames, voices = {}, {}, {}
    for match in SENTENCE.finditer(text):
        sentence = match.group()
        for key in match_keys(PATTERNS, sentence):
            topics.setdefault(key, match.span())
        for key in match_keys(FRAME_PATTERNS, sentence):
            frames.setdefault(key, match.span())
        statement = voice(sentence)
        if statement:
            voices.setdefault(statement, match.span())
    return dict(topics=topics, frames=frames,
                voices=[dict(group=g, target=t, position=p, span=span)
                        for (g, t, p), span in voices.items()])
