"""報告的文字：切成段落和表格，再看寫得白不白話。只做計算，不連網路。

看得出的是寫法：代名詞、沒有解釋的詞、用箭頭代替文字、沒說完或太長的句子、每個問題和建議該寫的有沒有寫。
句子有沒有主詞、意思清不清楚，程式看不出來，要自己從頭讀一遍。只用在繁體中文的報告。
"""
import re

from facts import QUIET

LONG = 60  # 一句話最多幾個字，再長就要拆開
START = 150  # 第一段之前最多幾個字，讀的人才會很快看到結論
LIST, FINDINGS = "名詞表", "最有感的發現"
PROBLEM, IDEA = ("發生了什麼事", "有什麼影響", "為什麼會發生"), ("誰要做什麼", "做完會怎樣", "怎麼確認做好了", "怎麼復原")
TERMS = {  # {專有名詞: 可以直接貼上的解釋}
    "PR": "一份等大家確認的改動。作者把改好的程式放上 GitHub，自動檢查和審查通過之後，才放進正式版本",
    "合併": "把改動放進正式版本",
    "主線": "大家共用的正式版本",
    "推送": "作者把改好的程式傳到 GitHub",
    "自動檢查": "改好的程式傳到 GitHub 之後，電腦自動執行的測試和其他檢查",
    "中位數": "把所有數字從小排到大，正中間的那一個",
    "百分點": "兩個百分比相減的差，例如從百分之八減到百分之五，是少三個百分點",
    "誤報": "程式沒有錯，電腦的檢查卻說有錯",
    "issue": "GitHub 上的待辦事項，一件工作一張",
    "commit": "一次存檔的紀錄，記著改了哪些內容",
    "CI": "自動執行測試和檢查的系統",
    "GitHub Actions": "GitHub 用來自動執行測試和其他檢查的服務",
    "合併佇列": "排隊等著放進正式版本的地方。電腦會先測試放在一起之後的結果，通過才真的放進去",
    "分支": "從正式版本分出去的一份副本，作者在副本裡修改",
    "草稿": "作者還沒有準備好讓別人審查的改動",
    "部署": "把程式放到正式的機器上，讓使用者用得到",
    "快取": "把下載過或算過的東西存起來，下一次直接拿來用",
    "覆蓋率": "測試執行到的程式碼，占全部程式碼的比例",
    "前端": "使用者在瀏覽器裡看得到的部分",
    "後端": "在伺服器上執行、使用者看不到的部分",
    "建置": "把程式碼轉成可以執行的程式",
    "執行器": "用來執行測試和其他檢查的電腦",
    "套件": "別人寫好、專案直接拿來用的程式",
    "lint": "自動找出寫法有問題的地方",
    "返工": "已經放進正式版本的改動，又要回頭修同一個地方",
    "獨立驗證": "放進正式版本之前，有作者以外的人或程式確認過",
}
PRONOUNS = re.compile("|".join((
    r"(?<!其)(它們?)", r"(?<![其排利吉])(他(?![人鄉])們?|她們?)", r"(前者|後者|同上|同前|上述|前述|下述)", r"(?<![因如從彼由故至])(此)(?!外)", r"(?<![極尤與])(其)(?![中他它餘實次])",
    r"(?<![應不只都就才也再還])(該)(?=專案|檔案|項|次|段|步驟|問題|位|個|批|功能|PR)", r"([這那]樣)", r"([這那]些)(?=[都是會也就不能可要在有，。、；])",
    r"(?:^|[，。；：、！？（「\s*]|因為|所以|但是|但|而且|如果|雖然)(這(?=[是會讓使代表對不也就都能可要在有很只和跟意說])|那(?=[是會讓使代表對不也都能可要在有很只和跟意說]))")))


# ---------- 切成段落和表格 ----------

def reading(text):
    """大概要讀多少字：中文一個字算一個，英文單字和數字算兩個。網址、註解和表格的線不算。"""
    text = re.sub(r"<!--.*?-->|https?://[^\s)|]+|^\|[-|: ]+\|$", "", text, flags=re.S | re.M)
    return len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text)) + 2 * len(re.findall(r"[A-Za-z0-9][\w.%+-]*", text))


def mark(name):
    return f"<!-- {name} -->"


def coded(text):
    """[(一行, 是不是程式區塊的一部分)]。"""
    out, fence = [], ""
    for line in text.split("\n"):
        edge, inside = re.match(r"\s*(`{3,}|~{3,})", line), bool(fence)
        if edge and (not fence or edge[1].startswith(fence)):
            fence, inside = "" if fence else edge[1], True
        out.append((line, inside))
    return out


def sections(text):
    """[(標題, 前一行的註解, 內容)]，只看兩個 # 的標題。程式區塊裡的不算。"""
    out, notes = [], ""
    for line, code in coded(text):
        if line.startswith("## ") and not code:
            out.append([line[3:].strip(), notes, ""])
        elif out:
            out[-1][2] += line + "\n"
        notes = line if line.startswith("<!--") else notes if not line.strip() else ""
    return out


def find(parts, name):
    """這一段是第幾個；沒有就是 None。「建議」不能找成「建議下次診斷」。"""
    pattern = rf"([\d一二三四五六七八九十]+[.、]\s*)?{name}(?!下次)"
    return next((i for i, (title, notes, _) in enumerate(parts) if re.match(pattern, title) or mark(name) in notes), None)


def cells(line):
    """表格的一列切成格子；不是表格就是空的。"""
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))] if line.strip().startswith("|") else []


def words(text):
    """[(第幾行, 文字)]：程式區塊拿掉，設定值、註解和網址換成空白。"""
    return [(i, "" if code else QUIET.sub(lambda m: " " * len(m[0]), line)) for i, (line, code) in enumerate(coded(text), 1)]


# ---------- 白不白話 ----------

def pronouns(text):
    """[(第幾行, 代名詞)]：讀的人要回頭找，才知道在說什麼。"""
    return [(i, next(filter(None, m.groups()))) for i, line in words(text) for m in PRONOUNS.finditer(line)]


def named(term):
    """在文字裡找這個專有名詞。英文的前後不能接著別的字母；「合併佇列」不算用到「合併」。"""
    longer = "|".join(re.escape(x[len(term):]) for x in TERMS if x != term and x.startswith(term))
    return re.compile(rf"(?<![A-Za-z]){re.escape(term)}s?(?![A-Za-z])" if term.isascii() else re.escape(term) + (f"(?!{longer})" if longer else ""))


def unexplained(text):
    """第一次出現的時候沒有解釋的專有名詞。解釋寫成「- **詞**：解釋」，或寫在詞後面的括號裡。"""
    return list(too_early(text))


def too_early(text):
    """{第一次出現的時候沒有解釋的專有名詞: (第幾行用到, 第幾行才解釋；從頭到尾都沒有就是 None)}"""
    lines, out = words(text), {}
    bold = {i: re.match(r"\s*(?:[-*]\s+)?\*\*([^*：:]+)\*\*\s*[：:]\s*\S", line) for i, line in lines}
    for term in TERMS:
        name = named(term)
        told = next((i for i, m in bold.items() if m and term in re.split(r"[、／/]\s*", m[1].strip())), None)
        used = next(((i, line[m.end():]) for i, line in lines if i != told and not (bold[i] and bold[i][1].strip() in TERMS) and (m := name.search(line))), None)
        if used and not (told and told < used[0]) and not re.match(r"\s*\**\s*（[^）]{5,}）|\s*[：:][^（）]{5,}）", used[1]):
            out[term] = used[0], told
    return out


def explained(term, text, at):
    """可以直接貼上的解釋。詞本來就在括號裡的，接在冒號後面，不要再放一層括號。"""
    line, meaning = dict(words(text))[at], TERMS[term].split("。")[0]
    before = line[:named(term).search(line).start()]
    return f"{term}：{meaning}" if before.count("（") > before.count("）") else f"{term}（{meaning}）"


def nested(text):
    """括號裡面又有括號的那幾行。連結的網址不算。"""
    return [i for i, line in words(text) if re.search("（[^）]*（", re.sub(r"\]\([^)]*\)", "]", line))]


def repeated(text):
    """[(第幾行, 詞)]：前面解釋過，又再解釋一次。括號裡的說明和名詞表的解釋有一半以上相同，才算是在解釋。"""
    out, pairs = [], lambda said: {said[i:i + 2] for i in range(len(said) - 1)}
    for term, meaning in TERMS.items():
        told = [i for i, line in words(text) for m in named(term).finditer(line) if (said := re.match(r"\**\s*（([^）]{5,})）", line[m.end():])) and 2 * len(pairs(said[1]) & pairs(meaning)) >= len(pairs(said[1]))]
        out += [(i, term) for i in told[1:]]
    return sorted(out)


def arrows(text):
    """表格以外，用箭頭代替文字的那幾行。"""
    return [i for i, line in words(text) if re.search("→|⇒|[=-]>", line) and not cells(line)]


def unfinished(text):
    """[(第幾行, 文字)]：沒有說完整的句子。標題、表格和整行粗體的小標題不算。"""
    out = []
    for i, line in words(text):
        said = re.sub(r"^\s*(>\s*)*([-*+]|\d+[.)])?\s+|\*\*", "", " " + line).strip()
        if len(said) > 3 and not line.startswith("#") and not cells(line) and not re.fullmatch(r"\s*\*\*[^*]+\*\*\s*", line) and not re.search(r"[。！？：:][」』）)]*$", said):
            out.append((i, said))
    return out


def long_ones(text):
    """[(第幾行, 開頭幾個字)]：太長的句子。"""
    return [(i, said.strip(" -*>")[:20]) for i, line in words(text) if not cells(line) for said in re.split("[。！？]", line) if reading(said) > LONG]


def cell(said):
    """表格裡的一格要改什麼：要說完整，也不能用代名詞。"""
    lazy = [word for _, word in pronouns(said)]
    return ([] if re.search(r"。[」』）)]*$", said) else [f"要寫成完整的句子，用句號結尾：{said[:20]}"]) + ([f"有代名詞「{'」「'.join(lazy)}」，要直接寫出名稱"] if lazy else [])


def split(body, kind):
    """「問題 1：」「建議 1：」每一項的內容：{編號: 文字}。中文數字換成 1、2、3。"""
    out = {}
    for chunk in re.split(rf"(?m)^(?=[#>* \t]*{kind}\s*[\d一二三四五六七八九十]+\s*[：:])", body)[1:]:
        n = re.search(rf"{kind}\s*([\d一二三四五六七八九十]+)", chunk)[1]
        out[str("一二三四五六七八九十".find(n) + 1) if n in "一二三四五六七八九十" else n] = chunk
    return out


def fields(body, kind, wanted):
    """「問題 1：」「建議 1：」每一項，少寫了哪幾件事。回傳（有幾項, 要改的地方）。"""
    chunks = re.split(rf"(?m)^(?=[#>* \t]*{kind}\s*[\d一二三四五六七八九十]+\s*[：:])", body)[1:]
    out = []
    for chunk in chunks:
        title = re.search(rf"{kind}\s*[\d一二三四五六七八九十]+", chunk)[0]
        lost = [name for name in wanted if not re.search(rf"{name}\**\s*[：:]\**\s*[^\n]*。", chunk)]
        if lost:
            out.append(f"{title} 少了：{'、'.join(lost)}。每一件都要用完整的句子說明，例如「**{lost[0]}**：……。」")
    return len(chunks), out


def check_list(report, parts):
    """名詞表：放在最後，用到的詞都要在裡面。"""
    at, start = find(parts, LIST), re.split(r"(?m)^## ", report)[0]
    listed = lambda text: {x for x in TERMS if re.search(rf"(?m)^\s*[-*]\s+\*\*([^*：:]+[、／/]\s*)?{re.escape(x)}([、／/][^*：:]+)?\*\*\s*[：:]\s*\S", text)}
    out = [f"「{LIST}」要移到報告的最後，讀的人才會先看到結論"] if listed(start) or at is not None and at != len(parts) - 1 else []
    text = "\n".join(line for _, line in words("\n".join([start, *(f"{title}\n{body}" for i, (title, _, body) in enumerate(parts) if i != at)])))
    lost = [x for x in TERMS if named(x).search(text) and x not in listed(parts[at][2] if at is not None else "")]
    return out + ([f"報告最後的「{LIST}」少了用到的詞。加上：" + "".join(f"\n  - **{x}**：{TERMS[x]}。" for x in lost)] if lost else [])


def check_start(report):
    """第一段之前只留幾句，讀的人很快就看到結論。"""
    size = reading(re.split(r"(?m)^## ", report)[0])
    return [f"第一段之前太長：大約 {size} 字，最多 {START} 字。只留日期、版本和資料夠做到哪裡，其他的移到「關於這份報告」"] if size > START else []


def check_findings(summary, full):
    """最有感的發現：三到五個，每個都有數字。資料不夠的可以不寫。full 是資料夠不夠做完整診斷。"""
    before, _, after = summary.partition(f"**{FINDINGS}**")
    found = []
    for line in after.strip().split("\n") if after else []:
        item = re.match(r"\s*\d+[.)、]\s*(.*)", line)
        if item:
            found.append(item[1])
        elif line.strip() and not line.startswith(" "):  # 換成別的內容，後面就不是發現了
            break
    out = [f"摘要要有「**{FINDINGS}**」，用 1. 2. 3. 編號寫三到五個，現在有 {len(found)} 個。每個一兩句，寫出數字和對團隊的影響；做得好的也可以寫"] if full and len(found) < 3 else []
    out += [f"「{FINDINGS}」最多五個，現在有 {len(found)} 個。只留影響最大的"] if len(found) > 5 else []
    out += [f"「{FINDINGS}」的第 {i} 個發現沒有數字。寫出量到多少，不要只說很多或很慢" for i, x in enumerate(found, 1) if not re.search(r"\d", x)]
    return out + ([f"「{FINDINGS}」要放在表格前面，緊接著第一句結論"] if after and re.search(r"(?m)^\s*\|", before) else [])


def check(report, ideas, full=False):
    """回傳每一個要改的地方。ideas 是 plan.json 裡這次新的建議有幾項，full 是資料夠不夠做完整診斷。"""
    parts, out = sections(report), []
    body = lambda name: next((x for i, (_, _, x) in enumerate(parts) if i == find(parts, name)), "")
    some = lambda found: "、".join(found[:12]) + (f"……共 {len(found)} 個" if len(found) > 12 else "")
    lazy, early, signs, short, long = pronouns(report), too_early(report), arrows(report), unfinished(report), long_ones(report)
    if lazy:
        out.append(f"有代名詞，讀的人要回頭找才知道在說什麼。直接寫出名稱：{some([f'第 {i} 行「{said}」' for i, said in lazy])}")
    if early:
        out.append("有專有名詞在第一次出現的時候沒有解釋。換成一般人的說法，或在後面用括號說明（可以改得更貼近這個專案）：" + "".join(f"\n  - 第 {used} 行「{x}」：{explained(x, report, used)}" for x, (used, _) in early.items()))
    if nested(report):
        out.append(f"括號裡面又有括號，很難讀。改寫成一句話，或把解釋移到括號外面：第 {some([str(i) for i in nested(report)])} 行")
    if repeated(report):
        out.append(f"有詞解釋了不只一次，只在第一次出現時解釋就好：{some([f'第 {i} 行「{x}」' for i, x in repeated(report)])}")
    out += check_list(report, parts) + check_start(report)
    if signs:
        out.append(f"用箭頭代替了文字，要寫成「從多少變成多少」：第 {some([str(i) for i in signs])} 行")
    if short:
        out.append(f"有沒說完整的句子，要寫出誰、做了什麼，用句號結尾：{some([f'第 {i} 行「{said[:20]}」' for i, said in short])}")
    if long:
        out.append(f"有句子超過 {LONG} 個字，要拆開，一句話只說一件事：{some([f'第 {i} 行「{said}……」' for i, said in long])}")
    first = next((x for x in body("摘要").split("\n") if x.strip()), "")
    if body("摘要") and (re.match(r"\s*([|>#-]|\*\s)", first) or "。" not in first):
        out.append("摘要的第一句要直接說：最需要改善的是什麼、建議做什麼、做完會怎樣。不要用表格或清單開頭")
    out += check_findings(body("摘要"), full) if body("摘要") else []
    if body("摘要") and "決定" not in body("摘要"):
        out.append("摘要要說有沒有事情需要使用者決定：有的話寫幾件，沒有的話寫「這次沒有需要你決定的事」")
    out += fields(body("問題"), "問題", PROBLEM)[1]
    told, lost = fields(body("建議"), "建議", IDEA)
    if told < ideas:
        out.append(f"plan.json 有 {ideas} 項建議，報告只說明了 {told} 項。每一項都要有「建議 1：」這樣的小標題，下面寫：{'、'.join(IDEA)}")
    return out + lost
