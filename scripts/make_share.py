#!/usr/bin/env python3
"""分享預覽圖（1200x630 PNG），類型名與配色同網頁（web/ledger.css）。
需要 Pillow 與 Noto Sans CJK 字型；Pillow 延遲到要畫圖時才 import（只算 hash、不畫圖的呼叫不需要）。"""
import re
import hashlib
import shutil
from pathlib import Path

Image = ImageDraw = ImageFont = None  # 由 need_pil() 填入

W, H = 1200, 630
INK, CANVAS, TEXT, DIM, LINE = (19, 19, 19), (19, 19, 19), (243, 241, 234), (179, 179, 179), (42, 42, 42)
COLORS = {  # 類型 → 主色，對應 web/ledger.css 的 --mint/--yellow/--pink/--bone/--coral/--sky 與 index.html 的 c-* 配對
    "credit": (60, 255, 208), "startup": (255, 217, 26), "hackathon": (255, 143, 208),
    "grant": (243, 241, 234), "deal": (255, 122, 102), "checkin": (143, 211, 255),
}
CAT_LABEL = {"credit": "額度", "startup": "新創方案", "hackathon": "比賽",
             "grant": "補助與就業", "deal": "折扣", "checkin": "簽到積分"}   # 同 ledger.js 的 CATS.full
TW_LABEL = {"yes": "可以", "no": "不可", "unk": "未確認"}   # 同 ledger.js 的 TW_LABEL；沒判讀＝未確認
FONT_DIRS = ["/usr/share/fonts/opentype/noto", "/usr/share/fonts/truetype/noto",
             "/usr/share/fonts/noto-cjk", "/usr/share/fonts/google-noto-cjk",
             "/usr/share/fonts/truetype/noto-cjk", "/usr/share/fonts/noto"]
FONT_NAMES = {True: ["NotoSansCJK-Bold.ttc", "NotoSansTC-Bold.otf", "NotoSansTC-Bold.ttf"],
              False: ["NotoSansCJK-Regular.ttc", "NotoSansTC-Regular.otf", "NotoSansTC-Regular.ttf"]}
CACHE_VERSION = "layout-v4"  # 改版面時要改這個，快取才會失效
_fonts = {}


def need_pil():
    global Image, ImageDraw, ImageFont
    if Image is None:
        try:
            from PIL import Image as _I, ImageDraw as _D, ImageFont as _F
        except ImportError as e:
            raise RuntimeError("畫分享圖需要 Pillow（pip install -r requirements.txt）") from e
        Image, ImageDraw, ImageFont = _I, _D, _F


def check_ready():
    """畫圖前的環境檢查：Pillow 與中文字型都在，缺了就 raise。"""
    need_pil()
    find_font(True)


def find_font(bold):
    for d in FONT_DIRS:
        for n in FONT_NAMES[bold]:
            p = Path(d) / n
            if p.exists():
                return p
    raise RuntimeError("找不到 Noto Sans CJK / Noto Sans TC 字型（Debian/Ubuntu：apt-get install fonts-noto-cjk），"
                       "不能用不支援中文的字型畫分享圖")


def font(size, bold=True):
    need_pil()
    key = (size, bold)
    if key not in _fonts:
        p = find_font(bold)
        f = None
        if p.suffix == ".ttc":  # 取 TC 字形
            for idx in range(8):
                try:
                    cand = ImageFont.truetype(str(p), size, index=idx)
                except OSError:
                    break
                if "TC" in " ".join(cand.getname()):
                    f = cand
                    break
        _fonts[key] = f or ImageFont.truetype(str(p), size)
    return _fonts[key]


NO_LINE_START = set("，。、；：！？）」』】》,.;:!?)]}%")


def wrap(draw, text, fnt, width, max_lines):
    lines, cur = [], ""
    # 英數連在一起的字（如 US$200,000、Gemini）當成一個單位，不從中間斷行；太長才逐字切
    toks = re.findall(r"[A-Za-z0-9$€£¥%.,+\-/&']+|.", " ".join(str(text).split()))
    toks = [t if draw.textlength(t, font=fnt) <= width else None for t in toks]
    toks = [c for t, raw in zip(toks, re.findall(r"[A-Za-z0-9$€£¥%.,+\-/&']+|.", " ".join(str(text).split()))) for c in ([t] if t else list(raw))]
    for ch in toks:
        if ch == " " and not cur:
            continue
        if draw.textlength(cur + ch, font=fnt) > width and cur:
            if ch in NO_LINE_START and len(cur) > 1:  # 標點不放行首：把前一字一起帶下去
                lines.append(cur[:-1])
                cur = cur[-1] + ch
            else:
                lines.append(cur)
                cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    lines = [ln.strip() for ln in lines if ln.strip()] or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=fnt) > width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def clip(draw, text, fnt, width):
    return wrap(draw, text, fnt, width, 1)[0] if text else ""


def card_fields(it):
    ai = it.get("ai") or {}
    title = ai.get("title_zh") or it.get("title") or ""
    summary = ai.get("summary_zh") or it.get("value") or ""
    tw = TW_LABEL.get({"yes": "yes", "no": "no"}.get(ai.get("tw"), "unk"))
    if it.get("claim_deadline"):
        dl = it["claim_deadline"]
    else:
        dl = "報名截止日未公布" if it.get("category") == "hackathon" else "長期有效"
    if it.get("category") == "hackathon" and it.get("prize_usd"):
        value = f"獎金 US${int(it['prize_usd']):,}"
    else:
        value = it.get("value") or ("獎金未公布" if it.get("category") == "hackathon" else "詳見官方頁面")   # 同 ledger.js 的 valText
    seen = (it.get("first_seen_at") or "")[:10]   # 首次收錄日不會每天變（last_seen_at 每天都變，不能放進圖或 hash）
    return title, summary, tw, dl, value, seen


def render_item(it, path):
    need_pil()
    title, summary, tw, dl, value, seen = card_fields(it)
    col = COLORS.get(it.get("category"), COLORS["credit"])
    im = Image.new("RGB", (W, H), CANVAS)
    d = ImageDraw.Draw(im)
    # header
    d.rounded_rectangle((56, 40, 90, 74), 8, fill=COLORS["credit"])
    d.ellipse((62, 46, 84, 68), outline=INK, width=2)
    d.polygon([(77, 52), (73, 64), (67, 58)], fill=INK)
    d.text((104, 57), "AI 情報儀表板", font=font(26), fill=TEXT, anchor="lm")
    d.text((W - 56, 57), "每天彙整可以白拿的 AI 資源", font=font(18, False), fill=DIM, anchor="rm")
    # lead card
    x0, y0, x1, y1 = 56, 100, W - 56, 540
    d.rounded_rectangle((x0, y0, x1, y1), 22, fill=col)
    px = x0 + 36
    inner = x1 - 36 - px
    f = font(18)
    label = CAT_LABEL.get(it.get("category"), "")
    lw = d.textlength(label, font=f)
    d.rounded_rectangle((px, y0 + 28, px + lw + 24, y0 + 28 + 32), 7, fill=INK)
    d.text((px + 12, y0 + 44), label, font=f, fill=col, anchor="lm")
    prov = clip(d, it.get("provider") or "", font(18), inner - lw - 60)
    d.text((px + lw + 40, y0 + 44), prov, font=font(18), fill=INK, anchor="lm")
    # 內容區（標籤列下緣到分隔線上緣）垂直置中；短標題字更大，標題最多 3 行
    body_top, body_bot = y0 + 76, y1 - 74 - 12
    sf = font(25)
    sl = wrap(d, summary, sf, inner, 2) if summary else []
    for size, lh in ((84, 100), (72, 86), (64, 76), (56, 68)):
        ft = font(size)
        tl = wrap(d, title, ft, inner, 3)
        if len(tl) <= (1 if size == 84 else 2 if size >= 64 else 3) or size == 56:
            break
    th = len(tl) * lh + (22 + len(sl) * 36 if sl else 0)
    ty = body_top + max(0, (body_bot - body_top - th) // 2)
    for ln in tl:
        d.text((px, ty), ln, font=ft, fill=INK)
        ty += lh
    sy = ty + 22
    for ln in sl:
        d.text((px, sy), ln, font=sf, fill=(19, 19, 19))
        sy += 36
    # cells
    cy = y1 - 74
    d.line((px, cy, x1 - 36, cy), fill=(19, 19, 19), width=2)
    cells = [("台灣可否（AI 判讀）", tw, 330), ("截止", dl, 250), ("價值", value, inner - 330 - 250)]
    cx = px
    for lab, val, w in cells:
        d.text((cx, cy + 14), lab, font=font(15), fill=INK)
        d.text((cx, cy + 36), clip(d, val, font(22), w - 24), font=font(22), fill=INK)
        cx += w
    # footer
    d.text((56, 585), "資料以官方為準 · 詳細內容請看網站", font=font(16, False), fill=DIM, anchor="lm")
    d.text((W - 56, 585), f"首次收錄 {seen}" if seen else "", font=font(16, False), fill=DIM, anchor="rm")
    save(im, path, it.get("category"))


def render_default(path, site_name, count, today):
    need_pil()
    im = Image.new("RGB", (W, H), CANVAS)
    d = ImageDraw.Draw(im)
    col = COLORS["credit"]
    d.rounded_rectangle((56, 100, W - 56, 540), 22, fill=col)
    d.text((100, 190), site_name, font=font(84), fill=INK)
    for i, ln in enumerate(["每天彙整可以白拿的 AI 資源：", "免費額度、黑客松、新創方案、補助，", "一眼看出台灣人拿不拿得到。"]):
        d.text((100, 320 + i * 46), ln, font=font(33), fill=INK)
    d.text((100, 480), f"{today} 目前收錄 {count:,} 筆", font=font(24), fill=INK)
    d.text((56, 585), "資料以官方為準", font=font(16, False), fill=DIM, anchor="lm")
    save(im, path)


_palettes = {}


def save(im, path, key=None):
    """轉調色盤 PNG。同類型共用第一張算出的調色盤（省時間；顏色組成相同）。"""
    if key is not None and key in _palettes:
        q = im.quantize(palette=_palettes[key], dither=Image.Dither.NONE)
    else:
        q = im.quantize(colors=48, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        if key is not None:
            _palettes[key] = q
    q.save(path, optimize=True)


def item_hash(it):
    return hashlib.sha1(repr((CACHE_VERSION, it.get("category"), it.get("provider"), card_fields(it))).encode()).hexdigest()[:16]


def cache_name(it):
    return f"{item_hash(it)}.png"


def render_cached(it, path, cache_dir=None):
    """內容 hash 相同就直接複製快取。"""
    if cache_dir is None:
        render_item(it, path)
        return False
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    c = cache_dir / cache_name(it)
    hit = c.exists()
    if not hit:
        render_item(it, c)
    shutil.copyfile(c, path)
    return hit


def prune_cache(cache_dir, keep):
    """刪掉快取資料夾裡這次沒用到的 .png（只動該資料夾第一層、副檔名 .png 的一般檔）。回傳刪掉幾個。"""
    cache_dir, n = Path(cache_dir), 0
    if not cache_dir.is_dir():
        return 0
    for f in cache_dir.iterdir():
        if f.suffix == ".png" and f.is_file() and not f.is_symlink() and f.name not in keep:
            f.unlink()
            n += 1
    return n
