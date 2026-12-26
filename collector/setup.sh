#!/bin/sh
# 装一次就行：在这个文件夹里建独立的 Python 环境，装 Scrapy、Playwright 和一个浏览器。
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
.venv/bin/playwright install chromium
echo "装好了。试试：.venv/bin/python collect.py status"
