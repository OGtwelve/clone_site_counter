from dataclasses import dataclass, asdict
from decimal import Decimal, ROUND_HALF_UP, getcontext
from typing import Dict, List, Optional, Tuple
import math, re, mimetypes, io, os
from datetime import datetime

try:
    from PIL import Image  # type: ignore
except Exception:
    Image = None  # type: ignore

try:
    from moviepy.editor import VideoFileClip  # type: ignore
except Exception:
    VideoFileClip = None  # type: ignore

getcontext().prec = 28

SUPPORTED_TEXT_EXTS = {".txt", ".md", ".csv", ".tsv"}
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".avi", ".mkv", ".m4v"}

CURRENCY_SYMBOLS = {
    "CNY": "¥", "USD": "$", "JPY": "¥", "EUR": "€", "GBP": "£",
}

@dataclass
class PricingConfig:
    currency: str = "CNY"
    tax_rate: Decimal = Decimal("0.00")
    round_to: int = 2
    # text
    text_per_unit: int = 1000
    text_unit_name: str = "每千字"
    text_unit_price: Decimal = Decimal("50.00")
    text_minimum_per_file: Decimal = Decimal("30.00")
    text_cjk_sensitive: bool = True
    # image
    image_base_price: Decimal = Decimal("40.00")
    image_tiers: Tuple[Tuple[Optional[float], float], ...] = ((1.0, 1.0), (5.0, 1.2), (None, 1.5))
    image_default_multiplier: float = 1.2
    # video
    video_base_price: Decimal = Decimal("150.00")
    video_per_minute: Decimal = Decimal("60.00")
    video_min_minutes: int = 1
    video_round_up_seconds: bool = True
    # global
    rush_multiplier: Decimal = Decimal("0.00")
    discount_rate: Decimal = Decimal("0.00")

    @staticmethod
    def from_dict(d: Dict) -> "PricingConfig":
        def D(x, dv): 
            try: return Decimal(str(x))
            except: return dv
        cfg = PricingConfig()
        cfg.currency   = d.get("currency", cfg.currency)
        cfg.tax_rate   = D(d.get("tax_rate", cfg.tax_rate), cfg.tax_rate)
        cfg.round_to   = int(d.get("round_to", cfg.round_to))
        text = d.get("text", {})
        cfg.text_per_unit = int(text.get("per_unit", cfg.text_per_unit))
        cfg.text_unit_name = text.get("unit_name", cfg.text_unit_name)
        cfg.text_unit_price = D(text.get("unit_price", cfg.text_unit_price), cfg.text_unit_price)
        cfg.text_minimum_per_file = D(text.get("minimum_per_file", cfg.text_minimum_per_file), cfg.text_minimum_per_file)
        cfg.text_cjk_sensitive = bool(text.get("cjk_sensitive", cfg.text_cjk_sensitive))
        image = d.get("image", {})
        cfg.image_base_price = D(image.get("base_price", cfg.image_base_price), cfg.image_base_price)
        tiers = []
        for t in image.get("tiers", []):
            max_mp = t.get("max_megapixels", None)
            tiers.append((float(max_mp) if max_mp is not None else None, float(t.get("multiplier", 1.0))))
        if tiers: cfg.image_tiers = tuple(tiers)
        cfg.image_default_multiplier = float(image.get("default_multiplier", cfg.image_default_multiplier))
        video = d.get("video", {})
        cfg.video_base_price = D(video.get("base_price", cfg.video_base_price), cfg.video_base_price)
        cfg.video_per_minute = D(video.get("per_minute", cfg.video_per_minute), cfg.video_per_minute)
        cfg.video_min_minutes = int(video.get("min_minutes", cfg.video_min_minutes))
        cfg.video_round_up_seconds = bool(video.get("round_up_seconds", cfg.video_round_up_seconds))
        sur = d.get("surcharges", {})
        cfg.rush_multiplier = D(sur.get("rush_multiplier", cfg.rush_multiplier), cfg.rush_multiplier)
        cfg.discount_rate   = D(sur.get("discount_rate", cfg.discount_rate), cfg.discount_rate)
        return cfg

@dataclass
class FileRecord:
    name: str
    ext: str
    kind: str
    uploadDate: str  # YYYY-MM-DD (Asia/Tokyo recommended)
    meta: Dict

@dataclass
class LineItem:
    kind: str
    name: str
    qty: float
    unit: str
    unit_price: float
    subtotal: float
    meta: Dict

CJK_RANGE = re.compile(r"[\\u4e00-\\u9fff]")

def classify_by_name(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    if ext in SUPPORTED_TEXT_EXTS: return "text"
    if ext in SUPPORTED_IMAGE_EXTS: return "image"
    if ext in SUPPORTED_VIDEO_EXTS: return "video"
    mt, _ = mimetypes.guess_type(name)
    if mt:
        if mt.startswith("text/"): return "text"
        if mt.startswith("image/"): return "image"
        if mt.startswith("video/"): return "video"
    return "other"

def count_text_units_from_bytes(raw: bytes, cjk_sensitive: bool, per_unit: int):
    if not raw: 
        return 0, dict(chars=0, words=0, is_cjk=False)
    try:
        txt = raw.decode("utf-8", errors="ignore")
    except Exception:
        txt = raw.decode("latin-1", errors="ignore")
    is_cjk = bool(CJK_RANGE.search(txt))
    if cjk_sensitive and is_cjk:
        chars = sum(1 for ch in txt if CJK_RANGE.match(ch))
        units = math.ceil(chars / per_unit) if per_unit > 0 else 0
        return units, dict(chars=chars, words=0, is_cjk=True)
    words = re.findall(r"\\b\\w+\\b", txt, flags=re.UNICODE)
    units = math.ceil(len(words) / per_unit) if per_unit > 0 else 0
    return units, dict(chars=0, words=len(words), is_cjk=False)

def image_megapixels_from_bytes(raw: bytes) -> Optional[float]:
    if Image is None: return None
    try:
        im = Image.open(io.BytesIO(raw))
        w, h = im.size
        return (w * h) / 1_000_000.0
    except Exception:
        return None

def video_seconds_from_bytes(raw: bytes, suffix: str) -> Optional[float]:
    if VideoFileClip is None: 
        return None
    import tempfile
    try:
        with tempfile.NamedTemporaryFile(delete=True, suffix=suffix) as tf:
            tf.write(raw)
            tf.flush()
            with VideoFileClip(tf.name) as clip:
                return float(clip.duration or 0.0)
    except Exception:
        return None

def pick_image_multiplier(megapixels: Optional[float], tiers, default_mul: float) -> float:
    if megapixels is None: 
        return default_mul
    for max_mp, mul in tiers:
        if max_mp is None: return mul
        if megapixels <= max_mp: return mul
    return tiers[-1][1] if tiers else default_mul

def make_line_item(file_rec: FileRecord, cfg: PricingConfig) -> LineItem:
    kind = file_rec.kind
    m = file_rec.meta or {}
    if kind == "text":
        qty = float(m.get("units", 0))
        unit_price = float(cfg.text_unit_price)
        subtotal = max(qty * unit_price, float(cfg.text_minimum_per_file))
        return LineItem(kind, file_rec.name, qty, cfg.text_unit_name, unit_price, subtotal, m)
    if kind == "image":
        mul = pick_image_multiplier(m.get("megapixels"), cfg.image_tiers, cfg.image_default_multiplier)
        unit_price = float(cfg.image_base_price) * float(mul)
        subtotal = unit_price
        return LineItem(kind, file_rec.name, 1.0, "张（按分辨率系数）", unit_price, subtotal, m | {"multiplier": mul})
    if kind == "video":
        seconds = m.get("seconds")
        minutes_raw = (seconds or 0.0) / 60.0
        if cfg.video_round_up_seconds:
            minutes = max(cfg.video_min_minutes, math.ceil(minutes_raw))
        else:
            minutes = max(cfg.video_min_minutes, int(minutes_raw) if minutes_raw>=1 else 1)
        unit_price = float(cfg.video_per_minute)
        subtotal = float(cfg.video_base_price) + minutes * unit_price
        return LineItem(kind, file_rec.name, float(minutes), "分钟", unit_price, subtotal, m | {"base_price": float(cfg.video_base_price)})
    return LineItem("other", file_rec.name, 1.0, "项", 0.0, 0.0, {"note": "未识别类型，需手动定价"})

def summarize(line_items: List[LineItem], cfg: PricingConfig) -> Dict:
    subtotal = sum(i.subtotal for i in line_items)
    after_rush = subtotal * float(cfg.rush_multiplier)
    discount = after_rush * float(cfg.discount_rate)
    discounted = after_rush - discount
    tax = discounted * float(cfg.tax_rate)
    total = discounted + tax
    return dict(subtotal=subtotal, after_rush=after_rush, discount=discount, discounted=discounted, tax=tax, total=total)

from string import Template

def invoice_html(line_items: List[LineItem], cfg: PricingConfig, meta: Dict) -> str:
    """
    生成可下载的 HTML 报价单（使用 string.Template 避免 f-string 与 CSS 花括号冲突）
    """
    sym = CURRENCY_SYMBOLS.get(cfg.currency.upper(), "")

    def m(n: float) -> str:
        val = round(float(n) + 1e-12, cfg.round_to)
        return f"{sym}{val:.{cfg.round_to}f}" if sym else f"{val:.{cfg.round_to}f} {cfg.currency}"

    s = summarize(line_items, cfg)

    # 单行模板（无需任何反斜杠转义）
    row_tpl = Template("""
<tr>
  <td>$kind</td>
  <td>$name</td>
  <td style="text-align:right">$qty</td>
  <td>$unit</td>
  <td style="text-align:right">$unit_price</td>
  <td style="text-align:right">$subtotal</td>
</tr>
""")

    rows = "".join(
        row_tpl.substitute(
            kind=it.kind,
            name=it.name,
            qty=it.qty,
            unit=it.unit,
            unit_price=m(it.unit_price),
            subtotal=m(it.subtotal),
        )
        for it in line_items
    )

    html_tpl = Template("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>报价 / 账单</title>
<meta name="viewport" content="width=device-width, initial-scale=1" />
<style>
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, 'Noto Sans', 'PingFang SC', 'Microsoft YaHei', sans-serif; margin: 24px; }
h1, h2 { margin: 0 0 8px 0; }
small { color: #666; }
table { border-collapse: collapse; width: 100%; margin-top: 12px; }
th, td { border: 1px solid #ddd; padding: 8px; }
th { background: #f6f8fa; text-align: left; }
tfoot td { font-weight: bold; }
.section { margin-top: 16px; }
.right { text-align: right; }
.badge { display:inline-block; padding:2px 6px; background:#eef2ff; border:1px solid #c7d2fe; border-radius:6px; }
</style>
</head>
<body>
<h1>账单 / 报价单</h1>
<div class="section">
  <div><strong>客户：</strong>$customer &nbsp; <span class="badge">$project</span></div>
  <div><strong>单号：</strong>$invoice_id &nbsp; <strong>日期：</strong>$date</div>
</div>

<table>
  <thead>
    <tr><th>类别</th><th>文件名</th><th class="right">数量</th><th>单位</th><th class="right">单价</th><th class="right">小计</th></tr>
  </thead>
  <tbody>
  $rows
  </tbody>
</table>

<div class="section">
  <table>
    <tbody>
      <tr><td>小计</td><td class="right">$subtotal</td></tr>
      <tr><td>加急系数</td><td class="right">× $rush_multiplier</td></tr>
      <tr><td>加急后金额</td><td class="right">$after_rush</td></tr>
      <tr><td>折扣</td><td class="right">- $discount （$discount_rate%）</td></tr>
      <tr><td>税额</td><td class="right">$tax （税率 $tax_rate%）</td></tr>
      <tr><td>合计</td><td class="right">$total</td></tr>
    </tbody>
  </table>
</div>

<div class="section">
  <small>说明：文字按 $text_per_unit $text_unit_name 计费；图片按分辨率（百万像素）套用系数；视频按分钟计费，含基础处理费。</small>
</div>
</body>
</html>""")

    html = html_tpl.substitute(
        customer=meta.get("customer", "-"),
        project=meta.get("project", ""),
        invoice_id=meta.get("invoice_id", "-"),
        date=meta.get("date", "-"),
        rows=rows,
        subtotal=m(s["subtotal"]),
        rush_multiplier=f"{float(cfg.rush_multiplier)}",
        after_rush=m(s["after_rush"]),
        discount=m(s["discount"]),
        discount_rate=f"{float(cfg.discount_rate)*100:.2f}",
        tax=m(s["tax"]),
        tax_rate=f"{float(cfg.tax_rate)*100:.2f}",
        total=m(s["total"]),
        text_per_unit=cfg.text_per_unit,
        text_unit_name=cfg.text_unit_name,
    )
    return html
