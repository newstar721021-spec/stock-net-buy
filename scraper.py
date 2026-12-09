import pandas as pd

MAX_DAYS = 500  # 保留最近 500 個交易日（左新右舊）


def update_rolling_sheet(ws, df_today: pd.DataFrame, target_date: str):
    """
    df_today 欄位格式: ['代號', '名稱', target_date]
    target_date 格式: 'YYYY/MM/DD'，例如 '2026/12/09'
    輸出欄序: ['代號', '名稱', 最新日期, ..., 最舊日期]
    """
    df_today = df_today.copy()
    df_today["代號"] = df_today["代號"].astype(str).str.strip()
    df_today["名稱"] = df_today["名稱"].astype(str).str.strip()

    existing_values = ws.get_all_values()

    if existing_values and len(existing_values) > 1:
        headers = existing_values[0]
        df_old = pd.DataFrame(existing_values[1:], columns=headers)
        df_old["代號"] = df_old["代號"].astype(str).str.strip()
        df_old["名稱"] = df_old["名稱"].astype(str).str.strip()

        # 若舊表已有同一天欄位，先移除以便用最新抓到的值覆蓋
        if target_date in df_old.columns:
            df_old = df_old.drop(columns=[target_date])

        # 合併股票清單（保留歷史曾出現的股票，並更新最新名稱）
        base_stocks = pd.concat(
            [df_today[["代號", "名稱"]], df_old[["代號", "名稱"]]],
            ignore_index=True,
        ).drop_duplicates(subset=["代號"], keep="first")

        old_date_cols = [c for c in df_old.columns if c not in ["代號", "名稱"]]
        merged = base_stocks.merge(
            df_old[["代號"] + old_date_cols], on="代號", how="left"
        )
        merged = merged.merge(
            df_today[["代號", target_date]], on="代號", how="left"
        )
    else:
        merged = df_today[["代號", "名稱", target_date]].copy()

    # 依代號由小到大排序，日期欄位則「由新到舊」排列（左新右舊）
    merged = merged.sort_values("代號").reset_index(drop=True)
    date_cols = sorted(
        [c for c in merged.columns if c not in ["代號", "名稱"]],
        reverse=True,
    )

    # 超過 500 個交易日，保留最左側最新的 500 欄（裁掉右邊最舊的）
    if len(date_cols) > MAX_DAYS:
        date_cols = date_cols[:MAX_DAYS]

    final_df = merged[["代號", "名稱"] + date_cols].fillna("NO_DATA")

    rows_to_write = [final_df.columns.tolist()] + final_df.values.tolist()
    ws.clear()
    ws.update(range_name="A1", values=rows_to_write, value_input_option="USER_ENTERED")
    print(
        f"更新完成（左新右舊）：最新 {target_date}，共 {len(final_df)} 檔，"
        f"累計 {len(date_cols)} 個交易日"
    )
