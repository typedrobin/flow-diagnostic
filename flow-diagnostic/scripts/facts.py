"""報告裡的每個數字都要查得到出處，而且講的是同一件事：從文字裡認出時間、百分比和次數，和量到的資料對一遍。只做計算，不連網路。

同一件事是看兩邊共同的詞夠不夠多、有沒有比最像的那一行少太多，所以不能保證全對：同一行裡兩個數字對調，就看不出來。
看得懂中文、日文和英文的單位，別的語言認不出來，就不查。
"""
import re

from figures import PLAIN, label

SIZE = {"天": 86400, "時": 3600, "分": 60, "秒": 1}
WORDS = {"比例": r"%|％|percent|[個个]百分[點点]", "天": r"天|days?", "時": r"[個个]?小[時时]|時間|hours?|hrs?|h", "分": r"分[鐘钟]|分(?![支片組组類类別别之數数析享])|minutes?|mins?|m",
         "秒": r"秒[鐘钟]?|seconds?|secs?|s", "個數": r"[個个](?![月半])|次|[筆笔]|件"}
NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
FACT = re.compile(rf"(?P<n>{NUMBER})\s*(?:{'|'.join(f'(?P<{k}>{w})' for k, w in WORDS.items())})(?![A-Za-z])(?P<半>半)?")
BEFORE = re.compile(rf"(?:(?:{NUMBER})\s*、\s*)+$|(?:{NUMBER})\s*(?:[–—~～到至-]|to)\s*$")  # 後面的數字帶著單位，前面的省略了：7–9 分鐘、3、5 秒
ABOUT = re.compile(r"(約|大概|將近|将近|接近|不到|超過|超过|至少|最多|少於|少于|多於|多于|差不多|about|around|roughly|nearly|almost|under|over|than|~|≈)\s*$", re.I)
QUIET = re.compile(r"`[^`]*`|<!--.*?-->|https?://[^)]*")  # 設定值、註解和網址不是量到的數字
MANY = 20  # 比這個少的次數到處都有，查了沒有意義
SURE = 1.5  # 共同的詞至少要這麼多，才算講同一件事：一個明確的詞，加一個到處都有的
CLOSE = .3  # 而且至少要有最像的那一行的這麼多。每一句都會寫到「測試」這類詞，差太多就只是剛好寫到
SAME = (("偶發失敗", "誤報"), ("等待時間", "等待的時間", "等檢查", "等自動檢查"), ("返工", "又修", "又要修"))  # 同一件事的不同說法


def number(text):
    return float(text.replace(",", ""))


def read(line):
    """一行文字裡的數字：[{kind, value（時間換成秒）, off（照寫出來的位數，四捨五入會差多少）, loose（「約」這類說法多放寬一些）, text}]。"""
    line, out, last = QUIET.sub(lambda m: " " * len(m[0]), line), [], None
    for m in FACT.finditer(line):
        unit = next(k for k in WORDS if m[k])
        kind, size, joined = "時間" if unit in SIZE else unit, SIZE.get(unit, 1), last and last["end"] == m.start()
        front = line[:m.start()]
        if last and kind == last["kind"] == "時間" and size < last["size"] and not line[last["end"]:m.start()].strip():  # 3 分 36 秒是一個數字
            last.update(value=last["value"] + number(m["n"]) * size, off=.5 * size, loose=.5 * size, size=size, end=m.end(), text=line[last["start"]:m.end()])
            continue
        if re.search(r"[A-Za-z0-9_.#/]$", front) and not joined:
            continue
        chain = BEFORE.search(front)
        head = front[:chain.start()] if chain else front
        if chain and re.search(r"[A-Za-z0-9_.#/-]$", head):  # 日期或編號的一部分
            chain, head = None, front
        if re.search(r"第\s*$", head):
            continue
        texts = [(x, chain.start()) for x in re.findall(NUMBER, chain[0])] if chain else []
        for text, start in [*texts, (m["n"], m.start())]:
            step = size * 10.0 ** -len(text.partition(".")[2])
            value = (number(text) + (.5 if m["半"] else 0)) * size
            off = step * (.25 if m["半"] else .5)
            last = {"kind": kind, "value": value, "off": off, "loose": max(step, .1 * value) if ABOUT.search(head) else off, "size": size, "start": start, "end": m.end(),
                    "text": line[m.start():m.end()] if text is m["n"] else text + line[m.end("n"):m.end()]}
            out.append(last)
    return out


def counts(text):
    """沒有寫單位的數字，例如表格裡的 1,775。日期和編號不算。"""
    return [number(x) for x in re.findall(rf"(?<![A-Za-z0-9_.,:#/-])({NUMBER})(?![A-Za-z0-9_:#/-]|\.\d)", FACT.sub(" ", text))]


def topic(text):
    """這段文字在講什麼：中文兩個字一組，英文一個單字，加上 SAME 裡的說法。「的」和到處都有的詞不算。"""
    pairs = {text[i:i + 2] for i in range(len(text) - 1) if all("\u4e00" <= c <= "\u9fff" and c != "的" for c in text[i:i + 2])}
    return (pairs | {w.lower() for w in re.findall(r"#\d+|[A-Za-z][A-Za-z.-]+", text)} | {f"={said[0]}" for said in SAME if any(x in text for x in said)}) - COMMON


def weigh(words):
    """這些詞多能證明在講同一件事：很多地方都有的算半個，SAME 裡的說法和英文單字算兩個，其他的算一個。"""
    return sum(2 if w.isascii() or w[0] == "=" else .5 if w in OFTEN else 1 for w in words)


COMMON = set()
COMMON = set().union(*map(topic, "現在 每次 一次 這次 上次 大約 不到 超過 至少 以上 以下 以內 可以 沒有 不是 只有 全部 其他 之後 之前 這個 這些 一個 分鐘 小時 百分點 中位數 平均 最慢 最久 目標 估計 改善 建議 PR CI GitHub main Run 自動檢 時間 比例 併之 貢獻者 部貢 占全".split()))
OFTEN = set().union(*map(topic, "檢查 合併 到合 審查 失敗 作者 第一 等第 跑完".split()))


def related(ours, source):
    """講的是不是同一件事：看共同的詞夠不夠多。來源只有一個詞時（括號裡的說明不算），那一個相同就算。"""
    return weigh(ours & source["topic"]) >= source["need"]


def sentence(line, at):
    """第 at 個字在哪一句話裡。表格的一列算一句。"""
    ends = [0, *(m.end() for m in re.finditer("[。！？；]", line)), len(line)] if not line.startswith("|") else [0, len(line)]
    return next(line[a:b] for a, b in zip(ends, ends[1:]) if a <= at < b)


def lines(text):
    """[(第幾行, 文字, 看哪一行才知道在講什麼)]。通常就是那一行；表格裡整列都是數字的，看表頭。"""
    out, head, before = [], "", ""
    for i, line in enumerate(text.split("\n"), 1):
        if line.startswith("|") and not before.startswith("|"):
            head = line
        out.append((i, line, head if line.startswith("|") and not topic(line) else line))
        before = line
    return out


def of(metric, value):
    """一個指標的值。metrics.json 只留一位小數，所以多放寬一點。"""
    size = next((s for end, s in (("（秒）", 1), ("（分）", 60), ("（小時）", 3600)) if metric.endswith(end)), None)
    return {"kind": "時間" if size else "比例" if metric.endswith("（%）") else "個數", "value": value * (size or 1), "off": .05 * (size or 1)}


def aimed(goal):
    """目標寫成 "<= 145" 時的 145；看不懂就是 None。"""
    m = re.search(r"-?\d[\d.]*", str(goal))
    return float(m[0]) if m else None


def known(texts, metrics, plan):
    """資料裡有的數字，各自在講什麼、寫在哪裡。texts 是 {檔名: 文字}。compare.md 裡有上次的數字，所以另外記著。"""
    out, real = [], lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    need = lambda text: min(SURE, weigh(topic(re.sub(r"（[^）]*）|\([^)]*\)", "", text)))) or 1
    add = lambda said, name, found: out.extend({**f, "topic": topic(said), "need": need(said), "where": name} for f in found)
    for name, text in texts.items():
        for _, line, said in lines(text):
            cell = re.sub(r"\*\*|`|^[#>\s-]+", "", next((c for c in line.split("|") if c.strip()), "")).strip()
            item = name.startswith("附錄") and line.startswith("|") and re.fullmatch(r"\d+|[A-Z]", cell)
            body = re.sub(r"^\|[^|]*\|", "|", line) if item else line  # 逐項檢查的編號不是量到的數字
            add(said, f"附錄第 {cell} 項" if item else ("和上次的比較：" if name == "compare.md" else "") + (cell if len(cell) <= 16 else cell[:16] + "…"), [{**f, "off": 0} for f in read(line)] + [{"kind": "個數", "value": v, "off": 0} for v in counts(body)])
    for name in PLAIN.values():  # 名稱裡面的數字，例如「合併之後 7 天內」
        add(name, "指標的名稱", read(name))
    values = [(k, v) for k, v in metrics.items() if real(v)] + [(k, v) for k, pair in (metrics.get("起伏") or {}).items() for v in pair]
    for name, v in values + [(k, v) for k, v in (metrics.get("最近每天") or {}).items()]:
        add(f"{name} {label(name)}", label(name), [of(name, v)])
    for g in plan.get("目標") or []:
        name, first, ends = g.get("指標") or "", g.get("原本"), [v for v in (g.get("預期"), aimed(g.get("目標"))) if real(v)]
        found = [of(name, v) for v in [first, *ends] if real(v)] + [of("", v) for v in [g.get("需要")] if real(v)]
        if real(first):  # 改善幾 %，或幾個百分點
            found += [{"kind": "比例", "value": abs(first - v) if name.endswith("（%）") else 100 * abs(v / first - 1), "off": .5} for v in ends if first or name.endswith("（%）")]
        add(f"{name} {label(name)}", label(name), found)
    for x in plan.get("自己量的") or []:
        name = x.get("指標") or ""
        add(f"{name} {x.get('怎麼量')}", label(name), [of(name, v) for v in [x.get("數值")] if real(v)] + [of("", v) for v in [x.get("看了幾筆")] if real(v)])
    for x in plan.get("失敗原因") or []:
        add(f"失敗的原因 {x.get('原因')} {x.get('怎麼看出來的')}", f"失敗原因：{x.get('原因')}", [of("", v) for v in [x.get("次數")] if real(v)])
    return out


def lost(report, sources, topics=True):
    """報告裡查不到出處的數字：[(第幾行, 文字, 資料裡同樣的數字寫在哪裡)]。最後一格是空的，表示資料裡根本沒有這個數字。"""
    out, past = [], False  # past：這一段可以寫上次的數字
    best, every = {}, {frozenset(s["topic"]) for s in sources}

    def close(ours, source):
        """共同的詞，有沒有比最像的那一行少太多。來源的詞幾乎全部都有，也算。"""
        key = frozenset(ours)
        if key not in best:
            best[key] = max((weigh(key & words) for words in every), default=0)
        return weigh(key & source["topic"]) >= min(CLOSE * best[key], .8 * weigh(source["topic"]))
    for i, line, said in lines(report):
        past = "改善分析" in line if line.startswith("## ") else past
        if "建議下次診斷" in line:  # 日期另外核對
            continue
        for f in read(line):
            if f["kind"] == "比例" and f["value"] in (0, 100) or f["kind"] == "個數" and f["value"] < MANY:
                continue
            ours, part = topic(said), topic(sentence(said, f["start"]) if said is line else said)
            same = [s for s in sources if f["kind"] == s["kind"] and abs(f["value"] - s["value"]) <= max(f["loose"], s["off"]) + 1e-6]
            if not same or topics and not any(related(ours, s) and (close(part, s) or close(ours, s)) and (past or "上次" in line or not s["where"].startswith("和上次的比較")) for s in same):
                out.append((i, f["text"].strip(), list(dict.fromkeys(s["where"] for s in same))))
    return out


def holds(line, metric, value):
    """這一行有沒有寫到這個指標的這個值。"""
    want = of(metric, value)
    found = read(line) if want["kind"] != "個數" else [{"kind": "個數", "value": v, "off": .05} for v in counts(line)] + read(line)
    return any(f["kind"] == want["kind"] and abs(f["value"] - want["value"]) <= max(f["off"], want["off"]) + 1e-6 for f in found)


def same(text, line):
    """text 裡的每個數字，這一行都有寫到。"""
    found = read(line)
    near = lambda a: any(a["kind"] == b["kind"] and abs(a["value"] - b["value"]) <= max(a["off"], b["off"]) + 1e-6 for b in found)
    return all(map(near, read(text))) and set(counts(text)) <= {*counts(line), *(f["value"] for f in found)}
