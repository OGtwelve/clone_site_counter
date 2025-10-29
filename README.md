# Billing Counter Web（Python/Streamlit）

可视化的“按素材计价 + 按上传日期归档”的小工具，**纯 Python**（Streamlit），无需引入其他语言：

- 上传 txt/png/jpg/mp4… 自动计价（中文按字数、其他按单词；图片按百万像素分档；视频按分钟 + 基础费）
- 支持税率、加急系数、折扣、币种/小数位等
- 一键导出 **HTML 报价单 / CSV / JSON**
- **按上传日期**归档：`archive/YYYY-MM-DD/INV-.../`，含账单与原始文件
- 归档面板可浏览历史账单与下载

## 安装
```bash
python -m venv .venv && . .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## 运行
```bash
streamlit run app.py
```

## 说明
- 无 Pillow / moviepy 也能运行：只是图片分辨率/视频时长无法自动读取（视频以最少分钟计）
- 归档默认在项目根目录 `archive/`，可按需修改 `ARCHIVE_ROOT`