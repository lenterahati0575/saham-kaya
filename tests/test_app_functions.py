"""
Unit test untuk fungsi-fungsi murni (bukan UI Streamlit) di app.py.

app.py TIDAK bisa di-import biasa (`import app`) karena berisi kode level-atas yang
langsung jalan begitu file dibuka - fetch data live, baca st.secrets, render UI, dst.
Modul ini mengekstrak definisi fungsi yang dibutuhkan lewat AST (baca source, ambil
node FunctionDef yang namanya cocok, compile & exec di namespace terbatas) - supaya
bisa dites TANPA menjalankan seluruh aplikasi.
"""
import ast
import math
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

APP_PATH = Path(__file__).resolve().parent.parent / "app.py"

_NEEDED_FUNCS = {
    "calculate_atr", "validate_order",
    "format_countdown", "moon_phase", "fibonacci_retracement",
    "to_csv_excel_id",
}
# Konstanta level-modul yang dipakai fungsi di atas (saat ini tidak ada).
_NEEDED_CONSTANTS: set = set()


def _extract_functions():
    with open(APP_PATH, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    ns = {"np": np, "pd": pd, "math": math, "datetime": datetime, "timedelta": timedelta}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in _NEEDED_FUNCS:
            mod = ast.Module(body=[node], type_ignores=[])
            exec(compile(mod, f"<app_extract:{node.name}>", "exec"), ns)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in _NEEDED_CONSTANTS:
            mod = ast.Module(body=[node], type_ignores=[])
            exec(compile(mod, f"<app_extract:{node.targets[0].id}>", "exec"), ns)
    missing = _NEEDED_FUNCS - set(ns.keys())
    assert not missing, f"Fungsi tidak ditemukan di app.py (mungkin nama berubah): {missing}"
    missing_const = _NEEDED_CONSTANTS - set(ns.keys())
    assert not missing_const, f"Konstanta tidak ditemukan di app.py (mungkin nama berubah): {missing_const}"
    return ns


_FN = _extract_functions()
calculate_atr = _FN["calculate_atr"]
validate_order = _FN["validate_order"]
format_countdown = _FN["format_countdown"]
moon_phase = _FN["moon_phase"]
fibonacci_retracement = _FN["fibonacci_retracement"]
to_csv_excel_id = _FN["to_csv_excel_id"]


def _flat_ohlcv(n, price=1000.0, volume=2_000_000.0):
    idx = pd.date_range("2024-01-01", periods=n, freq="B")
    return pd.DataFrame({"Open": price, "High": price, "Low": price, "Close": price, "Volume": volume}, index=idx)


class TestCalculateATR:
    def test_flat_price_atr_nol(self):
        df = _flat_ohlcv(30)
        assert calculate_atr(df, period=14) == pytest.approx(0.0, abs=1e-9)

    def test_data_kurang_return_nol(self):
        df = _flat_ohlcv(5)
        assert calculate_atr(df, period=14) == 0

    def test_true_range_naik_saat_volatil(self):
        df = _flat_ohlcv(30, price=1000.0)
        df.loc[df.index[-1], ["High", "Low"]] = [1050.0, 950.0]  # range 100 di hari terakhir
        atr = calculate_atr(df, period=14)
        assert atr > 0


class TestValidateOrder:
    def test_dana_cukup_valid(self):
        ok, msg, total = validate_order("BBCA", "BUY", qty=10, price=1000, cash_available=2_000_000)
        assert ok is True

    def test_dana_tidak_cukup_invalid(self):
        ok, msg, total = validate_order("BBCA", "BUY", qty=100, price=1000, cash_available=1000)
        assert ok is False
        assert "Dana tidak cukup" in msg

    def test_qty_nol_invalid(self):
        ok, msg, total = validate_order("BBCA", "BUY", qty=0, price=1000, cash_available=10_000_000)
        assert ok is False

    def test_harga_nol_invalid(self):
        ok, msg, total = validate_order("BBCA", "BUY", qty=10, price=0, cash_available=10_000_000)
        assert ok is False


class TestFormatCountdown:
    def test_nol_atau_negatif(self):
        assert format_countdown(0) == "00:00:00"
        assert format_countdown(-5) == "00:00:00"

    def test_format_benar(self):
        assert format_countdown(3661) == "01:01:01"  # 1 jam 1 menit 1 detik


class TestMoonPhase:
    def test_di_tanggal_new_moon_acuan_age_mendekati_nol(self):
        result = moon_phase(datetime(2000, 1, 6, 18, 14))
        assert result["age"] == pytest.approx(0.0, abs=0.01)
        assert result["name"] == "🌑 NEW MOON"

    def test_setengah_siklus_full_moon(self):
        result = moon_phase(datetime(2000, 1, 6, 18, 14) + timedelta(days=14.5))
        assert "FULL MOON" in result["name"]


class TestFibonacciRetracement:
    def test_level_50_persen_di_tengah(self):
        levels, position, nearest = fibonacci_retracement(high=1000.0, low=800.0, current=900.0)
        assert levels["50%"] == pytest.approx(900.0, abs=0.01)

    def test_high_dan_low_level_benar(self):
        levels, position, nearest = fibonacci_retracement(high=1000.0, low=800.0, current=900.0)
        assert levels["0% (High)"] == pytest.approx(1000.0, abs=0.01)
        assert levels["100% (Low)"] == pytest.approx(800.0, abs=0.01)

    def test_position_0_di_low_1_di_high(self):
        _, pos_at_low, _ = fibonacci_retracement(high=1000.0, low=800.0, current=800.0)
        _, pos_at_high, _ = fibonacci_retracement(high=1000.0, low=800.0, current=1000.0)
        assert pos_at_low == pytest.approx(0.0, abs=0.01)
        assert pos_at_high == pytest.approx(1.0, abs=0.01)


class TestToCsvExcelId:
    """User: "saya mau download csv langsung ke excel" - CSV standar (koma sbg pemisah
    kolom) TIDAK terbuka rapi kalau langsung di-double-click di Excel locale Indonesia
    (yang pakai titik-koma sbg pemisah, koma sbg desimal) - DITAMBAH banyak kolom tabel
    di app ini sudah diformat jadi teks berkoma ("Rp1,234,567") yang bikin CSV
    ber-koma makin ambigu dipecah Excel. Fix: titik-koma sbg pemisah + BOM UTF-8."""

    def test_pakai_titik_koma_bukan_koma(self):
        df = pd.DataFrame([{"Kode": "AAA", "Harga": 1000, "Nama": "Test"}])
        out = to_csv_excel_id(df)
        text = out.decode("utf-8-sig")
        assert "Kode;Harga;Nama" in text
        assert "AAA;1000;Test" in text

    def test_ada_bom_utf8(self):
        df = pd.DataFrame([{"Kode": "AAA"}])
        out = to_csv_excel_id(df)
        assert out.startswith(b"\xef\xbb\xbf")  # BOM UTF-8

    def test_isi_sel_berkoma_tidak_pecah_kolom(self):
        # Kolom yg sudah diformat teks ber-koma (mis. "Rp1,234,567") - kalau pemisah CSV
        # JUGA koma, Excel akan salah pecah ini jadi 3 kolom. Titik-koma menghindarinya.
        df = pd.DataFrame([{"Kode": "AAA", "Harga": "Rp1,234,567"}])
        out = to_csv_excel_id(df)
        text = out.decode("utf-8-sig")
        lines = text.strip().split("\r\n") if "\r\n" in text else text.strip().split("\n")
        assert len(lines[1].split(";")) == 2  # tetap 2 kolom, bukan 4


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
