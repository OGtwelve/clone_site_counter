import os, io, json
from pathlib import Path
from datetime import datetime, date
from zoneinfo import ZoneInfo

import mimetypes
import requests

import streamlit as st
import pandas as pd

from billing_core import (
    PricingConfig, FileRecord, make_line_item, summarize, invoice_html,
    classify_by_name, count_text_units_from_bytes, image_megapixels_from_bytes,
    video_seconds_from_bytes
)

# -------------------- 基本配置 --------------------
ARCHIVE_ROOT = Path(__file__).resolve().parent / "archive"
ARCHIVE_ROOT.mkdir(exist_ok=True, parents=True)

CHINA = ZoneInfo("Asia/Shanghai")

# 环境变量默认值（可在系统/容器里配置）
# https://v0-golden-sunshine-clone.vercel.app/
DEFAULT_BASE_URL   = os.getenv("BASE_SERVER_URL",  "https://v0-golden-sunshine-clone.vercel.app")
DEFAULT_UPLOAD_API = os.getenv("UPLOAD_API_PATH",   "/api/upload")
DEFAULT_CLEAR_API  = os.getenv("CLEAR_API_PATH",    "/api/blob/clear")

# 源站预设（可自行扩展更多条目）
SOURCES = {
    "Golden Sun Shine": {
        "base_url": DEFAULT_BASE_URL,
        "upload_path": DEFAULT_UPLOAD_API,
        "clear_path": DEFAULT_CLEAR_API,
    },
    "自定义": None,  # 选择这个才显示可编辑输入框
}

def current_today_str():
    now = datetime.now(CHINA)
    return now.strftime("%Y-%m-%d")

def fmt_money(n: float, currency: str, round_to: int):
    sym = {"CNY":"¥","USD":"$","JPY":"¥","EUR":"€","GBP":"£"}.get(currency, "")
    return f"{sym}{n:.{round_to}f}" if sym else f"{n:.{round_to}f} {currency}"

# -------------------- 推送/清空 请求封装 --------------------
def _guess_mime(name: str) -> str:
    mt = mimetypes.guess_type(name)[0]
    if mt:
        return mt
    ext = Path(name).suffix.lower()
    if ext in {".txt", ".md", ".csv", ".tsv"}:
        return "text/plain"
    if ext in {".jpg", ".jpeg"}:
        return "image/jpeg"
    if ext in {".png", ".webp", ".bmp", ".tiff"}:
        return f"image/{ext[1:]}"
    if ext in {".mp4", ".m4v"}:
        return "video/mp4"
    return "application/octet-stream"

from urllib.parse import urljoin

def push_to_source(base_url: str, upload_path: str, files_list, meta: dict, summary: dict, date_str: str, timeout=30):
    base = (base_url or "").rstrip("/") + "/"
    path = (upload_path or "").lstrip("/")
    url = urljoin(base, path)

    files_form = []
    for f in files_list:
        mime = _guess_mime(f["name"])
        files_form.append(("files", (f["name"], f["data"], mime)))

    data = {
        "date": date_str,
        "meta": json.dumps(meta, ensure_ascii=False),
        "summary": json.dumps(summary, ensure_ascii=False),
    }

    resp = requests.post(url, data=data, files=files_form, timeout=timeout)
    resp.request_url = url  # 便于显示
    return resp

def clear_all_news(base_url: str, clear_path: str, dry_run: bool = False, timeout=120):
    """
    调用 Next 的 /api/blob/clear 接口，删除 news/ 前缀 Blob 数据。
    注意：按你的要求，这里不带任何权限头；前端自行做验证保护。
    """
    base = (base_url or "").rstrip("/") + "/"
    path = (clear_path or "").lstrip("/")
    url = urljoin(base, path)
    payload = {"prefix": "news/", "dryRun": bool(dry_run)}
    return requests.post(url, json=payload, timeout=timeout)

# -------------------- UI --------------------
st.set_page_config(page_title="Billing Counter", layout="wide")
st.title("🧾 Billing Counter")

if "quote" not in st.session_state:
    st.session_state.quote = None

with st.sidebar:
    st.header("全局配置 / 源站")

    # 1) 选择源站
    source_label = st.selectbox("源站", list(SOURCES.keys()), index=0, key="src_label")

    # 2) 根据选择应用配置
    if source_label != "自定义":
        sel = SOURCES[source_label] or {}
        base_url      = sel.get("base_url", DEFAULT_BASE_URL)
        upload_path   = sel.get("upload_path", DEFAULT_UPLOAD_API)
        clear_api_path= sel.get("clear_path", DEFAULT_CLEAR_API)

        # 只显示为信息，避免误改；真正使用的是上面的变量
        st.caption("使用预设：")
        st.write(f"• Base URL：`{base_url}`")
        st.write(f"• 上传 API：`{upload_path}`")
        st.write(f"• 清空 API：`{clear_api_path}`")
    else:
        # 自定义时，才显示可编辑输入框
        base_url = st.text_input("源站地址（Base URL）", DEFAULT_BASE_URL, key="custom_base_url")
        upload_path = st.text_input("上传路径（API 路径）", DEFAULT_UPLOAD_API, key="custom_upload_path")
        clear_api_path = st.text_input("清空 API 路径", DEFAULT_CLEAR_API, key="custom_clear_path")

    auto_push = st.checkbox("计算后自动推送到源站", True)
    dry_run_clear = st.checkbox("清空新闻仅预演（不删除）", False)

    st.markdown("---")
    currency = st.selectbox("币种", ["CNY","USD","JPY","EUR","GBP"], index=0)
    tax_rate = st.number_input("税率", 0.0, 1.0, 0.00, 0.01, format="%.2f")
    round_to = st.number_input("金额小数位", 0, 4, 2, 1)

    st.markdown("---")
    st.caption("文字计价")
    text_per_unit = st.number_input("每单位字/词数量", 1, 10000, 1000, 1)
    text_unit_name = st.text_input("单位名称", "每千字")
    text_unit_price = st.number_input("单位单价", 0.0, 1e6, 50.0, 1.0)
    text_minimum_per_file = st.number_input("单文件最低价", 0.0, 1e6, 30.0, 1.0)
    text_cjk_sensitive = st.checkbox("中文按字数，其他按单词", True)

    st.markdown("---")
    st.caption("图片计价")
    image_base_price = st.number_input("图片基础价", 0.0, 1e6, 40.0, 1.0)
    colA, colB, colC = st.columns(3)
    with colA: tier1 = st.number_input("≤1MP 乘数", 0.0, 10.0, 1.0, 0.1)
    with colB: tier5 = st.number_input("≤5MP 乘数", 0.0, 10.0, 1.2, 0.1)
    with colC: tierN = st.number_input(">5MP 乘数", 0.0, 10.0, 1.5, 0.1)
    image_default_multiplier = st.number_input("未知分辨率乘数", 0.0, 10.0, 1.2, 0.1)

    st.markdown("---")
    st.caption("视频计价")
    video_base_price = st.number_input("视频基础费", 0.0, 1e6, 150.0, 1.0)
    video_per_minute = st.number_input("每分钟单价", 0.0, 1e6, 60.0, 1.0)
    video_min_minutes = st.number_input("最少分钟数", 1, 600, 1, 1)
    video_round_up = st.checkbox("秒数向上取整到分钟", True)

    st.markdown("---")
    rush_multiplier = st.number_input("加急系数", 0.0, 10.0, 0.0, 0.05)
    discount_rate = st.number_input("折扣比例", 0.0, 1.0, 0.0, 0.01, format="%.2f")

    cfg = PricingConfig.from_dict({
        "currency": currency,
        "tax_rate": tax_rate,
        "round_to": round_to,
        "text": {"per_unit": text_per_unit, "unit_name": text_unit_name, "unit_price": text_unit_price, "minimum_per_file": text_minimum_per_file, "cjk_sensitive": text_cjk_sensitive},
        "image": {"base_price": image_base_price, "tiers": [{"max_megapixels": 1.0, "multiplier": tier1}, {"max_megapixels": 5.0, "multiplier": tier5}, {"max_megapixels": None, "multiplier": tierN}], "default_multiplier": image_default_multiplier},
        "video": {"base_price": video_base_price, "per_minute": video_per_minute, "min_minutes": video_min_minutes, "round_up_seconds": video_round_up},
        "surcharges": {"rush_multiplier": rush_multiplier, "discount_rate": discount_rate},
    })

# ===== 右上角：清空所有新闻（Blob）按钮 =====
left_spacer, right_actions = st.columns([8, 2], vertical_alignment="center")
with right_actions:
    if st.button("🧨 清空所有新闻（Blob）", use_container_width=True):
        with st.spinner("正在清空 Blob（news/ 前缀）..."):
            try:
                resp = clear_all_news(base_url, clear_api_path, dry_run=dry_run_clear)
                if 200 <= resp.status_code < 300:
                    try:
                        data = resp.json()
                    except Exception:
                        data = {"raw": resp.text}
                    st.success("已执行清空操作" + ("（预演）" if dry_run_clear else ""))
                    st.json(data)
                else:
                    st.error(f"清空失败：HTTP {resp.status_code}")
                    st.code(resp.text)
            except Exception as e:
                st.error(f"清空异常：{e}")

tab_upload, tab_archive = st.tabs(["📤 上传与报价", "🗂️ 归档浏览"])

with tab_upload:
    st.subheader("上传素材（用于生成报价并推送）")
    upload_date = st.date_input("归档日期（Asia/Shanghai）", value=date.fromisoformat(current_today_str()))
    allow_exts = ["txt","md","csv","tsv","jpg","jpeg","png","webp","bmp","tiff","mp4","mov","mkv","avi","m4v"]
    files = st.file_uploader("选择文件（可多选）", accept_multiple_files=True, type=allow_exts, key="uploader")

    customer = st.text_input("客户名称", "客户")
    project  = st.text_input("项目/用途", "图片/文字/视频修改")

    if st.button("计算报价", type="primary", key="compute_btn"):
        if not files:
            st.warning("请先选择文件")
        else:
            file_recs = []
            for f in files:
                kind = classify_by_name(f.name)
                meta = {}
                raw = f.getvalue()
                if kind == "text":
                    units, meta_extra = count_text_units_from_bytes(raw, cfg.text_cjk_sensitive, cfg.text_per_unit)
                    meta = {"units": units, **meta_extra}
                elif kind == "image":
                    mp = image_megapixels_from_bytes(raw)
                    meta = {"megapixels": mp}
                elif kind == "video":
                    secs = video_seconds_from_bytes(raw, suffix=Path(f.name).suffix or ".mp4")
                    meta = {"seconds": secs}
                file_recs.append(
                    FileRecord(
                        name=f.name,
                        ext=Path(f.name).suffix.lower(),
                        kind=kind,
                        uploadDate=str(upload_date),
                        meta=meta
                    )
                )

            items = [make_line_item(fr, cfg) for fr in file_recs]
            df = pd.DataFrame([{
                "类别": it.kind,
                "文件名": it.name,
                "数量": it.qty,
                "单位": it.unit,
                "单价": fmt_money(it.unit_price, cfg.currency, cfg.round_to),
                "小计": fmt_money(it.subtotal, cfg.currency, cfg.round_to)
            } for it in items])
            st.dataframe(df, use_container_width=True)

            s = summarize(items, cfg)
            col1, col2, col3 = st.columns(3)
            col1.metric("小计", fmt_money(s["subtotal"], cfg.currency, cfg.round_to))
            col2.metric("税额", fmt_money(s["tax"], cfg.currency, cfg.round_to))
            col3.metric("合计", fmt_money(s["total"], cfg.currency, cfg.round_to))

            invoice_id = f"INV-{datetime.now(CHINA).strftime('%Y%m%d-%H%M%S')}"
            meta_info = {
                "invoice_id": invoice_id,
                "customer": customer,
                "project": project,
                "date": datetime.now(CHINA).strftime("%Y-%m-%d"),
                "source": {"label": source_label, "base_url": base_url, "upload_path": upload_path},
            }
            html_text = invoice_html(items, cfg, meta_info)

            import csv
            from io import StringIO
            csv_buf = StringIO()
            cw = csv.writer(csv_buf)
            cw.writerow(["类别","文件名","数量","单位","单价","小计"])
            for it in items:
                cw.writerow([it.kind, it.name, it.qty, it.unit, it.unit_price, it.subtotal])

            payload = {
                "currency": cfg.currency,
                "round_to": cfg.round_to,
                "items": [it.__dict__ for it in items],
                "summary": s,
                "meta": meta_info
            }
            json_text = json.dumps(payload, ensure_ascii=False, indent=2)

            st.session_state.quote = {
                "date": str(upload_date),
                "invoice_id": invoice_id,
                "html_text": html_text,
                "json_text": json_text,
                "csv_text": csv_buf.getvalue(),
                "files": [{"name": f.name, "data": f.getvalue()} for f in files],
                "meta": meta_info,
                "summary": s,
                "push": {"base_url": base_url, "upload_path": upload_path},
            }

            st.download_button("导出 HTML 报价单", data=html_text, file_name=f"{invoice_id}.html", mime="text/html")
            st.download_button("导出 JSON 明细", data=json_text, file_name=f"{invoice_id}.json", mime="application/json")
            st.download_button("导出 CSV 明细", data=csv_buf.getvalue(), file_name=f"{invoice_id}.csv", mime="text/csv")

            if auto_push:
                try:
                    resp = push_to_source(
                        base_url, upload_path,
                        st.session_state.quote["files"],
                        meta_info, s, date_str=str(upload_date)
                    )
                    if 200 <= resp.status_code < 300:
                        st.success(f"已推送到源站：{base_url}{upload_path}")
                        st.caption((resp.text or "")[:500] + ("..." if len(resp.text or "") > 500 else ""))
                    else:
                        st.error(f"推送失败：HTTP {resp.status_code}")
                        st.code(resp.text)
                except Exception as e:
                    st.error(f"推送异常：{e}")

    can_push = bool(st.session_state.quote)
    if st.button("立即推送到源站", disabled=not can_push, key="push_btn"):
        q = st.session_state.quote
        if not q:
            st.warning("请先计算报价")
        else:
            try:
                resp = push_to_source(
                    q["push"]["base_url"], q["push"]["upload_path"],
                    q["files"], q["meta"], q["summary"], date_str=q["date"]
                )
                if 200 <= resp.status_code < 300:
                    st.success(f"已推送到源站：{q['push']['base_url']}{q['push']['upload_path']}")
                    st.caption((resp.text or "")[:500] + ("..." if len(resp.text or "") > 500 else ""))
                else:
                    st.error(f"推送失败：HTTP {resp.status_code}")
                    st.code(resp.text)
            except Exception as e:
                st.error(f"推送异常：{e}")

    can_save = bool(st.session_state.quote)
    if st.button("保存到归档（含源文件与账单）", disabled=not can_save, key="save_btn"):
        q = st.session_state.quote
        if not q:
            st.warning("请先计算报价")
        else:
            day_dir = ARCHIVE_ROOT / q["date"]
            inv_dir = day_dir / q["invoice_id"]
            (inv_dir / "files").mkdir(parents=True, exist_ok=True)
            (inv_dir / "invoice.html").write_text(q["html_text"], encoding="utf-8")
            (inv_dir / "invoice.json").write_text(q["json_text"], encoding="utf-8")
            (inv_dir / "invoice.csv").write_text(q["csv_text"], encoding="utf-8")
            for f in q["files"]:
                (inv_dir / "files" / f["name"]).write_bytes(f["data"])
            st.success(f"已保存到：{inv_dir}")
            st.toast("归档完成", icon="✅")

with tab_archive:
    st.subheader("按日期浏览归档")
    dates = sorted([p.name for p in ARCHIVE_ROOT.iterdir() if p.is_dir()])
    if not dates:
        st.info("暂无归档")
    else:
        date_sel = st.selectbox("选择日期", dates, index=len(dates)-1)
        day_dir = ARCHIVE_ROOT / date_sel
        invoices = sorted([p.name for p in day_dir.iterdir() if p.is_dir()])
        if not invoices:
            st.info("该日期暂无账单")
        else:
            inv_sel = st.selectbox("选择账单编号", invoices, index=len(invoices)-1)
            inv_dir = day_dir / inv_sel
            st.write(f"目录：{inv_dir}")
            payload_path = inv_dir / "invoice.json"
            if payload_path.exists():
                payload = json.loads(payload_path.read_text(encoding="utf-8"))
                items = payload.get("items", [])
                df = pd.DataFrame([{
                    "类别": it["kind"], "文件名": it["name"], "数量": it["qty"], "单位": it["unit"],
                    "单价": fmt_money(it["unit_price"], payload["currency"], payload["round_to"]),
                    "小计": fmt_money(it["subtotal"], payload["currency"], payload["round_to"])
                } for it in items])
                st.dataframe(df, use_container_width=True)
                s = payload.get("summary", {})
                col1, col2, col3 = st.columns(3)
                col1.metric("小计", fmt_money(s.get("subtotal",0), payload["currency"], payload["round_to"]))
                col2.metric("税额", fmt_money(s.get("tax",0), payload["currency"], payload["round_to"]))
                col3.metric("合计", fmt_money(s.get("total",0), payload["currency"], payload["round_to"]))
            else:
                st.warning("缺少 invoice.json")
            colA, colB, colC = st.columns(3)
            for name, col in [("invoice.html", colA), ("invoice.json", colB), ("invoice.csv", colC)]:
                p = inv_dir / name
                if p.exists():
                    col.download_button(f"下载 {name}", data=p.read_bytes(), file_name=name)
            st.caption("源文件")
            files_dir = inv_dir / "files"
            if files_dir.exists():
                for f in sorted(files_dir.iterdir()):
                    st.write(f"- {f.name}")
