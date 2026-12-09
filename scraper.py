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
    m_upd = re.search(r"最後更新日[:：]?\s*(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", soup.get_text(" ", strip=True))
    if m_upd:
        return f"{int(m_upd.group(1)):04d}/{int(m_upd.group(2)):02d}/{int(m_upd.group(3)):02d}"

    full_text = soup.get_text(" ", strip=True)
    m = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", full_text)
    if m:
        return f"{int(m.group(1)):04d}/{int(m.group(2)):02d}/{int(m.group(3)):02d}"

    return datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d")


def fetch_net_buy_sell(stock_code: str) -> tuple[str, int | float]:
    url = BASE_URL.format(code=stock_code)
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "big5"

    soup = BeautifulSoup(resp.text, "html.parser")
    date_str = extract_date_str(soup)

    buy_total = None
    sell_total = None

    for tr in soup.find_all("tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all(["td", "th"])]
        if not cells:
            continue

        for idx, cell in enumerate(cells):
            if "合計買超張數" in cell and buy_total is None:
                for nxt in cells[idx + 1 :]:
                    num = parse_number(nxt)
                    if num is not None:
                        buy_total = num
                        break

            if "合計賣超張數" in cell and sell_total is None:
                for nxt in cells[idx + 1 :]:
                    num = parse_number(nxt)
                    if num is not None:
                        sell_total = num
                        break

    if buy_total is None or sell_total is None:
        raise ValueError("找不到合計買超張數或合計賣超張數")

    diff = buy_total - sell_total
    return date_str, format_num(diff)


def get_target_codes() -> list[str]:
    # 先用 1101 與 2330 驗證；確認數字正確後再擴充代號清單
    return ["1101", "2330"]


def main():
    sheet_id = os.environ["SHEET_ID"]
    ws = get_worksheet(sheet_id, "data")

    codes = get_target_codes()
    rows = [["股票代號", "日期", "合計買賣超", "狀態"]]

    for code in codes:
        try:
            date_str, net_val = fetch_net_buy_sell(code)
            rows.append([code, date_str, net_val, "OK"])
        except Exception as exc:
            rows.append([code, "", "", f"ERR: {exc}"])
        time.sleep(1.0)

    ws.clear()
    ws.update("A1", rows, value_input_option="USER_ENTERED")
    print(f"已完成更新，共處理 {len(codes)} 檔。")


if __name__ == "__main__":
    main()
