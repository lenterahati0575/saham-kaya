"""Tab Peluang (2026-12-04) - kandidat swing berbasis ATURAN + status IHSG tiga keadaan + forward test mandiri.

Latar belakang (user): kandidat Swing lama hanya menandai ~1,5 saham/hari dan hanya menangkap ~2% saham yang kemudian naik
besar; yang lolos justru saham yang SUDAH terbang (median +73% dalam 20 hari). User ingin saham yang "mau naik" - breakout
atau belum - dengan peluang dan keyakinan yang bisa dipertanggungjawabkan, dan IHSG yang mulai rebound dianggap peluang.

Dasar bukti (backtest walk-forward 891 saham IDX likuid, nilai transaksi >= Rp5 M/hari, 2014-2026, entry = buka besok, biaya 0,4% +
selip menurut likuiditas, keluar = stop awal + trailing low 10 hari, tanpa target, maks 90 hari). Angka R memakai satuan risiko awal;
selang 95% = bootstrap per bulan. Lihat BUKTI di bawah dan README > "Tab Peluang".

Modul MURNI (tanpa streamlit) supaya teruji. Semua fitur dihitung HANYA dari data sampai bar terakhir (tanpa lookahead).
"""
import numpy as np
import pandas as pd

from scorecard import status_data, wilson

# ---------------------------------------------------------------- konstanta (sama dgn yang diuji)
MIN_NILAI = 5e9            # nilai transaksi rata-rata 20 hari (Rp) - saham tipis tidak dipercaya (selip sulit dimodelkan)
MIN_HARGA = 50
JENDELA_PIVOT = 40         # pivot low = low terendah 40 hari terakhir
MAKS_HARI = 90             # batas tahan simulasi (hari bursa)
TRAIL_HARI = 10            # trailing = low 10 hari
BIAYA_PP = 0.004           # biaya pulang-pergi
SELIP = 0.0025             # selip per sisi (asumsi saham likuid sedang)
BATAS_BASI_HARI = 5        # saham yang bar terakhirnya > 5 hari kalender lebih tua dari bar terbaru pasar dianggap tidak aktif
BATAS_RISIKO_LEBAR = 0.12  # tandai bila jarak stop > 12% dari entry
MAKS_POSISI_PCT = 20.0     # nilai satu posisi paling banyak 20% Total Equity (batas pengaman pilihan penulis, BUKAN hasil uji)
MAKS_LIKUID_PCT = 2.0      # nilai satu posisi paling banyak 2% nilai transaksi harian rata-rata 20 hari (supaya bisa keluar tanpa menggeser harga)

TIPE_BREAKOUT = "Breakout"
TIPE_PIVOT = "Pivot naik (belum breakout)"
TIPE_AWAL = "Pivot awal (pantau)"
TIPE_MOMENTUM = "Momentum 60 hari"
URUT_TINGKAT = {"Tinggi": 0, "Sedang": 1, "Rendah": 2}

# Bukti per (keadaan IHSG, jenis setup): (tingkat keyakinan, ringkasan bukti backtest). JANGAN diubah tanpa uji ulang.
BUKTI = {
    ("BULL", TIPE_MOMENTUM): ("Tinggi", "5 teratas momentum 60 hari saat IHSG>MA200: R +0,29 (selang 0,10..0,50), 1.965 hari uji; menang ~27%"),
    ("BULL", TIPE_BREAKOUT): ("Sedang", "semua breakout 20 hari: R +0,16 (0,04..0,27); sistem lama R +0,24 (-0,11..0,71) tapi hanya 1,5 sinyal/hari"),
    ("BULL", TIPE_PIVOT): ("Rendah", "setup pivot naik saat bull: R +0,02..+0,08, tidak bisa dibedakan dari nol"),
    ("REBOUND", TIPE_PIVOT): ("Sedang", "setup pivot naik saat IHSG rebound: R +0,19 (-0,16..0,55); hanya ~10 episode, selang mencakup nol"),
    ("REBOUND", TIPE_BREAKOUT): ("Rendah", "saat IHSG rebound hampir tidak ada breakout valid (33 hari, R -0,16)"),
    ("BEAR", TIPE_PIVOT): ("Rendah", "saat IHSG masih turun: R +0,03 (-0,12..0,17), tidak ada keunggulan"),
    ("BEAR", TIPE_BREAKOUT): ("Rendah", "saat IHSG masih turun: R -0,11 (-0,46..0,38)"),
}
BUKTI_AWAL = ("Rendah", "masuk 5-20% dari pivot: R -0,09 (-0,18..0,00) di uji; sering hanya pantulan kecil yang gagal")
BUKTI_DEFAULT = ("Rendah", "tidak ada bukti uji untuk kombinasi ini")


# ---------------------------------------------------------------- status IHSG
def status_ihsg(ihsg_df: pd.DataFrame) -> dict:
    """Tiga keadaan IHSG (definisi SAMA dgn uji): BULL = close > MA200; REBOUND = di bawah MA200, pivot low 40 hari terbentuk
    3-30 hari lalu, naik >= 5% darinya dan di atas MA20; BEAR = lainnya (masih turun/datar). Butuh >= 200 bar."""
    kosong = {"keadaan": "TANPA DATA", "close": None, "ma200": None, "ma20": None, "pivot": None, "hari_sejak_pivot": None,
              "naik_dari_pivot_pct": None, "dd_puncak_pct": None, "catatan": "Data IHSG kurang dari 200 bar - status tidak terhitung."}
    if ihsg_df is None or ihsg_df.empty or len(ihsg_df) < 200 or "Close" not in ihsg_df.columns:
        return kosong
    c = ihsg_df["Close"].astype(float).dropna()
    low = (ihsg_df["Low"] if "Low" in ihsg_df.columns else ihsg_df["Close"]).astype(float).dropna()
    if len(c) < 200 or len(low) < JENDELA_PIVOT:
        return kosong
    close = float(c.iloc[-1]); ma200 = float(c.tail(200).mean()); ma20 = float(c.tail(20).mean())
    lw = low.tail(JENDELA_PIVOT).values
    pivot = float(lw.min()); ds = int(JENDELA_PIVOT - 1 - int(np.argmin(lw)))
    gain = close / pivot - 1.0
    dd = close / float(c.tail(252).max()) - 1.0
    if close > ma200:
        ke, cat = "BULL", "IHSG di atas MA200."
    elif 3 <= ds <= 30 and gain >= 0.05 and close > ma20:
        ke = "REBOUND"
        if gain < 0.10:
            cat = "Rebound awal (5-10% dari pivot): di uji ~30% rebound seperti ini gagal (menembus pivot lagi dalam 30 hari)."
        else:
            cat = "Rebound sudah 10%+ dari pivot: di uji hanya ~4% yang gagal menembus pivot lagi (sedikit episode)."
        cat += f" Jika IHSG menutup di bawah {pivot:,.0f}, rebound dianggap gagal - hentikan entri baru dan perketat stop."
    else:
        ke, cat = "BEAR", "IHSG di bawah MA200 dan belum ada pivot low yang terkonfirmasi (masih turun/datar). Di uji ~52% gagal tembus pivot lagi."
    return {"keadaan": ke, "close": close, "ma200": ma200, "ma20": ma20, "pivot": pivot, "hari_sejak_pivot": ds,
            "naik_dari_pivot_pct": round(gain * 100, 1), "dd_puncak_pct": round(dd * 100, 1), "catatan": cat}


# ---------------------------------------------------------------- fitur saham
def fitur_saham(df: pd.DataFrame, ihsg_close: pd.Series | None = None) -> dict | None:
    """Fitur satu saham dari bar terakhir. None bila data < 210 bar / tidak terbaca."""
    if df is None or df.empty:
        return None
    kol = ["Open", "High", "Low", "Close", "Volume"]
    if any(k not in df.columns for k in kol):
        return None
    d = df[kol].astype(float).dropna(subset=["Close", "High", "Low"]).sort_index()
    d = d[~d.index.duplicated()]
    if len(d) < 210:
        return None
    c, h, l, v = d["Close"], d["High"], d["Low"], d["Volume"].fillna(0.0)
    close = float(c.iloc[-1])
    if not (close > 0):
        return None
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = float(tr.tail(14).mean())
    hi20p = float(h.iloc[-21:-1].max())
    lw = l.iloc[-JENDELA_PIVOT:].values
    low40 = float(lw.min()); ds = int(JENDELA_PIVOT - 1 - int(np.argmin(lw)))
    rng = float(h.iloc[-1] - l.iloc[-1])
    ret60 = close / float(c.iloc[-61]) - 1.0
    rs60 = ret60
    if ihsg_close is not None and len(ihsg_close) > 61:
        ih = ihsg_close.astype(float).reindex(c.index, method="ffill").dropna()
        if len(ih) > 61 and float(ih.iloc[-61]) > 0:
            rs60 = ret60 - (float(ih.iloc[-1]) / float(ih.iloc[-61]) - 1.0)
    vol_rata = float(v.iloc[-21:-1].mean())
    ma20 = float(c.tail(20).mean()); ma200 = float(c.tail(200).mean())
    return {
        "close": close, "atr": atr, "atrp": atr / close, "hi20p": hi20p, "dist20": close / hi20p - 1.0,
        "low40": low40, "ds": ds, "gain": close / low40 - 1.0, "depth": low40 / float(h.iloc[-160:].max()) - 1.0,
        "ma20r": close / ma20 - 1.0, "ma200r": close / ma200 - 1.0, "dist52": close / float(c.iloc[-252:].max()) - 1.0,
        "ret20": close / float(c.iloc[-21]) - 1.0, "ret60": ret60, "rs60": rs60,
        "closepos": 1.0 if rng <= 0 else float((close - l.iloc[-1]) / rng), "volr": float(v.iloc[-1] / vol_rata) if vol_rata > 0 else float("nan"),
        "nilai": float((c * v).tail(20).mean()), "lo10": float(l.tail(TRAIL_HARI).min()), "tgl": d.index[-1],
    }


def jenis_setup(f: dict) -> str | None:
    """Klasifikasi setup (hanya saham likuid). Breakout = close menembus high 20 hari SEBELUM hari ini. Pivot naik = turun >= 25%
    dari puncak 160 hari, pivot low 40 hari terbentuk 3-30 hari lalu, naik 20-60% darinya, di atas MA20, belum breakout.
    Pivot awal = sama tapi naik baru 5-20% (di uji merugi - hanya untuk dipantau)."""
    if f is None or f["nilai"] < MIN_NILAI or f["close"] < MIN_HARGA or not np.isfinite(f["atr"]) or f["atr"] <= 0:
        return None
    if f["dist20"] > 0:
        return TIPE_BREAKOUT
    if f["depth"] <= -0.25 and f["ma20r"] > 0 and 3 <= f["ds"] <= 30:
        if 0.20 <= f["gain"] <= 0.60:
            return TIPE_PIVOT
        if 0.05 <= f["gain"] < 0.20:
            return TIPE_AWAL
    return None


def stop_awal(setup: str, f: dict) -> float:
    """Breakout/Momentum: 2 ATR di bawah harga. Pivot: di bawah pivot low (-1,5%), tidak lebih jauh dari 12% di bawah harga."""
    entry = f["close"]
    if setup in (TIPE_PIVOT, TIPE_AWAL):
        return max(f["low40"] * 0.985, entry * 0.88)
    return entry - 2.0 * f["atr"]


def tick_idx(harga: float) -> int:
    """Kelipatan harga (tick size) di BEI: <200 -> 1; 200-<500 -> 2; 500-<2.000 -> 5; 2.000-<5.000 -> 10; >=5.000 -> 25."""
    return 1 if harga < 200 else 2 if harga < 500 else 5 if harga < 2000 else 10 if harga < 5000 else 25


def bulatkan_tick_atas(harga: float) -> float:
    """Bulatkan KE ATAS ke kelipatan harga yang sah, supaya stop jatuh di harga yang bisa dipesan dan batas risiko 12% tidak terlampaui
    (selisihnya paling banyak satu tick)."""
    t = tick_idx(harga)
    return float(np.ceil(harga / t - 1e-9) * t)


def keyakinan(keadaan: str, setup: str, top5_momentum: bool) -> tuple[str, str]:
    """(tingkat, bukti). 'Tinggi' HANYA untuk 5 teratas momentum 60 hari saat IHSG BULL - satu-satunya kombinasi yang selang 95%-nya
    di atas nol di uji; itu pun menang hanya ~27% (untung dari sedikit trade besar). Selebihnya Sedang/Rendah."""
    if keadaan == "BULL" and top5_momentum:
        return BUKTI[("BULL", TIPE_MOMENTUM)]
    if setup == TIPE_AWAL:
        return BUKTI_AWAL
    return BUKTI.get((keadaan, setup), BUKTI_DEFAULT)


def lot_dari_risiko(total_equity: float | None, risk_pct: float, entry: float, stop: float) -> int | None:
    """Lot murni dari risiko: (Total Equity x risiko%) / (entry - stop) / 100. TANPA batas nilai posisi - lihat lot_terbatas()."""
    if not total_equity or total_equity <= 0 or entry <= stop:
        return None
    lembar = total_equity * (risk_pct / 100.0) / (entry - stop)
    lot = int(lembar // 100)
    return lot if lot >= 1 else None


def lot_terbatas(total_equity: float | None, risk_pct: float, entry: float, stop: float, nilai_harian: float | None = None,
                 maks_posisi_pct: float | None = MAKS_POSISI_PCT, maks_likuid_pct: float | None = MAKS_LIKUID_PCT) -> tuple[int | None, str]:
    """(lot, pembatas). Lot dari risiko, lalu dipotong oleh (a) batas nilai posisi terhadap Total Equity dan (b) batas terhadap nilai
    transaksi harian saham itu. pembatas = 'Risiko' (tidak terpotong) / 'Modal' / 'Likuiditas' / '' bila lot tidak terhitung.
    Bila setelah dipotong < 1 lot -> (None, pembatas): jangan dibeli dengan aturan ini."""
    if not total_equity or total_equity <= 0 or entry <= 0 or entry <= stop:
        return None, ""
    lembar = total_equity * (risk_pct / 100.0) / (entry - stop)
    pembatas = "Risiko"
    if maks_posisi_pct and maks_posisi_pct > 0:
        batas = total_equity * (maks_posisi_pct / 100.0) / entry
        if batas < lembar:
            lembar, pembatas = batas, "Modal"
    if maks_likuid_pct and maks_likuid_pct > 0 and nilai_harian and nilai_harian > 0:
        batas = nilai_harian * (maks_likuid_pct / 100.0) / entry
        if batas < lembar:
            lembar, pembatas = batas, "Likuiditas"
    lot = int(lembar // 100)
    return (lot, pembatas) if lot >= 1 else (None, pembatas)


# ---------------------------------------------------------------- pemindaian
def cari_kandidat(price_data: dict, ihsg_df: pd.DataFrame, nama_sektor: dict | None = None, total_equity: float | None = None,
                  risk_pct: float = 1.0, sertakan_awal: bool = False, maks_posisi_pct: float | None = MAKS_POSISI_PCT,
                  maks_likuid_pct: float | None = MAKS_LIKUID_PCT) -> tuple[dict, pd.DataFrame]:
    """Return (status_ihsg, tabel kandidat). Urutan: tingkat keyakinan, lalu momentum 60 hari. Tabel kosong bila tak ada yang lolos."""
    st_ = status_ihsg(ihsg_df)
    ihc = ihsg_df["Close"] if ihsg_df is not None and not ihsg_df.empty and "Close" in ihsg_df.columns else None
    fitur = {}
    for kode, df in (price_data or {}).items():
        f = fitur_saham(df, ihc)
        if f is not None and f["nilai"] >= MIN_NILAI and f["close"] >= MIN_HARGA and np.isfinite(f["atr"]) and f["atr"] > 0:
            fitur[kode] = f
    if fitur:   # buang saham yang bar terakhirnya jauh tertinggal dari pasar (suspensi/tidak diperdagangkan): sinyalnya basi
        tgl_pasar = max(pd.Timestamp(f["tgl"]) for f in fitur.values())
        fitur = {k: f for k, f in fitur.items() if pd.Timestamp(f["tgl"]) >= tgl_pasar - pd.Timedelta(days=BATAS_BASI_HARI)}
    top5 = set(sorted(fitur, key=lambda k: fitur[k]["ret60"], reverse=True)[:5])
    ret60_urut = pd.Series({k: fitur[k]["ret60"] for k in fitur}).rank(pct=True) if fitur else pd.Series(dtype=float)
    rows = []
    for kode, f in fitur.items():
        setup = jenis_setup(f)
        adalah_top5 = kode in top5
        if setup is None and st_["keadaan"] == "BULL" and adalah_top5:
            setup = TIPE_MOMENTUM
        if setup is None or (setup == TIPE_AWAL and not sertakan_awal):
            continue
        sl = bulatkan_tick_atas(stop_awal(setup, f))
        entry = f["close"]
        if sl >= entry:
            continue
        tingkat, bukti = keyakinan(st_["keadaan"], setup, adalah_top5)
        risiko = (entry - sl) / entry
        lot, pembatas = lot_terbatas(total_equity, risk_pct, entry, sl, f["nilai"], maks_posisi_pct, maks_likuid_pct)
        belum_breakout = (f"Belum: {abs(f['dist20']) * 100:.1f}% di bawah high 20 hari (Rp{f['hi20p']:,.0f})" if f["dist20"] <= 0
                          else f"Sudah: close {f['dist20'] * 100:.1f}% di atas high 20 hari (Rp{f['hi20p']:,.0f})")
        rows.append({
            "Kode": kode, "Setup": setup, "Breakout?": belum_breakout, "Jarak High 20h %": round(f["dist20"] * 100, 1), "Keyakinan": tingkat, "Top-5 Momentum": "Ya" if adalah_top5 else "",
            "Harga": entry, "Stop Awal": round(sl, 0), "Risiko %": round(risiko * 100, 1),
            "Risiko Lebar": "⚠️" if risiko > BATAS_RISIKO_LEBAR else "",
            "Trailing (low 10 hari)": round(f["lo10"], 0), "Lot": lot, "Lot Dibatasi Oleh": pembatas,
            "Nilai Posisi (Rp)": round(lot * 100 * entry, 0) if lot else None,
            "Rugi bila Stop (Rp)": round(lot * 100 * (entry - round(sl, 0)), 0) if lot else None,   # pakai Stop yang tampil (dibulatkan)
            "Naik dari Pivot %": round(f["gain"] * 100, 1), "Umur Pivot (hari)": f["ds"], "Pivot Low": round(f["low40"], 0),
            "Momentum 60h %": round(f["ret60"] * 100, 1), "Peringkat Momentum": round(float(ret60_urut.get(kode, np.nan)) * 100, 0),
            "RS vs IHSG 60h %": round(f["rs60"] * 100, 1), "Volume x": round(f["volr"], 2) if np.isfinite(f["volr"]) else np.nan,
            "ATR %": round(f["atrp"] * 100, 1), "Nilai Transaksi (Rp M)": round(f["nilai"] / 1e9, 1), "Bukti": bukti,
            "Tgl Data": pd.Timestamp(f["tgl"]).date(),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return st_, out
    if nama_sektor:
        out.insert(1, "Sektor", out["Kode"].map(nama_sektor))
    out["_u"] = out["Keyakinan"].map(URUT_TINGKAT)
    out = out.sort_values(["_u", "Momentum 60h %"], ascending=[True, False]).drop(columns="_u").reset_index(drop=True)
    return st_, out


# ---------------------------------------------------------------- penjelasan bahasa sehari-hari
def status_ringkas(row) -> str:
    """Satu label pendek untuk kolom 'Status' (pengganti istilah teknis)."""
    setup = row["Setup"]
    jarak = row.get("Jarak High 20h %", np.nan)
    if setup == TIPE_MOMENTUM:
        return "🚀 Momentum terkuat"
    if setup == TIPE_BREAKOUT:
        return "✅ Sudah breakout"
    if setup in (TIPE_PIVOT, TIPE_AWAL):
        tambah = f" ({abs(float(jarak)):.1f}% lagi)" if pd.notna(jarak) else ""
        return ("⏳ Naik dari dasar" if setup == TIPE_PIVOT else "👀 Baru naik dari dasar") + ", belum breakout" + tambah
    return str(setup)


def contoh_batas_rugi(harga: float, stop: float, lo10: float | None = None) -> str:
    """Contoh PENGANDAIAN (bukan ramalan) jalannya batas rugi yang ikut naik, memakai harga beli dan stop saham itu. Angka lain diturunkan dari
    harga beli dengan pengali tetap supaya contoh selalu masuk akal. Batas hanya naik; keluar saat harga menyentuh batas. Bila titik terendah 10 hari
    saat ini masih di bawah stop awal (kasus umum pivot naik), ditunjukkan bahwa batas TIDAK ikut turun ke sana."""
    def rp(x: float) -> str:
        return f"Rp{x:,.0f}"

    def pct(x: float) -> str:
        return f"{(x / harga - 1) * 100:+.0f}%"
    naik1, bawah1 = harga * 1.31, harga * 1.08      # harga naik 31%; titik terendah 10 hari terakhir ikut naik ke +8% dari harga beli
    naik2, bawah2 = harga * 1.48, harga * 1.25
    baris = [f"*Ini pengandaian supaya mudah dibayangkan, bukan ramalan harga.* Anda beli di {rp(harga)}, batas rugi awal {rp(stop)}.", ""]
    if lo10 is not None and lo10 <= stop:
        baris.append(f"- **Hari-hari awal.** Titik terendah 10 hari terakhir ({rp(lo10)}) masih di bawah batas awal. Batas **tetap {rp(stop)}**, tidak ikut turun ke {rp(lo10)}.")
    baris += [
        f"- **Harga naik ke {rp(naik1)}.** Dasar lama sudah lewat dari 10 hari, titik terendah 10 hari terakhir kini {rp(bawah1)}, lebih tinggi dari batas awal. "
        f"Batas rugi **naik ke {rp(bawah1)}**. Kalau harga lalu turun dan kena batas ini, Anda keluar dengan untung sekitar {pct(bawah1)}, bukan rugi.",
        f"- **Harga naik lagi ke {rp(naik2)}.** Titik terendah 10 hari kini {rp(bawah2)}. Batas rugi **naik ke {rp(bawah2)}** (untung terkunci sekitar {pct(bawah2)}).",
        f"- **Harga turun sampai {rp(bawah2)}.** Batas kena, Anda jual. Hasilnya sekitar {pct(bawah2)} (belum termasuk biaya jual-beli).",
        "",
        f"**Kalau harga justru langsung turun** dan tidak pernah naik, batas tetap di {rp(stop)}. Anda jual di sana dan rugi sekitar {abs(stop / harga - 1) * 100:.0f}%.",
    ]
    return "\n".join(baris)


def penjelasan_kandidat(row, keadaan: str) -> dict:
    """Penjelasan bahasa sehari-hari untuk satu kandidat (dipakai kartu rincian). Isinya HANYA fakta dari data + bukti uji;
    tanpa dugaan arah harga. Kunci: 'kenapa', 'rencana' (markdown berbutir), 'hati_hati' (daftar), 'bukti'."""
    setup = row["Setup"]
    harga, stop = float(row["Harga"]), float(row["Stop Awal"])
    risiko = float(row["Risiko %"])
    if setup == TIPE_BREAKOUT:
        vol = row.get("Volume x", np.nan)
        kenapa = ("Harga baru saja naik melewati titik tertinggi 20 hari terakhir" +
                  (f", dengan volume {float(vol):.1f} kali dari biasanya. " if pd.notna(vol) else ". ") +
                  f"Dalam 60 hari harga naik {float(row['Momentum 60h %']):+.0f}% (IHSG {float(row['Momentum 60h %']) - float(row['RS vs IHSG 60h %']):+.0f}%).")
    elif setup == TIPE_MOMENTUM:
        kenapa = (f"Salah satu dari 5 saham yang naik paling kencang dalam 60 hari terakhir ({float(row['Momentum 60h %']):+.0f}%), saat IHSG sedang di atas rata-rata 200 harinya. "
                  "Ini mengikuti kenaikan yang sudah berjalan, bukan menebak titik balik.")
    else:
        kenapa = (f"Harga sempat turun jauh, lalu berhenti turun di Rp{float(row['Pivot Low']):,.0f} ({int(row['Umur Pivot (hari)'])} hari lalu) dan sejak itu naik "
                  f"{float(row['Naik dari Pivot %']):.0f}%. Harga sekarang di atas rata-rata 20 hari terakhir, tanda tren pendeknya naik. "
                  f"Belum menembus titik tertinggi 20 hari: kurang {abs(float(row['Jarak High 20h %'])):.1f}% lagi.")
    lo10 = float(row["Trailing (low 10 hari)"])
    if lo10 <= stop:
        langkah3 = (f"**3. Batas rugi ikut naik kalau harga naik.** Batas baru = harga terendah 10 hari terakhir, tetapi hanya dipakai kalau lebih tinggi dari batas sekarang. "
                    f"Saat ini harga terendah 10 hari Rp{lo10:,.0f}, masih di bawah Rp{stop:,.0f}, jadi batas tetap Rp{stop:,.0f} dulu. Batas tidak pernah diturunkan.")
    else:
        langkah3 = (f"**3. Batas rugi ikut naik kalau harga naik.** Saat ini harga terendah 10 hari terakhir Rp{lo10:,.0f}, sudah di atas Rp{stop:,.0f}. "
                    f"Jadi mulai hari kedua setelah masuk, batas naik ke sekitar Rp{lo10:,.0f} lalu terus mengikuti harga terendah 10 hari. Batas tidak pernah diturunkan.")
    rencana = (f"**1. Beli di harga buka hari bursa berikutnya.** Harga sekarang Rp{harga:,.0f}, jadi perkiraan beli sekitar itu.\n\n"
               f"**2. Pasang batas rugi (stop) di Rp{stop:,.0f}.** Kalau harga turun sampai situ, jual. Ruginya sekitar {risiko:.1f}% (belum termasuk biaya jual-beli).\n\n"
               f"{langkah3}\n\n"
               "**4. Tidak ada target jual.** Biarkan naik. Keluar hanya kalau batas rugi kena, atau sudah 90 hari.")
    peringatan = []
    if risiko > BATAS_RISIKO_LEBAR * 100:
        peringatan.append(f"Jarak batas rugi {risiko:.1f}% termasuk jauh. Beli lebih sedikit lot supaya rugi tetap sesuai batas yang Anda tetapkan.")
    if keadaan == "BEAR":
        peringatan.append("IHSG masih turun atau mendatar. Di pengujian, pada kondisi ini tidak ada keunggulan.")
    if keadaan == "REBOUND":
        peringatan.append("IHSG baru mulai memantul dan contoh sejarahnya sedikit (sekitar 10 kali). Kalau IHSG ditutup di bawah dasar pantulannya, jangan tambah posisi baru.")
    if float(row.get("ATR %", 0) or 0) >= 6:
        peringatan.append(f"Harga saham ini bergerak lincah (rata-rata {float(row['ATR %']):.1f}% per hari), jadi batas rugi mudah tersentuh.")
    peringatan.append("Dari 10 transaksi, rata-rata hanya 2-3 yang untung. Untungnya datang dari sedikit transaksi yang naik besar. Rugi 5-8 kali berturut-turut itu wajar.")
    return {"kenapa": kenapa, "rencana": rencana, "contoh": contoh_batas_rugi(harga, stop, lo10), "hati_hati": peringatan, "bukti": str(row.get("Bukti", ""))}


# ---------------------------------------------------------------- rencana beli: batas jumlah posisi dan total risiko
MAKS_POSISI_RENCANA = 5       # pengaman pilihan penulis (sama dgn batas posisi baru/hari di auto_run), BUKAN hasil uji
MAKS_RISIKO_TOTAL_PCT = 5.0   # total "rugi bila stop" semua posisi rencana <= 5% Total Equity (5 posisi x 1%); BUKAN hasil uji
MAKS_PER_SEKTOR = 2           # saham sesektor cenderung turun bersamaan
TINGKAT_RENCANA = ("Tinggi", "Sedang")   # 'Rendah' = di uji tidak ada keunggulan -> tidak masuk rencana


def pilih_portofolio(tabel: pd.DataFrame, total_equity: float | None, maks_posisi: int = MAKS_POSISI_RENCANA,
                     maks_risiko_total_pct: float = MAKS_RISIKO_TOTAL_PCT, maks_per_sektor: int = MAKS_PER_SEKTOR,
                     tingkat: tuple = TINGKAT_RENCANA) -> pd.DataFrame:
    """Tambah kolom 'Urutan Beli' (1, 2, ... atau '') = nama mana yang masuk RENCANA, mengikuti urutan tabel (keyakinan, lalu momentum).
    Aturan (semua pengaman, bukan hasil uji): hanya tingkat `tingkat`; harus punya Lot (>= 1 setelah batas nilai posisi); maks `maks_posisi` nama;
    maks `maks_per_sektor` per sektor; jumlah 'Rugi bila Stop' <= maks_risiko_total_pct % Total Equity; jumlah nilai posisi <= Total Equity
    (tanpa utang). Nama yang membuat batas terlewati dilewati, nama berikutnya yang lebih kecil masih bisa masuk. Tanpa Total Equity: tidak ada rencana."""
    out = tabel.copy()
    out["Urutan Beli"] = ""
    if out.empty or not total_equity or total_equity <= 0 or "Lot" not in out.columns:
        return out
    anggaran_risiko = total_equity * maks_risiko_total_pct / 100.0
    pakai_risiko = pakai_nilai = 0.0
    per_sektor: dict = {}
    n = 0
    for i, r in out.iterrows():
        if n >= maks_posisi:
            break
        if r["Keyakinan"] not in tingkat or pd.isna(r["Lot"]):
            continue
        sek = r["Sektor"] if "Sektor" in out.columns else None
        if sek is not None and pd.notna(sek) and per_sektor.get(sek, 0) >= maks_per_sektor:
            continue
        rugi, nilai = float(r["Rugi bila Stop (Rp)"]), float(r["Nilai Posisi (Rp)"])
        if pakai_risiko + rugi > anggaran_risiko or pakai_nilai + nilai > total_equity:
            continue
        n += 1
        pakai_risiko += rugi; pakai_nilai += nilai
        if sek is not None and pd.notna(sek):
            per_sektor[sek] = per_sektor.get(sek, 0) + 1
        out.at[i, "Urutan Beli"] = str(n)
    return out


def ringkas_portofolio(tabel: pd.DataFrame, total_equity: float | None) -> dict | None:
    """Ringkasan rencana: jumlah nama, total nilai posisi, total rugi bila semua stop kena (Rp dan % Total Equity). None bila tidak ada rencana."""
    if tabel is None or tabel.empty or "Urutan Beli" not in tabel.columns or not total_equity:
        return None
    r = tabel[tabel["Urutan Beli"] != ""]
    if r.empty:
        return None
    nilai = float(r["Nilai Posisi (Rp)"].sum()); rugi = float(r["Rugi bila Stop (Rp)"].sum())
    return {"n": len(r), "kode": list(r["Kode"]), "nilai": nilai, "nilai_pct": nilai / total_equity * 100, "rugi": rugi, "rugi_pct": rugi / total_equity * 100}


# ---------------------------------------------------------------- forward test mandiri (dua sistem diuji bersama)
SISTEM_PELUANG = "Peluang"
SISTEM_KANDIDAT = "Kandidat lama"
KOLOM_LOG_WAJIB = ["Tanggal Sinyal", "Kode", "Setup", "Keadaan IHSG", "Keyakinan", "Entry Acuan", "Stop Awal"]  # log lama (tanpa 'Sistem')
KOLOM_LOG = ["Tanggal Sinyal", "Sistem"] + KOLOM_LOG_WAJIB[1:]


def buat_log(kandidat: pd.DataFrame, status: dict, sistem: str = SISTEM_PELUANG) -> pd.DataFrame:
    """Baris log (untuk diunduh & disimpan user). Satu baris per kandidat, tanggal sinyal = tanggal data bar terakhir saham."""
    if kandidat is None or kandidat.empty:
        return pd.DataFrame(columns=KOLOM_LOG)
    return pd.DataFrame({
        "Tanggal Sinyal": pd.to_datetime(kandidat["Tgl Data"]).dt.strftime("%Y-%m-%d"), "Sistem": sistem, "Kode": kandidat["Kode"],
        "Setup": kandidat["Setup"], "Keadaan IHSG": status.get("keadaan", "TANPA DATA"), "Keyakinan": kandidat["Keyakinan"],
        "Entry Acuan": kandidat["Harga"], "Stop Awal": kandidat["Stop Awal"]})[KOLOM_LOG]


def buat_log_kandidat_lama(cands: pd.DataFrame, status: dict, price_data: dict) -> pd.DataFrame:
    """Log untuk daftar Kandidat Swing LAMA (kolom Saham/Entry/Stop Loss dari build_trade_candidates) supaya diuji dengan aturan keluar
    yang SAMA (stop awal + trailing low 10 hari, tanpa target). Stop Awal = Stop Loss milik sistem lama. Tanggal sinyal = bar terakhir
    saham. Daftar yang kosong (mis. IHSG Bearish dan Mode Pemulihan mati) = tidak ada baris: memang tidak ada sinyal."""
    if cands is None or cands.empty:
        return pd.DataFrame(columns=KOLOM_LOG)
    rows = []
    for _, r in cands.iterrows():
        df = (price_data or {}).get(str(r["Saham"]))
        if df is None or df.empty:
            continue
        rows.append({"Tanggal Sinyal": pd.Timestamp(df.index[-1]).strftime("%Y-%m-%d"), "Sistem": SISTEM_KANDIDAT, "Kode": r["Saham"],
                     "Setup": "Swing lama (breakout + RR)", "Keadaan IHSG": status.get("keadaan", "TANPA DATA"), "Keyakinan": "-",
                     "Entry Acuan": float(r["Entry"]), "Stop Awal": float(r["Stop Loss"])})
    return pd.DataFrame(rows, columns=KOLOM_LOG)


def simulasi_posisi(df: pd.DataFrame, tgl_sinyal, stop: float, maks_hari: int = MAKS_HARI, biaya: float = BIAYA_PP, selip: float = SELIP) -> dict:
    """Simulasikan satu posisi dgn aturan yang diuji: masuk di BUKA bar setelah tgl_sinyal; stop awal tetap pada hari masuk, lalu
    stop naik mengikuti low 10 hari sebelumnya (tidak pernah turun); buka <= stop -> keluar di buka (gap); low <= stop -> keluar di stop;
    bar ke-`maks_hari` -> keluar di close. Return status TUTUP / OPEN (belum keluar, nilai ke harga terakhir) / BELUM MASUK / TIDAK VALID."""
    if df is None or df.empty:
        return {"status": "TANPA DATA"}
    d = df[["Open", "High", "Low", "Close"]].astype(float).dropna().sort_index()
    d = d[~d.index.duplicated()]
    pos = int(d.index.searchsorted(pd.Timestamp(tgl_sinyal).normalize(), side="right"))
    if pos >= len(d):
        return {"status": "BELUM MASUK"}
    o, h, l, c = d["Open"].values, d["High"].values, d["Low"].values, d["Close"].values
    entry = float(o[pos]); ru = entry - float(stop)
    if not (ru > 0):
        return {"status": "TIDAK VALID", "entry": entry}
    sl = float(stop); keluar = None; hari = 0; alasan = ""
    ujung = min(pos + maks_hari - 1, len(d) - 1)
    for j in range(pos, ujung + 1):
        k = j - pos + 1
        if k >= 2:
            sl = max(sl, float(l[max(0, j - TRAIL_HARI):j].min()))
            if o[j] <= sl:
                keluar, hari, alasan = float(o[j]), k, "stop (gap)"; break
        if l[j] <= sl:
            keluar, hari, alasan = sl, k, "stop"; break
        if k == maks_hari:
            keluar, hari, alasan = float(c[j]), k, "batas hari"; break
    status = "TUTUP"
    if keluar is None:
        status, keluar, hari, alasan = "OPEN", float(c[ujung]), ujung - pos + 1, "belum keluar"
    bersih = (keluar / entry - 1.0) - biaya - 2.0 * selip
    return {"status": status, "tgl_masuk": d.index[pos].date(), "entry": entry, "keluar": keluar, "hari": hari, "alasan": alasan,
            "pct": bersih * 100.0, "R": bersih / (ru / entry), "stop_kini": sl}


def _ringkas(t: pd.DataFrame, n_open: int) -> dict:
    n = len(t); menang = int((t["pct"] > 0).sum()) if n else 0
    lo, hi = wilson(menang, n)
    w = t.loc[t["pct"] > 0, "pct"].sum(); ls = -t.loc[t["pct"] <= 0, "pct"].sum()
    return {"N Tutup": n, "N Open": n_open, "Win Rate %": round(menang / n * 100, 1) if n else np.nan,
            "WR CI Bawah %": round(lo * 100, 0) if n else np.nan, "WR CI Atas %": round(hi * 100, 0) if n else np.nan,
            "Rata2 %": round(float(t["pct"].mean()), 2) if n else np.nan, "Median %": round(float(t["pct"].median()), 2) if n else np.nan,
            "Rata2 R": round(float(t["R"].mean()), 2) if n else np.nan,
            "Profit Factor": (round(w / ls, 2) if ls > 0 else (np.inf if w > 0 else np.nan)) if n else np.nan, "Status Data": status_data(n)}


def evaluasi_log(log_df: pd.DataFrame, price_data: dict, **kw) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(rincian per kandidat, ringkasan per Sistem x Setup x Keadaan IHSG). Log lama tanpa kolom 'Sistem' dianggap sistem Peluang.
    Ringkasan hanya memakai posisi TUTUP; OPEN dihitung terpisah."""
    if log_df is None or log_df.empty:
        return pd.DataFrame(), pd.DataFrame()
    log_df = log_df.copy()
    if "Sistem" not in log_df.columns:
        log_df["Sistem"] = SISTEM_PELUANG
    log_df["Sistem"] = log_df["Sistem"].fillna(SISTEM_PELUANG)
    rows = []
    for _, r in log_df.iterrows():
        res = simulasi_posisi((price_data or {}).get(str(r["Kode"])), r["Tanggal Sinyal"], float(r["Stop Awal"]), **kw)
        rows.append({**{k: r[k] for k in KOLOM_LOG if k in r.index}, **res})
    det = pd.DataFrame(rows)
    for kol in ("pct", "R"):
        if kol not in det.columns:  # semua posisi BELUM MASUK / TANPA DATA
            det[kol] = np.nan
    ring = []
    for (sistem, setup, ke), g in det.groupby(["Sistem", "Setup", "Keadaan IHSG"]):
        ring.append({"Sistem": sistem, "Setup": setup, "Keadaan IHSG": ke,
                     **_ringkas(g[g["status"] == "TUTUP"], int((g["status"] == "OPEN").sum()))})
    return det, pd.DataFrame(ring)


def bandingkan_sistem(det: pd.DataFrame) -> pd.DataFrame:
    """Satu baris per Sistem (semua setup/keadaan digabung) + selisih rata-rata R. Hanya angka; tidak menyatakan pemenang bila N kecil
    (kolom 'Status Data' dari scorecard.status_data). Dua sistem dinilai pada aturan keluar yang sama sehingga adil dibandingkan."""
    if det is None or det.empty or "Sistem" not in det.columns:
        return pd.DataFrame()
    rows = []
    for sistem, g in det.groupby("Sistem"):
        rows.append({"Sistem": sistem, "N Sinyal": len(g), "Total R": round(float(g.loc[g["status"] == "TUTUP", "R"].sum()), 2),
                     **_ringkas(g[g["status"] == "TUTUP"], int((g["status"] == "OPEN").sum()))})
    return pd.DataFrame(rows).sort_values("Sistem").reset_index(drop=True)


def susun_log_gabungan(price_data: dict, ihsg_df: pd.DataFrame, cands_lama: pd.DataFrame | None, nama_sektor: dict | None = None) -> pd.DataFrame:
    """Log harian dua sistem (Peluang + Kandidat lama) dari data yang sama - dipakai skrip terjadwal. Peluang: semua tingkat keyakinan,
    tanpa filter tampilan dan tanpa Total Equity (log hanya butuh entry & stop)."""
    st_, tabel = cari_kandidat(price_data, ihsg_df, nama_sektor=nama_sektor)
    return pd.concat([buat_log(tabel, st_), buat_log_kandidat_lama(cands_lama, st_, price_data)], ignore_index=True)


# ---------------------------------------------------------------- pantauan pasar (meniru preset Top Gainer / Top Value / Top Volume)
# Permintaan user 2026-12-07: saham seperti UVCR/RMKO/BOBA naik tinggi dan muncul di Top Gainer Stockbit, tetapi tidak di kandidat kita.
# Preset Stockbit hanya PERINGKAT kejadian hari ini, bukan prediksi. Bagian ini menampilkan daftar yang sama, tetapi tiap nama diberi
# label dari uji historis (2014-2026, beli di buka besok setelah naik >=10% dengan volume >=2x dan tutup dekat high, bersih biaya + selip).
# Murni tampilan: TIDAK menjadi kandidat, TIDAK masuk log/jurnal.
DAFTAR_PANTAUAN = ("Top Gainer", "Top Value", "Top Volume")
LABEL_SEPI = "Sepi"
LABEL_REBOUND = "Rebound dalam"
LABEL_PUNCAK = "Dekat puncak"
LABEL_CAMPUR = "Campuran"
DD_REBOUND_DALAM = -0.40
DD_DEKAT_PUNCAK = -0.20
BUKTI_PANTAUAN = {
    LABEL_SEPI: ("Rugi", "nilai transaksi rata-rata di bawah Rp5 miliar/hari. Di uji, yang Rp1-5 miliar rata-rata rugi 2,7% dalam 5 hari setelah naik >=10% "
                         "(selang 95% -3,8 s/d -1,5); di bawah Rp1 miliar tidak bisa diuji. Biaya dan selip besar, sulit keluar. Jangan dibeli."),
    LABEL_REBOUND: ("Rugi", "sebelum naik sudah turun >=40% dari puncak 52 minggu. Di uji, setelah naik >=10% rata-rata rugi 1,9% dalam 5 hari "
                            "(selang 95% -3,6 s/d -0,1). Pantulan dari dasar dalam cenderung gagal bila dikejar."),
    LABEL_PUNCAK: ("Positif kecil", "sebelum naik masih dekat puncak (kurang dari 20% di bawahnya). Di uji, setelah naik >=10% rata-rata +2,3% dalam 5 hari "
                                   "(selang 95% +0,4 s/d +4,5). Salah satu dari banyak kelompok yang diuji, jadi belum pasti."),
    LABEL_CAMPUR: ("Belum ada bukti", "jarak puncak 20-40% atau data kurang. Tidak ada bukti uji untuk kelompok ini."),
}


def label_pantauan(nilai20: float, dd52: float | None) -> tuple[str, str, str]:
    """(label, arah bukti, uraian). nilai20 = nilai transaksi rata-rata 20 hari SEBELUM hari ini (Rp); dd52 = jarak close kemarin ke puncak 52 minggu (-0,4 = 40% di bawah)."""
    if not np.isfinite(nilai20) or nilai20 < MIN_NILAI:
        lab = LABEL_SEPI
    elif dd52 is None or not np.isfinite(dd52):
        lab = LABEL_CAMPUR
    elif dd52 <= DD_REBOUND_DALAM:
        lab = LABEL_REBOUND
    elif dd52 > DD_DEKAT_PUNCAK:
        lab = LABEL_PUNCAK
    else:
        lab = LABEL_CAMPUR
    return (lab, *BUKTI_PANTAUAN[lab])


def pantauan_pasar(price_data: dict, kode_peluang=None, nama_sektor: dict | None = None, top_n: int = 15) -> dict:
    """Tiga daftar peringkat hari bursa terbaru: Top Gainer (% naik), Top Value (nilai transaksi hari ini), Top Volume (jumlah lembar).
    Hanya saham yang punya bar pada tanggal pasar terbaru, harga >= MIN_HARGA, dan minimal 22 bar. Tiap baris diberi label + bukti uji."""
    kode_peluang = set(kode_peluang or [])
    baris = []
    for kode, df in (price_data or {}).items():
        if df is None or df.empty or len(df) < 22 or not {"Close", "Volume"}.issubset(df.columns):
            continue
        c = df["Close"].astype(float).to_numpy(); v = df["Volume"].astype(float).to_numpy()
        if not np.isfinite(c[-1]) or not np.isfinite(c[-2]) or c[-2] <= 0 or c[-1] < MIN_HARGA or not np.isfinite(v[-1]):
            continue
        vol_rata = float(np.nanmean(v[-21:-1]))
        nilai20 = float(np.nanmean(c[-21:-1] * v[-21:-1]))                  # SEBELUM hari ini (sama dengan yang diuji)
        riwayat = c[max(0, len(c) - 253):-1]                                # sampai kemarin, maks 252 bar
        dd52 = float(c[-2] / np.nanmax(riwayat) - 1) if len(riwayat) >= 120 and np.isfinite(c[-2]) else None
        lab, arah, uraian = label_pantauan(nilai20, dd52)
        baris.append({"Kode": kode, "_tgl": pd.Timestamp(df.index[-1]), "Harga": float(c[-1]), "Naik %": round((c[-1] / c[-2] - 1) * 100, 1),
                      "Volume x": round(float(v[-1]) / vol_rata, 1) if vol_rata > 0 else np.nan,
                      "Volume (lot)": float(v[-1]) / 100, "Nilai Hari Ini (Rp M)": round(float(c[-1] * v[-1]) / 1e9, 1),
                      "Nilai Rata-rata 20h (Rp M)": round(nilai20 / 1e9, 1),
                      "Jarak Puncak Sebelum Naik %": round(dd52 * 100, 0) if dd52 is not None else np.nan,
                      "Label": lab, "Arah Bukti": arah, "Kandidat Peluang": "Ya" if kode in kode_peluang else "", "Bukti": uraian})
    kosong = {n: pd.DataFrame() for n in DAFTAR_PANTAUAN}
    if not baris:
        return kosong
    t = pd.DataFrame(baris)
    t = t[t["_tgl"] == t["_tgl"].max()].drop(columns="_tgl")               # hanya yang diperdagangkan di hari bursa terbaru
    if nama_sektor:
        t.insert(1, "Sektor", t["Kode"].map(nama_sektor))
    urut = {"Top Gainer": "Naik %", "Top Value": "Nilai Hari Ini (Rp M)", "Top Volume": "Volume (lot)"}
    return {n: t.sort_values(k, ascending=False).head(top_n).reset_index(drop=True) for n, k in urut.items()}
