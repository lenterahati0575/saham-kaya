"""Tab Peluang (peluang.py) - data sintetis, tanpa jaringan."""
import numpy as np
import pandas as pd
import pytest

import peluang as pl


def _ohlc(close, vol=1e8, start="2025-01-02"):
    c = pd.Series(np.asarray(close, dtype=float))
    idx = pd.bdate_range(start, periods=len(c))
    return pd.DataFrame({"Open": c.shift(1).fillna(c.iloc[0]).values, "High": (c * 1.01).values, "Low": (c * 0.99).values,
                         "Close": c.values, "Volume": np.full(len(c), vol)}, index=idx)


def _ihsg_bull():
    return _ohlc(np.linspace(5000, 7500, 250), vol=1e9)


def _ihsg_rebound():
    # naik 130 bar, turun 100 bar ke dasar 5000 (idx 229), naik 20 bar ke 5600 (+12%): di bawah MA200, pivot 20 hari lalu
    return _ohlc(np.concatenate([np.linspace(6000, 7000, 130), np.linspace(7000, 5000, 100), np.linspace(5000, 5600, 20)]), vol=1e9)


def _ihsg_bear():
    return _ohlc(np.linspace(7500, 5000, 250), vol=1e9)


def _saham_breakout():
    c = np.full(250, 100.0) + np.sin(np.arange(250)) * 0.5
    c[-1] = 110.0
    return _ohlc(c)


def _saham_pivot(akhir=72.0):
    return _ohlc(np.concatenate([np.full(150, 100.0), np.linspace(100, 60, 75), np.linspace(60, akhir, 25)]))


class TestStatusIhsg:
    def test_tiga_keadaan(self):
        assert pl.status_ihsg(_ihsg_bull())["keadaan"] == "BULL"
        r = pl.status_ihsg(_ihsg_rebound())
        assert r["keadaan"] == "REBOUND" and 3 <= r["hari_sejak_pivot"] <= 30 and r["naik_dari_pivot_pct"] >= 5 and "gagal" in r["catatan"]
        b = pl.status_ihsg(_ihsg_bear())
        assert b["keadaan"] == "BEAR"

    def test_data_kurang(self):
        assert pl.status_ihsg(_ihsg_bull().head(100))["keadaan"] == "TANPA DATA"
        assert pl.status_ihsg(None)["keadaan"] == "TANPA DATA"
        assert pl.status_ihsg(pd.DataFrame())["keadaan"] == "TANPA DATA"

    def test_rebound_butuh_naik_5_persen(self):
        s = _ihsg_rebound()
        kecil = _ohlc(np.concatenate([np.linspace(6000, 7000, 130), np.linspace(7000, 5000, 100), np.linspace(5000, 5100, 20)]), vol=1e9)
        assert pl.status_ihsg(kecil)["keadaan"] == "BEAR"          # baru +2%
        assert pl.status_ihsg(s)["keadaan"] == "REBOUND"


class TestKlasifikasi:
    def test_breakout(self):
        f = pl.fitur_saham(_saham_breakout())
        assert f["dist20"] > 0 and pl.jenis_setup(f) == pl.TIPE_BREAKOUT
        sl = pl.stop_awal(pl.TIPE_BREAKOUT, f)
        assert sl == pytest.approx(f["close"] - 2 * f["atr"]) and sl < f["close"]

    def test_pivot_naik_belum_breakout(self):
        f = pl.fitur_saham(_saham_pivot(72.0))
        assert f["dist20"] < 0 and 3 <= f["ds"] <= 30 and 0.20 <= f["gain"] <= 0.60 and f["depth"] <= -0.25
        assert pl.jenis_setup(f) == pl.TIPE_PIVOT
        sl = pl.stop_awal(pl.TIPE_PIVOT, f)
        assert sl == pytest.approx(max(f["low40"] * 0.985, f["close"] * 0.88))      # dibatasi 12% di bawah harga
        assert sl < f["close"]

    def test_pivot_awal_dan_tak_lolos(self):
        assert pl.jenis_setup(pl.fitur_saham(_saham_pivot(65.0))) == pl.TIPE_AWAL     # baru ~+9% dari pivot
        assert pl.jenis_setup(pl.fitur_saham(_ohlc(np.full(250, 100.0) + np.sin(np.arange(250))))) is None

    def test_saham_tipis_dan_data_pendek_ditolak(self):
        assert pl.jenis_setup(pl.fitur_saham(_ohlc(_saham_breakout().Close.values, vol=1e5))) is None
        assert pl.fitur_saham(_saham_breakout().head(120)) is None
        assert pl.fitur_saham(None) is None

    def test_tanpa_lookahead_hi20_tidak_termasuk_hari_ini(self):
        d = _saham_breakout()
        f = pl.fitur_saham(d)
        assert f["hi20p"] == pytest.approx(float(d["High"].iloc[-21:-1].max()))
        assert f["hi20p"] < float(d["High"].iloc[-1])


class TestKeyakinan:
    def test_hanya_top5_momentum_saat_bull_yang_tinggi(self):
        assert pl.keyakinan("BULL", pl.TIPE_BREAKOUT, True)[0] == "Tinggi"
        assert pl.keyakinan("BULL", pl.TIPE_BREAKOUT, False)[0] == "Sedang"
        assert pl.keyakinan("REBOUND", pl.TIPE_PIVOT, False)[0] == "Sedang"
        assert pl.keyakinan("REBOUND", pl.TIPE_PIVOT, True)[0] == "Sedang"       # top-5 bukan bukti di luar Bull
        assert pl.keyakinan("BEAR", pl.TIPE_PIVOT, True)[0] == "Rendah"
        assert pl.keyakinan("REBOUND", pl.TIPE_AWAL, False)[0] == "Rendah"
        assert pl.keyakinan("TANPA DATA", pl.TIPE_BREAKOUT, False)[0] == "Rendah"
        assert all(len(v[1]) > 10 for v in pl.BUKTI.values())

    def test_lot_dari_risiko(self):
        assert pl.lot_dari_risiko(100_000_000, 1.0, 1000, 950) == 200            # 1 juta risiko / 50 per lembar = 20.000 lembar = 200 lot
        assert pl.lot_dari_risiko(None, 1.0, 1000, 950) is None
        assert pl.lot_dari_risiko(1_000_000, 0.1, 1000, 500) is None             # < 1 lot


class TestCariKandidat:
    def _data(self):
        return {"BRK": _saham_breakout(), "PVT": _saham_pivot(72.0), "AWL": _saham_pivot(65.0),
                "DATAR": _ohlc(np.full(250, 100.0) + np.sin(np.arange(250))), "TIPIS": _ohlc(_saham_breakout().Close.values, vol=1e5)}

    def test_rebound_pivot_sedang_dan_awal_tersembunyi(self):
        st, t = pl.cari_kandidat(self._data(), _ihsg_rebound())
        assert st["keadaan"] == "REBOUND"
        assert set(t["Kode"]) == {"BRK", "PVT"}                                   # AWL hanya bila diminta, DATAR/TIPIS tak lolos
        pv = t[t["Kode"] == "PVT"].iloc[0]
        assert pv["Setup"] == pl.TIPE_PIVOT and pv["Keyakinan"] == "Sedang" and pv["Breakout?"].startswith("Belum")
        assert pv["Stop Awal"] < pv["Harga"] and pv["Risiko %"] <= 12.0 and pv["Trailing (low 10 hari)"] > 0
        br = t[t["Kode"] == "BRK"].iloc[0]
        assert br["Keyakinan"] == "Rendah" and br["Breakout?"].startswith("Sudah")
        assert list(t["Keyakinan"]) == sorted(t["Keyakinan"], key=lambda x: pl.URUT_TINGKAT[x])

    def test_sertakan_awal(self):
        _, t = pl.cari_kandidat(self._data(), _ihsg_rebound(), sertakan_awal=True)
        assert "AWL" in set(t["Kode"]) and t[t["Kode"] == "AWL"].iloc[0]["Keyakinan"] == "Rendah"

    def test_bull_momentum_top5_tinggi_dan_lot(self):
        st, t = pl.cari_kandidat(self._data(), _ihsg_bull(), nama_sektor={"BRK": "X"}, total_equity=100_000_000, risk_pct=1.0)
        assert st["keadaan"] == "BULL"
        brk = t[t["Kode"] == "BRK"].iloc[0]
        assert brk["Keyakinan"] == "Tinggi" and brk["Top-5 Momentum"] == "Ya" and brk["Sektor"] == "X" and brk["Lot"] >= 1
        assert (t["Kode"] == "DATAR").any()                                        # momentum top-5 bisa masuk walau bukan breakout/pivot

    def test_kosong(self):
        st, t = pl.cari_kandidat({}, _ihsg_bull())
        assert t.empty and st["keadaan"] == "BULL"
        st, t = pl.cari_kandidat({"DATAR": _ohlc(np.full(250, 100.0) + np.sin(np.arange(250)))}, _ihsg_bear())
        assert t.empty

    def test_log(self):
        st, t = pl.cari_kandidat(self._data(), _ihsg_rebound())
        lg = pl.buat_log(t, st)
        assert list(lg.columns) == pl.KOLOM_LOG and len(lg) == len(t) and set(lg["Keadaan IHSG"]) == {"REBOUND"}
        assert lg["Tanggal Sinyal"].iloc[0] == str(t["Tgl Data"].iloc[0])
        assert pl.buat_log(pd.DataFrame(), st).empty


def _jalur(open_, high, low, close):
    n = len(close)
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close}, index=pd.bdate_range("2026-01-05", periods=n))


BIAYA_TOTAL = pl.BIAYA_PP + 2 * pl.SELIP


class TestSimulasi:
    def test_stop_hari_masuk(self):
        # sinyal idx 0; masuk buka idx 1 = 100; stop 95; low idx 1 = 94 -> keluar di 95
        d = _jalur([100] * 3, [101] * 3, [99, 94, 99], [100] * 3)
        r = pl.simulasi_posisi(d, d.index[0], stop=95.0)
        assert r["status"] == "TUTUP" and r["hari"] == 1 and r["keluar"] == 95.0 and r["alasan"] == "stop"
        assert r["pct"] == pytest.approx((95 / 100 - 1 - BIAYA_TOTAL) * 100)
        assert r["R"] == pytest.approx((95 / 100 - 1 - BIAYA_TOTAL) / 0.05)

    def test_trailing_naik_mengikuti_low_10_hari(self):
        n = 30
        close = np.concatenate([[100], np.linspace(100, 140, 20), [139, 138, 137, 120, 119, 118, 117, 116, 115]])
        d = _jalur(close, close * 1.005, close * 0.995, close)
        r = pl.simulasi_posisi(d, d.index[0], stop=90.0)
        assert r["status"] == "TUTUP" and r["alasan"].startswith("stop") and r["keluar"] > 100 and r["pct"] > 0   # untung krn stop naik
        assert r["stop_kini"] > 90.0

    def test_gap_turun_keluar_di_buka(self):
        d = _jalur([100, 100, 101, 102, 103, 80, 80], [101, 102, 103, 104, 105, 81, 81], [99, 99.5, 100.5, 101.5, 102.5, 79, 79],
                   [100, 101, 102, 103, 104, 80, 80])
        r = pl.simulasi_posisi(d, d.index[0], stop=95.0)
        assert r["status"] == "TUTUP" and r["keluar"] == 80.0 and r["alasan"] == "stop (gap)" and r["hari"] == 5
        assert r["R"] == pytest.approx((80 / 100 - 1 - BIAYA_TOTAL) / 0.05) and r["R"] < -3 and r["stop_kini"] == 99.0   # stop sempat naik ke 99 (low 10 hari)

    def test_batas_hari_open_dan_belum_masuk(self):
        close = np.linspace(100, 110, 12)
        d = _jalur(close, close * 1.001, close * 0.999, close)
        r = pl.simulasi_posisi(d, d.index[0], stop=80.0, maks_hari=5)
        assert r["status"] == "TUTUP" and r["alasan"] == "batas hari" and r["hari"] == 5
        r2 = pl.simulasi_posisi(d, d.index[0], stop=80.0)                           # data habis sebelum 90 hari
        assert r2["status"] == "OPEN" and r2["hari"] == 11
        assert pl.simulasi_posisi(d, d.index[-1], stop=80.0)["status"] == "BELUM MASUK"
        assert pl.simulasi_posisi(d, d.index[0], stop=150.0)["status"] == "TIDAK VALID"
        assert pl.simulasi_posisi(None, "2026-01-05", 1.0)["status"] == "TANPA DATA"

    def test_evaluasi_log_ringkasan(self):
        kalah = _jalur([100] * 3, [101] * 3, [99, 94, 99], [100] * 3)
        close = np.concatenate([[100], np.linspace(100, 140, 20), [139, 138, 137, 120, 119, 118, 117, 116, 115]])
        menang = _jalur(close, close * 1.005, close * 0.995, close)
        log = pd.DataFrame({"Tanggal Sinyal": [str(kalah.index[0].date())] * 3, "Kode": ["KLH", "MNG", "ADA"], "Setup": [pl.TIPE_PIVOT] * 3,
                            "Keadaan IHSG": ["REBOUND"] * 3, "Keyakinan": ["Sedang"] * 3, "Entry Acuan": [100.0] * 3, "Stop Awal": [95.0, 90.0, 90.0]})
        det, ring = pl.evaluasi_log(log, {"KLH": kalah, "MNG": menang})
        assert list(det["status"]) == ["TUTUP", "TUTUP", "TANPA DATA"]
        r = ring.iloc[0]
        assert r["N Tutup"] == 2 and r["Win Rate %"] == 50.0 and r["Status Data"].startswith("Belum cukup") and 0 <= r["WR CI Bawah %"] < 50 < r["WR CI Atas %"] <= 100
        assert pl.evaluasi_log(pd.DataFrame(), {})[0].empty


class TestBacaDanUjiBersama:
    """Penjelasan bahasa sehari-hari + log dua sistem (Peluang vs Kandidat lama) pada aturan keluar yang sama."""

    def _tabel(self, ihsg):
        return pl.cari_kandidat({"BRK": _saham_breakout(), "PVT": _saham_pivot()}, ihsg)

    def test_status_ringkas_per_setup(self):
        st, t = self._tabel(_ihsg_rebound())
        s = {r["Kode"]: pl.status_ringkas(r) for _, r in t.iterrows()}
        assert "breakout" in s["BRK"].lower() and s["BRK"].startswith("✅")
        assert "belum breakout" in s["PVT"] and "% lagi" in s["PVT"]

    def test_penjelasan_memuat_angka_dan_tanpa_target(self):
        st, t = self._tabel(_ihsg_rebound())
        for _, r in t.iterrows():
            p = pl.penjelasan_kandidat(r, st["keadaan"])
            assert set(p) == {"kenapa", "rencana", "contoh", "hati_hati", "bukti"}
            assert f"{r['Stop Awal']:,.0f}" in p["rencana"] and "Tidak ada target jual" in p["rencana"]
            assert any("2-3 yang untung" in x for x in p["hati_hati"])
            assert "nan" not in (p["kenapa"] + p["rencana"]).lower()
        pv = t[t["Kode"] == "PVT"].iloc[0]
        assert any("baru mulai memantul" in x for x in pl.penjelasan_kandidat(pv, "REBOUND")["hati_hati"])
        assert any("tidak ada keunggulan" in x for x in pl.penjelasan_kandidat(pv, "BEAR")["hati_hati"])

    def test_log_ada_kolom_sistem(self):
        st, t = self._tabel(_ihsg_rebound())
        lg = pl.buat_log(t, st)
        assert list(lg.columns) == pl.KOLOM_LOG and set(lg["Sistem"]) == {pl.SISTEM_PELUANG}

    def test_log_kandidat_lama_pakai_stop_loss_sendiri(self):
        st = {"keadaan": "BULL"}
        cands = pd.DataFrame({"Saham": ["BRK", "TDK"], "Entry": [110.0, 50.0], "Stop Loss": [100.0, 45.0], "Target": [130.0, 60.0], "RR": [2.0, 2.0]})
        lg = pl.buat_log_kandidat_lama(cands, st, {"BRK": _saham_breakout()})   # TDK tidak punya data -> dilewati
        assert list(lg["Kode"]) == ["BRK"] and lg.iloc[0]["Sistem"] == pl.SISTEM_KANDIDAT and lg.iloc[0]["Stop Awal"] == 100.0
        assert lg.iloc[0]["Tanggal Sinyal"] == _saham_breakout().index[-1].strftime("%Y-%m-%d")
        assert pl.buat_log_kandidat_lama(pd.DataFrame(), st, {}).empty and list(pl.buat_log_kandidat_lama(None, st, {}).columns) == pl.KOLOM_LOG

    def test_log_lama_tanpa_sistem_dianggap_peluang(self):
        kalah = _jalur([100] * 3, [101] * 3, [99, 94, 99], [100] * 3)
        log = pd.DataFrame({"Tanggal Sinyal": [str(kalah.index[0].date())], "Kode": ["KLH"], "Setup": [pl.TIPE_PIVOT], "Keadaan IHSG": ["REBOUND"],
                            "Keyakinan": ["Sedang"], "Entry Acuan": [100.0], "Stop Awal": [95.0]})
        det, ring = pl.evaluasi_log(log, {"KLH": kalah})
        assert det.iloc[0]["Sistem"] == pl.SISTEM_PELUANG and ring.iloc[0]["Sistem"] == pl.SISTEM_PELUANG

    def test_bandingkan_sistem(self):
        kalah = _jalur([100] * 3, [101] * 3, [99, 94, 99], [100] * 3)
        close = np.concatenate([[100], np.linspace(100, 140, 20), [139, 138, 137, 120, 119, 118, 117, 116, 115]])
        menang = _jalur(close, close * 1.005, close * 0.995, close)
        tgl = str(kalah.index[0].date())
        log = pd.DataFrame({"Tanggal Sinyal": [tgl] * 3, "Sistem": [pl.SISTEM_PELUANG, pl.SISTEM_PELUANG, pl.SISTEM_KANDIDAT],
                            "Kode": ["MNG", "KLH", "KLH"], "Setup": ["a", "a", "b"], "Keadaan IHSG": ["BULL"] * 3, "Keyakinan": ["Sedang", "Sedang", "-"],
                            "Entry Acuan": [100.0] * 3, "Stop Awal": [90.0, 95.0, 95.0]})
        det, ring = pl.evaluasi_log(log, {"KLH": kalah, "MNG": menang})
        assert set(ring["Sistem"]) == {pl.SISTEM_PELUANG, pl.SISTEM_KANDIDAT}
        b = pl.bandingkan_sistem(det).set_index("Sistem")
        assert b.loc[pl.SISTEM_PELUANG, "N Tutup"] == 2 and b.loc[pl.SISTEM_KANDIDAT, "N Tutup"] == 1
        assert b.loc[pl.SISTEM_KANDIDAT, "Win Rate %"] == 0.0 and b.loc[pl.SISTEM_PELUANG, "Win Rate %"] == 50.0
        assert b.loc[pl.SISTEM_PELUANG, "Total R"] > b.loc[pl.SISTEM_KANDIDAT, "Total R"]
        assert pl.bandingkan_sistem(pd.DataFrame()).empty

    def test_semua_belum_masuk_tidak_error(self):
        d = _jalur([100] * 3, [101] * 3, [99] * 3, [100] * 3)
        log = pd.DataFrame({"Tanggal Sinyal": [str(d.index[-1].date())], "Kode": ["X"], "Setup": ["a"], "Keadaan IHSG": ["BULL"], "Keyakinan": ["-"],
                            "Entry Acuan": [100.0], "Stop Awal": [95.0]})
        det, ring = pl.evaluasi_log(log, {"X": d})
        assert det.iloc[0]["status"] == "BELUM MASUK" and ring.iloc[0]["N Tutup"] == 0
        assert len(pl.bandingkan_sistem(det)) == 1


class TestLotTerbatas:
    """Lot dari risiko dipotong batas nilai posisi (modal) dan likuiditas."""

    def test_tanpa_pemotongan_sama_dengan_lot_risiko(self):
        # risiko 1 juta / 50 = 20.000 lembar = 200 lot = Rp20 juta = 20% modal Rp100 juta -> tepat di batas, tidak terpotong
        lot, p = pl.lot_terbatas(100_000_000, 1.0, 1000, 950, nilai_harian=1e12, maks_posisi_pct=20.0, maks_likuid_pct=2.0)
        assert (lot, p) == (200, "Risiko")
        assert lot == pl.lot_dari_risiko(100_000_000, 1.0, 1000, 950)

    def test_stop_sangat_dekat_dibatasi_modal(self):
        # stop 0,5% -> lot risiko = 1 juta/5 = 200.000 lembar = Rp200 juta (200% modal); batas 20% -> 20.000 lembar = 200 lot
        assert pl.lot_dari_risiko(100_000_000, 1.0, 1000, 995) == 2000
        lot, p = pl.lot_terbatas(100_000_000, 1.0, 1000, 995, nilai_harian=1e12)
        assert (lot, p) == (200, "Modal")
        assert lot * 100 * 1000 <= 0.20 * 100_000_000

    def test_dibatasi_likuiditas(self):
        # nilai harian Rp1 miliar x 2% = Rp20 juta / 1000 = 20.000 lembar = 200 lot; modal besar tidak memotong lebih dulu
        lot, p = pl.lot_terbatas(10_000_000_000, 1.0, 1000, 900, nilai_harian=1e9)
        assert (lot, p) == (200, "Likuiditas")

    def test_kurang_dari_satu_lot_dan_tanpa_data(self):
        assert pl.lot_terbatas(1_000_000, 1.0, 1000, 900, nilai_harian=1e12)[0] == 1               # risiko 10.000 / 100 = 100 lembar = tepat 1 lot
        lot, p = pl.lot_terbatas(500_000, 1.0, 1000, 900, nilai_harian=1e12)                       # 50 lembar < 1 lot
        assert lot is None and p == "Risiko"
        assert pl.lot_terbatas(None, 1.0, 1000, 900) == (None, "")
        assert pl.lot_terbatas(100_000_000, 1.0, 1000, 1000) == (None, "")

    def test_batas_bisa_dimatikan(self):
        lot, p = pl.lot_terbatas(100_000_000, 1.0, 1000, 995, nilai_harian=1e9, maks_posisi_pct=None, maks_likuid_pct=None)
        assert (lot, p) == (2000, "Risiko")

    def test_cari_kandidat_memuat_kolom_lot_baru(self):
        st, t = pl.cari_kandidat({"BRK": _saham_breakout()}, _ihsg_bull(), total_equity=100_000_000, risk_pct=1.0)
        r = t[t["Kode"] == "BRK"].iloc[0]
        assert r["Lot Dibatasi Oleh"] in {"Risiko", "Modal", "Likuiditas"} and r["Lot"] >= 1
        assert r["Nilai Posisi (Rp)"] <= 0.20 * 100_000_000 + r["Harga"] * 100          # tidak melebihi batas modal
        assert abs(r["Rugi bila Stop (Rp)"] - r["Lot"] * 100 * (r["Harga"] - r["Stop Awal"])) < 1
        st, t0 = pl.cari_kandidat({"BRK": _saham_breakout()}, _ihsg_bull())              # tanpa equity
        assert t0.iloc[0]["Lot"] is None and t0.iloc[0]["Nilai Posisi (Rp)"] is None


class TestPenjelasanTrailing:
    def _row(self, stop, lo10):
        return pd.Series({"Setup": pl.TIPE_PIVOT, "Harga": 1755.0, "Stop Awal": stop, "Risiko %": 12.0, "Trailing (low 10 hari)": lo10, "Jarak High 20h %": -3.0,
                          "Pivot Low": 1330.0, "Umur Pivot (hari)": 20, "Naik dari Pivot %": 30.0, "ATR %": 4.0, "Bukti": "x"})

    def test_trailing_di_bawah_stop_dijelaskan_belum_berlaku(self):
        r = pl.penjelasan_kandidat(self._row(1544.0, 1330.0), "REBOUND")["rencana"]
        assert "masih di bawah Rp1,544" in r and "1,330" in r and "batas tetap Rp1,544 dulu" in r and "tidak pernah diturunkan" in r

    def test_trailing_di_atas_stop_ikut_naik(self):
        r = pl.penjelasan_kandidat(self._row(1544.0, 1600.0), "REBOUND")["rencana"]
        assert "sudah di atas Rp1,544" in r and "1,600" in r and "masih di bawah" not in r


class TestContohBatasRugi:
    def test_contoh_pakai_angka_saham_dan_batas_hanya_naik(self):
        c = pl.contoh_batas_rugi(1755.0, 1544.0, 1330.0)
        assert "Rp1,755" in c and "Rp1,544" in c and "pengandaian" in c and "bukan ramalan" in c
        assert "tetap Rp1,544" in c and "tidak ikut turun ke Rp1,330" in c                 # kondisi awal: low10 di bawah stop -> batas tidak turun
        assert "nan" not in c.lower()
        # batas di tiap langkah naik (2194 > 1895 > 1544) dan keluar dengan untung terkunci
        assert c.index("Rp1,895") < c.index("Rp2,194") and "+25%" in c and "rugi sekitar 12%" in c

    def test_tanpa_bagian_awal_bila_low10_sudah_di_atas_stop(self):
        c = pl.contoh_batas_rugi(1755.0, 1544.0, 1600.0)
        assert "Hari-hari awal" not in c and "Rp1,895" in c

    def test_masuk_ke_penjelasan(self):
        r = pd.Series({"Setup": pl.TIPE_PIVOT, "Harga": 1755.0, "Stop Awal": 1544.0, "Risiko %": 12.0, "Trailing (low 10 hari)": 1330.0, "Jarak High 20h %": -3.0,
                       "Pivot Low": 1330.0, "Umur Pivot (hari)": 20, "Naik dari Pivot %": 30.0, "ATR %": 4.0, "Bukti": "x"})
        assert "Hari-hari awal" in pl.penjelasan_kandidat(r, "BULL")["contoh"]


class TestTickDanBasi:
    def test_tick_idx(self):
        assert [pl.tick_idx(x) for x in (50, 199, 200, 499, 500, 1999, 2000, 4999, 5000, 9000)] == [1, 1, 2, 2, 5, 5, 10, 10, 25, 25]

    def test_bulatkan_tick_atas(self):
        assert pl.bulatkan_tick_atas(1544.4) == 1545 and pl.bulatkan_tick_atas(1545) == 1545
        assert pl.bulatkan_tick_atas(63.36) == 64 and pl.bulatkan_tick_atas(2481.6) == 2490 and pl.bulatkan_tick_atas(6336) == 6350
        assert pl.bulatkan_tick_atas(300.0) == 300

    def test_stop_di_tabel_kelipatan_tick_dan_batas_risiko_terjaga(self):
        st, t = pl.cari_kandidat({"PVT": _saham_pivot()}, _ihsg_rebound())
        for _, r in t.iterrows():
            assert r["Stop Awal"] % pl.tick_idx(r["Stop Awal"]) == 0
            assert r["Risiko %"] <= 12.0 + 1e-9

    def test_saham_tidak_aktif_dibuang(self):
        basi = _saham_breakout()
        basi.index = basi.index - pd.Timedelta(days=30)      # data persis sama, tapi bar terakhirnya 30 hari lebih tua dari pasar
        assert "BASI" in set(pl.cari_kandidat({"BASI": basi}, _ihsg_bull())[1]["Kode"])          # sendirian: tetap kandidat (pembanding)
        st, t = pl.cari_kandidat({"BASI": basi, "BRK": _saham_breakout()}, _ihsg_bull())
        assert "BASI" not in set(t["Kode"]) and "BRK" in set(t["Kode"])
