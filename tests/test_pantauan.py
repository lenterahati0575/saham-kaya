"""Pantauan pasar (Top Gainer / Top Value / Top Volume) dengan label dari uji historis."""
import numpy as np
import pandas as pd
import pytest

import peluang as pel


def _df(n=260, harga=1000.0, vol=10_000_000.0, hari_ini=None, vol_hari_ini=None, dasar=None, akhir="2026-12-07"):
    """Harga datar `harga`; `dasar`: close tertinggi di awal (membuat jarak puncak); hari_ini: close bar terakhir."""
    idx = pd.bdate_range(end=akhir, periods=n)
    c = np.full(n, float(harga))
    if dasar is not None:
        c[:10] = dasar
    if hari_ini is not None:
        c[-1] = hari_ini
    v = np.full(n, float(vol))
    if vol_hari_ini is not None:
        v[-1] = vol_hari_ini
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": v}, index=idx)


class TestLabel:
    def test_sepi_menang_atas_semua(self):
        assert pel.label_pantauan(1e9, -0.5)[0] == pel.LABEL_SEPI
        assert pel.label_pantauan(1e9, -0.05)[0] == pel.LABEL_SEPI

    def test_rebound_dalam(self):
        assert pel.label_pantauan(2e10, -0.45)[0] == pel.LABEL_REBOUND
        assert pel.label_pantauan(2e10, -0.40)[0] == pel.LABEL_REBOUND      # batas: <= -40%

    def test_dekat_puncak(self):
        assert pel.label_pantauan(2e10, -0.05)[0] == pel.LABEL_PUNCAK
        assert pel.label_pantauan(2e10, -0.19)[0] == pel.LABEL_PUNCAK

    def test_campuran_di_antara_dan_data_kurang(self):
        assert pel.label_pantauan(2e10, -0.20)[0] == pel.LABEL_CAMPUR       # batas -20% belum 'dekat puncak'
        assert pel.label_pantauan(2e10, -0.30)[0] == pel.LABEL_CAMPUR
        assert pel.label_pantauan(2e10, None)[0] == pel.LABEL_CAMPUR
        assert pel.label_pantauan(float("nan"), -0.1)[0] == pel.LABEL_SEPI

    def test_arah_bukti_jujur(self):
        assert pel.label_pantauan(1e9, -0.1)[1] == "Rugi"
        assert pel.label_pantauan(2e10, -0.6)[1] == "Rugi"
        assert pel.label_pantauan(2e10, -0.05)[1] == "Positif kecil"
        assert pel.label_pantauan(2e10, -0.3)[1] == "Belum ada bukti"


class TestPantauanPasar:
    def _data(self):
        return {
            "UVCX": _df(harga=1000, hari_ini=1151, vol_hari_ini=2e7, dasar=1900),        # rebound dalam (puncak 1900 -> 1000 = -47%), likuid
            "BOBX": _df(harga=100, hari_ini=112, vol=20_000, vol_hari_ini=40_000),       # sepi: nilai rata2 Rp2 juta/hari
            "PUNX": _df(harga=1000, hari_ini=1100, vol_hari_ini=3e7, dasar=1050),        # dekat puncak (-5%), likuid
            "BIGX": _df(harga=5000, hari_ini=5010, vol=20_000_000, vol_hari_ini=50_000_000),   # nilai terbesar & volume terbesar
        }

    def test_tiga_daftar_dan_urutan(self):
        p = pel.pantauan_pasar(self._data(), top_n=10)
        assert set(p) == set(pel.DAFTAR_PANTAUAN)
        g = p["Top Gainer"]
        assert list(g["Kode"]) == ["UVCX", "BOBX", "PUNX", "BIGX"]          # 15,1% > 12% > 10% > 0,2%
        assert g["Naik %"].is_monotonic_decreasing
        assert p["Top Value"]["Kode"].iloc[0] == "BIGX" and p["Top Volume"]["Kode"].iloc[0] == "BIGX"
        assert p["Top Value"]["Nilai Hari Ini (Rp M)"].is_monotonic_decreasing

    def test_label_dan_peluang_per_saham(self):
        g = pel.pantauan_pasar(self._data(), kode_peluang=["PUNX"])["Top Gainer"].set_index("Kode")
        assert g.loc["UVCX", "Label"] == pel.LABEL_REBOUND and g.loc["UVCX", "Arah Bukti"] == "Rugi"
        assert g.loc["BOBX", "Label"] == pel.LABEL_SEPI
        assert g.loc["PUNX", "Label"] == pel.LABEL_PUNCAK
        assert g.loc["PUNX", "Kandidat Peluang"] == "Ya" and g.loc["UVCX", "Kandidat Peluang"] == ""

    def test_angka_naik_dan_volume_x(self):
        g = pel.pantauan_pasar(self._data())["Top Gainer"].set_index("Kode")
        assert g.loc["UVCX", "Naik %"] == pytest.approx(15.1, abs=0.1)
        assert g.loc["UVCX", "Volume x"] == pytest.approx(2.0, abs=0.1)
        assert g.loc["UVCX", "Jarak Puncak Sebelum Naik %"] == pytest.approx(-47, abs=1)

    def test_saham_basi_tidak_ikut(self):
        d = self._data()
        d["BASI"] = _df(harga=1000, hari_ini=2000, vol_hari_ini=9e6, akhir="2026-12-02")   # bar terakhir bukan hari bursa terbaru
        for t in pel.pantauan_pasar(d).values():
            assert "BASI" not in set(t["Kode"])

    def test_harga_gocap_dan_data_pendek_dibuang(self):
        d = self._data()
        d["GOCP"] = _df(harga=40, hari_ini=48, vol_hari_ini=9e6)
        d["PNDK"] = _df(n=10)
        k = set(pel.pantauan_pasar(d)["Top Gainer"]["Kode"])
        assert "GOCP" not in k and "PNDK" not in k

    def test_top_n_dan_sektor(self):
        d = {f"S{i:03d}": _df(harga=1000, hari_ini=1000 + i, vol_hari_ini=2e6) for i in range(30)}
        t = pel.pantauan_pasar(d, nama_sektor={k: "Energi" for k in d}, top_n=5)["Top Gainer"]
        assert len(t) == 5 and t["Sektor"].eq("Energi").all() and t["Kode"].iloc[0] == "S029"

    def test_kosong_dan_tanpa_data_tidak_error(self):
        for x in (None, {}, {"A": pd.DataFrame()}):
            p = pel.pantauan_pasar(x)
            assert set(p) == set(pel.DAFTAR_PANTAUAN) and all(t.empty for t in p.values())

    def test_data_kurang_dari_120_bar_jarak_puncak_kosong_label_campuran(self):
        d = {"BARU": _df(n=60, harga=1000, hari_ini=1100, vol_hari_ini=3e6)}
        r = pel.pantauan_pasar(d)["Top Gainer"].iloc[0]
        assert pd.isna(r["Jarak Puncak Sebelum Naik %"]) and r["Label"] == pel.LABEL_CAMPUR

