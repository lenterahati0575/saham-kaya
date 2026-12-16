"""Unit test untuk indicators.py - RSI/MA/Swing point pakai data sintetis."""

import numpy as np
import pandas as pd
import pytest

from indicators import moving_averages_panel, technical_indicators_panel, _rsi, find_swing_points, overall_summary


def _trending_ohlc(n=250, start=1000, step=2):
    idx = pd.date_range("2023-01-01", periods=n, freq="B")
    close = start + np.arange(n) * step
    df = pd.DataFrame({
        "Open": close, "High": close + 5, "Low": close - 5, "Close": close,
        "Volume": 1_000_000,
    }, index=idx)
    return df


class TestRSI:
    def test_rsi_uptrend_kuat_di_atas_50(self):
        close = pd.Series(np.arange(1000, 1000 + 30 * 5, 5))  # naik terus
        rsi = _rsi(close)
        assert rsi.iloc[-1] > 70

    def test_rsi_downtrend_kuat_di_bawah_50(self):
        close = pd.Series(np.arange(1000, 1000 - 30 * 5, -5))
        rsi = _rsi(close)
        assert rsi.iloc[-1] < 30


class TestMovingAveragesPanel:
    def test_uptrend_mayoritas_buy(self):
        df = _trending_ohlc(n=250, step=3)
        table, summary = moving_averages_panel(df)
        assert summary["overall"] == "Buy"
        assert summary["buy"] > summary["sell"]

    def test_downtrend_mayoritas_sell(self):
        df = _trending_ohlc(n=250, step=-3)
        table, summary = moving_averages_panel(df)
        assert summary["overall"] == "Sell"


class TestTechnicalIndicatorsPanel:
    def test_return_shape(self):
        df = _trending_ohlc(n=100, step=2)
        table, summary = technical_indicators_panel(df)
        assert len(table) == 8  # RSI, STOCH, STOCHRSI, MACD, ADX, CCI, UO, Williams%R
        assert summary["overall"] in ("Buy", "Sell", "Neutral")

    def test_kolom_bukti_idx_dan_macd_menampilkan_signal(self):
        table, _ = technical_indicators_panel(_trending_ohlc(n=100, step=2))
        assert list(table.columns) == ["Indikator", "Value", "Action", "Bukti IDX"]
        bukti = dict(zip(table["Indikator"], table["Bukti IDX"]))
        for nama in ["RSI(14)", "MACD(12,26)", "ADX(14)", "UO"]:
            assert bukti[nama].startswith("✓")
        for nama in ["STOCH(9,6)", "STOCHRSI(14)", "CCI(14)", "William's %R"]:
            assert bukti[nama].startswith("✗")
        macd_value = table.loc[table["Indikator"] == "MACD(12,26)", "Value"].iloc[0]
        assert "signal" in macd_value and macd_value.endswith(")")


class TestOverallSummary:
    """Badge Summary (2026-12-17): selisih satu suara tidak boleh membalik verdict."""

    @staticmethod
    def _s(mb, ms, tb, tn, ts):
        return {"buy": mb, "sell": ms}, {"buy": tb, "neutral": tn, "sell": ts}

    def test_kasus_film_selisih_satu_suara_jadi_neutral(self):
        ma, ti = self._s(6, 6, 2, 3, 3)          # MA Neutral 6-6, TI Neutral 2-3-3 -> total Buy 8 vs Sell 9 dari 20
        assert overall_summary(ma, ti) == "Neutral"

    def test_selisih_dua_suara_dari_20_sudah_arah(self):
        assert overall_summary(*self._s(6, 6, 3, 3, 2)) == "Neutral"      # 9 vs 8: selisih satu suara
        assert overall_summary(*self._s(6, 6, 4, 2, 2)) == "Buy"          # 10 vs 8: selisih dua suara
        assert overall_summary(*self._s(6, 6, 2, 2, 4)) == "Sell"         # 8 vs 10 dari 20

    def test_mayoritas_jelas_dan_data_kosong(self):
        assert overall_summary(*self._s(12, 0, 6, 1, 1)) == "Buy"
        assert overall_summary(*self._s(0, 12, 1, 1, 6)) == "Sell"
        assert overall_summary({"buy": 0, "sell": 0}, {"buy": 0, "neutral": 0, "sell": 0}) == "Neutral"


class TestSwingPoints:
    def test_deteksi_swing_pada_pola_zigzag(self):
        # Bentuk pola naik-turun jelas supaya swing high/low mudah terdeteksi
        vals = [100, 105, 110, 105, 100, 95, 90, 95, 100, 105, 110, 108, 105]
        idx = pd.date_range("2024-01-01", periods=len(vals), freq="B")
        df = pd.DataFrame({"Open": vals, "High": vals, "Low": vals, "Close": vals,
                            "Volume": 1_000_000}, index=idx)
        highs, lows = find_swing_points(df, order=2)
        assert len(highs) >= 1
        assert len(lows) >= 1


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
