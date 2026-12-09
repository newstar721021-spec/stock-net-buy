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
        raise ValueError("找不到合計買超或合計賣超數值")

    net_diff = buy_total - sell_total
    net_val: int | float = int(net_diff) if float(net_diff).is_integer() else round(net_diff, 2)
    return date_str, net_val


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
