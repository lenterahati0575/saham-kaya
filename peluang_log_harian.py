"""Pencatatan harian forward test tab Peluang vs Kandidat lama -> worksheet LOG_PELUANG (Google Sheets).

Dijalankan GitHub Actions SETELAH bursa tutup (.github/workflows/peluang_log.yml, 17:30 WIB) supaya bar hari itu lengkap - beda dari auto_run.py
yang sore hari masih memakai bar yang belum selesai. TIDAK membuka posisi, TIDAK menyentuh jurnal POSISI. Idempoten: baris yang sama (tanggal sinyal,
sistem, kode, setup) tidak ditulis dua kali, jadi aman dijalankan ulang atau pada hari libur bursa.
"""
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

import gsheet_journal as gj
import peluang as pel
import peluang_gsheet as pg
from auto_run import DONCHIAN_LB_SWING, MIN_RR_SWING, MODE_PEMULIHAN_AKTIF, N_SCAN, RISK_PCT_PER_TRADE
from screener import (DEFAULT_PARAMS, FAKTOR_UKURAN_PEMULIHAN, build_screener_table, build_trade_candidates, fetch_ihsg_history,
                      get_price_history_with_report, load_ticker_universe, market_regime, market_regime_pemulihan)

WIB = ZoneInfo("Asia/Jakarta")


def log(msg: str):
    print(f"[{datetime.now(WIB).strftime('%Y-%m-%d %H:%M:%S')} WIB] {msg}", flush=True)


def main():
    if not gj.is_configured():
        log("Google Sheets belum terkonfigurasi (secrets tidak ditemukan). Berhenti.")
        sys.exit(1)
    universe = load_ticker_universe()
    tickers = universe["Kode"].tolist()[:N_SCAN]
    log(f"Mengambil data {len(tickers)} saham...")
    price_data, gagal = get_price_history_with_report(tickers)
    log(f"Berhasil {len(price_data)}/{len(tickers)} saham; gagal {len(gagal)}.")
    table = build_screener_table(price_data, universe, DEFAULT_PARAMS)
    if table.empty:
        log("Tabel screener kosong (gagal ambil data). Berhenti.")
        sys.exit(1)
    ihsg_hist = fetch_ihsg_history()
    regime = market_regime(ihsg_hist)
    # Kandidat lama persis seperti yang dibuka auto_run.py (top 10; kosong bila IHSG tidak Bullish kecuali Mode Pemulihan)
    cands = build_trade_candidates(table, price_data, DONCHIAN_LB_SWING, MIN_RR_SWING, top_n=10, require_bullish_regime=True,
                                   regime_status=regime["status"], total_equity=None, risk_pct=RISK_PCT_PER_TRADE)
    if MODE_PEMULIHAN_AKTIF and market_regime_pemulihan(ihsg_hist)["status"] == "PEMULIHAN":
        cands = build_trade_candidates(table, price_data, DONCHIAN_LB_SWING, MIN_RR_SWING, top_n=10, require_bullish_regime=False,
                                       regime_status=regime["status"], total_equity=None, risk_pct=RISK_PCT_PER_TRADE * FAKTOR_UKURAN_PEMULIHAN)
    ihsg_2y = fetch_ihsg_history(period="2y")
    sektor = dict(zip(universe["Kode"], universe["Sektor"]))
    log_gab = pel.susun_log_gabungan(price_data, ihsg_2y, cands, sektor)
    n_pel = int((log_gab["Sistem"] == pel.SISTEM_PELUANG).sum()); n_lama = int((log_gab["Sistem"] == pel.SISTEM_KANDIDAT).sum())
    log(f"Sinyal hari ini: Peluang {n_pel}, Kandidat lama {n_lama}.")
    baru = pg.catat_log_harian(log_gab, datetime.now(WIB).strftime("%Y-%m-%d %H:%M"))
    log(f"Ditulis ke worksheet {pg.SHEET_NAME}: {baru} baris baru ({len(log_gab) - baru} sudah ada).")


if __name__ == "__main__":
    main()
