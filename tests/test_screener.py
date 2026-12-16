"""
Unit test untuk screener.py - TIDAK butuh koneksi internet/Yahoo Finance sama sekali.
Semua data harga di sini SINTETIS (dibuat manual dengan pandas), supaya logika skor bisa
diuji dengan angka yang presisi diketahui, dan supaya test ini bisa jalan otomatis di
GitHub Actions setiap kali ada perubahan kode (lihat .github/workflows/tests.yml).
"""

import numpy as np
import pandas as pd
import pytest

from screener import (DEFAULT_PARAMS, compute_metrics, market_regime, market_regime_kandidat, build_trade_candidates, level_sinyal,
                      ihsg_seasonality, build_screener_table,
                      compute_zigzag_pivots, detect_open_ihsg_gaps, ihsg_gap_fill_stats,
                      _hitung_hari_likuid,
                      build_v_shape_candidates, arb_limit_pct, lot_maks_arb, build_rebound_berkualitas, tambah_fundamental_arb,
                      keadaan_ihsg_crash, rencana_crash, build_crash_blue_chips, build_saham_tahan_banting,
                      status_pivot_low, tanggal_siklus, build_pantauan)


def _flat_ohlcv(n: int, price: float = 1000.0, volume: float = 2_000_000.0) -> pd.DataFrame:
    """DataFrame OHLCV datar (harga & volume konstan) sepanjang n hari - dipakai sebagai
    dasar histori sebelum baris terakhir diubah untuk menguji skenario tertentu."""
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.DataFrame({
        "Open": price, "High": price, "Low": price, "Close": price, "Volume": volume,
    }, index=idx)


def _uptrend_ohlcv(n: int, start_price: float = 1000.0, step: float = 2.0,
                    volume: float = 10_000_000.0) -> pd.DataFrame:
    """DataFrame OHLCV naik LINEAR sepanjang n hari - dipakai khusus utk uji "Gap Trend
    Aligned" (susunan MA20>MA50>MA200 butuh histori panjang & benar-benar uptrend,
    _flat_ohlcv tidak cukup krn harga datar bikin semua MA sama)."""
    idx = pd.date_range("2023-01-01", periods=n, freq="B")
    prices = [start_price + i * step for i in range(n)]
    return pd.DataFrame({
        "Open": prices, "High": prices, "Low": prices, "Close": prices, "Volume": volume,
    }, index=idx)


def _params(**overrides):
    p = dict(DEFAULT_PARAMS)
    p.update(overrides)
    return p


class TestGateLikuiditas:
    def test_saham_ilikuid_di_skip(self):
        # value traded = price * avg_volume20 harus DI BAWAH min_value_traded
        df = _flat_ohlcv(25, price=100, volume=1_000)  # value traded ~ Rp100rb/hari
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m is not None
        assert m["Score"] == -99
        assert m["Signal"] == "SKIP (ILIKUID)"
        assert m["Layak Likuiditas"] is False

    def test_saham_likuid_lolos_gate(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)  # value traded = Rp10 miliar/hari
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Layak Likuiditas"] is True
        assert m["Score"] != -99


class TestCrashVeto:
    def test_crash_veto_sekarang_hard_block_bukan_cuma_penalti(self):
        """Sebelum perbaikan: saham crash tajam TAPI breakout+volume tinggi bisa tetap lolos
        BUY karena bonus breakout(+3) dan volume(+3 atau +5) menutup penalti crash lama (-3).
        Setelah perbaikan: begitu crash_veto tersentuh, skor HARUS -50 (SKIP), titik - tidak
        peduli seberapa besar bonus breakout/volume lainnya."""
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        # Hari terakhir: harga jatuh -8% (lebih dari crash_veto -5%) TAPI volume meledak 5x
        # dan harga breakout di atas seluruh histori - kombinasi yang dulu bisa lolos BUY.
        df.iloc[-1, df.columns.get_loc("Close")] = 920.0  # -8% dari 1000
        df.iloc[-1, df.columns.get_loc("High")] = 2000.0  # breakout jauh di atas histori
        df.iloc[-1, df.columns.get_loc("Volume")] = 50_000_000  # 5x avg volume

        m = compute_metrics(df, _params(min_value_traded=3_000_000_000, crash_veto=-0.05))
        assert m["Score"] == -50, "Crash veto harus hard block, bukan cuma penalti -3 poin"
        assert m["Signal"] == "SKIP (CRASH VETO)"

    def test_penurunan_kecil_tidak_kena_veto(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Close")] = 985.0  # -1.5%, di atas ambang -5%
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000, crash_veto=-0.05))
        assert m["Score"] != -50
        assert m["Signal"] != "SKIP (CRASH VETO)"


class TestBreakoutDonchian:
    def test_donchian_tidak_menghitung_candle_hari_ini(self):
        """Donchian High/Low harus dihitung dari histori SEBELUM hari ini - kalau hari ini
        breakout, level Donchian High-nya tidak boleh ikut naik gara-gara harga hari ini."""
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Close")] = 1500.0
        df.iloc[-1, df.columns.get_loc("High")] = 1500.0
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000, donchian_lookback=20))
        assert m["Donchian High"] == 1000.0  # histori sebelum hari ini masih flat di 1000
        assert m["Status Breakout"] == "BREAKOUT"

    def test_strong_buy_saat_breakout_dan_volume_tinggi(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Close")] = 1080.0  # +8%
        df.iloc[-1, df.columns.get_loc("High")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Volume")] = 40_000_000  # 4x avg volume
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Signal"] == "STRONG BUY"
        assert m["Score"] >= DEFAULT_PARAMS["score_strong_buy"]

    def test_data_kurang_return_none(self):
        df = _flat_ohlcv(5)  # kurang dari lookback+2
        assert compute_metrics(df, _params()) is None


class TestOpenLowPattern:
    """Pola "Open=Low" (Shaven Bottom) - EKSPLORATIF, ditambahkan setelah user berbagi
    sistem trading praktisi ttg candle tanpa ekor bawah. TIDAK divalidasi backtest (butuh
    konfirmasi order book yg tidak ada di data historis) - cuma info tambahan di UI."""

    def test_low_sama_open_terdeteksi_shaven_bottom(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        # Breakout + volume tinggi + Low == Open (candle tanpa ekor bawah sama sekali)
        df.iloc[-1, df.columns.get_loc("Open")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1080.0
        df.iloc[-1, df.columns.get_loc("High")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Volume")] = 40_000_000
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Open=Low"] is True
        assert m["Status Breakout"] == "BREAKOUT"
        assert m["Setup A Breakout"] is True  # shaven bottom + breakout + volume tinggi

    def test_ada_ekor_bawah_tidak_terdeteksi(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        # Low JAUH di bawah Open (ekor bawah panjang) - bukan shaven bottom
        df.iloc[-1, df.columns.get_loc("Open")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1000.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1080.0
        df.iloc[-1, df.columns.get_loc("High")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Volume")] = 40_000_000
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Open=Low"] is False
        assert m["Setup A Breakout"] is False

    def test_shaven_bottom_tanpa_breakout_bukan_setup_a(self):
        # Low==Open (shaven bottom) TAPI harga TIDAK breakout (masih di dalam range histori
        # flat 1000) - "Open=Low" True tapi "Setup A Breakout" False (syarat breakout gagal).
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1000.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1000.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1000.0
        df.iloc[-1, df.columns.get_loc("High")] = 1000.0
        df.iloc[-1, df.columns.get_loc("Volume")] = 40_000_000
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Open=Low"] is True
        assert m["Status Breakout"] != "BREAKOUT"
        assert m["Setup A Breakout"] is False

    def test_shaven_bottom_breakout_tapi_volume_rendah_bukan_setup_a(self):
        # Low==Open + breakout, TAPI volume TIDAK di atas ambang 1.5x rata-rata - gagal
        # syarat "volume tinggi" di Setup A.
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1080.0
        df.iloc[-1, df.columns.get_loc("High")] = 1080.0
        df.iloc[-1, df.columns.get_loc("Volume")] = 10_000_000  # SAMA dgn rata-rata, bukan 1.5x
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Open=Low"] is True
        assert m["Status Breakout"] == "BREAKOUT"
        assert m["Setup A Breakout"] is False

    def test_open_low_trend_aligned_true_saat_susunan_ma_bullish_penuh(self):
        # SAMA persis konsep dgn "Gap Trend Aligned" (Harga>MA20>MA50>MA200, no lookahead).
        # Dibacktest (README > "Backtest Open=Low"): Setup B (tanpa breakout) + Trend
        # Aligned avg +0,30%/hari (vs -0,05% tanpa filter) - info tambahan, BUKAN filter
        # keras (magnitude masih di bawah fee 0,4%, beda dari Gap Up yg +2,82%).
        df = _uptrend_ohlcv(251, start_price=1000.0, step=2.0)
        prev_close = float(df["Close"].iloc[-2])
        df.iloc[-1, df.columns.get_loc("Open")] = prev_close
        df.iloc[-1, df.columns.get_loc("Low")] = prev_close  # Low == Open -> shaven bottom
        df.iloc[-1, df.columns.get_loc("Close")] = prev_close * 1.01
        df.iloc[-1, df.columns.get_loc("High")] = prev_close * 1.01
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Open=Low"] is True
        assert m["Open=Low Trend Aligned"] is True

    def test_open_low_trend_aligned_false_kalau_histori_flat(self):
        df = _flat_ohlcv(251, price=1000.0, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1000.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1000.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1010.0
        df.iloc[-1, df.columns.get_loc("High")] = 1010.0
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Open=Low"] is True
        assert m["Open=Low Trend Aligned"] is False


class TestGapUpDown:
    """classify_gap() - EKSPLORATIF, proxy dari data EOD (Open vs Prev Close), belum
    dibacktest. Ditambahkan atas permintaan user setelah berbagi materi trading gap
    up/down - beda dari sistem intraday (opening range/VWAP) yg butuh data real-time
    yang tidak tersedia gratis."""

    def test_gap_up_terdeteksi_dan_dikonfirmasi(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)  # prev close = 1000
        df.iloc[-1, df.columns.get_loc("Open")] = 1040.0   # +4% dari prev close -> Gap Up
        df.iloc[-1, df.columns.get_loc("Low")] = 1030.0
        df.iloc[-1, df.columns.get_loc("High")] = 1060.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1050.0  # Close >= Open -> konfirmasi
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP UP"
        assert round(m["Gap %"], 1) == 4.0
        assert m["Gap Konfirmasi"] is True

    def test_gap_down_terdeteksi_dan_dikonfirmasi_lanjut_turun(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 960.0    # -4% -> Gap Down
        df.iloc[-1, df.columns.get_loc("Low")] = 940.0
        df.iloc[-1, df.columns.get_loc("High")] = 965.0
        df.iloc[-1, df.columns.get_loc("Close")] = 950.0   # Close <= Open -> lanjut turun
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP DOWN"
        assert round(m["Gap %"], 1) == -4.0
        assert m["Gap Konfirmasi"] is True

    def test_gap_down_tidak_dikonfirmasi_artinya_arah_tidak_jelas(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 960.0
        df.iloc[-1, df.columns.get_loc("Low")] = 940.0
        df.iloc[-1, df.columns.get_loc("High")] = 985.0
        df.iloc[-1, df.columns.get_loc("Close")] = 980.0   # Close > Open -> gap mulai "dimakan"
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP DOWN"
        assert m["Gap Konfirmasi"] is False

    def test_gap_di_bawah_ambang_tidak_dianggap_gap(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1010.0   # +1%, di bawah ambang default 3%
        df.iloc[-1, df.columns.get_loc("Low")] = 1005.0
        df.iloc[-1, df.columns.get_loc("High")] = 1020.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1015.0
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "NONE"

    def test_gap_up_dgn_breakout_dan_volume_tinggi_terdeteksi_gap_breakout(self):
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1040.0    # gap up
        df.iloc[-1, df.columns.get_loc("Low")] = 1030.0
        df.iloc[-1, df.columns.get_loc("High")] = 1080.0    # > histori flat 1000 -> BREAKOUT
        df.iloc[-1, df.columns.get_loc("Close")] = 1070.0   # >= Open -> konfirmasi
        df.iloc[-1, df.columns.get_loc("Volume")] = 40_000_000  # 4x rata-rata -> volume tinggi
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP UP"
        assert m["Status Breakout"] == "BREAKOUT"
        assert m["Gap Breakout"] is True

    def test_ambang_gap_bisa_diatur_lewat_params(self):
        # gap_min_pct dinaikkan ke 6% - gap +4% seharusnya TIDAK lolos lagi.
        df = _flat_ohlcv(25, price=1000, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1040.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1030.0
        df.iloc[-1, df.columns.get_loc("High")] = 1060.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1050.0
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000, gap_min_pct=6.0))
        assert m["Gap Type"] == "NONE"

    def test_trend_aligned_true_saat_susunan_ma_bullish_penuh(self):
        # Susunan MA20>MA50>MA200 (uptrend panjang, 250 hari) + Gap Up + Konfirmasi.
        # Dibacktest (615 saham/5 tahun): kombinasi ini avg +2,82%/hari berikutnya,
        # konsisten split-half (+2,91%/+2,74%) - jauh di atas Gap Up+Konfirmasi tanpa
        # filter tren (+1,42%). Atas permintaan user: "diatas MA20 diatas MA50 dan MA200,
        # MA50 diatas MA200... MA20>MA50>MA200".
        df = _uptrend_ohlcv(251, start_price=1000.0, step=2.0)
        prev_close = float(df["Close"].iloc[-2])
        gap_open = prev_close * 1.04
        df.iloc[-1, df.columns.get_loc("Open")] = gap_open
        df.iloc[-1, df.columns.get_loc("Low")] = gap_open * 0.995
        df.iloc[-1, df.columns.get_loc("Close")] = gap_open * 1.01   # >= Open -> konfirmasi
        df.iloc[-1, df.columns.get_loc("High")] = gap_open * 1.02
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP UP"
        assert m["Gap Konfirmasi"] is True
        assert m["Gap Trend Aligned"] is True

    def test_trend_aligned_false_kalau_histori_flat_walau_gap_up_konfirmasi(self):
        # Histori PANJANG (250 hari, cukup utk MA200) tapi FLAT (bukan uptrend) - harga
        # kemarin TIDAK di atas MA20/50/200 (semua sama), jadi trend_aligned harus False
        # walau Gap Up-nya sendiri terdeteksi & confirmed.
        df = _flat_ohlcv(251, price=1000.0, volume=10_000_000)
        df.iloc[-1, df.columns.get_loc("Open")] = 1040.0
        df.iloc[-1, df.columns.get_loc("Low")] = 1030.0
        df.iloc[-1, df.columns.get_loc("Close")] = 1050.0
        df.iloc[-1, df.columns.get_loc("High")] = 1060.0
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP UP"
        assert m["Gap Konfirmasi"] is True
        assert m["Gap Trend Aligned"] is False

    def test_trend_aligned_selalu_false_untuk_gap_down_walau_uptrend(self):
        # Versi simetris (susunan bearish penuh) utk Gap Down DIUJI TAPI TIDAK terbukti
        # (README > "Backtest Gap Up/Down") - trend_aligned SELALU False utk Gap Down,
        # brapa pun susunan MA-nya, supaya tidak jadi filter ketat yang keliru di sisi itu.
        df = _uptrend_ohlcv(251, start_price=1000.0, step=2.0)
        prev_close = float(df["Close"].iloc[-2])
        gap_open = prev_close * 0.96  # -4% gap down
        df.iloc[-1, df.columns.get_loc("Open")] = gap_open
        df.iloc[-1, df.columns.get_loc("High")] = gap_open * 1.005
        df.iloc[-1, df.columns.get_loc("Close")] = gap_open * 0.99   # <= Open -> lanjut turun
        df.iloc[-1, df.columns.get_loc("Low")] = gap_open * 0.98
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP DOWN"
        assert m["Gap Trend Aligned"] is False

    def test_trend_aligned_false_kalau_histori_kurang_dari_200_hari(self):
        # Uptrend tapi histori cuma 25 hari (kurang dari 200) - ma200_prev None ->
        # trend_aligned harus False, bukan error.
        df = _uptrend_ohlcv(26, start_price=1000.0, step=2.0)
        prev_close = float(df["Close"].iloc[-2])
        gap_open = prev_close * 1.04
        df.iloc[-1, df.columns.get_loc("Open")] = gap_open
        df.iloc[-1, df.columns.get_loc("Low")] = gap_open * 0.995
        df.iloc[-1, df.columns.get_loc("Close")] = gap_open * 1.01
        df.iloc[-1, df.columns.get_loc("High")] = gap_open * 1.02
        m = compute_metrics(df, _params(min_value_traded=3_000_000_000))
        assert m["Gap Type"] == "GAP UP"
        assert m["Gap Trend Aligned"] is False


class TestMarketRegime:
    def test_bullish_saat_close_di_atas_ma(self):
        idx = pd.date_range("2024-01-01", periods=60, freq="B")
        prices = np.linspace(6000, 7200, 60)  # uptrend jelas
        df = pd.DataFrame({"Close": prices}, index=idx)
        r = market_regime(df, ma_period=50)
        assert r["status"] == "BULLISH"

    def test_bearish_saat_close_di_bawah_ma(self):
        idx = pd.date_range("2024-01-01", periods=60, freq="B")
        prices = np.linspace(7200, 6000, 60)  # downtrend jelas
        df = pd.DataFrame({"Close": prices}, index=idx)
        r = market_regime(df, ma_period=50)
        assert r["status"] == "BEARISH"

    def test_unknown_saat_data_kurang(self):
        df = pd.DataFrame({"Close": [7000, 7010, 7020]})
        r = market_regime(df, ma_period=50)
        assert r["status"] == "UNKNOWN"


class TestBuildTradeCandidates:
    def test_hanya_lolos_rr_minimum(self):
        table = pd.DataFrame([
            {"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 1000.0, "Value Traded (Rp)": 5e9},
            {"Kode": "BBB", "Signal": "BUY", "Score": 6, "Harga": 1000.0, "Value Traded (Rp)": 5e9},
        ])
        # AAA: RR tinggi (SL dekat, target jauh) -> lolos. BBB: RR rendah -> tidak lolos.
        price_data = {
            "AAA": _flat_ohlcv(25, price=1000).assign(
                **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 950)}
            ),
            "BBB": _flat_ohlcv(25, price=1000),
        }
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=2.0, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert isinstance(out, pd.DataFrame)
        # Tidak boleh ada baris dengan RR < 2.0
        if not out.empty:
            assert (out["RR"] >= 2.0).all()

    def test_regime_bearish_kosongkan_kandidat(self):
        # Entry=910 (dekat Donchian Low=900, jauh dari Donchian High=1000) -> RR tinggi
        # (risk kecil, reward besar). Entry == Donchian High selalu menghasilkan RR == 1.0
        # persis (Target = 2*High - Low, jadi Reward = High - Low = Risk kalau Entry = High) -
        # itu sebabnya entry TIDAK dibuat sama dengan harga flat 1000 seperti fixture lain.
        table = pd.DataFrame([
            {"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0, "Value Traded (Rp)": 5e9},
        ])
        price_data = {
            "AAA": _flat_ohlcv(25, price=1000).assign(
                **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)}
            ),
        }
        out_bearish = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False,
                                              require_bullish_regime=True, regime_status="BEARISH")
        assert out_bearish.empty

        out_bullish = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False,
                                              require_bullish_regime=True, regime_status="BULLISH")
        assert not out_bullish.empty

        out_default = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert not out_default.empty  # require_bullish_regime default False - perilaku lama tidak berubah

    def test_tanpa_total_equity_lot_tidak_diisi(self):
        # Entry=910, Donchian Low=900, Donchian High=1000 (sama seperti fixture regime test)
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0, "Value Traded (Rp)": 5e9}])
        price_data = {"AAA": _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert "Lot" not in out.columns  # perilaku lama: fallback ke default 10 lot di gsheet_journal.py

    def test_dengan_total_equity_lot_dihitung_dari_risiko(self):
        # risk = entry - sl = 910 - 900 = 10 (Rupiah/lembar). Modal 10jt, risiko 1% = Rp100rb.
        # lembar = 100_000 / 10 = 10_000 -> lot = 10_000 // 100 = 100.
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0, "Value Traded (Rp)": 5e9}])
        price_data = {"AAA": _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False,
                                      total_equity=10_000_000, risk_pct=1.0)
        assert "Lot" in out.columns
        assert out.iloc[0]["Lot"] == 100

    def test_risiko_terlalu_kecil_saham_dilewati_bukan_fallback_default(self):
        # Modal sangat kecil -> lot hasil hitung < 1 -> JANGAN fallback ke lot default (itu
        # melanggar batas risiko yang diminta), saham ini harus DIKELUARKAN dari hasil.
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0, "Value Traded (Rp)": 5e9}])
        price_data = {"AAA": _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False,
                                      total_equity=100.0, risk_pct=1.0)
        assert out.empty

    def _price_data_close_pos(self, today_high, today_low):
        # dh=1000 (High flat sepanjang histori), dl=900 (Low di-override 2-dari-akhir) -
        # SAMA seperti fixture RR test di atas. Baris TERAKHIR (hari ini) High/Low
        # dikontrol penuh - dipakai uji syarat "Close solid" (entry=950 dari table).
        df = _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})
        df = df.astype({"Open": float, "High": float, "Low": float, "Close": float})
        df.iloc[-1, df.columns.get_loc("High")] = today_high
        df.iloc[-1, df.columns.get_loc("Low")] = today_low
        return {"AAA": df}

    def test_close_solid_dekat_high_lolos(self):
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 950.0, "Value Traded (Rp)": 5e9}])
        pd_ = self._price_data_close_pos(today_high=960.0, today_low=900.0)  # close_pos=0.83
        out = build_trade_candidates(table, pd_, lookback=20, min_rr=0.1, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert not out.empty

    def test_close_solid_fade_dikeluarkan(self):
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 950.0, "Value Traded (Rp)": 5e9}])
        pd_ = self._price_data_close_pos(today_high=1000.0, today_low=900.0)  # close_pos=0.5, fade
        out = build_trade_candidates(table, pd_, lookback=20, min_rr=0.1, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert out.empty

    def test_close_solid_ara_high_eq_low_dianggap_solid(self):
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 950.0, "Value Traded (Rp)": 5e9}])
        pd_ = self._price_data_close_pos(today_high=950.0, today_low=950.0)  # High==Low
        out = build_trade_candidates(table, pd_, lookback=20, min_rr=0.1, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert not out.empty


class TestComputeZigzagPivots:
    """Fungsi murni, walk-forward-safe - dites dgn seri harga yg swing-nya dikontrol persis
    (naik >=5% dari titik awal -> arah 'up', turun >=5% dari peak -> pivot H, turun lagi ->
    extreme baru, naik >=5% dari situ -> pivot L) supaya index & tipe pivot bisa diverifikasi
    tepat, bukan cuma 'jalan tanpa error'."""

    def test_pivot_h_dan_l_terdeteksi_di_index_yang_benar(self):
        closes = ([1000] * 9 +
                  [1000, 1010, 1020, 1040, 1060, 1080, 1100,  # naik ke 1100 (idx 15) -> peak
                   1080, 1050, 1010, 990,                      # turun >=5% dari 1100 -> pivot H @ idx15
                   970, 950, 920, 900,                         # turun lagi, extreme baru 900 @ idx23
                   950])                                       # naik +5,56% dari 900 -> pivot L @ idx23
        s = pd.Series(closes)
        pivots = compute_zigzag_pivots(s, threshold_pct=5.0)
        assert pivots == [(15, 1100, "H"), (23, 900, "L")]

    def test_harga_flat_tidak_ada_pivot(self):
        s = pd.Series([1000] * 30)
        assert compute_zigzag_pivots(s, threshold_pct=5.0) == []

    def test_ambang_lebih_tinggi_menyaring_swing_kecil(self):
        # Swing cuma +/-6% - lolos threshold 5%, tersaring kalau threshold dinaikkan ke 10%.
        closes = [1000] * 5 + [1000, 1060, 1000, 940, 1000]
        s = pd.Series(closes)
        assert len(compute_zigzag_pivots(s, threshold_pct=5.0)) > 0
        assert compute_zigzag_pivots(s, threshold_pct=10.0) == []


class TestIhsgGap:
    """Fitur murni INFO/konteks psikologis (user: gap "bikin lebih tenang, lebih sabar"
    saat floating loss, minta juga breakdown fill-rate "bisa jadi acuan kedepannya") -
    BUKAN sinyal trading, README > "Analisis Gap IHSG (fill rate)"."""

    def _gap_naik_lalu_terisi(self):
        # 10 hari flat @1000, lompat naik (gap NAIK, level=1000 = High hari ke-9), flat
        # beberapa hari, lalu turun balik tembus 1000 -> gap terisi di hari ke-16 (index
        # 0-based), yaitu 6 hari setelah terbentuk (index 10).
        # Hari terakhir (idx16) SENGAJA overlap dgn High/Low hari sebelumnya (idx15) -
        # supaya turun balik ke 990 (mengisi gap lama di level 1000) TIDAK sekaligus
        # membentuk gap TURUN baru (yg akan terjadi kalau High hari itu < Low hari
        # sebelumnya - bukan yang mau diuji di sini).
        idx = pd.date_range("2024-01-01", periods=17, freq="B")
        data = {
            "Open":  [1000] * 10 + [1105, 1110, 1110, 1110, 1110, 1110, 1105],
            "High":  [1000] * 10 + [1120, 1120, 1120, 1120, 1120, 1120, 1115],
            "Low":   [1000] * 10 + [1100, 1105, 1105, 1105, 1105, 1105, 990],
            "Close": [1000] * 10 + [1110, 1110, 1110, 1110, 1110, 1110, 1000],
        }
        return pd.DataFrame(data, index=idx)

    def _gap_turun(self, n_hari_setelah=1):
        idx = pd.date_range("2024-01-01", periods=10 + n_hari_setelah, freq="B")
        data = {
            "Open":  [1000] * 10 + [895] * n_hari_setelah,
            "High":  [1000] * 10 + [905] * n_hari_setelah,
            "Low":   [1000] * 10 + [890] * n_hari_setelah,
            "Close": [1000] * 10 + [895] * n_hari_setelah,
        }
        return pd.DataFrame(data, index=idx)

    def test_gap_naik_terdeteksi_dgn_level_benar(self):
        df = self._gap_naik_lalu_terisi()
        gaps = detect_open_ihsg_gaps(df.iloc[:11])  # cuma s.d. hari gap terbentuk, blm terisi
        assert len(gaps) == 1
        assert gaps.iloc[0]["Tipe"] == "NAIK"
        assert gaps.iloc[0]["Level"] == 1000.0

    def test_gap_yang_sudah_terisi_tidak_muncul_di_open_gaps(self):
        df = self._gap_naik_lalu_terisi()  # penuh 17 hari, gap sudah terisi di hari terakhir
        assert detect_open_ihsg_gaps(df).empty

    def test_gap_yang_masih_terbuka_tetap_muncul(self):
        df = self._gap_naik_lalu_terisi()
        gaps = detect_open_ihsg_gaps(df.iloc[:14])  # sblm hari pengisian (index 16)
        assert len(gaps) == 1
        assert gaps.iloc[0]["Hari Sejak Terbentuk"] == 3

    def test_gap_turun_terdeteksi(self):
        df = self._gap_turun()
        gaps = detect_open_ihsg_gaps(df)
        assert len(gaps) == 1
        assert gaps.iloc[0]["Tipe"] == "TURUN"
        assert gaps.iloc[0]["Level"] == 1000.0

    def test_tanpa_gap_hasil_kosong(self):
        assert detect_open_ihsg_gaps(_flat_ohlcv(20)).empty

    def test_fill_stats_median_hari_dan_horizon_benar(self):
        df = self._gap_naik_lalu_terisi()
        stats = ihsg_gap_fill_stats(df)
        assert stats["NAIK"]["n"] == 1
        assert stats["NAIK"]["median_hari"] == 6.0  # terbentuk idx10, terisi idx16
        assert stats["NAIK"]["~1 tahun"] == 100.0
        assert stats["NAIK"]["~1 bulan"] == 100.0  # terisi 6 hari, <= horizon 20 hari (~1bln)
        assert stats["TURUN"]["n"] == 0
        assert stats["Gabungan"]["n"] == 1

    def test_fill_stats_gap_yang_belum_terisi_tidak_dihitung_terisi(self):
        df = self._gap_naik_lalu_terisi().iloc[:14]  # gap msh terbuka
        stats = ihsg_gap_fill_stats(df)
        assert stats["NAIK"]["n"] == 1
        assert stats["NAIK"]["Selamanya (s.d. data terakhir)"] == 0.0

    def test_fill_stats_data_kosong_tidak_error(self):
        stats = ihsg_gap_fill_stats(pd.DataFrame())
        assert stats["Gabungan"]["n"] == 0
        assert stats["Gabungan"]["median_hari"] is None


class TestHitungHariLikuid:
    """Info konsistensi likuiditas (2026-09-12, user khawatir saham yang "cuma meledak
    sewaktu-waktu" susah dijual lagi) - berapa dari 20 hari TERAKHIR yang Value Traded
    HARIANNYA SENDIRI (bukan rata-rata 20 hari, itu gate likuiditas UTAMA yg terpisah)
    sudah >= ambang. Diuji sbg FILTER dulu - hasil MENYESATKAN (README > "Info
    Konsistensi Likuiditas"), jadi ditampilkan sbg INFO saja, bukan aturan keras."""

    def _df_likuid(self, closes, volumes):
        idx = pd.date_range("2024-01-01", periods=len(closes), freq="B")
        return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes,
                              "Volume": volumes}, index=idx)

    def test_semua_hari_likuid(self):
        # 20 hari, Value Traded harian = 1000 x 5_000_000 = Rp5 M (>= ambang 3 M) semua.
        df = self._df_likuid([1000.0] * 20, [5_000_000.0] * 20)
        assert _hitung_hari_likuid(df, 3_000_000_000) == 20

    def test_sebagian_hari_likuid(self):
        # 12 hari Value Traded Rp5 M (lolos), 8 hari Rp1 M (tidak lolos ambang 3 M).
        closes = [1000.0] * 20
        volumes = [5_000_000.0] * 12 + [1_000_000.0] * 8
        df = self._df_likuid(closes, volumes)
        assert _hitung_hari_likuid(df, 3_000_000_000) == 12

    def test_cuma_hitung_20_hari_terakhir(self):
        # 30 hari histori, 10 hari PALING AWAL sengaja Value Traded rendah (tidak boleh
        # ikut terhitung krn di luar window 20 hari terakhir).
        closes = [1000.0] * 30
        volumes = [500_000.0] * 10 + [5_000_000.0] * 20  # 10 hari awal rendah, 20 terakhir tinggi
        df = self._df_likuid(closes, volumes)
        assert _hitung_hari_likuid(df, 3_000_000_000) == 20  # semua 20 hari TERAKHIR lolos

    def test_min_value_traded_nonpositif_return_none(self):
        df = self._df_likuid([1000.0] * 20, [5_000_000.0] * 20)
        assert _hitung_hari_likuid(df, 0) is None
        assert _hitung_hari_likuid(df, -1) is None

    def test_df_none_return_none(self):
        assert _hitung_hari_likuid(None, 3_000_000_000) is None


class TestBuildVShapeCandidates:
    """V-Shape Recovery (deep value, horizon s.d. 1 tahun) - user: "saya juga akan
    mencari saham yang kecenderungan setelah turun dalam dia akan kembali bullish...
    cocok untuk investasi jangka pendek dibawah 1 tahun". DIUJI (336 saham/3 tahun,
    walk-forward): N=697, avg +62,16%/trade, PF 9,63 - lebih baik dari kontrol acak
    (avg +48,48%, PF 6,47) tapi cuma 43% pulih penuh dlm 1 tahun. README > "Ide V-Shape
    Recovery (Deep Value)"."""

    def _df_vshape(self, harga_hari_ini=1300.0, low_hari_ini=1300.0, volume=5_000_000.0,
                    harga_stabil=1300.0):
        # 252 hari puncak @2000, lalu 10 hari "stabil" @harga_stabil, lalu 1 hari ini.
        n_puncak = 252
        closes = [2000.0] * n_puncak + [harga_stabil] * 10 + [harga_hari_ini]
        highs = list(closes)
        lows = list(closes)
        lows[-1] = low_hari_ini
        idx = pd.date_range("2020-01-01", periods=len(closes), freq="B")
        return pd.DataFrame({"Open": closes, "High": highs, "Low": lows, "Close": closes,
                              "Volume": volume}, index=idx)

    def test_turun_dalam_dan_stabil_muncul(self):
        df = self._df_vshape()  # turun (2000->1300)=35%, low hari ini == 10 hari stabil
        out = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10)
        assert list(out["Kode"]) == ["AAA"]
        assert out.iloc[0]["Turun dari Puncak %"] == 35.0
        assert out.iloc[0]["Target Pemulihan (Puncak 252h)"] == 2000.0

    def test_turun_tidak_cukup_dalam_dikeluarkan(self):
        # Turun cuma (2000-1900)/2000=5% - di bawah ambang 30%.
        df = self._df_vshape(harga_hari_ini=1900.0, low_hari_ini=1900.0, harga_stabil=1900.0)
        out = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10)
        assert out.empty

    def test_belum_stabil_masih_bikin_low_baru_dikeluarkan(self):
        # Low hari ini (1200) LEBIH RENDAH dari low 10 hari stabil (1300) - msh terjun,
        # belum "dasar" - harus DIKELUARKAN meski turunnya sudah cukup dalam.
        df = self._df_vshape(harga_hari_ini=1300.0, low_hari_ini=1200.0, harga_stabil=1300.0)
        out = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10)
        assert out.empty

    def test_likuiditas_gate_menyaring(self):
        df = self._df_vshape(volume=100_000.0)  # 1300*100rb=Rp130jt, di bawah gate 3M
        out = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10,
                                        min_value_traded=3_000_000_000)
        assert out.empty
        out_off = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10,
                                            min_value_traded=0)
        assert not out_off.empty

    def test_histori_kurang_dikeluarkan_tanpa_crash(self):
        # Di bawah minimum BARU (60+stabilize_days+1=71, lihat catatan bug "1y fetch" di
        # screener.py) - harus tetap dikeluarkan dgn aman, bukan crash.
        df = self._df_vshape().iloc[:50]
        out = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10)
        assert out.empty

    def test_histori_kurang_dari_252_tapi_cukup_tetap_terdeteksi(self):
        # BUG NYATA 2026-09-12 (laporan user: "sudah coba ganti angka tetapi tidak ada
        # yang tertangkap"): price_data live di-fetch period="1y" (~244-249 baris, BUKAN
        # 252+), dulu guard `len(df) < 252+stabilize_days+1` membuang SEMUA saham tanpa
        # peduli parameter apapun. Fixture ini mensimulasikan histori 245 baris (realistis
        # spt fetch "1y" di live) dgn pola turun dalam + stabil yang GENUINE - harus tetap
        # TERDETEKSI (bukan lagi selalu kosong) setelah guard diturunkan.
        n_puncak = 234
        closes = [2000.0] * n_puncak + [1300.0] * 11  # turun (2000->1300)=35%; 10 hari stabil + hari ini
        idx = pd.date_range("2020-01-01", periods=len(closes), freq="B")
        df = pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes,
                            "Volume": 5_000_000.0}, index=idx)
        assert len(df) == 245  # sama persis dgn panjang realistis fetch "1y" live
        out = build_v_shape_candidates({"AAA": df}, decline_threshold=30.0, stabilize_days=10)
        assert list(out["Kode"]) == ["AAA"]


class TestArbDanReboundBerkualitas:
    """Rebound Berkualitas (2026-10-20) - jadwal ARB dari berita (bukan primer BEI), lot maks
    berbasis ARB, & gerbang kualitas fundamental. Semua data SINTETIS."""
    from datetime import date as _d

    def test_arb_masa_transisi_15_persen_di_atas_rp10(self):
        assert arb_limit_pct(150.0, self._d(2026, 10, 20)) == 15.0
        assert arb_limit_pct(3000.0, self._d(2026, 12, 31)) == 15.0

    def test_arb_mulai_2027_bertingkat_harga(self):
        d = self._d(2027, 1, 1)
        assert arb_limit_pct(150.0, d) == 35.0      # Rp11-200
        assert arb_limit_pct(200.0, d) == 35.0      # batas atas inklusif
        assert arb_limit_pct(201.0, d) == 25.0      # >200 - 5000
        assert arb_limit_pct(5000.0, d) == 25.0
        assert arb_limit_pct(5001.0, d) == 20.0     # >5000

    def test_arb_harga_sangat_rendah_nominal_rp1(self):
        assert arb_limit_pct(5.0, self._d(2026, 10, 20)) == 20.0   # Rp1 / Rp5
        assert arb_limit_pct(0, self._d(2026, 10, 20)) is None

    def test_lot_maks_arb(self):
        # modal 100jt, risiko 2% = 2jt; ARB 35% -> nilai posisi maks 5,714jt; harga 100 -> Rp10rb/lot -> 571 lot
        assert lot_maks_arb(100_000_000, 100.0, 35.0, 2.0) == 571
        assert lot_maks_arb(None, 100.0, 35.0, 2.0) is None

    def _cands(self, harga=1000.0, kode="AAA"):
        return pd.DataFrame([{"Kode": kode, "Harga": harga, "Turun dari Puncak %": 45.0, "Potensi Return %": 80.0}])

    def _fund(self, kode="AAA", **kw):
        base = {"Kode": kode, "Ada Data Fundamental": True, "ROE %": 15.0, "Debt/Equity": 0.5,
                "Current Ratio": 1.8, "EPS": 50.0, "Margin Laba %": 8.0, "Free Cash Flow": 1e9}
        base.update(kw)
        return pd.DataFrame([base])

    def test_kualitas_lolos_semua(self):
        out = build_rebound_berkualitas(self._cands(), self._fund(), tanggal=self._d(2026, 10, 20))
        assert bool(out.iloc[0]["Lolos Kualitas"]) and out.iloc[0]["Tes Kualitas"] == "4/4"

    def test_rugi_gagal_gerbang_laba(self):
        out = build_rebound_berkualitas(self._cands(), self._fund(EPS=-5.0), tanggal=self._d(2026, 10, 20))
        assert not bool(out.iloc[0]["Lolos Kualitas"]) and "Laba" in out.iloc[0]["Gagal di"]

    def test_utang_berat_gagal_der(self):
        out = build_rebound_berkualitas(self._cands(), self._fund(**{"Debt/Equity": 3.0}), tanggal=self._d(2026, 10, 20))
        assert not bool(out.iloc[0]["Lolos Kualitas"]) and "DER" in out.iloc[0]["Gagal di"]

    def test_bank_tidak_dicek_der_dan_current_ratio(self):
        f = self._fund(**{"Debt/Equity": 9.0, "Current Ratio": 0.2})
        out = build_rebound_berkualitas(self._cands(), f, sektor_map={"AAA": "Financials"}, tanggal=self._d(2026, 10, 20))
        assert bool(out.iloc[0]["Lolos Kualitas"]) and out.iloc[0]["Tes Kualitas"] == "2/2"

    def test_data_fundamental_kosong_bukan_dianggap_lolos(self):
        kosong = pd.DataFrame([{"Kode": "AAA", "Ada Data Fundamental": False}])
        out = build_rebound_berkualitas(self._cands(), kosong, tanggal=self._d(2026, 10, 20))
        assert not bool(out.iloc[0]["Lolos Kualitas"]) and out.iloc[0]["Tes Kualitas"] == "tanpa data"

    def test_min_harga_membuang_saham_murah_dan_kolom_arb_2027(self):
        c = pd.concat([self._cands(150.0, "AAA"), self._cands(1000.0, "BBB")], ignore_index=True)
        f = pd.concat([self._fund("AAA"), self._fund("BBB")], ignore_index=True)
        out = build_rebound_berkualitas(c, f, min_harga=200.0, modal=100_000_000, tanggal=self._d(2026, 10, 20))
        assert list(out["Kode"]) == ["BBB"]
        assert out.iloc[0]["ARB 1 Jan 2027 %"] == 25.0 and out.iloc[0]["ARB Sekarang %"] == 15.0
        assert out.iloc[0]["Lot Maks (ARB 2027)"] == 80   # 100jt*2%/25% = 8jt / Rp100rb per lot

    def test_cands_kosong_return_kosong(self):
        assert build_rebound_berkualitas(pd.DataFrame(), pd.DataFrame()).empty


class TestTambahFundamentalArb:
    """Overlay fundamental+ARB ke daftar kandidat teknikal manapun (2026-10-20)."""
    from datetime import date as _d

    def _cands(self):
        return pd.DataFrame([{"Saham": "AAA", "Entry": 1000.0, "RR": 2.0}, {"Saham": "BBB", "Entry": 150.0, "RR": 3.0},
                             {"Saham": "CCC", "Entry": 5000.0, "RR": 1.6}])

    def _fund(self):
        base = {"Ada Data Fundamental": True, "ROE %": 15.0, "Debt/Equity": 0.5, "Current Ratio": 1.8,
                "EPS": 50.0, "Margin Laba %": 8.0, "Free Cash Flow": 1e9}
        return pd.DataFrame([{"Kode": "AAA", **base}, {"Kode": "BBB", **{**base, "EPS": -1.0}},
                             {"Kode": "CCC", "Ada Data Fundamental": False}])

    def test_urutan_dan_kolom_asli_terjaga_dan_label_benar(self):
        out = tambah_fundamental_arb(self._cands(), self._fund(), tanggal=self._d(2027, 1, 5))
        assert list(out["Saham"]) == ["AAA", "BBB", "CCC"]          # urutan asli tidak berubah
        assert list(out["RR"]) == [2.0, 3.0, 1.6]                   # kolom asli utuh
        assert list(out["Kualitas Fundamental"]) == ["✅ Lolos", "❌ Gagal", "❔ Tanpa data"]
        assert "Lolos Kualitas" not in out.columns

    def test_kolom_arb_2027_dan_lot_maks(self):
        out = tambah_fundamental_arb(self._cands(), self._fund(), modal=100_000_000, risiko_arb_pct=2.0,
                                      tanggal=self._d(2026, 10, 20))
        r = out.set_index("Saham")
        assert r.loc["BBB", "ARB 1 Jan 2027 %"] == 35.0 and r.loc["BBB", "ARB Sekarang %"] == 15.0
        assert r.loc["AAA", "Lot Maks (ARB 2027)"] == 80            # 8jt / Rp100rb per lot

    def test_kolom_kode_harga_bisa_diganti_dan_kosong_aman(self):
        c = self._cands().rename(columns={"Saham": "Kode", "Entry": "Harga"})
        out = tambah_fundamental_arb(c, self._fund(), kode_col="Kode", harga_col="Harga")
        assert len(out) == 3
        assert tambah_fundamental_arb(pd.DataFrame(), self._fund()).empty


class TestCrashPlaybook:
    """Crash Playbook (2026-10-21): klasifikasi keadaan IHSG, rencana beli bertahap, daftar pantau blue chip."""

    def _ihsg(self, closes):
        idx = pd.date_range("2026-01-01", periods=len(closes), freq="B")
        return pd.DataFrame({"Close": closes}, index=idx)

    def test_hari_panik_terdeteksi(self):
        k = keadaan_ihsg_crash(self._ihsg([6000.0] * 80 + [5400.0]))
        assert k["status"] == "PANIK" and k["panic_ret"] == -10.0 and k["panic_close"] == 5400.0
        assert k["hari_sejak_panik"] == 0

    def test_turun_bertahap_bukan_panik(self):
        turun = list(np.linspace(6000.0, 5200.0, 16))   # ~-13% pelan2, tdk ada hari <= -7%
        k = keadaan_ihsg_crash(self._ihsg([6000.0] * 70 + turun))
        assert k["status"] == "TURUN BERTAHAP" and k["dd20"] <= -12

    def test_normal_dan_bearish_biasa_dan_unknown(self):
        assert keadaan_ihsg_crash(self._ihsg([6000.0] * 80 + [6100.0]))["status"] == "NORMAL"
        assert keadaan_ihsg_crash(self._ihsg([6000.0] * 80 + [5900.0]))["status"] == "BEARISH BIASA"
        assert keadaan_ihsg_crash(self._ihsg([6000.0] * 10))["status"] == "UNKNOWN"

    def test_rencana_bertahap_tahap2_belum_dan_sudah_terpicu(self):
        k = keadaan_ihsg_crash(self._ihsg([6000.0] * 70 + [5400.0, 5200.0, 5500.0]))
        r = rencana_crash(100_000_000, 20.0, k)
        assert r["aktif"] and r["dana_crash"] == 20_000_000
        assert r["tahap1_nominal"] == 10_000_000 and r["tahap2_nominal"] == 10_000_000
        assert round(r["tahap2_level_ihsg"]) == 5130 and r["tahap2_terpicu"] is False  # low 5200 > 5130
        assert r["rugi_terburuk_rp"] == 3_000_000 and round(r["rugi_terburuk_pct_modal"], 1) == 3.0
        k2 = keadaan_ihsg_crash(self._ihsg([6000.0] * 70 + [5400.0, 5100.0, 5500.0]))
        assert rencana_crash(100_000_000, 20.0, k2)["tahap2_terpicu"] is True

    def test_rencana_tidak_aktif_kalau_bukan_panik(self):
        k = keadaan_ihsg_crash(self._ihsg([6000.0] * 80 + [5900.0]))
        r = rencana_crash(100_000_000, 20.0, k)
        assert r["aktif"] is False and "PANIK" in r["alasan"]

    def test_blue_chip_filter_likuiditas_dan_penurunan(self):
        def df(close_akhir, vol):
            idx = pd.date_range("2026-09-01", periods=30, freq="B")
            c = [1000.0] * 29 + [close_akhir]
            return pd.DataFrame({"Open": c, "High": [1000.0] * 30, "Low": c, "Close": c, "Volume": vol}, index=idx)
        out = build_crash_blue_chips({"BIG": df(880.0, 5e7), "KECIL": df(880.0, 1e6), "TURUNKECIL": df(970.0, 5e7)})
        assert list(out["Kode"]) == ["BIG"] and out.iloc[0]["Turun dari Puncak 20h %"] == 12.0


class TestSahamTahanBanting:
    """Saham tahan banting (2026-10-21): skor = rata2 return pd hari IHSG turun; hari tanpa transaksi dibuang."""

    N = 130

    def _ihsg(self):
        idx = pd.date_range("2026-03-01", periods=self.N, freq="B")
        ret = np.where(np.arange(self.N) % 5 == 4, -0.02, 0.002)   # tiap hari ke-5 IHSG -2%
        return pd.DataFrame({"Close": 6000.0 * np.cumprod(1 + ret)}, index=idx), ret

    def _stock(self, idx, ret, volume=5e7):
        c = 1000.0 * np.cumprod(1 + ret)
        return pd.DataFrame({"Close": c, "High": c, "Low": c, "Volume": volume}, index=idx)

    def test_urutan_skor_dan_saham_sepi_dikeluarkan(self):
        ih, ret = self._ihsg()
        idx = ih.index
        a = self._stock(idx, np.where(ret < 0, 0.005, 0.001))   # naik tipis saat IHSG turun
        b = self._stock(idx, ret * 1.5)                          # beta tinggi, anjlok saat IHSG turun
        sepi = self._stock(idx, np.zeros(self.N), volume=0.0)    # datar & tanpa transaksi
        out = build_saham_tahan_banting({"A": a, "B": b, "SEPI": sepi}, ih, window=120)
        assert list(out["Kode"]) == ["A", "B"]                   # SEPI tidak muncul walau 'tahan' palsu
        assert out.iloc[0]["Return Rata2 Hari IHSG Turun %"] > 0 > out.iloc[1]["Return Rata2 Hari IHSG Turun %"]
        assert out.iloc[0]["Hari Naik Saat IHSG Turun %"] == 100.0

    def test_hari_ihsg_turun_kurang_return_kosong(self):
        idx = pd.date_range("2026-03-01", periods=self.N, freq="B")
        ih = pd.DataFrame({"Close": 6000.0 * np.cumprod(np.full(self.N, 1.002))}, index=idx)   # tdk pernah turun
        assert build_saham_tahan_banting({"A": self._stock(idx, np.full(self.N, 0.001))}, ih).empty


class TestGarisSiklus:
    """Helper grafik garis siklus (2026-11-16): status konfirmasi pivot low + tanggal siklus hari kalender."""
    from datetime import date as _d

    def test_tanggal_siklus_contoh_user_18_dan_22_nov_2026(self):
        out = tanggal_siklus(self._d(2026, 10, 19), ("Fibonacci", "Gann"), horizon_hari=40, hari_ini=self._d(2026, 11, 16))
        by = {(x["Jenis"], x["Hari"]): x for x in out}
        assert by[("Gann", 30)]["Tanggal"] == self._d(2026, 11, 18) and by[("Gann", 30)]["Nama Hari"] == "Rabu"
        f34 = by[("Fibonacci", 34)]
        assert f34["Tanggal"] == self._d(2026, 11, 22) and f34["Nama Hari"] == "Minggu"
        assert f34["Hari Bursa"] == self._d(2026, 11, 23) and f34["Hari Lagi"] == 6      # Minggu -> Senin
        assert by[("Gann", 30)]["Hari Bursa"] == self._d(2026, 11, 18)                    # hari kerja tetap
        assert [x["Tanggal"] for x in out] == sorted(x["Tanggal"] for x in out)

    def test_filter_jenis_dan_rentang(self):
        out = tanggal_siklus(self._d(2026, 10, 19), ("Gann",), horizon_hari=40, hari_ini=self._d(2026, 11, 16))
        assert out and all(x["Jenis"] == "Gann" for x in out)
        assert all(-5 <= x["Hari Lagi"] <= 40 for x in out)

    def _ihsg(self, lows):
        idx = pd.date_range("2026-08-03", periods=len(lows), freq="B")
        return pd.DataFrame({"Low": lows, "Close": lows}, index=idx)

    def test_pivot_belum_terkonfirmasi_dan_sudah(self):
        lows = [5000.0] * 50 + [4800.0] + [4900.0] * 5            # low terbaru baru 5 hari bursa lalu
        st_ = status_pivot_low(self._ihsg(lows))
        assert st_["harga"] == 4800.0 and st_["hari_sejak"] == 5
        assert st_["terkonfirmasi"] is False and st_["kurang"] == 5
        lows2 = [5000.0] * 50 + [4800.0] + [4900.0] * 12
        s2 = status_pivot_low(self._ihsg(lows2))
        assert s2["terkonfirmasi"] is True and s2["kurang"] == 0

    def test_input_kosong_aman(self):
        assert status_pivot_low(pd.DataFrame()) is None


class TestFilterAntiKejarHarga:
    """Bug nyata dari laporan user: klik 'Buka Posisi Swing Trading' di waktu sembarang
    (bukan pas market baru buka) bisa membeli saham yg SUDAH naik jauh dari Open hari itu,
    lalu koreksi kecil langsung kena SL (kasus nyata: SLIS beli 88, LOSS SL di 79, -10.63%).
    Dibacktest (615 saham/5 tahun): naik dari Open >10% saat entry -> avg net return NEGATIF
    konsisten di 2 periode. `max_naik_dari_open_pct` (default 10.0) memfilter ini di
    build_trade_candidates() - lihat README > 'Filter Anti-Kejar Harga'."""

    def _fixture(self, naik_dari_open_pct):
        # Entry=910, Donchian Low=900, Donchian High=1000 -> RR memenuhi min_rr=1.5 (sama
        # fixture dgn test regime/lot di atas).
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0,
                                "Value Traded (Rp)": 5e9, "Naik dari Open %": naik_dari_open_pct}])
        price_data = {"AAA": _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        return table, price_data

    def test_naik_dari_open_melebihi_ambang_default_dilewati(self):
        table, price_data = self._fixture(naik_dari_open_pct=15.0)  # > ambang default 10%
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert out.empty

    def test_naik_dari_open_dalam_ambang_tetap_lolos(self):
        table, price_data = self._fixture(naik_dari_open_pct=5.0)  # <= ambang default 10%
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert not out.empty

    def test_ambang_bisa_diatur_manual(self):
        table, price_data = self._fixture(naik_dari_open_pct=15.0)
        out_default = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert out_default.empty
        out_longgar = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False,
                                              max_naik_dari_open_pct=20.0)
        assert not out_longgar.empty

    def test_kolom_tidak_ada_tetap_jalan_seperti_dulu(self):
        # Tabel TANPA kolom "Naik dari Open %" sama sekali (mis. dari caller lama/test lain) -
        # tidak boleh crash, default ke 0 (tidak difilter).
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0, "Value Traded (Rp)": 5e9}])
        price_data = {"AAA": _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_minervini_position=False, require_trend=False, require_breakout=False)
        assert not out.empty


class TestIhsgSeasonality:
    """ihsg_seasonality() - fitur Efek Musiman, diminta user setelah nonton klaim 'Juli
    selalu hijau' di YouTube. Diuji dgn data sintetis 3 tahun yang Januari-nya SENGAJA
    selalu naik dan Februari-nya SENGAJA selalu turun, supaya avg_return & win_rate bisa
    diverifikasi persis (bukan cuma "jalan tanpa error")."""

    def _build_synthetic_monthly_df(self):
        # Titik "akhir bulan" yang nilainya dikontrol persis (dipakai resample().last())
        end_dates = [pd.Timestamp(2020, 1, 31), pd.Timestamp(2020, 2, 29)]
        end_dates += [pd.Timestamp(2020, m, 28) for m in range(3, 13)]
        end_dates += [pd.Timestamp(2021, 1, 31), pd.Timestamp(2021, 2, 28)]
        end_dates += [pd.Timestamp(2021, m, 28) for m in range(3, 13)]
        end_dates += [pd.Timestamp(2022, 1, 31), pd.Timestamp(2022, 2, 28)]
        end_dates += [pd.Timestamp(2022, m, 28) for m in range(3, 13)]
        end_closes = (
            [100, 90] + list(range(91, 101))       # 2020: Jan=100, Feb=90 (-10%), Mar..Des naik ke 100
            + [110, 99] + list(range(100, 110))    # 2021: Jan=110 (+10%), Feb=99 (-10%), Mar..Des ke 109
            + [120, 108] + list(range(109, 119))   # 2022: Jan=120 (+10.09%), Feb=108 (-10%), Mar..Des
        )
        assert len(end_dates) == len(end_closes) == 36
        # ihsg_seasonality() butuh >=60 baris MENTAH (jaga2 dari data harian yg jelas kurang) -
        # tambah baris "isian" di awal tiap bulan (SEBELUM tanggal akhir bulan di atas, jadi
        # tidak pernah jadi baris TERAKHIR yg diambil resample().last()) supaya total baris
        # cukup, tanpa mengubah nilai akhir bulan yang sudah dikontrol persis di atas.
        filler_dates = [d.replace(day=1) + pd.Timedelta(days=i) for d in end_dates for i in range(3)]
        filler_closes = [c for c in end_closes for _ in range(3)]  # nilai isian tidak relevan
        all_dates = filler_dates + end_dates
        all_closes = filler_closes + end_closes
        df = pd.DataFrame({"Close": all_closes}, index=pd.DatetimeIndex(all_dates)).sort_index()
        assert len(df) >= 60
        return df

    def test_januari_selalu_naik_win_rate_100(self):
        result = ihsg_seasonality(self._build_synthetic_monthly_df())
        jan = result[result["Bulan"] == "Jan"].iloc[0]
        assert jan["win_rate"] == 100.0
        assert jan["n_tahun"] == 2  # Jan 2020 tidak punya "return" (tidak ada Des 2019)
        assert jan["avg_return"] == pytest.approx(10.05, abs=0.1)

    def test_februari_selalu_turun_win_rate_0(self):
        result = ihsg_seasonality(self._build_synthetic_monthly_df())
        feb = result[result["Bulan"] == "Feb"].iloc[0]
        assert feb["win_rate"] == 0.0
        assert feb["n_tahun"] == 3
        assert feb["avg_return"] == pytest.approx(-10.0, abs=0.1)

    def test_urutan_bulan_jan_sampai_des(self):
        result = ihsg_seasonality(self._build_synthetic_monthly_df())
        assert result["Bulan"].tolist() == ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul",
                                             "Agu", "Sep", "Okt", "Nov", "Des"]

    def test_data_kosong_return_dataframe_kosong(self):
        assert ihsg_seasonality(pd.DataFrame()).empty
        assert ihsg_seasonality(None).empty

    def test_data_terlalu_pendek_return_kosong(self):
        short_df = pd.DataFrame({"Close": [100, 101]},
                                 index=pd.date_range("2024-01-01", periods=2))
        assert ihsg_seasonality(short_df).empty

    def test_split_half_konsisten_kalau_arah_sama_di_kedua_paruh(self):
        # Januari SENGAJA selalu naik di kedua tahun (2021 & 2022) - split-half harus konsisten.
        result = ihsg_seasonality(self._build_synthetic_monthly_df())
        jan = result[result["Bulan"] == "Jan"].iloc[0]
        assert jan["split_half_konsisten"] == True

    def test_p_value_terhitung_bukan_none_kalau_n_cukup(self):
        result = ihsg_seasonality(self._build_synthetic_monthly_df())
        feb = result[result["Bulan"] == "Feb"].iloc[0]
        assert feb["p_value"] is not None
        assert 0 <= feb["p_value"] <= 1


class TestMinerviniPosition52w:
    """Referensi screener profesional (Mark Minervini - Trend Template/SEPA) - user minta
    dievaluasi "apa yang perlu disempurnakan krn win rate rendah". Dibacktest (350 saham/3
    tahun, walk-forward): kandidat yg GAGAL posisi ini (blm >=25% dari low 52w ATAU masih
    >25% di bawah high 52w) terbukti MERUGI konsisten (median -2,85%, README > "Referensi
    Screener Profesional") - beda dari filter tren/RS relatif yg cuma memperbesar untung."""

    def test_ok_true_saat_uptrend_kuat_dan_dekat_high_52w(self):
        # Uptrend linear panjang -> harga hari ini selalu dekat high52w (baru dibuat) &
        # jauh di atas low52w (harga di awal histori, jauh lebih rendah).
        df = _uptrend_ohlcv(260, start_price=1000.0, step=3.0)
        m = compute_metrics(df, _params())
        assert m["Minervini Position OK"] is True
        assert m["Pct Above Low52w"] >= 25
        assert m["Pct Below High52w"] <= 25

    def test_ok_false_saat_histori_flat_belum_pernah_naik(self):
        # Flat total -> harga hari ini SAMA dgn low52w (0% di atas low) - gagal kriteria
        # ">=25% dari low", walau breakout kecil di hari terakhir.
        df = _flat_ohlcv(260, price=1000.0)
        df.iloc[-1, df.columns.get_loc("Close")] = 1010.0  # breakout kecil hari ini saja
        df.iloc[-1, df.columns.get_loc("High")] = 1010.0
        m = compute_metrics(df, _params())
        assert m["Minervini Position OK"] is False

    def test_none_kalau_histori_kurang_dari_60_hari(self):
        # compute_metrics() sendiri cuma butuh lookback+2 (22) hari, TAPI Minervini butuh
        # minimal 60 - histori 25 hari (spt banyak fixture lama) harus dapat False, BUKAN
        # crash/None yang tidak ditangani.
        df = _uptrend_ohlcv(25, start_price=1000.0, step=3.0)
        m = compute_metrics(df, _params())
        assert m["Minervini Position OK"] is False
        assert m["Pct Above Low52w"] is None
        assert m["Pct Below High52w"] is None


class TestMomentum5HariBeruntun:
    """Pola dari kursus user: "ciri saham yang mau naik - Close lebih tinggi dari hari
    sebelumnya selama minimal 5 hari, dengan volume meningkat". Dibacktest (350 saham/3
    tahun, walk-forward): TERVALIDASI KUAT - avg return +0,43%/+1,51% (1D/5D) vs baseline
    +0,10%/+0,48%, split-half KONSISTEN POSITIF di kedua paruh - lebih solid dari VCP.
    "Volume meningkat" diuji 2 definisi: LONGGAR (rata2 5 hari > rata2 20 hari sebelumnya)
    tervalidasi; KETAT (naik SETIAP hari) GAGAL split-half (N kecil) - LONGGAR yang dipakai.
    README > "Referensi Screener Profesional"."""

    def _histori_dgn_streak(self, close_5hari, volume_5hari, volume_sebelum=1_000_000.0):
        """25 hari flat (harga & volume dasar), lalu 5 hari terakhir diganti sesuai param -
        cukup utk syarat len(df)>=25 di compute_metrics()."""
        df = _flat_ohlcv(25, price=close_5hari[0] - 10, volume=volume_sebelum)
        tambahan = pd.DataFrame({
            "Open": close_5hari, "High": close_5hari, "Low": close_5hari,
            "Close": close_5hari, "Volume": volume_5hari,
        }, index=pd.bdate_range(df.index[-1] + pd.Timedelta(days=1), periods=5))
        return pd.concat([df.iloc[:-5], tambahan])  # ganti 5 hari terakhir, total tetap 25

    def test_true_saat_5_hari_naik_beruntun_dan_volume_rata2_lbh_tinggi(self):
        df = self._histori_dgn_streak(
            close_5hari=[1000, 1010, 1020, 1030, 1040],
            volume_5hari=[3_000_000] * 5,  # jauh > volume dasar 1jt
            volume_sebelum=1_000_000.0,
        )
        m = compute_metrics(df, _params())
        assert m["Momentum 5 Hari"] is True

    def test_false_kalau_hari_terakhir_turun_streak_putus(self):
        df = self._histori_dgn_streak(
            close_5hari=[1000, 1010, 1020, 1030, 1025],  # hari terakhir TURUN
            volume_5hari=[3_000_000] * 5,
            volume_sebelum=1_000_000.0,
        )
        m = compute_metrics(df, _params())
        assert m["Momentum 5 Hari"] is False

    def test_false_kalau_naik_beruntun_tapi_volume_tidak_naik(self):
        df = self._histori_dgn_streak(
            close_5hari=[1000, 1010, 1020, 1030, 1040],
            volume_5hari=[800_000] * 5,  # LEBIH RENDAH dari volume dasar 1jt
            volume_sebelum=1_000_000.0,
        )
        m = compute_metrics(df, _params())
        assert m["Momentum 5 Hari"] is False

    def test_false_kalau_histori_kurang_dari_25_hari_bukan_crash(self):
        # 24 hari: cukup utk compute_metrics() sendiri (min lookback+2=22), TAPI kurang dari
        # 25 yg dibutuhkan Momentum 5 Hari - harus False, BUKAN crash.
        df = _uptrend_ohlcv(24, start_price=1000.0, step=5.0)
        m = compute_metrics(df, _params())
        assert m is not None
        assert m["Momentum 5 Hari"] is False


class TestMinerviniFilterDiTradeCandidates:
    def _fixture_gagal_minervini(self):
        # Flat 300 hari (gagal posisi 52w - lihat test di atas), breakout kecil hari
        # terakhir spt fixture RR yg sudah ada di TestBuildTradeCandidates.
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0,
                                "Value Traded (Rp)": 5e9}])
        price_data = {"AAA": _flat_ohlcv(300, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        return table, price_data

    def test_default_membuang_kandidat_yang_gagal_posisi_52_minggu(self):
        table, price_data = self._fixture_gagal_minervini()
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10)
        assert out.empty  # require_minervini_position default True

    def test_matikan_filter_meloloskan_kandidat_yang_sama(self):
        table, price_data = self._fixture_gagal_minervini()
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10,
                                      require_minervini_position=False, require_trend=False, require_breakout=False)
        assert not out.empty

    def test_kolom_tidak_ada_dianggap_gagal_bukan_crash(self):
        # table TANPA kolom "Minervini Position OK" sama sekali (mis. caller lama/test lain
        # yg bikin table manual) - default False (aman, bukan lolos diam2), BUKAN crash.
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 5, "Harga": 910.0,
                                "Value Traded (Rp)": 5e9}])
        price_data = {"AAA": _flat_ohlcv(25, price=1000).assign(
            **{"Low": lambda d: d["Low"].where(d.index != d.index[-2], 900)})}
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10)
        assert out.empty


class TestFilterSahamTidakAktifSuspen:
    """Bug nyata dari laporan user: DOOH SUSPEN (tidak ada transaksi hari itu) tapi masih
    muncul di screener - berpotensi jadi kandidat BELI utk saham yang tidak bisa ditransaksikan
    hari itu. Dideteksi 2 pola sekaligus (lihat komentar build_screener_table()): (a) bar hari
    itu ADA tapi Volume=0 (OHLC rata, tidak ada transaksi - pola nyata terlihat di histori
    DOOH 6 Agustus: O=H=L=C=274, Volume=0), (b) bar hari itu TIDAK ADA sama sekali (saham lain
    di batch scan yang sama sudah update ke tanggal lebih baru)."""

    def _names(self, kodes):
        return pd.DataFrame({"Kode": kodes, "Nama": kodes})

    def test_saham_dgn_volume_nol_hari_ini_dikeluarkan(self):
        df_aktif = _flat_ohlcv(30, price=1000, volume=10_000_000)
        df_suspen = df_aktif.copy()
        df_suspen.iloc[-1, df_suspen.columns.get_loc("Volume")] = 0
        price_data = {"AAA": df_aktif, "BBB": df_suspen}
        out = build_screener_table(price_data, self._names(["AAA", "BBB"]), _params())
        assert "AAA" in out["Kode"].tolist()
        assert "BBB" not in out["Kode"].tolist()

    def test_saham_dgn_bar_tertinggal_dari_pasar_dikeluarkan(self):
        # BBB histori-nya 1 hari lebih pendek -> tanggal bar terakhirnya TERTINGGAL dibanding
        # AAA (yang sudah update) - simulasi "belum ada bar baru sama sekali hari ini".
        df_aktif = _flat_ohlcv(30, price=1000, volume=10_000_000)
        df_tertinggal = _flat_ohlcv(29, price=1000, volume=10_000_000)
        price_data = {"AAA": df_aktif, "BBB": df_tertinggal}
        out = build_screener_table(price_data, self._names(["AAA", "BBB"]), _params())
        assert "AAA" in out["Kode"].tolist()
        assert "BBB" not in out["Kode"].tolist()

    def test_semua_saham_tertinggal_sehari_sama_rata_tidak_ada_yg_terfilter(self):
        # Scan dijalankan SEBELUM data market ter-update semua saham - SEMUA saham di batch
        # ini sama2 "tertinggal" 1 hari dari kalender asli, tapi SALING KONSISTEN satu sama
        # lain (tanggal bar terakhirnya SAMA) - tidak boleh ada yang salah kefilter.
        df_a = _flat_ohlcv(30, price=1000, volume=10_000_000)
        df_b = _flat_ohlcv(30, price=2000, volume=5_000_000)
        price_data = {"AAA": df_a, "BBB": df_b}
        out = build_screener_table(price_data, self._names(["AAA", "BBB"]), _params())
        assert set(out["Kode"]) == {"AAA", "BBB"}

    def test_kolom_internal_tanggal_harga_raw_tidak_bocor_ke_tabel_akhir(self):
        df = _flat_ohlcv(30, price=1000, volume=10_000_000)
        out = build_screener_table({"AAA": df}, self._names(["AAA"]), _params())
        assert "_tanggal_harga_raw" not in out.columns


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))


class TestMarketRegimeKandidat:
    """Regime Kandidat (2026-12-11): IHSG harus di atas MA50 DAN MA200."""

    @staticmethod
    def _ihsg(closes):
        idx = pd.date_range("2024-01-01", periods=len(closes), freq="B")
        return pd.DataFrame({"Close": closes}, index=idx)

    def test_bullish_saat_di_atas_ma50_dan_ma200(self):
        r = market_regime_kandidat(self._ihsg([1000 + i for i in range(260)]))
        assert r["status"] == "BULLISH"
        assert r["close"] > r["ma"] > r["ma200"]

    def test_bearish_saat_di_atas_ma50_tetapi_di_bawah_ma200(self):
        # turun dalam lalu pantul: close di atas MA50 tetapi masih di bawah MA200
        closes = [1000.0] * 145 + [800.0] * 40 + [800 + 100 * (i + 1) / 15 for i in range(15)] + [900.0] * 5
        r = market_regime_kandidat(self._ihsg(closes))
        assert r["close"] > r["ma"]
        assert r["close"] < r["ma200"]
        assert r["status"] == "BEARISH"

    def test_unknown_saat_data_kurang_dari_200_bar(self):
        assert market_regime_kandidat(self._ihsg([1000.0] * 120))["status"] == "UNKNOWN"
        assert market_regime_kandidat(pd.DataFrame())["status"] == "UNKNOWN"


class TestPenyempurnaanKandidat20261211:
    """Saringan baru build_trade_candidates(): breakout nyata, tren Close > MA50 > MA200,
    dan tidak naik >= 15% hari itu. Kolom baru 'Target 1R' = Entry + 1x risiko."""

    @staticmethod
    def _fixture(n=300, status="BREAKOUT", perubahan=0.03):
        price_data = {"AAA": _uptrend_ohlcv(n, start_price=1000.0, step=2.0)}
        harga = float(price_data["AAA"]["Close"].iloc[-1])
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 6, "Harga": harga,
                                "Value Traded (Rp)": 5e9, "Naik dari Open %": 1.0, "Minervini Position OK": True,
                                "Status Breakout": status, "Perubahan %": perubahan}])
        return table, price_data, harga

    def test_lolos_semua_dan_target_1r_benar(self):
        table, price_data, harga = self._fixture()
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10)
        assert len(out) == 1
        r = out.iloc[0]
        assert r["Target 1R"] == pytest.approx(r["Entry"] + (r["Entry"] - r["Stop Loss"]), abs=1.0)
        assert r["Entry"] < r["Target 1R"] < r["Target"]
        assert r["Target 1.5R"] == pytest.approx(r["Entry"] + 1.5 * (r["Entry"] - r["Stop Loss"]), abs=1.0)
        assert r["Target 1R"] < r["Target 1.5R"] <= r["Target"] + 1.0     # RR>=1,5 ke Target menjamin Target >= 1.5R

    def test_bukan_breakout_dibuang_default_dan_lolos_kalau_dimatikan(self):
        table, price_data, _ = self._fixture(status="NETRAL")
        assert build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10).empty
        assert not build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_breakout=False).empty

    def test_naik_15_persen_atau_lebih_dibuang_dan_ambang_bisa_diatur(self):
        table, price_data, _ = self._fixture(perubahan=0.16)
        assert build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10).empty
        assert not build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, max_naik_hari_pct=20.0).empty

    def test_histori_kurang_dari_200_bar_gagal_tren_kecuali_dimatikan(self):
        table, price_data, _ = self._fixture(n=150)
        assert build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10).empty
        assert not build_trade_candidates(table, price_data, lookback=20, min_rr=1.5, top_n=10, require_trend=False).empty

    def test_tren_turun_gagal_tren(self):
        price_data = {"AAA": _uptrend_ohlcv(300, start_price=2000.0, step=-2.0)}
        harga = float(price_data["AAA"]["Close"].iloc[-1])
        table = pd.DataFrame([{"Kode": "AAA", "Signal": "BUY", "Score": 6, "Harga": harga, "Value Traded (Rp)": 5e9,
                                "Naik dari Open %": 1.0, "Minervini Position OK": True, "Status Breakout": "BREAKOUT",
                                "Perubahan %": 0.03}])
        out = build_trade_candidates(table, price_data, lookback=20, min_rr=0.1, top_n=10)
        assert out.empty


class TestLevelSinyal:
    """level_sinyal() = Entry/SL/Target untuk SEMUA sinyal BUY/STRONG BUY di tab Semua. Aturan
    emas: baris berstatus Lolos HARUS sama persis dgn hasil build_trade_candidates()."""

    @staticmethod
    def _data(n=300, step=2.0):
        price_data = {"AAA": _uptrend_ohlcv(n, start_price=1000.0, step=step)}
        return price_data, float(price_data["AAA"]["Close"].iloc[-1])

    @staticmethod
    def _row(harga, **kw):
        base = {"Kode": "AAA", "Signal": "BUY", "Score": 6, "Harga": harga, "Value Traded (Rp)": 5e9, "Naik dari Open %": 1.0,
                "Minervini Position OK": True, "Status Breakout": "BREAKOUT", "Perubahan %": 0.03}
        base.update(kw)
        return base

    def test_lolos_dan_level_sama_dengan_kandidat(self):
        price_data, harga = self._data()
        table = pd.DataFrame([self._row(harga)])
        lv = level_sinyal(table, price_data, 20, 1.5, regime_status="BULLISH")
        cand = build_trade_candidates(table, price_data, 20, 1.5, top_n=10)
        assert len(lv) == 1 and bool(lv.iloc[0]["Lolos"]) and lv.iloc[0]["Status Kandidat"].startswith("✅")
        for kol in ["Entry", "Stop Loss", "Target", "Target 1R", "Target 1.5R", "RR"]:
            assert lv.iloc[0][kol] == pytest.approx(cand.iloc[0][kol])

    def test_ihsg_lemah_tampil_pause_bukan_lolos(self):
        price_data, harga = self._data()
        lv = level_sinyal(pd.DataFrame([self._row(harga)]), price_data, 20, 1.5, regime_status="BEARISH")
        assert not bool(lv.iloc[0]["Lolos"]) and lv.iloc[0]["Status Kandidat"].startswith("⏸")
        assert lv.iloc[0]["Entry"] > 0 and lv.iloc[0]["Stop Loss"] > 0 and lv.iloc[0]["Target"] > 0

    def test_gagal_tetap_diberi_level_dan_semua_alasan(self):
        price_data, harga = self._data()
        row = self._row(harga, **{"Status Breakout": "NETRAL", "Perubahan %": 0.16, "Naik dari Open %": 12.0, "Minervini Position OK": False, "Pct Below High52w": 44.6})
        lv = level_sinyal(pd.DataFrame([row]), price_data, 20, 1.5, regime_status="BULLISH")
        st_ = lv.iloc[0]["Status Kandidat"]
        assert st_.startswith("❌")
        for frag in ["bukan breakout", "di bawah high 52 minggu", "dari open", "hampir ARA"]:
            assert frag in st_
        assert lv.iloc[0]["Entry"] > 0 and lv.iloc[0]["Stop Loss"] > 0

    def test_hanya_sinyal_buy_yang_dihitung(self):
        price_data, harga = self._data()
        table = pd.DataFrame([self._row(harga, Signal="HOLD")])
        assert level_sinyal(table, price_data, 20, 1.5, regime_status="BULLISH").empty

    def test_konsisten_dengan_build_trade_candidates_di_banyak_kombinasi(self):
        price_data, harga = self._data()
        variasi = [dict(), {"Status Breakout": "NETRAL"}, {"Perubahan %": 0.16}, {"Naik dari Open %": 12.0}, {"Minervini Position OK": False},
                   {"Signal": "STRONG BUY"}, {"Perubahan %": 0.149}, {"Naik dari Open %": 10.0}]
        for v in variasi:
            table = pd.DataFrame([self._row(harga, **v)])
            lolos_lv = bool(level_sinyal(table, price_data, 20, 1.5, regime_status="BULLISH").iloc[0]["Lolos"])
            lolos_cand = not build_trade_candidates(table, price_data, 20, 1.5, top_n=10).empty
            assert lolos_lv == lolos_cand, f"beda untuk {v}"

    def test_histori_pendek_gagal_tren_sama_dengan_kandidat(self):
        price_data, harga = self._data(n=150)
        table = pd.DataFrame([self._row(harga)])
        lv = level_sinyal(table, price_data, 20, 1.5, regime_status="BULLISH")
        assert not bool(lv.iloc[0]["Lolos"]) and "200 hari" in lv.iloc[0]["Status Kandidat"]
        assert build_trade_candidates(table, price_data, 20, 1.5, top_n=10).empty

    def test_saringan_dimatikan_tidak_gagalkan_tapi_alasan_tetap_tertulis(self):
        price_data, harga = self._data()
        row = self._row(harga, **{"Minervini Position OK": False, "Pct Below High52w": 44.6})
        table = pd.DataFrame([row])
        # saringan 52 minggu AKTIF -> gagal
        aktif = level_sinyal(table, price_data, 20, 1.5, regime_status="BULLISH")
        assert aktif.iloc[0]["Status Kandidat"].startswith("❌") and "di bawah high 52 minggu" in aktif.iloc[0]["Status Kandidat"]
        # DIMATIKAN -> lolos (sama dgn build_trade_candidates), tetapi catatan "seharusnya gagal" tertulis
        mati = level_sinyal(table, price_data, 20, 1.5, regime_status="BULLISH", require_minervini_position=False)
        assert bool(mati.iloc[0]["Lolos"]) and mati.iloc[0]["Status Kandidat"].startswith("✅")
        assert "seharusnya gagal" in mati.iloc[0]["Status Kandidat"] and "di bawah high 52 minggu" in mati.iloc[0]["Status Kandidat"]
        assert not build_trade_candidates(table, price_data, 20, 1.5, top_n=10, require_minervini_position=False).empty

    def test_regime_dimatikan_lolos_dengan_catatan_ihsg(self):
        price_data, harga = self._data()
        table = pd.DataFrame([self._row(harga)])
        mati = level_sinyal(table, price_data, 20, 1.5, regime_status="BEARISH", regime_wajib=False)
        assert bool(mati.iloc[0]["Lolos"]) and "IHSG di bawah MA50/MA200" in mati.iloc[0]["Status Kandidat"]
        cand = build_trade_candidates(table, price_data, 20, 1.5, top_n=10, require_bullish_regime=False, regime_status="BEARISH")
        assert not cand.empty


class TestPantauan:
    """build_pantauan (2026-12-16): saham likuid yang liar (vol20 >= 4%) dan belum naik >= 5% hari ini."""

    @staticmethod
    def _liar(n=80, harga=1000.0, amp=0.05, volume=5_000_000.0, naik_akhir=0.0):
        idx = pd.date_range("2025-01-01", periods=n, freq="B")
        r = np.where(np.arange(n) % 2 == 0, amp, -amp)           # bolak-balik +-amp -> std harian ~ amp
        r[-1] = naik_akhir
        close = harga * np.cumprod(1 + r)
        return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": volume}, index=idx)

    def test_saham_liar_masuk_dan_kolom_lengkap(self):
        out = build_pantauan({"AAA": self._liar()})
        assert list(out["Kode"]) == ["AAA"]
        assert out.iloc[0]["Volatilitas 20h %"] >= 4.0
        for kol in ["Harga", "Naik Hari Ini %", "Hari >=+10% (20h)", "Hari >=+10% (60h)", "Return 20h %", "Nilai Transaksi 60h (Rp M)", "Chart"]:
            assert kol in out.columns

    def test_tenang_tidak_masuk(self):
        assert build_pantauan({"TENANG": self._liar(amp=0.01)}).empty

    def test_sudah_naik_5_persen_hari_ini_tidak_masuk(self):
        assert build_pantauan({"NAIK": self._liar(naik_akhir=0.06)}).empty
        assert not build_pantauan({"NAIK": self._liar(naik_akhir=0.04)}).empty

    def test_tidak_likuid_dan_harga_murah_tidak_masuk(self):
        assert build_pantauan({"SEPI": self._liar(volume=1_000.0)}).empty
        assert build_pantauan({"MURAH": self._liar(harga=20.0)}).empty

    def test_artefak_data_lonjakan_besar_30_hari_dibuang(self):
        df = self._liar()
        df.loc[df.index[-10:], "Close"] = df["Close"].iloc[-10:].values * 2.0      # lompatan +100% = split belum disesuaikan
        assert not build_pantauan({"NORMAL": self._liar()}).empty
        assert build_pantauan({"SPLIT": df}).empty

    def test_data_pendek_atau_kosong_aman_dan_urut_volatilitas(self):
        assert build_pantauan({"PENDEK": self._liar(n=30), "NONE": None}).empty
        out = build_pantauan({"A": self._liar(amp=0.05), "B": self._liar(amp=0.08)})
        assert list(out["Kode"]) == ["B", "A"]
