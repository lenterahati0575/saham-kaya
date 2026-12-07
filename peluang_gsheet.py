"""Log harian tab Peluang di Google Sheets (worksheet TERPISAH "LOG_PELUANG") - dipakai skrip terjadwal peluang_log_harian.py dan tab Peluang.

Sengaja TIDAK menyentuh worksheet POSISI (jurnal TP/SL lama): aturan keluar Peluang = stop awal + trailing low 10 hari tanpa target, tidak cocok dengan jurnal itu.
Fungsi inti menerima objek worksheet (get_all_values / append_rows) supaya bisa diuji tanpa jaringan.
"""
import pandas as pd

import peluang as pel

SHEET_NAME = "LOG_PELUANG"
HEADERS = pel.KOLOM_LOG + ["Dicatat Pada"]
KUNCI = ["Tanggal Sinyal", "Sistem", "Kode", "Setup"]


def _kunci_baris(tgl, sistem, kode, setup) -> tuple:
    return (str(tgl).strip(), str(sistem).strip(), str(kode).strip(), str(setup).strip())


def catat_baru(ws, log_df: pd.DataFrame, waktu: str) -> int:
    """Tambahkan baris log yang BELUM ada (kunci: Tanggal Sinyal + Sistem + Kode + Setup) - aman dipanggil berulang. Return jumlah baris baru.
    Nilai ditulis sebagai teks/angka apa adanya (RAW) supaya tanggal tidak berubah format."""
    if log_df is None or log_df.empty:
        return 0
    nilai = ws.get_all_values()
    ada = set()
    if nilai:
        kepala = nilai[0]
        ix = [kepala.index(k) for k in KUNCI if k in kepala]
        if len(ix) == len(KUNCI):
            ada = {_kunci_baris(*[b[i] if i < len(b) else "" for i in ix]) for b in nilai[1:]}
    baru = []
    for _, r in log_df.iterrows():
        if _kunci_baris(r["Tanggal Sinyal"], r["Sistem"], r["Kode"], r["Setup"]) in ada:
            continue
        ada.add(_kunci_baris(r["Tanggal Sinyal"], r["Sistem"], r["Kode"], r["Setup"]))
        baru.append([str(r["Tanggal Sinyal"]), str(r["Sistem"]), str(r["Kode"]), str(r["Setup"]), str(r["Keadaan IHSG"]), str(r["Keyakinan"]),
                     float(r["Entry Acuan"]), float(r["Stop Awal"]), waktu])
    if baru:
        ws.append_rows(baru, value_input_option="RAW")
    return len(baru)


def baca_log(ws) -> pd.DataFrame:
    """Seluruh log dari worksheet sebagai DataFrame berkolom KOLOM_LOG (angka dikonversi)."""
    nilai = ws.get_all_values()
    if len(nilai) < 2:
        return pd.DataFrame(columns=pel.KOLOM_LOG)
    df = pd.DataFrame(nilai[1:], columns=nilai[0])
    for k in pel.KOLOM_LOG:
        if k not in df.columns:
            return pd.DataFrame(columns=pel.KOLOM_LOG)
    df = df[pel.KOLOM_LOG].copy()
    df["Entry Acuan"] = pd.to_numeric(df["Entry Acuan"], errors="coerce")
    df["Stop Awal"] = pd.to_numeric(df["Stop Awal"], errors="coerce")
    return df.dropna(subset=["Entry Acuan", "Stop Awal"]).reset_index(drop=True)


def buka_worksheet(sh, error_tidak_ada: type = Exception):
    """Ambil worksheet LOG_PELUANG; buat (dengan header) bila belum ada. `error_tidak_ada` = gspread.WorksheetNotFound pada pemakaian nyata."""
    try:
        return sh.worksheet(SHEET_NAME)
    except error_tidak_ada:
        ws = sh.add_worksheet(title=SHEET_NAME, rows=2000, cols=len(HEADERS))
        ws.append_row(HEADERS, value_input_option="RAW")
        return ws


def _sheet():
    """Spreadsheet milik pengguna (secrets GOOGLE_SHEET_ID) lewat klien yang sama dengan jurnal lama."""
    import streamlit as st
    import gspread
    import gsheet_journal as gj
    return gj._get_client().open_by_key(st.secrets["GOOGLE_SHEET_ID"]), gspread.exceptions.WorksheetNotFound


def catat_log_harian(log_df: pd.DataFrame, waktu: str) -> int:
    sh, nf = _sheet()
    return catat_baru(buka_worksheet(sh, nf), log_df, waktu)


def muat_log() -> pd.DataFrame:
    sh, nf = _sheet()
    return baca_log(buka_worksheet(sh, nf))
