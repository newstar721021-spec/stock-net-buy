import json
import os
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import requests
from bs4 import BeautifulSoup
from google.oauth2.service_account import Credentials

BASE_URL = "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco_{code}.djhtm"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fubon-ebrokerdj.fbs.com.tw/",
    "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
}


def get_worksheet(sheet_id: str, tab_name: str = "data"):
    raw_json = os.environ["GCP_SERVICE_ACCOUNT_JSON"]
    info = json.loads(raw_json)
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(info, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(sheet_id).worksheet(tab_name)


def parse_number(text: str) -> float | None:
    cleaned = re.sub(r"[,，\s]", "", text or "")
    if not cleaned or not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", cleaned):
        return None
    return float(cleaned)


def format_num(val: float) -> int | float:
    return int(val) if float(val).is_integer() else round(val, 2)


def extract_date_str(soup: BeautifulSoup) -> str:
    full_text = soup.get_text(" ", strip=True)
    m = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", full_text)
    if m:
        return f"{int(m.group(1)):04d}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"

    m_roc = re.search(r"\b(1\d{2})[/-](\d{1,2})[/-](\d{1,2})\b", full_text)
    if m_roc:
        return f"{int(m_roc.group(1)) + 1911:04d}/{int(m_roc.group(2)):02d}/{int(m_roc.group(3)):02d}"

    return datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d")


def fetch_debug(stock_code: str):
    url = BASE_URL.format(code=stock_code)
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "big5"

    soup = BeautifulSoup(resp.text, "html.parser")
    date_str = extract_date_str(soup)

    matched_rows = []
    buy_val = None
    sell_val = None

    for tr in soup.find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        row_text = " | ".join(cells)
        if "買超" in row_text or "賣超" in row_text or "合計" in row_text:
            matched_rows.append(row_text)
            if "合計買超" in row_text and buy_val is None:
                nums = [parse_number(c) for c in cells if parse_number(c) is not None]
                if nums:
                    buy_val = nums[-1]
            if "合計賣超" in row_text and sell_val is None:
                nums = [parse_number(c) for c in cells if parse_number(c) is not None]
                if nums:
                    sell_val = nums[-1]

    print(f"=== {stock_code} | date={date_str} | buy={buy_val} | sell={sell_val} ===")
    for r in matched_rows[-10:]:
        print("  ROW:", r)

    if buy_val is None or sell_val is None:
        return date_str, "", buy_val or "", sell_val or "", "未抓到合計買超/賣超"

    diff = format_num(buy_val - sell_val)
    return date_str, diff, format_num(buy_val), format_num(sell_val), "OK"


def main():
    sheet_id = os.environ["SHEET_ID"]
    ws = get_worksheet(sheet_id, "data")

    codes = ["1101"]
    rows = [["股票代號", "日期", "合計買賣超", "買超", "賣超", "狀態"]]

    for code in codes:
        try:
            date_str, diff, buy_val, sell_val, status = fetch_debug(code)
            rows.append([code, date_str, diff, buy_val, sell_val, status])
        except Exception as exc:
            rows.append([code, "", "", "", "", f"ERR: {exc}"])
        time.sleep(1.0)

    ws.clear()
    ws.update("A1", rows, value_input_option="USER_ENTERED")


if __name__ == "__main__":
    main()
