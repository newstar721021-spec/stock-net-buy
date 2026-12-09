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
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def extract_date_str(soup: BeautifulSoup) -> str:
    full_text = soup.get_text(" ", strip=True)
    # 優先抓 YYYY/MM/DD 或 YYYY-MM-DD
    m = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", full_text)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y:04d}/{mo:02d}/{d:02d}"

    # 備援抓民國年如 115/12/08
    m_roc = re.search(r"\b(1\d{2})[/-](\d{1,2})[/-](\d{1,2})\b", full_text)
    if m_roc:
        y = int(m_roc.group(1)) + 1911
        mo, d = int(m_roc.group(2)), int(m_roc.group(3))
        return f"{y:04d}/{mo:02d}/{d:02d}"

    return datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d")


def fetch_net_buy_sell(stock_code: str) -> tuple[str, float, str]:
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
        row_joined = "".join(cells)

        if "合計買超" in row_joined:
            nums = [parse_number(c) for c in cells if parse_number(c) is not None]
            if nums:
                buy_total = nums[-1]

        if "合計賣超" in row_joined:
            nums = [parse_number(c) for c in cells if parse_number(c) is not None]
            if nums:
                sell_total = nums[-1]

    if buy_total is None or sell_total is None:
        raise ValueError("找不到合計買超或合計賣超數值（可能頁面結構不同或非有效代號）")

    net_diff = buy_total - sell_total
    if float(net_diff).is_integer():
        net_val: float | int = int(net_diff)
    else:
        net_val = round(net_diff, 2)

    return date_str, net_val, f"{int(buy_total) if buy_total.is_integer() else buy_total}-{int(sell_total) if sell_total.is_integer() else sell_total}"


def get_target_codes() -> list[str]:
    # 建議先用少量代號驗證抓取值是否與網頁一致；確認無誤後再擴充為完整代號清單
    codes = ["1101", "2330"]
    valid = [c.strip() for c in codes if c.strip().isdigit() and int(c.strip()) >= 1101]
    return sorted(valid, key=lambda x: int(x))


def main():
    sheet_id = os.environ["SHEET_ID"]
    ws = get_worksheet(sheet_id, "data")

    codes = get_target_codes()
    rows = [["股票代號", "日期", "合計買賣超", "買賣明細", "狀態"]]

    for code in codes:
        try:
            date_str, net_val, detail = fetch_net_buy_sell(code)
            rows.append([code, date_str, net_val, detail, "OK"])
        except Exception as exc:
            rows.append([code, "", "", "", f"ERR: {exc}"])
        time.sleep(1.0)

    ws.clear()
    ws.update("A1", rows, value_input_option="USER_ENTERED")
    print(f"已完成更新，共處理 {len(codes)} 檔。")


if __name__ == "__main__":
    main()
