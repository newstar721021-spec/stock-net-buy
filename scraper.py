import json
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from zoneinfo import ZoneInfo

import gspread
import pandas as pd
import requests
from bs4 import BeautifulSoup
from google.oauth2.service_account import Credentials

OUT_FILE = "data/主力淨買超.csv"
SAVE_CSV = False

URL = "https://fubon-ebrokerdj.fbs.com.tw/z/zc/zco/zco_{code}.djhtm"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fubon-ebrokerdj.fbs.com.tw/",
}

INCLUDE_OTC = True
INCLUDE_INNOVATION = True
START_CODE = "1101"
WORKERS = 5
SLEEP_SEC = 0.2
TIMEOUT = 15
CUSTOM_FILE = "stocks.csv"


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


def load_custom_list():
    if not os.path.exists(CUSTOM_FILE):
        return []
    try:
        df = pd.read_csv(CUSTOM_FILE, dtype=str, encoding="utf-8-sig")
    except UnicodeDecodeError:
        df = pd.read_csv(CUSTOM_FILE, dtype=str, encoding="cp950")
    rows = []
    for _, r in df.iterrows():
        code = str(r.iloc[0]).strip()
        name = str(r.iloc[1]).strip() if df.shape[1] > 1 and pd.notna(r.iloc[1]) else ""
        if re.fullmatch(r"\d{4}", code) and code >= START_CODE:
            rows.append((code, name, "自訂"))
    return rows


def get_openapi_list():
    data = requests.get(
        "https://openapi.twse.com.tw/v1/opendata/t187ap03_L",
        headers=HEADERS,
        timeout=30,
    ).json()
    rows = []
    for d in data:
        code = str(d.get("公司代號", "")).strip()
        name = str(d.get("公司簡稱", "")).strip()
        if re.fullmatch(r"\d{4}", code) and code >= START_CODE:
            rows.append((code, name, "上市"))
    return rows


def get_isin_list(mode: int):
    url = f"https://isin.twse.com.tw/isin/C_public.jsp?strMode={mode}"
    r = requests.get(url, headers=HEADERS, timeout=30)
    soup = BeautifulSoup(r.content.decode("cp950", errors="ignore"), "html.parser")
    rows, markets, section = [], Counter(), ""
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if not tds:
            continue
        if len(tds) <= 1:
            section = tds[0].get_text(strip=True)
            continue
        if section != "股票":
            continue
        parts = re.split(r"\s+", tds[0].get_text(strip=True), maxsplit=1)
        code = parts[0]
        name = parts[1] if len(parts) > 1 else ""
        market_info = tds[3].get_text(" ", strip=True) if len(tds) > 3 else ""

        if not (re.fullmatch(r"\d{4}", code) and code >= START_CODE):
            continue

        is_innovation = "創新" in market_info
        if is_innovation and not INCLUDE_INNOVATION:
            continue

        board = "創新板" if is_innovation else ("上櫃" if mode == 4 else "上市")
        rows.append((code, name, board))
        if market_info:
            markets[market_info] += 1
    return rows, markets


def get_stock_list():
    merged: dict[str, tuple[str, str]] = {}

    for code, name, board in load_custom_list():
        merged[code] = (name, board)

    modes = [(2, "上市／創新板")] + ([(4, "上櫃")] if INCLUDE_OTC else [])
    for mode, label in modes:
        try:
            rows, markets = get_isin_list(mode)
            print(f"ISIN {label}清單：{len(rows)} 檔 {dict(markets)}", flush=True)
            for code, name, board in rows:
                prev_name, prev_board = merged.get(code, ("", ""))
                merged[code] = (name or prev_name, board or prev_board)
        except Exception as e:
            print(f"ISIN {label}清單取得失敗，略過（{e}）", flush=True)

    try:
        openapi = get_openapi_list()
        print(f"證交所開放資料：{len(openapi)} 檔", flush=True)
        for code, name, board in openapi:
            _, prev_board = merged.get(code, ("", board))
            merged[code] = (name, prev_board or board)
    except Exception as e:
        print(f"證交所開放資料取得失敗，略過（{e}）", flush=True)

    if not merged:
        raise SystemExit("所有股票清單來源都失敗，結束")

    result = [(code, info[0], info[1]) for code, info in sorted(merged.items(), key=lambda x: x[0])]
    board_counts = Counter(b for _, _, b in result)
    print(f"合計 {len(result)} 檔（板別統計：{dict(board_counts)}）", flush=True)
    return result


def fetch_one(code: str):
    """回傳 (資料日期, 淨買超整數)；抓不到回傳 (None, None)。"""
    result = (None, None)
    for attempt in range(3):
        try:
            r = requests.get(URL.format(code=code), headers=HEADERS, timeout=TIMEOUT)
            html = r.content.decode("cp950", errors="ignore")
            text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
            buy = re.search(r"合計買超張數\s*([\d,]+)", text)
            sell = re.search(r"合計賣超張數\s*([\d,]+)", text)
            day = re.search(r"最後更新日[：:]\s*(\d{4}/\d{2}/\d{2})", text)
            if buy and sell:
                net = int(buy.group(1).replace(",", "")) - int(sell.group(1).replace(",", ""))
                d_str = day.group(1) if day else datetime.now(ZoneInfo("Asia/Taipei")).strftime("%Y/%m/%d")
                result = (d_str, net)
            break
        except Exception:
            time.sleep(2 * (attempt + 1))
    time.sleep(SLEEP_SEC)
    return result


def main():
    stocks = get_stock_list()
    total = len(stocks)
    print(f"共 {total} 檔，同時抓 {WORKERS} 檔", flush=True)

    results: dict[str, tuple[str, int]] = {}
    dates = Counter()
    done = 0
    start = time.time()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(fetch_one, code): code for code, _, _ in stocks}
        for fut in as_completed(futures):
            code = futures[fut]
            d, net = fut.result()
            if d is not None and net is not None:
                dates[d] += 1
                results[code] = (d, net)
            done += 1
            if done % 100 == 0 or done == total:
                print(f"進度 {done}/{total}，已用 {int(time.time() - start)} 秒", flush=True)

    if not results:
        raise SystemExit("沒有抓到任何資料，結束（不寫入）")

    sheet_rows = [["股票代號", "名稱", "板別", "日期", "合計買賣超", "狀態"]]
    for code, name, board in stocks:
        if code in results:
            d, net = results[code]
            sheet_rows.append([code, name, board, d, net, "OK"])
        else:
            sheet_rows.append([code, name, board, "", "", "NO_DATA"])

    sheet_id = os.environ["SHEET_ID"]
    ws = get_worksheet(sheet_id, "data")
    ws.clear()
    ws.update("A1", sheet_rows, value_input_option="USER_ENTERED")
    print(f"已寫入 Google Sheet，共 {len(sheet_rows) - 1} 檔（日期分佈：{dict(dates)}）。", flush=True)

    if SAVE_CSV:
        os.makedirs("data", exist_ok=True)
        df_out = pd.DataFrame(sheet_rows[1:], columns=sheet_rows[0])
        df_out.to_csv(OUT_FILE, index=False, encoding="utf-8-sig")
        print(f"已同步存檔至 {OUT_FILE}", flush=True)


if __name__ == "__main__":
    main()
