"""數字怎麼算、怎麼寫成文字。只做計算，不連網路。"""
import math
from bisect import bisect_left

from flow import ENOUGH, FEW

SURE = 1.645  # 九成把握
WIDE = 2  # 最多是最少的幾倍以上，就要說出範圍
UNITS = (("（秒）", 1), ("（分）", 60), ("（小時）", 3600))
PLAIN = {  # {存檔用的短名稱: 一般人看得懂的完整說法}。給人看的一律用後面的；短名稱不能改，改了就不能和以前的診斷比
    "等待時間中位數（秒）": "作者推送改動之後，等自動檢查跑完的時間（中位數）",
    "等待時間最慢 5%（秒）": "作者推送改動之後，等自動檢查跑完的時間（最慢的 5%）",
    "排隊中位數（秒）": "自動檢查開始之前，排隊等電腦的時間（中位數）",
    "決定等待時間的工作": "最後才跑完的那一項自動檢查",
    "這個工作的中位數（秒）": "最後才跑完的那一項自動檢查，要跑多久（中位數）",
    "看到第一個失敗中位數（秒）": "自動檢查沒有通過時，作者等多久才看到第一個失敗（中位數）",
    "沒有通過時全部跑完中位數（秒）": "自動檢查沒有通過時，全部檢查跑完要多久（中位數）",
    "只改快最慢的一項最多降到（秒）": "只把最後才跑完的那一項自動檢查改快，作者最少還要等多久（中位數）",
    "接下來最慢的工作": "最後才跑完的那一項改快之後，接下來最後才跑完的自動檢查",
    "開出到合併中位數（分）": "PR 從打開到合併的時間（中位數）",
    "送審到合併中位數（分）": "PR 從請人審查到合併的時間（中位數）",
    "等第一次審查中位數（分）": "PR 等第一個人審查的時間（中位數）",
    "審查後來回修改中位數（分）": "第一次審查之後，作者來回修改 PR 的時間（中位數）",
    "等核准跑檢查中位數（分）": "外部貢獻者的 PR 等維護者同意跑自動檢查的時間（中位數）",
    "等合併中位數（分）": "PR 通過自動檢查之後，等人合併的時間（中位數）",
    "合併佇列中位數（分）": "PR 在合併佇列裡排隊和測試的時間（中位數）",
    "最花時間的一段": "PR 從打開到合併，最花時間的一段",
    "合併到上線中位數（小時）": "PR 合併之後，等到上線的時間（中位數）",
    "每週上線（次）": "每週上線幾次",
    "每天合併的 PR": "每天合併幾個 PR",
    "只改文件的 PR 占執行次數（%）": "只改文件的 PR 用掉的自動檢查次數，占全部的比例",
    "PR 檢查失敗（%）": "PR 的自動檢查失敗的比例",
    "主線檢查失敗（%）": "主線的自動檢查失敗的比例",
    "排程檢查失敗（%）": "定時執行的自動檢查失敗的比例",
    "疑似偶發失敗（%）": "程式沒有改，自動檢查卻有時失敗的比例（疑似誤報）",
    "疑似偶發失敗（次）": "程式沒有改，自動檢查卻有時失敗的次數（疑似誤報）",
    "沒有獨立驗證的 PR（%）": "合併之前，沒有別人也沒有自動檢查確認過的 PR 的比例",
    "核准後又改的 PR（%）": "有人核准之後又改了內容，沒有人再看過就合併的 PR 的比例",
    "返工的 PR（%）": "合併之後 7 天內，同一個地方又要修一次的 PR 的比例",
    "返工隔多久中位數（小時）": "合併之後，隔多久又要修同一個地方（中位數）",
    "一次就過的 PR（%）": "自動檢查從來沒有退回過的 PR 的比例",
    "互撞的 PR（%）": "PR 還開著的時候，別的 PR 先改了同一個檔案並合併的比例",
    "同時開著的 PR（個）": "打開 PR 的時候，還有幾個別的 PR 開著（中位數）",
    "審查最多的人占（%）": "審查最多的一個人，占全部審查的比例",
    "外部 PR 第一次回應中位數（小時）": "外部貢獻者的 PR 等第一次回應的時間（中位數）",
    "外部 PR 超過 7 天沒人回應（%）": "外部貢獻者的 PR 超過 7 天沒有人回應的比例",
    # PR 從打開到合併的每一段
    "草稿": "作者還在準備，PR 是草稿",
    "修改中": "作者繼續修改 PR",
    "等第一次審查": "PR 等第一個人審查",
    "審查後來回修改": "審查的人提出意見，作者來回修改",
    "等核准跑檢查": "外部貢獻者的 PR 等維護者同意跑自動檢查",
    "等檢查": "PR 等自動檢查跑完",
    "等合併": "PR 通過自動檢查，等人合併",
    "合併佇列": "PR 在合併佇列裡排隊和測試",
}


# ---------- 計算 ----------

def pct(values, q):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * q
    low = math.floor(k)
    return values[low] + (values[min(low + 1, len(values) - 1)] - values[low]) * (k - low)


def reach(done, still, q):
    """多久之內，有 q 這麼多比例完成。still 是還沒完成的已經過了多久：它們只會更久，不能當作沒有（Kaplan–Meier 的算法）。看不出來就是 None。"""
    if not still:
        return pct(done, q)
    done, still, left, exact = sorted(done), sorted(still), 1, None
    for value in sorted(set(done)):
        if exact is not None:
            return (exact + value) / 2
        left *= 1 - done.count(value) / (len(done) - bisect_left(done, value) + len(still) - bisect_left(still, value))
        if left < 1 - q - 1e-9:
            return value
        if left <= 1 - q + 1e-9:  # 剛好到，和平常的中位數一樣，取和下一個的中間
            exact = value
    return exact


def mid(values, still=()):
    return reach(values, still, .5) if len(values) >= FEW else None


def slow(values, still=()):
    return reach(values, still, .95) if len(values) >= ENOUGH else None


def spread(values, q=.5, still=()):
    """平常的起伏：換一批同樣的 PR 再算一次中位數，大約九成會落在這個範圍。"""
    values, n = sorted(values), len(values)
    middle, wide = n * q, SURE * math.sqrt(n * q * (1 - q))
    low, high = max(1, math.floor(middle - wide)), min(n, math.ceil(middle + wide) + 1)
    if still:
        return [reach(values, still, low / n), reach(values, still, high / n) or max(*values, *still)]
    return [values[low - 1], values[high - 1]]


def rate_spread(part, whole):
    """比例的起伏（Wilson 區間），單位是 %。"""
    p, extra = part / whole, SURE ** 2 / whole
    middle, wide = (p + extra / 2) / (1 + extra), math.sqrt(p * (1 - p) * extra + extra ** 2 / 4) / (1 + extra)
    return [100 * max(0, middle - wide), 100 * min(1, middle + wide)]


def wide(metrics):
    """範圍很大的時間：{指標: [最少, 最多]}。換一批 PR 再量，可能差到兩倍以上。只差幾分鐘的不算。比例不看：很少發生的事，另外規定要累積更多次。"""
    size = lambda key: next((secs for unit, secs in UNITS if key.endswith(unit)), 0)
    return {key: pair for key, pair in (metrics.get("起伏") or {}).items() if metrics.get(key) is not None and size(key) and pair[1] >= WIDE * pair[0] and (pair[1] - pair[0]) * size(key) >= 300}


def sudden(n, usual):
    """平常一天 usual 次，這一天有 n 次，是不是突然變多：至少 3 次、至少是平常的 3 倍，而且剛好碰上的可能性不到千分之一（Poisson）。"""
    return n >= max(3, 3 * usual) and 1 - sum(math.exp(-usual) * usual ** k / math.factorial(k) for k in range(n)) < .001


# ---------- 寫成文字 ----------

def span(secs):
    if secs is None:
        return "—"
    secs = round(secs)
    if secs < 100:
        return f"{secs} 秒"
    if secs < 6000:
        return f"{secs // 60} 分 {secs % 60} 秒"
    return f"{secs / 3600:.1f} 小時" if secs < 172800 else f"{secs / 86400:.1f} 天"


def num(value, digits=1):
    return "—" if value is None else f"{value:,.{digits}f}".rstrip("0").rstrip(".") if digits else f"{value:,.0f}"


def share(part, whole):
    return f"{100 * part / whole:.0f}%" if whole else "—"


def shown(key, value):
    """指標的值寫成好讀的樣子。單位看指標名稱最後的括號。"""
    if value is None or isinstance(value, str):
        return (label(value) if key == "最花時間的一段" and value else value) or "—"
    for unit, secs in UNITS:
        if key.endswith(unit):
            return span(value * secs)
    return num(value) + ("%" if key.endswith("（%）") else "")


def between(key, pair):
    return f"可能在 {shown(key, pair[0])}到 {shown(key, pair[1])}之間"


def label(key):
    """給人看的名稱。自己量的指標沒有另外的說法，只去掉單位。"""
    return PLAIN.get(key) or (key.rsplit("（", 1)[0] if key.endswith(("（秒）", "（分）", "（小時）", "（%）", "（個）")) else key)


def quoted(keys):
    """把幾個指標的名稱寫成一串。名稱裡面有逗號，所以每一個都加上引號。"""
    return "、".join(f"「{label(k)}」" for k in keys)


def table(head, rows):
    if not rows:
        return ["（沒有資料）", ""]
    clean = lambda c: str(c).replace("|", "\\|").replace("\n", " ")
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(clean, r)) + " |" for r in rows), ""]
