"""Pengambilan harga untuk SATU ticker: yfinance 1.5.x mengembalikan kolom bertingkat walau hanya satu ticker (group_by="ticker")."""
import numpy as np
import pandas as pd

import screener


def _frame(n=30):
    idx = pd.bdate_range("2026-10-01", periods=n)
    c = np.linspace(100, 120, n)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": np.full(n, 1e6)}, index=idx)


def _bertingkat(kode_yf: list[str]):
    return pd.concat({k: _frame() for k in kode_yf}, axis=1)           # kolom (ticker, field), seperti yfinance 1.5.x


class TestFetchSatuTicker:
    def test_satu_ticker_kolom_bertingkat_terbaca(self, monkeypatch):
        monkeypatch.setattr(screener.yf, "download", lambda chunk, **kw: _bertingkat(chunk))
        res, gagal = screener.get_price_history_with_report(["ZZA1"])
        assert gagal == [] and list(res) == ["ZZA1"] and "Close" in res["ZZA1"].columns and len(res["ZZA1"]) == 30

    def test_satu_ticker_kolom_datar_bentuk_lama_tetap_terbaca(self, monkeypatch):
        monkeypatch.setattr(screener.yf, "download", lambda chunk, **kw: _frame())
        res, gagal = screener.get_price_history_with_report(["ZZB2"])
        assert gagal == [] and "ZZB2" in res

    def test_banyak_ticker_tetap_terbaca_dan_yang_tidak_ada_gagal(self, monkeypatch):
        monkeypatch.setattr(screener.yf, "download", lambda chunk, **kw: _bertingkat([c for c in chunk if c != "ZZE5.JK"]))
        res, gagal = screener.get_price_history_with_report(["ZZC3", "ZZD4", "ZZE5"])
        assert set(res) == {"ZZC3", "ZZD4"} and gagal == ["ZZE5"]
