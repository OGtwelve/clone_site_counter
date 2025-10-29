import os, io, json
from pathlib import Path
from datetime import datetime, date
from zoneinfo import ZoneInfo

import streamlit as st
import pandas as pd

from billing_core import PricingConfig, FileRecord, make_line_item, summarize, invoice_html, classify_by_name, count_text_units_from_bytes, image_megapixels_from_bytes, video_seconds_from_bytes

ARCHIVE_ROOT = Path(__file__).resolve().parent / "archive"
ARCHIVE_ROOT.mkdir(exist_ok=True, parents=True)

CHINA = ZoneInfo("Asia/Shanghai")

def current_today_str():
    now = datetime.now(CHINA)
    return now.strftime("%Y-%m-%d")

def fmt_money(n: float, currency: str, round_to: int):
    sym = {"CNY":"¥","USD":"$","JPY":"¥","EUR":"€","GBP":"£"}.get(currency, "")
    return f"{sym}{n:.{round_to}f}" if sym else f"{n:.{round_to}f} {currency}"

st.set_page_config(page_title="Billing Counter", layout="wide")
st.title("🧾 Billing Counter")

if "quote" not in st.session_state:
    st.session_state.quote = None

with st.sidebar:
    st.header("全局配置")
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

tab_upload, tab_archive = st.tabs(["📤 上传与报价", "🗂️ 归档浏览"])

with tab_upload:
    st.subheader("上传素材")
    customer = st.text_input("客户名称", "客户")
    project  = st.text_input("项目/用途", "图片/文字/视频修改")
    upload_date = st.date_input("归档日期（Asia/Shanghai）", value=date.fromisoformat(current_today_str()))
    files = st.file_uploader("选择文件（可多选）", accept_multiple_files=True, type=None, key="uploader")

    # 计算报价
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
                file_recs.append(FileRecord(name=f.name, ext=Path(f.name).suffix.lower(), kind=kind, uploadDate=str(upload_date), meta=meta))

            # 明细与汇总
            items = [make_line_item(fr, cfg) for fr in file_recs]
            df = pd.DataFrame([{
                "类别": it.kind, "文件名": it.name, "数量": it.qty, "单位": it.unit,
                "单价": fmt_money(it.unit_price, cfg.currency, cfg.round_to),
                "小计": fmt_money(it.subtotal, cfg.currency, cfg.round_to)
            } for it in items])
            st.dataframe(df, use_container_width=True)

            s = summarize(items, cfg)
            col1, col2, col3 = st.columns(3)
            col1.metric("小计", fmt_money(s["subtotal"], cfg.currency, cfg.round_to))
            col2.metric("税额", fmt_money(s["tax"], cfg.currency, cfg.round_to))
            col3.metric("合计", fmt_money(s["total"], cfg.currency, cfg.round_to))

            # 生成发票与可下载内容
            invoice_id = f"INV-{datetime.now(CHINA).strftime('%Y%m%d-%H%M%S')}"
            meta_info = {"invoice_id": invoice_id, "customer": customer, "project": project, "date": datetime.now(CHINA).strftime("%Y-%m-%d")}
            html_text = invoice_html(items, cfg, meta_info)

            import csv
            from io import StringIO
            csv_buf = StringIO()
            cw = csv.writer(csv_buf)
            cw.writerow(["类别","文件名","数量","单位","单价","小计"])
            for it in items:
                cw.writerow([it.kind, it.name, it.qty, it.unit, it.unit_price, it.subtotal])

            payload = {
                "currency": cfg.currency, "round_to": cfg.round_to,
                "items": [it.__dict__ for it in items],
                "summary": s, "meta": meta_info
            }
            json_text = json.dumps(payload, ensure_ascii=False, indent=2)

            # —— 关键：把所有内容缓存到 session_state，供“保存到归档”按钮使用 —— #
            st.session_state.quote = {
                "date": str(upload_date),
                "invoice_id": invoice_id,
                "html_text": html_text,
                "json_text": json_text,
                "csv_text": csv_buf.getvalue(),
                "files": [{"name": f.name, "data": f.getvalue()} for f in files],  # 保存字节
            }

            # 下载按钮（直接用缓存的文本）
            st.download_button("导出 HTML 报价单", data=html_text, file_name=f"{invoice_id}.html", mime="text/html")
            st.download_button("导出 JSON 明细", data=json_text, file_name=f"{invoice_id}.json", mime="application/json")
            st.download_button("导出 CSV 明细", data=csv_buf.getvalue(), file_name=f"{invoice_id}.csv", mime="text/csv")

    # —— 保存到归档：放在计算块外，点击后从缓存写磁盘 —— #
    can_save = bool(st.session_state.quote)
    if st.button("保存到归档（含源文件与账单）", disabled=not can_save, key="save_btn"):
        q = st.session_state.quote
        if not q:
            st.warning("请先计算报价")
        else:
            day_dir = ARCHIVE_ROOT / q["date"]
            inv_dir = day_dir / q["invoice_id"]
            (inv_dir / "files").mkdir(parents=True, exist_ok=True)
            # 写账单
            (inv_dir / "invoice.html").write_text(q["html_text"], encoding="utf-8")
            (inv_dir / "invoice.json").write_text(q["json_text"], encoding="utf-8")
            (inv_dir / "invoice.csv").write_text(q["csv_text"], encoding="utf-8")
            # 写文件
            for f in q["files"]:
                (inv_dir / "files" / f["name"]).write_bytes(f["data"])
            st.success(f"已保存到：{inv_dir}")
            st.toast("归档完成", icon="✅")


with tab_archive:
    st.subheader("按日期浏览归档")
    # left panel: date list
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
            # read invoice.json
            payload_path = inv_dir / "invoice.json"
            if payload_path.exists():
                payload = json.loads(payload_path.read_text(encoding="utf-8"))
                items = payload.get("items", [])
                df = pd.DataFrame([{
                    "类别": it["kind"], "文件名": it["name"], "数量": it["qty"], "单位": it["unit"], "单价": fmt_money(it["unit_price"], payload["currency"], payload["round_to"]), "小计": fmt_money(it["subtotal"], payload["currency"], payload["round_to"])
                } for it in items])
                st.dataframe(df, use_container_width=True)
                s = payload.get("summary", {})
                col1, col2, col3 = st.columns(3)
                col1.metric("小计", fmt_money(s.get("subtotal",0), payload["currency"], payload["round_to"]))
                col2.metric("税额", fmt_money(s.get("tax",0), payload["currency"], payload["round_to"]))
                col3.metric("合计", fmt_money(s.get("total",0), payload["currency"], payload["round_to"]))
            else:
                st.warning("缺少 invoice.json")
            # download stored artifacts
            colA, colB, colC = st.columns(3)
            for name, col in [("invoice.html", colA), ("invoice.json", colB), ("invoice.csv", colC)]:
                p = inv_dir / name
                if p.exists():
                    col.download_button(f"下载 {name}", data=p.read_bytes(), file_name=name)
            # list files
            st.caption("源文件")
            files_dir = inv_dir / "files"
            if files_dir.exists():
                for f in sorted(files_dir.iterdir()):
                    st.write(f"- {f.name}")
