"""Rencana beli (batas posisi/risiko/sektor), log harian ke worksheet, dan penyusun log gabungan - tanpa jaringan."""
import numpy as np
import pandas as pd
import pytest

import peluang as pl
import peluang_gsheet as pg
from tests.test_peluang import _ihsg_bull, _ihsg_rebound, _saham_breakout, _saham_pivot, _ohlc


def _tabel(rows):
    return pd.DataFrame(rows)


def _r(kode, sektor, ky, lot, nilai, rugi):
    return {"Kode": kode, "Sektor": sektor, "Keyakinan": ky, "Lot": lot, "Nilai Posisi (Rp)": nilai, "Rugi bila Stop (Rp)": rugi}


class TestPilihPortofolio:
    EQ = 100_000_000

    def test_urutan_dan_batas_jumlah(self):
        t = _tabel([_r(f"K{i}", f"S{i}", "Sedang", 10, 5e6, 5e5) for i in range(8)])
        o = pl.pilih_portofolio(t, self.EQ, maks_posisi=3)
        assert list(o["Urutan Beli"]) == ["1", "2", "3", "", "", "", "", ""]

    def test_rendah_dan_tanpa_lot_tidak_masuk(self):
        t = _tabel([_r("A", "S1", "Rendah", 10, 5e6, 5e5), _r("B", "S2", "Sedang", None, None, None), _r("C", "S3", "Tinggi", 10, 5e6, 5e5)])
        o = pl.pilih_portofolio(t, self.EQ)
        assert list(o["Urutan Beli"]) == ["", "", "1"]

    def test_batas_total_risiko_melewati_yang_terlalu_besar_tapi_ambil_yang_kecil(self):
        # anggaran 5% x 100 juta = 5 juta; A 3 juta, B 3 juta (melewati -> dilewati), C 1 juta masih masuk
        t = _tabel([_r("A", "S1", "Tinggi", 10, 5e6, 3e6), _r("B", "S2", "Tinggi", 10, 5e6, 3e6), _r("C", "S3", "Sedang", 10, 5e6, 1e6)])
        o = pl.pilih_portofolio(t, self.EQ, maks_risiko_total_pct=5.0)
        assert list(o["Urutan Beli"]) == ["1", "", "2"]
        assert pl.ringkas_portofolio(o, self.EQ)["rugi"] == 4e6

    def test_batas_per_sektor(self):
        t = _tabel([_r("A", "BANK", "Tinggi", 10, 5e6, 5e5), _r("B", "BANK", "Tinggi", 10, 5e6, 5e5), _r("C", "BANK", "Tinggi", 10, 5e6, 5e5), _r("D", "TAMBANG", "Sedang", 10, 5e6, 5e5)])
        o = pl.pilih_portofolio(t, self.EQ, maks_per_sektor=2)
        assert list(o["Urutan Beli"]) == ["1", "2", "", "3"]

    def test_total_nilai_tidak_melebihi_modal(self):
        t = _tabel([_r(f"K{i}", f"S{i}", "Tinggi", 10, 60e6, 1e5) for i in range(3)])
        o = pl.pilih_portofolio(t, self.EQ, maks_posisi=5)
        assert list(o["Urutan Beli"]) == ["1", "", ""]              # 60 juta + 60 juta > 100 juta

    def test_tanpa_equity_atau_kosong(self):
        t = _tabel([_r("A", "S1", "Tinggi", 10, 5e6, 5e5)])
        assert list(pl.pilih_portofolio(t, None)["Urutan Beli"]) == [""]
        assert pl.pilih_portofolio(pd.DataFrame(), self.EQ).empty
        assert pl.ringkas_portofolio(pl.pilih_portofolio(t, None), None) is None

    def test_tidak_mengubah_tabel_asli_dan_urutan_kolom_sektor_opsional(self):
        t = _tabel([_r("A", "S1", "Tinggi", 10, 5e6, 5e5)]).drop(columns="Sektor")
        o = pl.pilih_portofolio(t, self.EQ)
        assert "Urutan Beli" not in t.columns and list(o["Urutan Beli"]) == ["1"]


class _WS:
    """Worksheet palsu: get_all_values / append_rows / append_row."""
    def __init__(self, nilai=None):
        self.nilai = [list(r) for r in (nilai or [])]
        self.opsi = []

    def get_all_values(self):
        return [list(map(str, r)) for r in self.nilai]

    def append_rows(self, rows, value_input_option=None):
        self.nilai += [list(r) for r in rows]; self.opsi.append(value_input_option)

    def append_row(self, row, value_input_option=None):
        self.nilai.append(list(row))


class _SH:
    def __init__(self, ada):
        self.ada = ada; self.dibuat = None

    def worksheet(self, nama):
        if not self.ada:
            raise KeyError(nama)
        return self.ada

    def add_worksheet(self, title, rows, cols):
        self.dibuat = (title, rows, cols); self.ada = _WS(); return self.ada


def _log(tgl="2026-12-04", sistem=pl.SISTEM_PELUANG, kode="ABCD", setup=pl.TIPE_BREAKOUT, ih="BULL", ky="Sedang", e=1000.0, s=900.0):
    return pd.DataFrame([{"Tanggal Sinyal": tgl, "Sistem": sistem, "Kode": kode, "Setup": setup, "Keadaan IHSG": ih, "Keyakinan": ky, "Entry Acuan": e, "Stop Awal": s}])[pl.KOLOM_LOG]


class TestLogHarianSheets:
    def test_catat_idempoten(self):
        ws = _WS([pg.HEADERS])
        assert pg.catat_baru(ws, _log(), "2026-12-04 17:30") == 1
        assert pg.catat_baru(ws, _log(), "2026-12-05 17:30") == 0                      # sama -> tidak ditulis ulang
        assert pg.catat_baru(ws, _log(kode="EFGH"), "2026-12-04 17:30") == 1
        assert pg.catat_baru(ws, _log(sistem=pl.SISTEM_KANDIDAT), "x") == 1            # sistem lain = baris lain
        assert len(ws.nilai) == 4 and ws.opsi[0] == "RAW"
        assert ws.nilai[1][0] == "2026-12-04" and ws.nilai[1][-1] == "2026-12-04 17:30"

    def test_catat_kosong_tidak_menyentuh_sheet(self):
        ws = _WS([pg.HEADERS])
        assert pg.catat_baru(ws, pd.DataFrame(columns=pl.KOLOM_LOG), "x") == 0 and pg.catat_baru(ws, None, "x") == 0 and len(ws.nilai) == 1

    def test_dedup_dalam_satu_batch(self):
        ws = _WS([pg.HEADERS])
        assert pg.catat_baru(ws, pd.concat([_log(), _log()], ignore_index=True), "x") == 1

    def test_baca_log_kembali_ke_dataframe_dan_bisa_dievaluasi(self):
        ws = _WS([pg.HEADERS])
        pg.catat_baru(ws, _log(e=1000.0, s=900.0), "x")
        df = pg.baca_log(ws)
        assert list(df.columns) == pl.KOLOM_LOG and df.iloc[0]["Entry Acuan"] == 1000.0 and df.iloc[0]["Stop Awal"] == 900.0
        det, ring = pl.evaluasi_log(df, {})
        assert det.iloc[0]["status"] == "TANPA DATA"                                   # tanpa data harga, tidak error

    def test_baca_log_kosong_atau_header_salah(self):
        assert pg.baca_log(_WS([])).empty and pg.baca_log(_WS([pg.HEADERS])).empty
        assert pg.baca_log(_WS([["a", "b"], ["1", "2"]])).empty

    def test_buka_worksheet_membuat_bila_belum_ada(self):
        sh = _SH(None)
        ws = pg.buka_worksheet(sh, KeyError)
        assert sh.dibuat == (pg.SHEET_NAME, 2000, len(pg.HEADERS)) and ws.nilai[0] == pg.HEADERS
        assert pg.buka_worksheet(sh, KeyError) is ws                                   # kedua kali: ambil yang ada, tidak membuat lagi

    def test_header_memuat_kunci(self):
        assert all(k in pg.HEADERS for k in pg.KUNCI) and pg.SHEET_NAME == "LOG_PELUANG"


class TestSusunLogGabungan:
    def test_dua_sistem_dalam_satu_log(self):
        data = {"BRK": _saham_breakout(), "PVT": _saham_pivot()}
        cands = pd.DataFrame({"Saham": ["BRK"], "Entry": [110.0], "Stop Loss": [100.0], "Target": [130.0], "RR": [2.0]})
        lg = pl.susun_log_gabungan(data, _ihsg_rebound(), cands)
        assert list(lg.columns) == pl.KOLOM_LOG
        assert set(lg["Sistem"]) == {pl.SISTEM_PELUANG, pl.SISTEM_KANDIDAT}
        assert (lg[lg["Sistem"] == pl.SISTEM_KANDIDAT]["Kode"] == "BRK").all() and (lg["Keadaan IHSG"] == "REBOUND").all()

    def test_kandidat_lama_kosong(self):
        lg = pl.susun_log_gabungan({"BRK": _saham_breakout()}, _ihsg_bull(), pd.DataFrame())
        assert set(lg["Sistem"]) == {pl.SISTEM_PELUANG}
        assert pl.susun_log_gabungan({}, _ihsg_bull(), None).empty
