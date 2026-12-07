import streamlit as st
from tutorial import show_tutorial
import streamlit.components.v1 as components
import pandas as pd
import plotly.graph_objects as go
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

WIB = ZoneInfo("Asia/Jakarta")
import math
import numpy as np
from scipy import stats
from scipy.stats import norm
from screener import (DEFAULT_PARAMS, load_ticker_universe, get_price_history_with_report, build_screener_table,
                      build_trade_candidates, build_simple_candidates, build_vcp_candidates, build_v_shape_candidates,
                      fetch_ihsg_history, market_regime, _donchian_levels, fetch_index_snapshot, ihsg_seasonality,
                      detect_open_ihsg_gaps, ihsg_gap_fill_stats, fetch_fundamental_snapshot,
                      build_rebound_berkualitas, arb_limit_pct, tambah_fundamental_arb,
                      keadaan_ihsg_crash, rencana_crash, build_crash_blue_chips, build_saham_tahan_banting,
                      status_pivot_low, tanggal_siklus, market_regime_pemulihan, REBOUND_PEMULIHAN_PCT,
                      FAKTOR_UKURAN_PEMULIHAN, TIPE_SWING_PEMULIHAN, MAKS_POSISI_BARU_PEMULIHAN)
from scorecard import papan_skor
import peluang as pel
from telegram_notify import send_telegram_message, format_watchlist_message
from datetime import date as _date_cls
_date_2027 = _date_cls(2027, 1, 1)
import gsheet_journal as gj
import simple_journal
import indicators as ind
import calculators as calc
import sectors as sec
import real_journal as rj
import equity as eq

st.set_page_config(page_title="IDX Screener Dashboard", page_icon="📈", layout="wide")

def _check_auth() -> bool:
    app_password = st.secrets.get("APP_PASSWORD", "")
    if not app_password:
        st.warning("⚠️ Dashboard ini belum terkunci. `APP_PASSWORD` belum diisi di Settings > Secrets.")
        return True
    if st.session_state.get("_authenticated", False):
        return True
    st.title("🔒 IDX Screener Dashboard")
    st.caption("Dashboard ini berisi data trading pribadi. Masukkan password untuk melanjutkan.")
    with st.form("_login_form"):
        pw = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Masuk", type="primary")
        if submitted:
            if pw == app_password:
                st.session_state["_authenticated"] = True
                st.rerun()
            else:
                st.error("Password salah.")
    return False

if not _check_auth():
    st.stop()

components.html("""
<script>
(function() {
try {
const doc = window.parent.document;
if (!window.parent.__autoSelectNumberInputs) {
window.parent.__autoSelectNumberInputs = true;
doc.addEventListener('focusin', function(e) {
if (e.target && e.target.tagName === 'INPUT' && e.target.type === 'number') {
e.target.select();
}
});
}
} catch (err) { }
})();
</script>
""", height=0)

def to_csv_excel_id(df: pd.DataFrame) -> bytes:
    """CSV yang terbuka RAPI kalau di-download lalu dibuka langsung di Excel (user:
    "saya mau download csv langsung ke excel") - BUKAN cuma soal locale ID (yang pakai
    titik-koma sbg pemisah kolom, koma sbg desimal, kebalikan dari CSV standar), tapi
    JUGA karena banyak kolom tabel di app ini SUDAH diformat jadi teks pakai koma sbg
    pemisah ribuan ("Rp1,234,567", "12.34%") - kalau CSV-nya SENDIRI dipisah pakai koma
    juga, Excel salah pecah SETIAP koma di dalam angka itu jadi kolom terpisah, bukan
    cuma soal locale. Titik-koma (;) sbg pemisah menghindari ambiguitas itu SEKALIGUS -
    aman dibuka locale ID MAUPUN saat isi sel mengandung koma. `encoding="utf-8-sig"`
    (BOM) supaya Excel deteksi UTF-8 dgn benar - tanpa ini simbol/emoji di header/isi
    (mis. Rp, %, ✅) bisa tampil rusak (mojibake) kalau dibuka langsung tanpa import
    manual."""
    return df.to_csv(index=False, sep=";").encode("utf-8-sig")


from format_export import (format_tanggal, format_tanggal_df, format_tanggal_styler, to_excel_bytes, XLSX_MIME)
from astro_real import posisi_planet, konjungsi_planet

# Tampilan tanggal seragam "18 Dec 2026" di SEMUA tabel st.dataframe (user 2026-11-17: "semua tanggal bisa diformat seperti
# ini"). Hanya TAMPILAN: kolom tanggal (datetime atau string ISO YYYY-MM-DD) diformat sebelum dikirim ke st.dataframe;
# data sumber/penyimpanan (Google Sheets) tetap ISO. Dibungkus SEKALI saja (Streamlit menjalankan ulang skrip tiap
# interaksi - tanpa penanda ini pembungkusnya menumpuk). Tabel via `kolom.dataframe(...)` tidak lewat sini.
if not getattr(st.dataframe, "_pembungkus_tanggal", False):
    _st_dataframe_asli = st.dataframe

    def _dataframe_tanggal(data=None, *args, **kwargs):
        try:
            if isinstance(data, pd.DataFrame):
                data = format_tanggal_df(data)
            elif isinstance(getattr(data, "data", None), pd.DataFrame) and hasattr(data, "format"):
                data = format_tanggal_styler(data)
        except Exception:
            pass   # format tanggal TIDAK boleh menggagalkan tabel - tampilkan apa adanya
        return _st_dataframe_asli(data, *args, **kwargs)

    _dataframe_tanggal._pembungkus_tanggal = True
    st.dataframe = _dataframe_tanggal


def embed_tradingview_chart(kode: str, height: int = 520):
    src = (
        f"https://s.tradingview.com/widgetembed/?symbol=IDX%3A{kode}"
        f"&interval=D&theme=dark&style=1&locale=id&toolbar_bg=%230e1117"
        f"&hide_top_toolbar=0&allow_symbol_change=1&save_image=0"
    )
    html = f'<iframe src="{src}" width="100%" height="{height}" frameborder="0" allowtransparency="true" scrolling="no"></iframe>'
    components.html(html, height=height + 10)

# ============================================================
# GANN SQUARE OF 9 + TIME CYCLE MODULE
# ============================================================
class GannSquareOf9:
    @staticmethod
    def calculate_level(price):
        sqrt_price = math.sqrt(price)
        return {
            'resistance': {
                'R1_45°': round((sqrt_price + 0.125) ** 2, 2), 'R2_90°': round((sqrt_price + 0.25) ** 2, 2),
                'R3_180°': round((sqrt_price + 0.5) ** 2, 2), 'R4_360°': round((sqrt_price + 1.0) ** 2, 2),
            },
            'support': {
                'S1_45°': round((sqrt_price - 0.125) ** 2, 2), 'S2_90°': round((sqrt_price - 0.25) ** 2, 2),
                'S3_180°': round((sqrt_price - 0.5) ** 2, 2), 'S4_360°': round((sqrt_price - 1.0) ** 2, 2),
            }
        }
    @staticmethod
    def time_cycle_analysis(start_date, price_at_start, current_date=None):
        if current_date is None: current_date = datetime.now()
        gann_cycles = [30, 45, 60, 90, 120, 180, 270, 360, 540, 720]
        fib_cycles = [8, 13, 21, 34, 55, 89, 144, 233, 377, 610]
        all_cycles = []
        for days in gann_cycles + fib_cycles:
            target_date = start_date + timedelta(days=days)
            days_from_now = (target_date - current_date).days
            all_cycles.append({'type': 'Gann' if days in gann_cycles else 'Fibonacci', 'days': days, 'date': format_tanggal(target_date), 'days_from_now': days_from_now, 'passed': days_from_now < 0})
        all_cycles.sort(key=lambda x: x['days_from_now'])
        return all_cycles

def detect_pivot_low(df, window=10):
    if df is None or len(df) < window * 2 + 1: return df.index[-1] if df is not None and len(df) > 0 else datetime.now(), 0
    lows = df['Low'].rolling(window=window*2+1, center=True).min()
    pivots = df[df['Low'] == lows].copy()
    if len(pivots) == 0:
        idx = df.iloc[-window:]['Low'].idxmin()
        return idx, df.loc[idx, 'Low']
    return pivots.index[-1], pivots['Low'].iloc[-1]

def detect_pivot_high(df, window=10):
    if df is None or len(df) < window * 2 + 1: return df.index[-1] if df is not None and len(df) > 0 else datetime.now(), 0
    highs = df['High'].rolling(window=window*2+1, center=True).max()
    pivots = df[df['High'] == highs].copy()
    if len(pivots) == 0:
        idx = df.iloc[-window:]['High'].idxmax()
        return idx, df.loc[idx, 'High']
    return pivots.index[-1], pivots['High'].iloc[-1]

def analyze_ihsg_gann(ihsg_hist):
    if ihsg_hist is None or ihsg_hist.empty: return None
    current_price = float(ihsg_hist['Close'].iloc[-1])
    high_1y = float(ihsg_hist['High'].max())
    low_1y = float(ihsg_hist['Low'].min())
    pivot_low_idx, pivot_low_price = detect_pivot_low(ihsg_hist, window=10)
    pivot_high_idx, pivot_high_price = detect_pivot_high(ihsg_hist, window=10)
    gann = GannSquareOf9.calculate_level(current_price)
    pivot_low_date = pivot_low_idx.to_pydatetime() if isinstance(pivot_low_idx, pd.Timestamp) else datetime.now() - timedelta(days=30)
    cycles = GannSquareOf9.time_cycle_analysis(pivot_low_date, pivot_low_price)
    upcoming = [c for c in cycles if not c['passed'] and c['days_from_now'] <= 90]
    range_total = high_1y - low_1y
    position_pct = ((current_price - low_1y) / range_total * 100) if range_total > 0 else 50
    rsi_approx = 30 + (position_pct / 100 * 40)
    near_resistance = current_price > gann['resistance']['R1_45°'] * 0.995
    near_support = current_price < gann['support']['S1_45°'] * 1.005
    cycle_alert = any(c['days_from_now'] <= 7 for c in upcoming)
    if near_support and rsi_approx < 35: bias = "🟢 BULLISH BIAS — Dekat Support"
    elif near_resistance and rsi_approx > 65: bias = "🔴 BEARISH BIAS — Dekat Resistance"
    elif cycle_alert: bias = "🟡 REVERSAL WATCH — Time Cycle Aktif"
    else: bias = "⚪ NEUTRAL — Pantau Breakout"
    return {'current': current_price, 'high_1y': high_1y, 'low_1y': low_1y, 'pivot_low': (pivot_low_idx, pivot_low_price), 'pivot_high': (pivot_high_idx, pivot_high_price), 'gann': gann, 'cycles': upcoming, 'position_pct': position_pct, 'rsi_approx': rsi_approx, 'bias': bias, 'cycle_alert': cycle_alert}

# BrokerAPI (class placeholder connect()/place_order() - 100% simulasi, tidak pernah benar2
# menghubungi broker manapun) & tab "🏦 Broker" yang memakainya DIHAPUS TOTAL per audit
# 2026-09-12 (dugaan user "kemungkinan besar tidak terpakai" terbukti benar - lihat README
# > "Audit Mendalam 21 Tab"). Tabel perbandingan fee + panduan API-nya dipindah ke tab
# Tutorial > Manajemen Portofolio (tutorial.py). validate_order() di bawah TETAP
# dipertahankan - itu murni matematika validasi order (lot/harga/dana cukup, ada test
# unit-nya), bukan bagian yang palsu, dan tetap berguna sbg utility kalau dipakai lagi.
def validate_order(kode, side, qty, price, cash_available, broker_fee_pct=0.0015):
    errors = []
    if qty < 1: errors.append("Lot minimal 1")
    if price <= 0: errors.append("Harga harus > 0")
    total = price * qty * 100; fee = total * broker_fee_pct; total_cost = total + fee
    if side.upper() == "BUY" and total_cost > cash_available: errors.append(f"Dana tidak cukup. Butuh: Rp{total_cost:,.0f}, Tersedia: Rp{cash_available:,.0f}")
    if errors: return False, " | ".join(errors), total_cost
    return True, f"Order valid. Total: Rp{total_cost:,.0f} (incl. fee Rp{fee:,.0f})", total_cost

def black_scholes(S, K, T, r, sigma, option_type='call'):
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0: return None
    d1 = (np.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    if option_type == 'call': price = S * norm.cdf(d1) - K * np.exp(-r * T) * norm.cdf(d2)
    else: price = K * np.exp(-r * T) * norm.cdf(-d2) - S * norm.cdf(-d1)
    delta = norm.cdf(d1) if option_type == 'call' else norm.cdf(d1) - 1
    gamma = norm.pdf(d1) / (S * sigma * np.sqrt(T))
    theta = -(S * norm.pdf(d1) * sigma) / (2 * np.sqrt(T))
    if option_type == 'put': theta = theta - r * K * np.exp(-r * T) * norm.cdf(-d2)
    else: theta = theta + r * K * np.exp(-r * T) * norm.cdf(d2)
    vega = S * norm.pdf(d1) * np.sqrt(T)
    return {"price": round(price, 2), "delta": round(delta, 4), "gamma": round(gamma, 6), "theta": round(theta, 4), "vega": round(vega, 4)}

def calculate_iv_rank(df, window=252):
    if df is None or len(df) < window: return None
    returns = df['Close'].pct_change().dropna()
    if len(returns) < window: return None
    rolling_vol = returns.rolling(20).std() * np.sqrt(252) * 100
    current_vol = rolling_vol.iloc[-1]; vol_high = rolling_vol.tail(window).max(); vol_low = rolling_vol.tail(window).min()
    iv_rank = ((current_vol - vol_low) / (vol_high - vol_low)) * 100 if vol_high != vol_low else 50
    return {"current_hv": round(current_vol, 2), "52w_high": round(vol_high, 2), "52w_low": round(vol_low, 2), "iv_rank": round(iv_rank, 1), "iv_percentile": round((rolling_vol.tail(window) < current_vol).mean() * 100, 1), "interpretation": "HIGH IV — Sell premium" if iv_rank > 70 else ("LOW IV — Buy premium" if iv_rank < 30 else "NORMAL IV")}

def expected_move(S, sigma, days=30):
    if S <= 0 or sigma <= 0: return None
    move = S * (sigma / 100) * np.sqrt(days / 252)
    return {"up": round(S + move, 2), "down": round(S - move, 2), "move_pct": round((move / S) * 100, 2), "range": f"Rp{S - move:,.0f} - Rp{S + move:,.0f}"}

def generate_option_chain(S, current_price, vol, r=0.065, days_to_expiry=30):
    T = days_to_expiry / 365
    step = max(25, round(current_price * 0.02 / 25) * 25)
    atm = round(current_price / step) * step
    strikes = [atm + (i - 5) * step for i in range(11)]
    chain = []
    for K in strikes:
        call = black_scholes(S, K, T, r, vol / 100, 'call'); put = black_scholes(S, K, T, r, vol / 100, 'put')
        moneyness = "ATM" if abs(K - S) < step * 0.5 else ("ITM" if K < S else "OTM")
        chain.append({"Strike": int(K), "Moneyness": moneyness, "Call Price": f"Rp{call['price']:,.0f}" if call else "-", "Call Delta": call['delta'] if call else "-", "Put Price": f"Rp{put['price']:,.0f}" if put else "-", "Put Delta": put['delta'] if put else "-"})
    return chain

def get_market_session():
    # WAJIB pakai timezone Asia/Jakarta (WIB) secara eksplisit - server (Streamlit Cloud)
    # biasanya jalan di UTC, jadi datetime.now() polos akan geser 7 jam dan salah baca
    # status buka/tutup pasar (bug ditemukan: dashboard bilang CLOSED padahal WIB sedang
    # jam bursa aktif).
    now = datetime.now(WIB); hour = now.hour; minute = now.minute; time_val = hour + minute / 60; weekday = now.weekday()
    if weekday >= 5:
        next_open = now + timedelta(days=(7 - weekday) % 7); next_open = next_open.replace(hour=8, minute=0, second=0)
        return {"session": "🔴 WEEKEND CLOSED", "color": "#7f1d1d", "desc": "Pasar tutup. Buka Senin 08:00 WIB.", "next_open": next_open, "countdown": (next_open - now).total_seconds(), "is_open": False}
    if 8 <= time_val < 9: return {"session": "🟡 PRE-MARKET", "color": "#eab308", "desc": "Bursa belum buka.", "next_open": now.replace(hour=9, minute=0), "countdown": 0, "is_open": False}
    elif 9 <= time_val < 9.5: return {"session": "🟢 OPENING AUCTION", "color": "#16a34a", "desc": "JATS opening auction.", "next_open": None, "countdown": 0, "is_open": True}
    elif 9.5 <= time_val < 12: return {"session": "🟢 REGULAR SESSION I", "color": "#16a34a", "desc": "Sesi reguler pagi.", "next_open": None, "countdown": 0, "is_open": True}
    elif 12 <= time_val < 13.5: return {"session": "🟠 LUNCH BREAK", "color": "#f97316", "desc": "Istirahat.", "next_open": now.replace(hour=13, minute=30), "countdown": 0, "is_open": False}
    elif 13.5 <= time_val < 15: return {"session": "🟢 REGULAR SESSION II", "color": "#16a34a", "desc": "Sesi reguler sore.", "next_open": None, "countdown": 0, "is_open": True}
    elif 15 <= time_val < 15.25: return {"session": "🟢 CLOSING AUCTION", "color": "#16a34a", "desc": "Closing auction.", "next_open": None, "countdown": 0, "is_open": True}
    elif 15.25 <= time_val < 16: return {"session": "🟡 POST-MARKET", "color": "#eab308", "desc": "After hours.", "next_open": None, "countdown": 0, "is_open": False}
    else:
        # time_val < 8 (dini hari/subuh, SEBELUM jam buka hari ini) vs time_val >= 16 (sesudah
        # tutup) itu DUA kasus beda - dulu keduanya dipaksa +1 hari (bug: jam 05:00 pagi hari
        # kerja dibilang next open BESOK, padahal harusnya HARI INI jam 08:00, selisihnya
        # nyaris 24 jam lebih lama dari yang seharusnya).
        if time_val < 8:
            next_open = now.replace(hour=8, minute=0, second=0, microsecond=0)
        else:
            next_day = now + timedelta(days=1); next_open = next_day.replace(hour=8, minute=0, second=0, microsecond=0)
            if next_open.weekday() >= 5: next_open += timedelta(days=(7 - next_open.weekday()) % 7)
        return {"session": "🔴 CLOSED", "color": "#7f1d1d", "desc": "Pasar tutup.", "next_open": next_open, "countdown": (next_open - now).total_seconds(), "is_open": False}

def format_countdown(seconds):
    if seconds <= 0: return "00:00:00"
    return f"{int(seconds // 3600):02d}:{int((seconds % 3600) // 60):02d}:{int(seconds % 60):02d}"

def moon_phase(date):
    known_new = datetime(2000, 1, 6, 18, 14); diff = (date - known_new).total_seconds() / 86400; lunar_cycle = 29.53059; age = diff % lunar_cycle; phase_pct = age / lunar_cycle
    if age < 1: name = "🌑 NEW MOON"; trading_bias = "🟢 BULLISH — Reversal ke atas"
    elif age < 7: name = "🌒 WAXING CRESCENT"; trading_bias = "🟢 BULLISH — Momentum naik"
    elif age < 14: name = "🌓 FIRST QUARTER"; trading_bias = "🟡 NEUTRAL-BULLISH"
    elif age < 16: name = "🌕 FULL MOON"; trading_bias = "🔴 BEARISH — Reversal ke bawah"
    elif age < 22: name = "🌖 WANING GIBBOUS"; trading_bias = "🔴 BEARISH — Momentum turun"
    elif age < 28: name = "🌗 LAST QUARTER"; trading_bias = "🟡 NEUTRAL-BEARISH"
    else: name = "🌘 WANING CRESCENT"; trading_bias = "🟢 BULLISH — Persiapan New Moon"
    return {"age": age, "phase_pct": phase_pct, "name": name, "bias": trading_bias}

def astro_cycle_analysis(current_date=None):
    if current_date is None: current_date = datetime.now()
    moon = moon_phase(current_date)
    # Posisi planet NYATA (2026-11-17): hitungan lama ("hari sejak 2000-01-01 mod periode orbit", semua planet dianggap mulai
    # 0 derajat) meleset 15-50 derajat dari langit sebenarnya (Mars/Jupiter di Cancer padahal Leo, Saturn Aquarius padahal
    # Aries) - konjungsi yg ditampilkan ikut palsu. Kini dari elemen orbit JPL (astro_real.py, akurasi ~1 derajat).
    planet_positions = posisi_planet(current_date)
    conjunctions = konjungsi_planet(planet_positions, orb=15.0)
    fib_days = [8, 13, 21, 34, 55, 89, 144, 233, 377]; recent_events = []
    last_new_moon = current_date - timedelta(days=int(moon["age"]))
    for fd in fib_days:
        target = last_new_moon + timedelta(days=fd); days_diff = (target - current_date).days
        if 0 <= days_diff <= 7: recent_events.append({"event": f"Fib {fd} dari New Moon", "date": format_tanggal(target), "days_left": days_diff, "type": "🌑 Lunar-Fib"})
    return {"moon": moon, "planets": planet_positions, "conjunctions": conjunctions, "events": recent_events}

# Periode SINODIK planet asli (hari kalender, angka astronomi standar - BUKAN dikira-kira),
# dikonversi ke hari bursa (x5/7) spy konsisten dgn pivot yg dihitung dari index harian bursa.
# Gaya "Sun-Jupiter Cycle"/"Venus Synodic" yg dipakai Astronacci/Eye of Future dkk - SUDAH diuji
# ke 10 tahun data IHSG asli (154 pivot terdeteksi, metodologi sama dgn Time Cycle Gann/Fib):
# hit rate 40.7%, SETARA kontrol hari acak (42.8%) & baseline semua hari (42.6%) - TIDAK
# terbukti lebih prediktif utk IHSG. Lihat README > "Validasi Siklus Planet".
PLANET_SYNODIC_DAYS_BURSA = {
    "Mercury": 83, "Venus": 417, "Mars": 557,
    "Jupiter": 285, "Saturn": 270, "Uranus": 264, "Neptune": 262,
}

def planetary_cycle_analysis(pivot_low_date, pivot_high_date, current_date=None):
    if current_date is None: current_date = datetime.now()
    all_cycles = []
    for source_name, start_date in [("Pivot Low", pivot_low_date), ("Pivot High", pivot_high_date)]:
        if start_date is None:
            continue
        for planet, days in PLANET_SYNODIC_DAYS_BURSA.items():
            target_date = start_date + timedelta(days=days)
            days_from_now = (target_date - current_date).days
            all_cycles.append({"source": source_name, "planet": planet, "days": days,
                                "date": format_tanggal(target_date),
                                "days_from_now": days_from_now, "passed": days_from_now < 0})
    all_cycles.sort(key=lambda x: x["days_from_now"])
    return all_cycles

# Domain resmi berita finansial Indonesia - membatasi hasil NewsAPI supaya tidak kena
# artikel PR global tak relevan yang kebetulan cocok kata kunci longgar (mis. boilerplate
# "the Company's common stock" di press release GlobeNewswire yang tidak ada hubungan
# dengan pasar modal Indonesia sama sekali - bug yang ditemukan & diperbaiki di sini).
_NEWS_DOMAINS = "cnbcindonesia.com,kontan.co.id,bisnis.com,investor.id,idxchannel.com,katadata.co.id"
_NEWS_RELEVANCE_KEYWORDS = ["ihsg", "saham", "bursa", "emiten", "rupiah", "bei", "reksadana",
                            "investor", "obligasi", "dividen", "ipo", "market cap", "kapitalisasi"]

# RSS feed GRATIS, TIDAK butuh API key - sumber UTAMA berita sekarang (lihat
# fetch_sentiment_news()). Ditemukan & diverifikasi manual (bukan asumsi) - kontan.co.id
# & bisnis.com/rss KEDUANYA balas 403 (blokir bot) walau pakai User-Agent browser wajar,
# TIDAK dipaksa dgn teknik bypass apa pun (di luar scope yang boleh dibantu) - jadi cuma
# 3 sumber ini yang dipakai. CNBC Indonesia "/market/" memang topik market; IDX Channel &
# Katadata RSS-nya UMUM (bukan khusus market) - filter _NEWS_RELEVANCE_KEYWORDS di atas
# menyaring yang tidak relevan dari 2 sumber itu.
_RSS_FEEDS = [
    ("CNBC Indonesia", "https://www.cnbcindonesia.com/market/rss/"),
    ("IDX Channel", "https://www.idxchannel.com/rss"),
    ("Katadata", "https://katadata.co.id/rss"),
]
_RSS_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                               "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
_SENTIMENT_POSITIVE_WORDS = ["naik", "rebound", "cuan", "profit", "bullish", "membeli", "net buy", "menguat", "positif", "optimis"]
_SENTIMENT_NEGATIVE_WORDS = ["turun", "jual", "bearish", "rugi", "loss", "melemah", "net sell", "jual asing", "inflasi", "resesi"]


def _classify_sentiment(title_lower: str) -> str:
    """Sentimen KASAR dari kata kunci di judul saja (bukan analisis NLP sungguhan) - dipakai
    baik utk hasil RSS maupun NewsAPI, supaya logikanya SATU tempat, tidak dobel-tulis."""
    pos_count = sum(1 for w in _SENTIMENT_POSITIVE_WORDS if w in title_lower)
    neg_count = sum(1 for w in _SENTIMENT_NEGATIVE_WORDS if w in title_lower)
    if pos_count > neg_count:
        return "positive"
    elif neg_count > pos_count:
        return "negative"
    return "neutral"


def _fetch_rss_news(max_items: int = 10) -> list[dict]:
    """Ambil berita dari RSS feed GRATIS (lihat _RSS_FEEDS) - TIDAK butuh API key sama
    sekali, beda dari NewsAPI yang butuh NEWSAPI_KEY (dan free-tier NewsAPI sebenarnya
    TIDAK boleh dipakai di app publik/production per Terms of Service mereka). Tiap feed
    dicoba independen - kalau satu gagal (timeout/403/dst), lanjut ke feed berikutnya,
    TIDAK menggagalkan semuanya."""
    import requests
    import xml.etree.ElementTree as ET
    news_items = []
    for source_name, url in _RSS_FEEDS:
        try:
            resp = requests.get(url, timeout=10, headers=_RSS_HEADERS)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item")[:max_items]:
                title = (item.findtext("title") or "").strip()
                if not title:
                    continue
                title_lower = title.lower()
                if not any(kw in title_lower for kw in _NEWS_RELEVANCE_KEYWORDS):
                    continue
                news_items.append({
                    "headline": title,
                    "sentiment": _classify_sentiment(title_lower),
                    "source": source_name,
                    "time": "recent",
                    "link": (item.findtext("link") or "").strip(),
                })
        except Exception:
            continue  # feed ini gagal - lanjut ke feed lain, JANGAN gagalkan semuanya
    return news_items


@st.cache_data(ttl=1800)
def fetch_sentiment_news():
    """Bug nyata dari laporan user: 'berita terkini tidak pernah berubah' - sebelum ini,
    kalau NEWSAPI_KEY belum diisi (ATAU panggilan API-nya gagal), fungsi diam2 jatuh ke 3
    berita CONTOH yang di-hardcode (dgn timestamp palsu "2h ago" dkk yang memang tidak
    pernah berubah) - sudah ada peringatan kuning di UI soal ini, tapi user tidak
    menyadarinya/inginnya beneran live. Fix: sumber UTAMA sekarang RSS feed GRATIS
    (_fetch_rss_news(), TIDAK butuh API key sama sekali) - NewsAPI jadi cadangan KEDUA
    (kalau RSS kosong & key tersedia), baru fallback statis kalau KEDUANYA gagal."""
    import requests
    news_items = _fetch_rss_news()

    if not news_items:
        try:
            api_key = st.secrets.get("NEWSAPI_KEY", "")
            if api_key:
                params = {
                    "q": '"IHSG" OR "bursa saham" OR "bursa efek" OR "harga saham"',
                    "domains": _NEWS_DOMAINS, "language": "id", "sortBy": "publishedAt",
                    "pageSize": 10, "apiKey": api_key,
                }
                resp = requests.get("https://newsapi.org/v2/everything", params=params, timeout=10)
                data = resp.json()
                if data.get("status") == "ok":
                    for a in data.get("articles", [])[:8]:
                        title = a.get("title", "")
                        title_lower = title.lower()
                        # Filter relevansi tambahan - kalaupun domain sudah dibatasi ke situs
                        # finansial, artikel di situs itu bisa saja bukan soal saham (mis.
                        # kanal properti/otomotif) - buang kalau tidak ada kata kunci pasar modal.
                        if not any(kw in title_lower for kw in _NEWS_RELEVANCE_KEYWORDS):
                            continue
                        news_items.append({"headline": title, "sentiment": _classify_sentiment(title_lower),
                                            "source": a.get("source", {}).get("name", "News"), "time": "recent",
                                            "link": a.get("url", "")})
        except Exception:
            pass
    # is_fallback=True: RSS KOSONG (semua feed gagal) DAN (NEWSAPI_KEY belum diisi ATAU
    # panggilan API-nya juga gagal) - berita di bawah ini CONTOH STATIS (bukan live), harus
    # ditandai jelas ke user supaya tidak dikira berita real hari ini (timestamp "2h ago"
    # dkk itu teks tetap, tidak pernah berubah sungguhan).
    is_fallback = not news_items
    if is_fallback:
        news_items = [{"headline": "IHSG Rebound 18% dari Low, Analis: Belum Konfirmasi Bull Run", "sentiment": "neutral", "source": "IDX Channel", "time": "2h ago"},
                      {"headline": "Asing Net Buy Rp500M Hari Ini, Fokus ke BBCA dan BMRI", "sentiment": "positive", "source": "Kontan", "time": "5h ago"},
                      {"headline": "Rupiah Melemah ke Rp18.200, BI Rate Diproyeksi Turun", "sentiment": "negative", "source": "Bisnis Indonesia", "time": "4h ago"}]
    pos = sum(1 for n in news_items if n["sentiment"] == "positive"); neg = sum(1 for n in news_items if n["sentiment"] == "negative"); neu = sum(1 for n in news_items if n["sentiment"] == "neutral"); total = len(news_items)
    sentiment_score = ((pos - neg) / total * 100) if total > 0 else 0
    if sentiment_score > 20: overall = "🟢 BULLISH"; color = "#16a34a"
    elif sentiment_score > 5: overall = "🟡 SLIGHTLY BULLISH"; color = "#eab308"
    elif sentiment_score > -5: overall = "⚪ NEUTRAL"; color = "#6b7280"
    elif sentiment_score > -20: overall = "🟠 SLIGHTLY BEARISH"; color = "#f97316"
    else: overall = "🔴 BEARISH"; color = "#dc2626"
    return {"items": news_items, "positive": pos, "negative": neg, "neutral": neu, "score": round(sentiment_score, 1), "overall": overall, "color": color, "is_fallback": is_fallback}

# Kalibrasi EMPIRIS dari backtest walk-forward (bukan tebakan): 615 saham x 5 tahun,
# forward return 10 hari sesudah tiap titik skor, step 5 hari bursa, TANPA lookahead
# (skor di titik t cuma pakai data sampai t, exact sama seperti compute_metrics di
# screener.py). Hasil dicek stabil di IN-SAMPLE vs OUT-OF-SAMPLE (split waktu) -
# urutan Score rendah->tinggi tetap konsisten naik di kedua periode, jadi RANKING-nya
# nyata. TAPI perhatikan: bahkan Score paling rendah (-3) rata-rata return-nya masih
# POSITIF (+0.52%) - karena universe saham secara umum cenderung naik dalam jendela
# 10 hari manapun (drift pasar), BUKAN karena skor ini memprediksi harga akan JATUH.
# Makanya label "SELL"/"STRONG SELL" di bawah HARUS dibaca sebagai "relatif lebih
# lemah dibanding skor lain", BUKAN "harga diprediksi turun secara mutlak".
_ML_SIGNAL_BACKTEST_STATS = {
    -3: {"win_rate": 42.8, "avg_return_10d": 0.52}, -2: {"win_rate": 42.5, "avg_return_10d": 0.49},
    -1: {"win_rate": 40.9, "avg_return_10d": 0.82}, 0: {"win_rate": 33.7, "avg_return_10d": 0.32},
    1: {"win_rate": 39.6, "avg_return_10d": 0.63}, 2: {"win_rate": 40.5, "avg_return_10d": 1.47},
    3: {"win_rate": 43.2, "avg_return_10d": 1.76}, 4: {"win_rate": 44.2, "avg_return_10d": 2.00},
    5: {"win_rate": 44.3, "avg_return_10d": 1.67}, 6: {"win_rate": 47.3, "avg_return_10d": 2.42},
}


def ml_signal_predict(df, lookback=20):
    if df is None or len(df) < lookback + 10: return None
    try:
        close = df['Close']; volume = df['Volume']
        ma5 = close.rolling(5).mean().iloc[-1]; ma20 = close.rolling(20).mean().iloc[-1]; ma50 = close.rolling(50).mean().iloc[-1] if len(close) >= 50 else ma20
        trend_score = 0
        if close.iloc[-1] > ma5: trend_score += 1
        if ma5 > ma20: trend_score += 1
        if ma20 > ma50: trend_score += 1
        high_20 = df['High'].tail(20).max(); low_20 = df['Low'].tail(20).min(); range_20 = high_20 - low_20
        momentum = (close.iloc[-1] - low_20) / range_20 if range_20 > 0 else 0.5
        momentum_score = 1 if momentum > 0.6 else (0 if momentum > 0.4 else -1)
        vol_avg = volume.tail(20).mean(); vol_today = volume.iloc[-1]
        vol_score = 1 if vol_today > vol_avg * 1.2 else (0 if vol_today > vol_avg * 0.8 else -1)
        atr = calculate_atr(df, 14); atr_pct = (atr / close.iloc[-1]) * 100 if close.iloc[-1] > 0 else 0
        vol_regime_score = 1 if atr_pct < 2.5 else (0 if atr_pct < 4 else -1)
        total_score = trend_score + momentum_score + vol_score + vol_regime_score
        if total_score >= 3: signal = "🟢 KUAT (relatif)"; signal_color = "#065f46"
        elif total_score >= 1: signal = "🟡 CUKUP KUAT (relatif)"; signal_color = "#16a34a"
        elif total_score <= -3: signal = "🔴 SANGAT LEMAH (relatif)"; signal_color = "#7f1d1d"
        elif total_score <= -1: signal = "🟠 LEMAH (relatif)"; signal_color = "#dc2626"
        else: signal = "⚪ NETRAL"; signal_color = "#6b7280"
        # confidence = win rate HISTORIS empiris dari backtest di atas (bukan lagi
        # rumus agreement*25 yang tidak divalidasi) - clamp ke rentang skor yang teruji.
        score_clamped = max(-3, min(6, total_score))
        stats = _ML_SIGNAL_BACKTEST_STATS[score_clamped]
        confidence = round(stats["win_rate"])
        return {"signal": signal, "confidence": confidence, "score": total_score,
                "hist_win_rate": stats["win_rate"], "hist_avg_return_10d": stats["avg_return_10d"],
                "features": {"Trend": trend_score, "Momentum": momentum_score, "Volume": vol_score, "Volatility": vol_regime_score},
                "signal_color": signal_color}
    except: return None

def check_alert_conditions(ihsg_gann_data, current_price, prev_price=None):
    alerts = []
    if ihsg_gann_data is None: return alerts
    gann = ihsg_gann_data['gann']
    for k, v in gann['resistance'].items():
        if abs(current_price - v) / v < 0.003: alerts.append(f"🚨 IHSG mendekati Gann RESISTANCE {k}: {v:,.0f}")
    for k, v in gann['support'].items():
        if abs(current_price - v) / v < 0.003: alerts.append(f"🚨 IHSG mendekati Gann SUPPORT {k}: {v:,.0f}")
    for c in ihsg_gann_data.get('cycles', []):
        if c['days_from_now'] == 0: alerts.append(f"⏰ TIME CYCLE HARI INI: {c['type']} {c['days']}D")
        elif c['days_from_now'] == 1: alerts.append(f"⏰ TIME CYCLE BESOK: {c['type']} {c['days']}D")
    return alerts

def calculate_atr(df, period=14):
    if df is None or len(df) < period + 1: return 0
    high_low = df['High'] - df['Low']; high_close = abs(df['High'] - df['Close'].shift()); low_close = abs(df['Low'] - df['Close'].shift())
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    return tr.rolling(period).mean().iloc[-1]

def volatility_regime(df, period=14):
    if df is None or df.empty or len(df) < period + 1: return None
    atr = calculate_atr(df, period); close = df['Close'].iloc[-1]; atr_pct = (atr / close) * 100 if close > 0 else 0
    if atr_pct < 1.0: return {"regime": "LOW", "atr_pct": atr_pct, "color": "#4ade80", "desc": "Volatilitas rendah"}
    elif atr_pct < 2.5: return {"regime": "NORMAL", "atr_pct": atr_pct, "color": "#38bdf8", "desc": "Volatilitas normal"}
    elif atr_pct < 4.0: return {"regime": "HIGH", "atr_pct": atr_pct, "color": "#fbbf24", "desc": "Volatilitas tinggi"}
    else: return {"regime": "EXTREME", "atr_pct": atr_pct, "color": "#f87171", "desc": "Volatilitas ekstrem"}

def market_breadth(price_data, tickers, lookback=20):
    above_ma = 0; below_ma = 0; total_valid = 0; advancers = 0; decliners = 0
    for kode in tickers:
        df = price_data.get(kode)
        if df is None or len(df) < lookback + 2: continue
        try:
            ma20 = df['Close'].rolling(lookback).mean().iloc[-1]; current = df['Close'].iloc[-1]; prev = df['Close'].iloc[-2]
            if pd.notna(ma20) and pd.notna(current):
                total_valid += 1
                if current > ma20: above_ma += 1
                else: below_ma += 1
                if current > prev: advancers += 1
                elif current < prev: decliners += 1
        except: continue
    if total_valid == 0: return None
    ad_ratio = advancers / max(decliners, 1); above_pct = (above_ma / total_valid) * 100
    if above_pct > 65 and ad_ratio > 1.5: health = "🟢 STRONG BULLISH"; health_color = "#16a34a"
    elif above_pct > 55: health = "🟡 BULLISH"; health_color = "#eab308"
    elif above_pct > 45: health = "⚪ NEUTRAL"; health_color = "#6b7280"
    elif above_pct > 35: health = "🟠 BEARISH"; health_color = "#f97316"
    else: health = "🔴 STRONG BEARISH"; health_color = "#dc2626"
    return {"total": total_valid, "above_ma": above_ma, "below_ma": below_ma, "above_pct": round(above_pct, 1), "advancers": advancers, "decliners": decliners, "ad_ratio": round(ad_ratio, 2), "health": health, "health_color": health_color}

def correlation_matrix(price_data, tickers, period=60):
    returns = {}
    for kode in tickers:
        df = price_data.get(kode)
        if df is not None and len(df) >= period + 5:
            try:
                ret = df['Close'].pct_change().dropna().tail(period)
                if len(ret) == period: returns[kode] = ret.values
            except: continue
    if len(returns) < 3: return None
    codes = list(returns.keys()); data_matrix = np.array([returns[c] for c in codes]); corr = np.corrcoef(data_matrix)
    return pd.DataFrame(corr, index=codes, columns=codes)

def smart_money_flow(df, period=20):
    if df is None or len(df) < period + 5: return None
    typical = (df['High'] + df['Low'] + df['Close']) / 3; vwap = (typical * df['Volume']).rolling(period).sum() / df['Volume'].rolling(period).sum()
    current = df['Close'].iloc[-1]; vwap_now = vwap.iloc[-1]; vol_avg = df['Volume'].rolling(period).mean().iloc[-1]; vol_today = df['Volume'].iloc[-1]
    vol_ratio = vol_today / vol_avg if vol_avg > 0 else 1
    if current > vwap_now and vol_ratio > 1.3: signal = "🟢 SMART MONEY ACCUMULATING"; strength = min(100, int(vol_ratio * 30))
    elif current < vwap_now and vol_ratio > 1.3: signal = "🔴 SMART MONEY DISTRIBUTING"; strength = min(100, int(vol_ratio * 30))
    elif current > vwap_now: signal = "🟡 Mild Accumulation"; strength = 30
    else: signal = "⚪ Neutral"; strength = 20
    return {"vwap": float(vwap_now) if pd.notna(vwap_now) else 0, "current": float(current), "vol_ratio": round(float(vol_ratio), 2), "signal": signal, "strength": strength}

def elliott_wave_count(df, period=20):
    if df is None or len(df) < period + 10: return None
    highs = df['High'].rolling(window=5, center=True).max(); lows = df['Low'].rolling(window=5, center=True).min()
    last_highs = df[df['High'] == highs].tail(5); last_lows = df[df['Low'] == lows].tail(5)
    if len(last_highs) < 3 or len(last_lows) < 3: return {"pattern": "INSUFFICIENT DATA", "confidence": 0}
    hh = last_highs['High'].is_monotonic_increasing; hl = last_lows['Low'].is_monotonic_increasing
    lh = last_highs['High'].is_monotonic_decreasing; ll = last_lows['Low'].is_monotonic_decreasing
    if hh and hl: return {"pattern": "IMPULSE WAVE (1-2-3-4-5) — Uptrend", "confidence": 75, "trend": "UP"}
    elif lh and ll: return {"pattern": "CORRECTIVE WAVE (A-B-C) — Downtrend", "confidence": 70, "trend": "DOWN"}
    else: return {"pattern": "CORRECTION / CONSOLIDATION", "confidence": 40, "trend": "SIDEWAYS"}

def risk_metrics(returns_series):
    if returns_series is None or len(returns_series) < 10: return None
    returns = pd.Series(returns_series).dropna()
    if len(returns) < 10: return None
    mean_ret = returns.mean(); std_ret = returns.std()
    sharpe = (mean_ret / std_ret) * np.sqrt(252) if std_ret > 0 else 0
    downside = returns[returns < 0]; downside_std = downside.std() if len(downside) > 0 else 0.0001
    sortino = (mean_ret / downside_std) * np.sqrt(252) if downside_std > 0 else 0
    cum = (1 + returns).cumprod(); peak = cum.cummax(); dd = (cum - peak) / peak; max_dd = dd.min()
    return {"sharpe": round(sharpe, 2), "sortino": round(sortino, 2), "max_dd": round(max_dd * 100, 2), "volatility": round(std_ret * np.sqrt(252) * 100, 2)}

def fibonacci_retracement(high, low, current):
    diff = high - low
    levels = {"0% (High)": high, "23.6%": high - diff * 0.236, "38.2%": high - diff * 0.382, "50%": high - diff * 0.5, "61.8%": high - diff * 0.618, "78.6%": high - diff * 0.786, "100% (Low)": low}
    position = (current - low) / diff if diff > 0 else 0.5
    return levels, position, min(levels.items(), key=lambda x: abs(x[1] - current))

def dataframe_with_chart(df_display, kode_col="Kode", height=460, key=None, column_config=None):
    event = st.dataframe(df_display, use_container_width=True, hide_index=True, height=height, on_select="rerun", selection_mode="single-row", key=key, column_config=column_config or {})
    selected_rows = event.selection.rows if event and hasattr(event, "selection") else []
    if selected_rows:
        kode_selected = df_display.iloc[selected_rows[0]][kode_col]
        st.markdown(f"📈 Chart TradingView — {kode_selected}")
        embed_tradingview_chart(kode_selected, height=420)
    else:
        st.caption("💡 Klik salah satu baris di tabel di atas untuk melihat chart TradingView langsung di sini.")

def overlay_fundamental_arb(df, kode_col, harga_col, key):
    """Lapisan FUNDAMENTAL + risiko ARB di bawah tabel kandidat TEKNIKAL (2026-10-20, user:
    "mungkin digabungkan fundamental dan technical"). On-demand (tombol) krn ~1 detik/saham dari
    Yahoo Finance - tidak boleh jalan di tiap rerun. Keputusan masuk tetap dari sinyal teknikal
    yg tervalidasi; ini cuma filter keamanan yg belum bisa diuji historis."""
    with st.expander("🛡️ Cek Fundamental & Risiko ARB kandidat ini (opsional, ~1 detik/saham)", expanded=False):
        st.caption("Sinyal TEKNIKAL di atas = dasar keputusan (sudah divalidasi backtest). Ini cuma LAPISAN "
                   "KEAMANAN: apakah perusahaannya laba, tidak berutang berat, arus kas sehat - kriteria ini "
                   "TIDAK bisa dibacktest (fundamental historis tdk tersedia gratis), data Yahoo utk saham "
                   "IDX sering kosong/telat. Plus batas ARB (15% s.d. 31 Des 2026; Rp11-200 = 35% mulai "
                   "1 Jan 2027 - dari berita, verifikasi ke BEI) & Lot Maks supaya 1 hari ARB penuh tdk "
                   "merugikan lebih dari batas risiko Bro.")
        _o1, _o2 = st.columns(2)
        _modal = _o1.number_input("Modal utk Lot Maks (Rp)", value=int(total_equity_now) if total_equity_now else 10_000_000,
                                  step=1_000_000, key=f"ov_modal_{key}")
        _risk = _o2.number_input("Maks rugi bila 1 hari ARB (% modal)", value=2.0, min_value=0.1, max_value=20.0,
                                 step=0.5, key=f"ov_risiko_{key}")
        if st.button("🔍 Cek fundamental kandidat", key=f"ov_btn_{key}"):
            _kodes = df[kode_col].tolist()
            with st.spinner(f"Mengambil fundamental {len(_kodes)} saham..."):
                _f = st.cache_data(ttl=3600, show_spinner=False)(fetch_fundamental_snapshot)(_kodes)
            st.session_state[f"ov_hasil_{key}"] = tambah_fundamental_arb(
                df[[kode_col, harga_col]], _f, kode_col=kode_col, harga_col=harga_col,
                sektor_map=dict(zip(universe["Kode"], universe["Sektor"])), modal=_modal, risiko_arb_pct=_risk)
        _hasil = st.session_state.get(f"ov_hasil_{key}")
        if _hasil is not None and not _hasil.empty:
            _hasil = _hasil[_hasil[kode_col].isin(df[kode_col])]
            _kol = [c for c in [kode_col, "Kualitas Fundamental", "Tes Kualitas", "Gagal di", "ROE %", "Debt/Equity",
                                "Current Ratio", "ARB Sekarang %", "ARB 1 Jan 2027 %", "Lot Maks (ARB 2027)"] if c in _hasil.columns]
            st.dataframe(_hasil[_kol], use_container_width=True, hide_index=True)


st.markdown("""<style>.block-container {padding-top: 1.5rem;} div[data-testid="stMetric"] {background: #111827; border-radius: 12px; padding: 12px 14px; border: 1px solid #1f2937; overflow: hidden;} div[data-testid="stMetricValue"] {font-size: 1.35rem !important; white-space: normal !important; overflow-wrap: break-word;} div[data-testid="stMetricLabel"] {font-size: 0.8rem !important;}</style>""", unsafe_allow_html=True)
st.title("📈 IDX Screener Dashboard")
st.caption("Data live Yahoo Finance · Gate likuiditas + Donchian 20D Breakout · Gratis & mobile-friendly")

# ============================================================
# LOAD DATA AWAL (DIPINDAHKAN KE SINI agar tidak error di Sidebar)
# ============================================================
universe = load_ticker_universe()
ihsg_hist = fetch_ihsg_history()
regime = market_regime(ihsg_hist)
regime_ext = market_regime_pemulihan(ihsg_hist)   # BEARISH dipecah: PEMULIHAN = rebound >= 8% dari dasar 20 hari (uji coba)

with st.sidebar:
    st.header("⚙️ Parameter Filter")
    # Penanda versi kode - bug nyata dari laporan user: kolom "VCP Kuat"/"Momentum 5 Hari"
    # tidak muncul di tabel Kandidat live PADAHAL kode di GitHub, lokal, DAN log deploy
    # (waktu commit vs waktu startup) semua sudah diverifikasi benar - reboot & clear cache
    # tidak membantu. String versi ini di-hardcode LANGSUNG di source (bukan baca git/
    # filesystem saat runtime) supaya bisa dipastikan 100% apakah app benar2 menjalankan
    # kode ini atau bukan, tanpa tebak-tebakan lagi lain kali ada laporan serupa - UPDATE
    # string ini setiap kali push signifikan.
    st.caption("🔖 Versi kode: 2026-12-04-peluang-baca-uji-bersama")
    session = get_market_session()
    st.markdown(f"""<div style="background:{session['color']};border-radius:10px;padding:12px;margin-bottom:12px;text-align:center;border:1px solid rgba(255,255,255,0.1);"><div style="font-size:11px;color:rgba(255,255,255,0.7);">MARKET SESSION</div><div style="font-size:16px;font-weight:700;color:#fff;margin:4px 0;">{session['session']}</div><div style="font-size:10px;color:rgba(255,255,255,0.6);">{session['desc']}</div></div>""", unsafe_allow_html=True)
    if session['next_open'] and session['countdown'] > 0:
        st.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:8px;margin-bottom:12px;text-align:center;border:1px solid #334155;"><div style="font-size:10px;color:#94a3b8;">NEXT OPEN IN</div><div style="font-size:18px;font-weight:700;color:#38bdf8;font-family:monospace;">{format_countdown(session['countdown'])}</div></div>""", unsafe_allow_html=True)
    auto_refresh = st.checkbox("🔄 Auto Refresh (5 menit)", value=False, key="auto_refresh")
    min_vt = st.number_input("Min. Value Traded (Rp miliar/hari)", min_value=0.0, value=3.0, step=0.5)
    crash_veto = st.slider("Ambang Crash Veto (%)", min_value=-15, max_value=-1, value=-5) / 100
    donchian_lb = st.number_input("Donchian Lookback - Swing (hari bursa)", min_value=5, max_value=60, value=20)
    min_rr_swing = st.number_input("Minimum Risk:Reward (RR) - Swing", min_value=1.0, value=1.5, step=0.1,
                                    help="Default 1.5, divalidasi lewat backtest realistis + out-of-sample "
                                         "(lihat README > Backtest Historis).")
    risk_pct_per_trade = st.number_input("Risiko per Trade (%)", min_value=0.1, max_value=10.0, value=1.0, step=0.1,
                                          help="Lot Auto-BUY di Jurnal Backtest dihitung dari % ini terhadap Total "
                                               "Equity Bro (tab Equity), bukan lagi angka tetap 10 lot untuk semua "
                                               "saham. Butuh snapshot Equity terisi - kalau belum ada, tetap fallback "
                                               "ke lot default lama.")
    # Bug nyata dari laporan user: 10 Agustus sistem buka SEMUA top_n=10 kandidat SEKALIGUS
    # dlm 1 hari, lalu IHSG terkoreksi tipis beberapa hari sesudahnya - SEMUA posisi kena SL
    # BERBARENGAN krn dibuka berbarengan (risiko terkonsentrasi, bukan tersebar). User (modal
    # kecil) diminta pilih batas realistis spt trader beneran - "ideal backtest ini
    # diperlakukan seperti saat membeli saham [beneran], bedanya ini dilakukan oleh sistem" -
    # dipilih 5. INI SOAL PENYEBARAN RISIKO, BUKAN kualitas sinyal (avg return/trade TIDAK
    # membaik dgn batas lebih ketat, sudah diuji - README > "Referensi Screener Profesional").
    max_posisi_per_hari = st.number_input("Maks Posisi Baru per Hari (Jurnal Backtest)", min_value=1, max_value=10, value=5, step=1,
                                           help="Batas TOTAL posisi baru (semua saham digabung, lintas cron otomatis "
                                                "& klik manual) yang boleh dibuka DALAM SATU HARI KALENDER - meniru "
                                                "disiplin trader modal kecil beneran (tidak beli 10 saham sekaligus "
                                                "dalam 1 hari). HANYA membatasi auto-buy, TIDAK mengurangi jumlah "
                                                "baris di tabel Kandidat (lihat 'Jumlah Kandidat Ditampilkan' di "
                                                "bawah - dipisah supaya Bro tetap punya banyak pilihan utk lihat/"
                                                "pilih manual). Default 5.")
    # User: "saya maunya diatas 10 supaya ada pilihan" - dipisah dari max_posisi_per_hari
    # (yang cuma soal auto-buy/penyebaran risiko) krn user tetap mau lihat kandidat LEBIH
    # BANYAK utk pilihan manual (mis. via "Kirim ke Jurnal Real"), walau yang dibeli
    # OTOMATIS tetap dibatasi 5/hari.
    jumlah_kandidat_tampil = st.number_input("Jumlah Kandidat Ditampilkan (tabel Kandidat)", min_value=5, max_value=50, value=20, step=5,
                                              help="Jumlah baris di tabel Kandidat - LEBIH BANYAK dari yang otomatis "
                                                   "dibeli (lihat 'Maks Posisi Baru per Hari' di atas), supaya Bro "
                                                   "tetap punya banyak pilihan utk lihat/pilih sendiri secara "
                                                   "manual. Tidak mempengaruhi batas auto-buy.")
    st.divider()
    st.subheader("Ambang Skor Sinyal")
    sb = st.number_input("Skor min. STRONG BUY", value=7)
    b = st.number_input("Skor min. BUY", value=5,
                         help="Default 5 (bukan 4) - skor 4 net rugi setelah fee di backtest out-of-sample.")
    s = st.number_input("Skor maks. SELL", value=-2); ss = st.number_input("Skor maks. STRONG SELL", value=-4)
    st.divider()
    n_scan = st.select_slider("Jumlah saham dipindai", options=[50, 100, 200, 400, 615, 962], value=400,
                               help="Default 400 (bukan 200) - sejak universe diperluas ke 962 saham resmi "
                                    "BEI, proporsi saham tidak likuid (SKIP ILIKUID) ikut naik, jadi sample "
                                    "200 saham alfabetis pertama kadang terlalu kecil utk konsisten dapat "
                                    "kandidat Swing Trade. 962 = seluruh saham tercatat di IDX. Makin "
                                    "banyak saham dipindai, makin banyak request ke Yahoo Finance - bisa "
                                    "lebih lambat/rawan rate-limit.")
    universe_filter = st.selectbox("Universe Saham", ["Semua", "Syariah (ISSI)", "Konvensional"], index=1,
                                    help="Filter saham yang DIPINDAI berdasarkan keanggotaan ISSI resmi BEI "
                                         "(Indeks Saham Syariah Indonesia). 'Semua' = 962 saham penuh, "
                                         "'Syariah (ISSI)' = 649 saham, 'Konvensional' = 313 saham.")
    refresh = st.button("🔄 Refresh Data Live", use_container_width=True, type="primary")
    st.divider()
    st.subheader("🌐 Kondisi Pasar (IHSG)")
    filter_market = st.checkbox("Sembunyikan kandidat Swing saat IHSG Bearish", value=True,
                                 help="Default AKTIF - divalidasi lewat backtest: sistem breakout Swing ini "
                                      "net rugi di pasar sideways/bearish, net profit konsisten kalau cuma "
                                      "aktif saat IHSG di atas MA50.")
    mode_pemulihan = st.checkbox("🧪 Mode Pemulihan (uji coba)", value=False,
                                  help=f"Hanya berlaku saat IHSG di bawah MA50 TAPI sudah rebound >= {REBOUND_PEMULIHAN_PCT:.0f}% dari "
                                       f"close terendah 20 hari. Kandidat Swing tetap ditampilkan (filter 52-minggu, RR, close solid, "
                                       f"likuiditas tetap berlaku) dgn ukuran posisi dipotong {int((1 - FAKTOR_UKURAN_PEMULIHAN) * 100)}%. "
                                       "BELUM ada bukti historis cukup (cuma 7 sinyal sejenis dlm 10 th) - ini uji coba; hasil live "
                                       "dinilai terpisah di Papan Skor (tab Performance). Default MATI - keputusan beli tetap di Bro.")
    # Bug nyata dari laporan user: setelah filter Minervini (posisi 52-minggu) diterapkan
    # sbg default aktif, di hari tertentu kandidat yang lolos jadi SANGAT sedikit (4 lolos
    # RR/regime, cuma 1 yang lolos Minervini juga) - meski rata-rata 3 tahun filter ini
    # meloloskan 58% kandidat, di hari² tertentu (mis. pasar baru terkoreksi, banyak saham
    # blm 25% dari low 52w) bisa jauh lebih ketat dari rata-rata itu. Dibuat OPSIONAL (spt
    # Gap Trend Aligned) drpd hard-code selalu ON - user bisa matikan saat kandidat terasa
    # terlalu sedikit, README > "Referensi Screener Profesional".
    filter_minervini = st.checkbox("Wajib posisi 52-minggu (Minervini) di Kandidat", value=True,
                                    help="Default AKTIF - divalidasi: kandidat yang GAGAL kriteria ini "
                                         "(blm >=25% dari low 52 minggu, atau masih >35% di bawah high 52 "
                                         "minggu) secara historis MERUGI (median -2,85%). Ambang sisi 'high' "
                                         "sudah dilonggarkan dari 25% ke 35% (~68% kandidat lolos, naik dari "
                                         "58%) khusus utk trader modal kecil yang butuh frekuensi lebih "
                                         "sering - matikan checkbox ini kalau masih terasa terlalu sedikit.")
    st.divider()
    st.subheader("🔬 Screener Sederhana")
    filter_likuiditas_sederhana = st.checkbox(
        "Wajib likuiditas tinggi (Value Traded >= Rp 3 M/hari) di Screener Sederhana",
        value=True,
        help="Gate yang SAMA dipakai tab Kandidat, TAPI baru ditemukan bahwa Screener "
             "Sederhana sebelumnya TIDAK PERNAH cek ini sama sekali - saham tidak likuid "
             "bisa lolos jadi kandidat tanpa disaring. Default AKTIF supaya konsisten "
             "dgn tab Kandidat - matikan kalau kandidat terasa terlalu sedikit (belum "
             "diuji dampaknya scr spesifik ke sistem ini, beda dari filter lain yang "
             "sudah divalidasi lewat backtest).")
    # User (2026-09-12): "berhari2 saya ikuti screener sederhana hampir tidak ada yang
    # tertangkap. mungkin volume rasio perlu dicari idealnya" - diuji funnel dulu (data
    # fresh 30 hari): syarat "Volume Ratio <= 1,0" terbukti PENGHALANG TERBESAR (-85,7%
    # dari kandidat yg sudah lolos Breakout+Minervini). Lanjut diuji sweep PENUH (336
    # saham/3 tahun, walk-forward, formula CURRENT - close_pos>=0.7, target 0.5x, SL cap
    # 5%, exit 2-lapis+Sinyal Jual Dini SAMA persis dgn sistem live): hasilnya TRADE-OFF
    # MONOTON bersih (BUKAN optimum interior spt SL cap di bawah) - makin longgar, makin
    # banyak sinyal TAPI PF turun terus, TIDAK ADA titik ajaib yg dapat KEDUANYA. Volume
    # TINGGI (kebalikannya, >=1.0) diuji juga sbg pembanding - JAUH lebih lemah (PF
    # 2,84-3,47) - mengkonfirmasi ULANG volume RENDAH memang genuine edge, bukan cuma
    # anggapan lama yg belum diuji ulang.
    #   <=0.3: N=47   PF=33,35  avg+33,46%  WR=80,9%  (paling ketat, paling jarang)
    #   <=0.5: N=60   PF=27,46  avg+33,34%  WR=76,7%
    #   <=0.7: N=93   PF=28,71  avg+32,18%  WR=78,5%
    #   <=1.0: N=168  PF=18,33  avg+22,71%  WR=75,6%  (DEFAULT/live sekarang)
    #   <=1.3: N=260  PF=10,84  avg+15,53%  WR=70,8%  (~55% lebih sering, PF turun ~41%)
    #   <=1.5: N=315  PF= 9,16  avg+13,43%  WR=69,5%  (~88% lebih sering, msh JAUH di atas
    #                                                   breakeven & di atas Kandidat ~3-4x)
    #   <=2.0: N=425  PF= 6,97  avg+10,79%  WR=66,1%
    #   Tanpa syarat sama sekali: N=654  PF=5,30  avg+9,16%  WR=60,2%
    # README > "Sweep Volume Ratio Screener Sederhana" utk detail lengkap.
    volume_ratio_max_sederhana = st.slider(
        "Batas Volume Ratio Screener Sederhana (volume HARUS di bawah nilai ini x rata-rata 20D)",
        min_value=0.3, max_value=2.0, value=1.0, step=0.1,
        help="Volume RENDAH saat breakout = inti keunggulan Screener Sederhana (BUKAN salah "
             "ketik - kebalikan dari intuisi umum 'volume tinggi = konfirmasi kuat'). Makin "
             "KECIL angka ini: sinyal makin JARANG tapi makin berkualitas (PF lebih tinggi). "
             "Makin BESAR: sinyal lebih SERING tapi kualitas turun - trade-off MONOTON murni, "
             "bukan ada titik 'terbaik' tunggal. Diuji (336 saham/3 tahun): 1,0 (default, "
             "N=168/3th, PF=18,33) -> 1,3 (~55% lebih sering, PF=10,84) -> 1,5 (~88% lebih "
             "sering, PF=9,16, masih jauh di atas breakeven). Naikkan kalau Bro merasa terlalu "
             "jarang & siap terima kualitas sedikit lebih rendah (msh solid), turunkan kalau "
             "mau lebih selektif.")
    # User: "uji juga stop loss 3%,5%,10%" -> hasilnya TRADE-OFF nyata (bukan satu menang
    # jelas spt volume/RR): makin longgar SL, makin tinggi winrate & avg return, TAPI makin
    # rendah Profit Factor & makin besar rugi terburuk/trade. Awalnya dibuat selectbox 3
    # pilihan tetap - user (2026-09-01): "mungkin dihilangkan saja pilihannya jadi ri
    # risiko 0-10% bisa muncul bersamaan. cukup di nampaakn dikolam risiko berapa
    # risikonya, saya bebas memilih" -> diganti slider bebas 1-10% (bukan dropdown
    # terbatas), spy Bro bisa pilih PERSIS berapa % sendiri, bukan cuma 3 titik.
    sl_cap_pct_sederhana_persen = st.slider(
        "Batas SL Screener Sederhana (%)", min_value=1, max_value=10, value=5, step=1,
        help="Diuji (336 saham/3 tahun, Breakout saja, walk-forward benar, target "
             "proyeksi 0,5x, RR minimum 1,5x) - angka di bawah dari SEBELUM syarat 'Close "
             "solid' ditambahkan (2026-09-12), belum diuji ulang per titik SL dgn filter "
             "itu, anggap sbg estimasi arah: 3% = PF 12,27 (avg +14,44%, winrate 62,3%, "
             "PALING stabil split-half). 5% = PF 12,49 (avg +18,51%, winrate "
             "69,6% - default). 10% = PF 10,76 (avg +25,55%, winrate 74,1% TERTINGGI, "
             "tapi rugi terburuk/trade jauh lebih besar). Makin longgar SL: winrate & avg "
             "return naik, TAPI PF & rugi terburuk memburuk - pilih sesuai toleransi "
             "risiko sendiri, bukan satu angka yang pasti 'terbaik'.")
    sl_cap_pct_sederhana = sl_cap_pct_sederhana_persen / 100
    st.divider()
    st.subheader("🔮 IHSG Gann + Time Cycle")
    st.caption("Sudah diuji historis (10 tahun IHSG) - hit rate-nya SETARA hari acak, bukan lebih akurat. "
               "Detail di tab 'IHSG Analysis'.")
    ihsg_gann_data = analyze_ihsg_gann(ihsg_hist)
    if ihsg_gann_data:
        g = ihsg_gann_data['gann']; c = ihsg_gann_data['current']
        st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:10px;margin-bottom:8px;border:1px solid #334155;"><div style="font-size:11px;color:#94a3b8;">IHSG SAAT INI</div><div style="font-size:18px;font-weight:700;color:#38bdf8;">{c:,.0f}</div></div>""", unsafe_allow_html=True)
        st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:10px;margin-bottom:8px;border:1px solid #334155;"><div style="font-size:11px;color:#94a3b8;">GANN BIAS</div><div style="font-size:12px;font-weight:600;color:#fbbf24;">{ihsg_gann_data['bias']}</div></div>""", unsafe_allow_html=True)
        if ihsg_gann_data['cycle_alert']:
            upcoming_now = [x for x in ihsg_gann_data['cycles'] if x['days_from_now'] <= 7][:1]
            if upcoming_now:
                st.markdown(f"""<div style="background:#7f1d1d;border-radius:8px;padding:8px;margin-top:8px;border:1px solid #dc2626;"><div style="font-size:11px;color:#fca5a5;">⚠️ TIME CYCLE DEKAT</div><div style="font-size:12px;color:#f87171;font-weight:600;">{upcoming_now[0]['type']} {upcoming_now[0]['days']}D → {upcoming_now[0]['date']}</div></div>""", unsafe_allow_html=True)
    st.divider()
    st.subheader("⚡ Volatility Regime")
    vol = volatility_regime(ihsg_hist)
    if vol:
        st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:10px;margin-bottom:8px;border:1px solid {vol['color']};"><div style="font-size:11px;color:#94a3b8;">IHSG VOLATILITY</div><div style="font-size:14px;font-weight:700;color:{vol['color']};">{vol['regime']} ({vol['atr_pct']:.2f}%)</div><div style="font-size:10px;color:#94a3b8;margin-top:2px;">{vol['desc']}</div></div>""", unsafe_allow_html=True)
    st.divider()
    st.subheader("📱 Telegram Alert")
    alert_messages = check_alert_conditions(ihsg_gann_data, regime.get("close", 0) if regime else 0)
    if alert_messages:
        st.markdown(f"""<div style="background:#7f1d1d;border-radius:8px;padding:10px;margin-bottom:8px;border:1px solid #dc2626;"><div style="font-size:11px;color:#fca5a5;font-weight:600;">🚨 {len(alert_messages)} ALERT AKTIF</div></div>""", unsafe_allow_html=True)
        for msg in alert_messages[:3]: st.markdown(f"<div style='font-size:10px;color:#f87171;margin-bottom:2px;'>• {msg}</div>", unsafe_allow_html=True)
    if st.button("📤 Kirim Alert ke Telegram", use_container_width=True, key="btn_telegram_alert"):
        if alert_messages:
            msg_text = "🚨 *IHSG ALERT* 🚨\n\n" + "\n".join(alert_messages) + f"\n\n📊 IHSG: {regime.get('close', 0):,.0f}\n🕐 {datetime.now().strftime('%d %b %Y %H:%M')}"
            try: send_telegram_message(msg_text); st.success("✅ Alert terkirim ke Telegram!")
            except Exception as e: st.error(f"Gagal kirim: {str(e)}")

params = {"min_value_traded": min_vt * 1_000_000_000, "crash_veto": crash_veto, "donchian_lookback": int(donchian_lb), "score_strong_buy": sb, "score_buy": b, "score_sell": s, "score_strong_sell": ss}
if universe_filter == "Syariah (ISSI)":
    universe_scan = universe[universe["Syariah"] == True]
elif universe_filter == "Konvensional":
    universe_scan = universe[universe["Syariah"] == False]
else:
    universe_scan = universe
tickers = universe_scan["Kode"].tolist()[:int(n_scan)]
if refresh: st.cache_data.clear()


# Bug performa nyata dari laporan user ("aplikasi ini sangat lambat loadingnya", TERUS-MENERUS
# bukan cuma sesekali): build_screener_table() (hitung Score/Signal/MA20/50/200/Donchian/Gap
# utk SAMPAI 400 saham) dulu TIDAK di-cache sama sekali - padahal fetch harga mentahnya
# (get_price_history_with_report) SUDAH di-cache 15 menit. Streamlit menjalankan ULANG SELURUH
# skrip (termasuk semua ~19 tab, terlepas mana yang lagi dibuka user - fakta arsitektur
# `st.tabs()` yang sudah diverifikasi sesi ini) di SETIAP interaksi apa pun, jadi perhitungan
# CPU berat ini (rolling MA/Donchian/gap utk ratusan saham) diulang dari nol tiap klik di
# MANA PUN di app, bukan cuma saat data live benar2 di-refresh. Fix: bungkus fetch+compute
# jadi SATU fungsi ter-cache (kunci: tickers + params, SAMA persis pola yg sudah dipakai
# _fetch_price_history_cached_v2) - ttl 300 detik msh cukup segar utk screener harian, TAPI
# menghapus biaya kalkulasi berulang di setiap klik selama app dibuka.
@st.cache_data(ttl=300, show_spinner=False)
def _scan_dan_bangun_tabel(tickers_key: list[str], params_key: dict):
    price_data_inner, failed_tickers_inner = get_price_history_with_report(tickers_key)
    universe_inner = load_ticker_universe()
    table_inner = build_screener_table(price_data_inner, universe_inner, params_key)
    return price_data_inner, table_inner, failed_tickers_inner


with st.spinner(f"Mengambil data live untuk {len(tickers)} saham..."):
    price_data, table, failed_tickers = _scan_dan_bangun_tabel(tickers, params)
    if table.empty: st.warning("Belum ada data yang berhasil diambil."); st.stop()
if failed_tickers:
    with st.expander(f"⚠️ {len(failed_tickers)} saham gagal diambil setelah retry (bukan diam-diam "
                      "diabaikan - hasil scan di bawah TIDAK lengkap)", expanded=False):
        st.write(", ".join(failed_tickers))

# PERINGATAN DATA BASI (2026-09-01) - user melaporkan "Tanggal Harga" nyangkut di 28
# Agustus walau sudah refresh berulang kali DAN reboot app penuh - dikonfirmasi via tes
# langsung: fetch_price_history() yang SAMA persis, dijalankan dari luar, berhasil dapat
# data terbaru (bukan bug di kode kita) - kemungkinan besar Yahoo Finance sendiri yang
# menahan/menyajikan respons basi khusus utk jaringan cloud hosting (Streamlit Cloud),
# masalah yang sudah dikenal luas utk aplikasi berbasis yfinance yang dihosting gratis -
# BUKAN sesuatu yang bisa diperbaiki dari sisi kode kita. Yang BISA dilakukan: beri tahu
# user SECARA JELAS begitu ini terjadi lagi, drpd diam-diam menampilkan data basi seolah
# normal - modus tanggal bar TERAKHIR di seluruh saham yang berhasil diambil, dibandingkan
# hari ini (buffer 3 hari kalender, bukan hari bursa persis, supaya TIDAK salah alarm di
# akhir pekan biasa - Sabtu/Minggu, tanpa perlu kalender libur bursa yang presisi).
if price_data:
    _tgl_terakhir_per_saham = [df.index[-1].date() for df in price_data.values() if df is not None and not df.empty]
    if _tgl_terakhir_per_saham:
        from collections import Counter
        _tgl_modus = Counter(_tgl_terakhir_per_saham).most_common(1)[0][0]
        _selisih_hari = (datetime.now(WIB).date() - _tgl_modus).days
        if _selisih_hari > 3:
            st.error(f"🚨 Data yang diambil kelihatannya BASI - mayoritas saham baru sampai "
                     f"**{_tgl_modus.strftime('%d %b %Y')}** ({_selisih_hari} hari lalu), padahal "
                     f"harusnya lebih baru. Ini BUKAN cache aplikasi (sudah dicek: fetch data yang "
                     f"sama dari luar app berhasil dapat data terbaru) - kemungkinan besar Yahoo "
                     f"Finance menahan respons basi khusus utk jaringan cloud hosting. Coba lagi "
                     f"beberapa saat, atau tunggu - biasanya pulih sendiri.")

# Sektor & Syariah dari data resmi BEI (tickers_idx.csv) - statis, instan, tanpa fetch
# tambahan (beda dgn versi lama yg fetch live per-saham ke Yahoo Finance & opt-in krn lambat).
table["Sektor"] = table["Kode"].map(dict(zip(universe["Kode"], universe["Sektor"])))
table["Syariah"] = table["Kode"].map(dict(zip(universe["Kode"], universe["Syariah"])))

st.caption(f"Terakhir refresh: {datetime.now().strftime('%d %b %Y, %H:%M')} · {len(table)}/{len(tickers)} saham")
if regime["status"] == "BEARISH": st.error(f"📉 IHSG BEARISH (Close {regime['close']:,.0f} < MA50 {regime['ma']:,.0f})")
elif regime["status"] == "BULLISH": st.success(f"📈 IHSG BULLISH (Close {regime['close']:,.0f} > MA50 {regime['ma']:,.0f})")
elif regime["status"] == "UNKNOWN" and filter_market: st.warning("⚠️ Regime IHSG tidak terhitung (data kurang) - kandidat Swing disembunyikan (safe default, sama seperti BEARISH).")
if regime_ext["status"] == "PEMULIHAN":
    st.info(f"🌱 **IHSG dalam fase PEMULIHAN**: masih di bawah MA50 tapi sudah rebound +{regime_ext['rebound_pct']:.1f}% dari close terendah "
            f"20 hari ({regime_ext['low20']:,.0f}). Kandidat Swing masih disembunyikan oleh filter regime. "
            + ("**Mode Pemulihan (uji coba) AKTIF** - kandidat ditampilkan dengan ukuran posisi dipotong." if mode_pemulihan else
               "Centang **🧪 Mode Pemulihan (uji coba)** di sidebar untuk melihat kandidat dgn ukuran posisi dipotong (belum ada bukti historis cukup - lihat Papan Skor di tab Performance)."))

# Index utama (IHSG/LQ45/JII) - IDX30 & SRI-KEHATI tidak dimasukkan krn tidak ada data
# gratis dari Yahoo Finance utk keduanya (sudah dicoba beberapa simbol, lihat screener.py).
idx_snapshot = fetch_index_snapshot(ihsg_hist)
if idx_snapshot:
    idx_cols = st.columns(len(idx_snapshot))
    for i, (label, d) in enumerate(idx_snapshot.items()):
        idx_cols[i].metric(label, f"{d['close']:,.0f}", f"{d['change_pct'] * 100:+.2f}%")
# BUG lama: market_ok cuma blokir kalau status persis "BEARISH", TAPI
# build_trade_candidates() (dipanggil di bawah dgn require_bullish_regime=filter_market)
# blokir kalau status BUKAN "BULLISH" (jadi juga blokir status "UNKNOWN" - data IHSG
# kurang/gagal fetch). Akibatnya: saat status UNKNOWN, market_ok bilang "aman" (BUY
# ditampilkan) TAPI cands_swing_all diam2 KOSONG (regime/RR tidak lolos) - user lihat
# sinyal BUY tanpa Entry/SL/Target, membingungkan. Disamakan jadi 1 kondisi yg SAMA
# PERSIS dgn build_trade_candidates(): market_ok = TRUE hanya kalau filter dimatikan
# ATAU status benar2 BULLISH.
mode_pemulihan_aktif = bool(mode_pemulihan and regime_ext["status"] == "PEMULIHAN")
market_ok = (not filter_market) or (regime["status"] == "BULLISH") or mode_pemulihan_aktif

# Total Equity terbaru (kalau ada snapshot) - dipakai utk hitung Lot Auto-BUY berbasis risiko
# (risk_pct_per_trade% dari modal / jarak Entry-SL), bukan lagi angka tetap 10 lot utk semua
# saham. Gagal ambil (belum ada snapshot/Sheets belum terhubung) -> None, build_trade_candidates
# fallback ke perilaku lama (Lot tidak diisi disini, default 10 di gsheet_journal.py).
total_equity_now = None
if gj.is_configured():
    try:
        eq_df_now = eq.load_equity()
        if not eq_df_now.empty:
            ts_now = eq.total_equity_over_time(eq_df_now)
            if not ts_now.empty:
                total_equity_now = float(ts_now["Total Equity (Rp)"].iloc[-1])
    except Exception:
        total_equity_now = None

# Day Trading dihapus - tidak ada parameter/sinyal yang terbukti konsisten profit
# (lihat README > "Day Trading: Bukan Soal Parameter, Tapi Desain Sinyal").
# top_n dipisah dari batas auto-buy - user: "saya maunya diatas 10 supaya ada pilihan"
# (mis. kolom "Rekomendasi" SWING TRADE vs WAIT butuh lebih banyak bahan utk dipilih
# manual). Jumlah TAMPIL (jumlah_kandidat_tampil, default 20) != jumlah yang DIBELI
# OTOMATIS (max_posisi_per_hari, default 5, diterapkan di open_positions_from_candidates())
# - open_positions_from_candidates() akan tetap ambil cuma sebanyak max_posisi_per_hari
# TERATAS (sudah diurutkan RR/VCP/Score) dari daftar yang lebih panjang ini.
cands_swing_all = build_trade_candidates(table, price_data, int(donchian_lb), min_rr_swing, top_n=int(jumlah_kandidat_tampil),
                                          require_bullish_regime=(filter_market and not mode_pemulihan_aktif), regime_status=regime["status"],
                                          total_equity=total_equity_now,
                                          risk_pct=risk_pct_per_trade * (FAKTOR_UKURAN_PEMULIHAN if mode_pemulihan_aktif else 1.0),
                                          require_minervini_position=filter_minervini)
if total_equity_now is None:
    st.sidebar.caption("💡 Lot Auto-BUY masih default (10 lot/saham) - isi snapshot di tab **Equity > Catat "
                        "Snapshot** supaya position sizing dihitung dari Total Equity + Risiko per Trade.")

# Tampilkan Market Breadth di main area (karena price_data baru di-load di sini)
breadth = market_breadth(price_data, tickers[:int(n_scan)], lookback=20)
if breadth:
    # Dipisah jadi 2 baris - "advancers/decliners" (naik/turun HARI INI dibanding kemarin)
    # dan "% above MA20" (posisi tren) itu DUA metrik independen, bukan satu angka yang
    # saling melengkapi - dulu digabung satu baris jadi kelihatan seperti totalnya harus
    # pas (222+258 vs 613 saham), padahal wajar beda krn sisanya close-nya persis sama
    # dgn kemarin (saham kurang likuid, umum di IDX).
    tidak_berubah = breadth['total'] - breadth['advancers'] - breadth['decliners']
    st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:10px;margin-bottom:12px;border:1px solid #334155;">
<div style="font-size:11px;color:#94a3b8;">MARKET HEALTH: {breadth['health']}</div>
<div style="font-size:10px;color:#94a3b8;margin-top:4px;">Advance/Decline HARI INI: {breadth['advancers']}↑ {breadth['decliners']}↓ {tidak_berubah} tetap (dari {breadth['total']} saham)</div>
<div style="font-size:10px;color:#94a3b8;margin-top:2px;">Trend (di atas MA20): {breadth['above_pct']}% dari {breadth['total']} saham</div>
</div>""", unsafe_allow_html=True)

# Kinerja Sektor & Syariah vs Konvensional - dijajarkan 1 baris (st.columns(2)) supaya
# hemat tempat vertikal, bukan 2 expander bertumpuk.
sect_perf = sec.sector_performance(table)
syar_breadth = sec.syariah_breadth(table)
exp_col1, exp_col2 = st.columns(2)
with exp_col1:
    with st.expander(f"🏷️ Kinerja Sektor{' (' + str(len(sect_perf)) + ' sektor)' if not sect_perf.empty else ''}",
                      expanded=False):
        if sect_perf.empty:
            st.caption("Data sektor tidak tersedia utk saham yang dipindai.")
        else:
            st.caption("Rata-rata Perubahan % antar saham per sektor (equal-weight) - BUKAN "
                        "cap-weighted resmi seperti indeks sektoral IDX-IC, karena free float "
                        "weight per saham tidak diikutkan dalam agregasi ini. Sektor dari "
                        "klasifikasi IDX-IC resmi (tickers_idx.csv, evaluasi BEI per 6 bulan).")
            n_cols_sect = 4
            for start in range(0, len(sect_perf), n_cols_sect):
                chunk = sect_perf.iloc[start:start + n_cols_sect]
                cols_sect = st.columns(n_cols_sect)
                for i, (_, r) in enumerate(chunk.iterrows()):
                    pct = r["rata_rata"] * 100
                    color = "#4ade80" if pct >= 0 else "#f87171"
                    with cols_sect[i]:
                        st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:12px;margin-bottom:10px;border:1px solid #334155;text-align:center;">
<div style="font-size:22px;">{sec.sector_icon(r['Sektor'])}</div>
<div style="font-size:11px;color:#cbd5e1;font-weight:600;margin-top:4px;min-height:28px;">{r['Sektor']}</div>
<div style="font-size:15px;font-weight:700;color:{color};margin-top:2px;">{pct:+.2f}%</div>
<div style="font-size:9px;color:#64748b;">{int(r['jumlah_saham'])} saham</div>
</div>""", unsafe_allow_html=True)
with exp_col2:
    # Syariah vs Konvensional - dari keanggotaan ISSI resmi (tickers_idx.csv) - supaya
    # kelihatan apakah pergerakan pasar hari ini lebih ditopang saham syariah atau
    # konvensional, bukan cuma angka Market Health gabungan yang menyembunyikan perbedaan itu.
    if syar_breadth is not None and not syar_breadth.empty:
        with st.expander("☯️ Syariah vs Konvensional", expanded=False):
            st.caption("Keanggotaan ISSI (Indeks Saham Syariah Indonesia) resmi BEI, evaluasi per 6 bulan.")
            cols_syar = st.columns(len(syar_breadth))
            for i, (_, r) in enumerate(syar_breadth.iterrows()):
                pct = r["rata_rata"] * 100
                color = "#4ade80" if pct >= 0 else "#f87171"
                with cols_syar[i]:
                    st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:12px;border:1px solid #334155;text-align:center;">
<div style="font-size:13px;color:#cbd5e1;font-weight:600;">{r['Kelompok']}</div>
<div style="font-size:17px;font-weight:700;color:{color};margin-top:4px;">{pct:+.2f}%</div>
<div style="font-size:10px;color:#94a3b8;margin-top:2px;">{int(r['naik'])}↑ {int(r['turun'])}↓ dari {int(r['jumlah_saham'])} saham</div>
</div>""", unsafe_allow_html=True)

# Tab "🏦 Broker" DIHAPUS TOTAL 2026-09-12 (audit mendalam, user minta dihapus) - dulu isinya
# tombol "Connect"/"Execute Order" yg 100% placeholder (BrokerAPI tidak pernah menghubungi
# broker manapun) + dropdown broker terpisah yg tidak nyambung ke Sekuritas asli (tab Jurnal
# Real). Bagian yg murni informasi (tabel perbandingan fee + panduan API) dipindah ke Tutorial
# > Manajemen Portofolio (tutorial.py::show_portfolio_management()).
#
# Tab "📜 Riwayat Saham" DIHAPUS 2026-09-12 (user: "riwayat saham mungkin dihapus saja
# sejauh ini belum ada mamfaat") - snapshot harian otomatis (auto_run.py) dihentikan juga
# (lihat komentar di sana), TIDAK ada gunanya terus menulis ke sheet yang sudah tidak
# ditampilkan lagi. riwayat_journal.py TETAP disimpan (kode berfungsi & teruji, bukan
# placeholder palsu spt BrokerAPI - beda kasus) siapa tahu berguna lagi nanti; data yang
# SUDAH terlanjur tersimpan di Google Sheets TIDAK dihapus (bukan kewenangan/akses sesi
# ini - hapus manual sendiri di sheet-nya kalau mau).
t_kandidat, t_peluang, t_sederhana, t_openlow, t_gap, t_semua, t_grafik, t_real, t_equity, t_perf, t_kalk, t_fundamental, t_invest, t_ihsg, t_corr, t_astro, t_sentiment, t_ml, t_options, t_tutorial = st.tabs([
    "🏆 Kandidat", "🎯 Peluang", "🔬 Screener Sederhana", "🕯️ Open=Low", "📊 Gap Up/Down", "📋 Semua", "📉 Grafik", "💼 Jurnal Real", "💰 Equity", "🚀 Performance",
    "🧮 Kalkulator", "📊 Fundamental", "🏛️ Value Invest", "📊 IHSG Analysis", "🔗 Correlation", "🌙 Astronacci", "📰 Sentiment", "🤖 ML Signal", "📉 Options", "📚 Tutorial"
])
# Tab "Open=Low" & "Gap Up/Down" SETARA dgn "Kandidat" (bukan sub-menu tersembunyi di
# dalam tab "Semua") - keduanya TETAP eksploratif/belum dibacktest, cuma diberi status
# tampilan yang sama menonjolnya dgn Kandidat. Lihat isinya masing-masing di bawah.
# Tab "Backtest" & "Top 10" digabung ke tab Kandidat - aksi "Buka Posisi Otomatis" ada
# di bawah tabel kandidat.

# ============================================================================
# TAB 1: KANDIDAT TERBAIK
# ============================================================================
with t_kandidat:
    picks = table[table["Signal"].isin(["STRONG BUY", "BUY"])].copy()
    if mode_pemulihan_aktif:
        st.warning(f"🧪 **MODE PEMULIHAN (UJI COBA) AKTIF** - IHSG masih di bawah MA50 ({regime_ext['close']:,.0f} < {regime_ext['ma']:,.0f}) "
                   f"tapi sudah rebound +{regime_ext['rebound_pct']:.1f}% dari dasar 20 hari. Lot di bawah dihitung dgn risiko "
                   f"{int(FAKTOR_UKURAN_PEMULIHAN * 100)}% dari biasa. **Belum ada bukti historis cukup** untuk kondisi ini (7 sinyal sejenis "
                   f"dlm 10 tahun) - masuk bertahap, maks {MAKS_POSISI_BARU_PEMULIHAN} posisi baru/hari, dan cek Papan Skor di tab Performance. "
                   "Bukan rekomendasi beli.")
    if not market_ok:
        alasan_regime = "IHSG Bearish" if regime["status"] == "BEARISH" else "regime IHSG tidak terhitung"
        st.info(f"🚦 Kandidat BUY disembunyikan sementara karena {alasan_regime}.")
        picks = picks.iloc[0:0]
    if not picks.empty:
        # Entry/SL/Target/RR pakai build_trade_candidates() yg divalidasi backtest -
        # kandidat yg tidak lolos RR/regime otomatis tidak muncul di sini.
        if not cands_swing_all.empty:
            cands_valid = cands_swing_all.copy()
            cands_valid["Tipe"] = "🌊 SWING TRADE"
            cands_valid = cands_valid.sort_values("RR", ascending=False)
            cands_valid = cands_valid.rename(columns={"Saham": "Kode"})
            cands_valid["Risiko %"] = ((cands_valid["Entry"] - cands_valid["Stop Loss"]) / cands_valid["Entry"] * 100).round(1)
            # Bug nyata dari laporan user: "VCP Kuat"/"Momentum 5 Hari" tidak pernah muncul di
            # tabel Kandidat walau kode sudah dipastikan versi terbaru (ditambah penanda versi
            # eksplisit di sidebar utk mematahkan semua dugaan cache/deploy). Root cause: KEDUA
            # kolom ini SUDAH ada di `picks` (dari `table`, lewat build_screener_table()) DAN
            # ADA LAGI di `cands_valid` (dari cands_swing_all, lewat build_trade_candidates())
            # - pandas.merge() dgn nama kolom yang SAMA di kedua sisi otomatis menambahkan
            # suffix "_x"/"_y" (default `suffixes=('_x','_y')`), jadi "VCP Kuat" brubah diam2
            # jadi "VCP Kuat_x"/"VCP Kuat_y" - BUKAN hilang, cuma ganti nama tanpa error/warning
            # apa pun. TIDAK PERLU digabung ulang - `picks` SUDAH punya nilai yang identik
            # langsung dari `table` (build_trade_candidates() sendiri MEMBACA nilai ini dari
            # `table` yang sama, jadi nilainya pasti sama, redundan kalau digabung lagi).
            kolom_merge = ["Kode", "Tipe", "RR", "Entry", "Target", "Stop Loss", "Risiko %", "Hari Likuid (20h)"]
            picks = picks.merge(cands_valid[kolom_merge], on="Kode", how="inner")
        else:
            picks = picks.iloc[0:0]
            st.info("Tidak ada kandidat yang lolos kriteria RR/regime/posisi 52-minggu yang sudah divalidasi.")
    if not picks.empty and "Tipe" in picks.columns:
        st.markdown("""<div style="background:#1e3a8a;border-radius:8px;padding:10px 14px;margin-bottom:10px;border:1px solid #2563eb;">
<div style="font-size:16px;font-weight:800;color:#fff;letter-spacing:0.3px;">🌊 SWING TRADE TERVALIDASI</div>
<div style="font-size:12px;color:#dbeafe;margin-top:3px;">RR / Entry / Target / Stop Loss = harga mati. <b>Disiplin kunci sukses trading.</b></div>
</div>""", unsafe_allow_html=True)
        fcol1, fcol2, fcol3 = st.columns(3)
        with fcol1:
            sektor_pilih_1 = st.multiselect("🏷️ Sektor", options=sorted(picks["Sektor"].dropna().unique().tolist()), key="sektor_tab1")
            if sektor_pilih_1:
                picks = picks[picks["Sektor"].isin(sektor_pilih_1)]
        with fcol2:
            if "Rekomendasi" in picks.columns:
                available_r = sorted(picks["Rekomendasi"].dropna().unique().tolist())
                r_filter = st.multiselect("Rekomendasi", options=available_r, default=available_r)
                if r_filter:
                    picks = picks[picks["Rekomendasi"].isin(r_filter)]
        with fcol3:
            if "Quality" in picks.columns:
                available_q = sorted(picks["Quality"].dropna().unique().tolist())
                q_filter = st.multiselect("Quality Rating", options=available_q, default=available_q)
                if q_filter:
                    picks = picks[picks["Quality"].isin(q_filter)]
    if not picks.empty and "RR" in picks.columns:
        picks = picks.sort_values(["RR", "Quality Score"], ascending=[False, False])
    if picks.empty:
        st.info("Tidak ada saham yang lolos filter. Coba longgarkan filter di atas.")
    else:
        # SL % referensi bebas (2026-09-10, user: "bisa buat rumus ini dalam sistem"
        # setelah tanya "harga KETR 940 SL 2% berapa" - awalnya kolom "SL 5%" tetap,
        # diganti input bebas supaya tidak perlu minta kolom baru tiap ganti angka).
        # Rumus: SL = Entry x (1 - persen/100) - SAMA persis dipakai user manual sebelumnya.
        # MURNI referensi, TIDAK menggantikan kolom "Stop Loss" resmi sistem (struktural,
        # dari Donchian Low/MA20 - dipakai hitung Lot/RR sebenarnya).
        sl_ref_pct = st.number_input("Referensi cepat: SL berapa % dari Entry?", min_value=1.0,
                                      max_value=20.0, value=5.0, step=0.5, key="sl_ref_pct_kandidat",
                                      help="Kolom tambahan di tabel di bawah, Entry x (1-persen/100) - "
                                           "murni referensi cepat, BUKAN SL resmi sistem (kolom "
                                           "'Stop Loss' tetap dari Donchian Low/MA20/cap 10%, itu yang "
                                           "dipakai hitung Lot & RR sebenarnya).")
        show = picks.copy()
        show["Harga"] = show["Harga"].map(lambda x: f"Rp{x:,.0f}")
        show["Perubahan %"] = (picks["Perubahan %"] * 100).map(lambda x: f"{x:+.2f}%")
        if "Naik dari Open %" in show.columns:
            show["Naik dari Open %"] = picks["Naik dari Open %"].map(lambda x: f"{x:+.2f}%")
        show["Value Traded (Rp)"] = picks["Value Traded (Rp)"].map(lambda x: f"Rp{x/1e9:,.1f} M")
        show["Volume Ratio"] = picks["Volume Ratio"].map(lambda x: f"{x:.1f}x")
        if "Quality Score" in show.columns:
            show["Quality Score"] = show["Quality Score"].map(lambda x: f"{float(x):.1f}" if pd.notnull(x) and x != "" else "-")
        if "Risiko %" in show.columns:
            show["Risiko %"] = show["Risiko %"].map(lambda x: f"{x:.1f}%" if pd.notnull(x) else "-")
        # VCP Kuat (kontraksi volatilitas sebelum breakout, referensi Minervini/VCP) - INFO
        # + sudah dipakai boost ranking di build_trade_candidates(), bukan filter keras (lihat
        # komentar di screener.py kenapa: win rate/SL rate membaik tapi median return
        # kelompoknya tetap negatif - bukan sinyal "pasti untung", cuma kecenderungan lebih
        # baik).
        if "VCP Kuat" in show.columns:
            show["VCP Kuat"] = show["VCP Kuat"].map(lambda x: "💪 Ya" if x else "-")
        # Momentum 5 Hari Beruntun + Volume Naik (pola dari kursus user, TERVALIDASI lebih
        # kuat dari VCP - avg return +0,43%/+1,51% 1D/5D, split-half konsisten POSITIF di
        # kedua paruh) - INFO + boost ranking (lihat komentar di screener.py).
        if "Momentum 5 Hari" in show.columns:
            show["Momentum 5 Hari"] = show["Momentum 5 Hari"].map(lambda x: "🚀 Ya" if x else "-")
        kolom_sl_ref = f"SL {sl_ref_pct:g}%"
        if "Entry" in show.columns:
            show[kolom_sl_ref] = (picks["Entry"] * (1 - sl_ref_pct / 100))
        for col in ["RR", "Entry", "Target", "Stop Loss", kolom_sl_ref]:
            if col in show.columns:
                if col == "RR":
                    show[col] = show[col].map(lambda x: f"{x:.2f}x" if pd.notnull(x) and x > 0 else "-")
                else:
                    show[col] = show[col].map(lambda x: f"Rp{x:,.0f}" if pd.notnull(x) and x > 0 else "-")
        # "Tipe" (selalu sama) & "Harga" (= Entry dibulatkan) tidak ditampilkan - redundan.
        kolom_tampil = [
            "Kode", "Nama", "Signal", "Score",
            "RR", "Risiko %", "Entry", "Tanggal Harga", "Target", "Stop Loss", kolom_sl_ref,
            "Rekomendasi", "Confidence", "Quality", "Quality Score", "Trend", "Smart Money", "Momentum",
            "Perubahan %", "Naik dari Open %", "Volume Ratio", "Value Traded (Rp)", "Hari Likuid (20h)", "Status Breakout",
            # VCP Kuat & Momentum 5 Hari dipindah ke PALING AKHIR (saran user) - relatif jarang
            # terisi (cuma sedikit saham yang lolos kriteria ini tiap hari), jadi lebih pas di
            # ujung drpd di tengah tabel yang bikin kolom2 utama (RR/Entry/Target/SL) makin ke
            # kanan/tersembunyi kalau layar sempit.
            "VCP Kuat", "Momentum 5 Hari",
        ]
        kolom_tampil.insert(2, "Sektor")
        kolom_tampil = [col for col in kolom_tampil if col in show.columns]
        def color_rec(val):
            val = str(val)
            if "SWING TRADE" in val: return "background-color: #2563eb; color: white; font-weight: bold;"
            if "AVOID" in val: return "background-color: #dc2626; color: white; font-weight: bold;"
            if "WAIT" in val: return "background-color: #eab308; color: black; font-weight: bold;"
            return ""
        def color_confidence(val):
            # SWING TRADE cuma tersisa confidence 85/70 (conf 55 didowngrade ke WAIT -
            # lihat get_trade_recommendation() & README > "Backtest Confidence Tier
            # SWING TRADE"). Backtest 615 saham/5 tahun: 85 TIDAK mengungguli 70 (avg
            # net return 1.27% vs 1.94%, keduanya konsisten positif di 2 paruh waktu) -
            # jadi keduanya diberi warna yang SETARA, bukan digradasi seolah 85 > 70.
            try:
                c = int(str(val).replace("%", "").strip())
            except ValueError:
                return ""
            if c in (85, 70): return "background-color: #1d4ed8; color: white; font-weight: bold;"
            return ""
        def color_q(val):
            val = str(val)
            if "HIGH" in val: return "background-color: #065f46; color: white; font-weight: bold;"
            if "MODERATE" in val: return "background-color: #92400e; color: white; font-weight: bold;"
            return ""
        def color_rr(val):
            try:
                rr = float(str(val).replace("x", "").strip())
                if rr >= 3.0: return "background-color: #16a34a; color: white; font-weight: bold;"
                elif rr >= 2.0: return "background-color: #2563eb; color: white; font-weight: bold;"
                elif rr >= 1.5: return "background-color: #eab308; color: black; font-weight: bold;"
                else: return "background-color: #dc2626; color: white; font-weight: bold;"
            except:
                return ""
        styler = show[kolom_tampil].style
        if "Rekomendasi" in kolom_tampil:
            styler = styler.map(color_rec, subset=["Rekomendasi"])
        if "Confidence" in kolom_tampil:
            styler = styler.map(color_confidence, subset=["Confidence"])
        if "Quality" in kolom_tampil:
            styler = styler.map(color_q, subset=["Quality"])
        if "RR" in kolom_tampil:
            styler = styler.map(color_rr, subset=["RR"])
        if "Hari Likuid (20h)" in kolom_tampil:
            st.caption("💧 **Hari Likuid (20h)**: dari 20 hari bursa terakhir, berapa hari yang Value "
                       "Traded HARIANNYA SENDIRI (bukan rata-rata) sudah >= Rp3 M - kalau angkanya "
                       "rendah (mis. <10) padahal lolos gate likuiditas (yang pakai RATA-RATA), "
                       "kemungkinan besar likuiditasnya 'meledak sewaktu-waktu' - lebih sulit keluar "
                       "posisi nanti. INFO saja, bukan filter (belum cukup bukti utk jadi aturan keras) "
                       "- nilai sendiri sebelum beli.")
        st.dataframe(styler, use_container_width=True, hide_index=True, height=460, key="df_kandidat_final")
        st.download_button("⬇️ Download Excel", to_excel_bytes(show[kolom_tampil]), file_name=f"kandidat_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME)
        overlay_fundamental_arb(picks, "Kode", "Entry", "kandidat")

    # ------------------------------------------------------------------------
    # SINYAL JUAL (posisi yang PERNAH muncul BUY di sini, sekarang berpotensi lanjut
    # turun) - user: "seingatku posisi hanya untuk backtest. apakah bisa ditambahkan
    # langsung di kandidat...berpotensi berlanjut muncul dikandidat sebagai signal sell."
    # Preview READ-ONLY (gj.preview_sinyal_jual_dini() TIDAK menutup apa pun) - keputusan
    # tutup sebenarnya tetap lewat gj.auto_close_positions() (cron otomatis, atau tombol
    # "Proses Sekarang" di bawah - SAMA fungsi yang sungguh menulis ke sheet).
    # ------------------------------------------------------------------------
    if gj.is_configured():
        try:
            price_lookup_kandidat = dict(zip(table["Kode"], table["Harga"])) if not table.empty else {}
            hl_lookup_kandidat = {kode: (float(df["High"].iloc[-1]), float(df["Low"].iloc[-1]))
                                   for kode, df in price_data.items() if df is not None and not df.empty}
            sinyal_jual = gj.preview_sinyal_jual_dini(price_lookup_kandidat, hl_lookup_kandidat)
        except Exception as e:
            sinyal_jual = pd.DataFrame()
            st.divider()
            st.error(f"❌ Gagal memuat Sinyal Jual: {e}")
        else:
            # SELALU tampilkan kotak ini (bukan hanya kalau ada isinya) - user melaporkan
            # "tidak menemukan kotak merah" saat kotak ini disembunyikan total ketika
            # kosong; sekarang kelihatan jelas apakah memang tidak ada sinyal (state
            # normal) vs fitur tidak jalan sama sekali (akan muncul sbg error di atas).
            st.divider()
            st.markdown("""<div style="background:#7f1d1d;border-radius:8px;padding:10px 14px;margin-bottom:10px;border:1px solid #dc2626;">
<div style="font-size:16px;font-weight:800;color:#fff;letter-spacing:0.3px;">🔴 SINYAL JUAL - Posisi Sudah Profit, Mulai Turun</div>
<div style="font-size:12px;color:#fecaca;margin-top:3px;">Saham ini pernah muncul BUY & masih OPEN - harga sekarang sudah turun cukup jauh dari puncaknya sejak dibeli, TAPI masih untung. Berpotensi lanjut turun - segera evaluasi.</div>
</div>""", unsafe_allow_html=True)
            if sinyal_jual.empty:
                st.info("Tidak ada posisi OPEN yang memenuhi kriteria Sinyal Jual Dini saat ini "
                        "(turun >=10% dari puncak sejak dibeli, sambil masih profit).")
            else:
                tampil_jual = sinyal_jual.copy()
                for col in ["Harga Beli", "Harga Sekarang", "Puncak Sejak Beli"]:
                    tampil_jual[col] = tampil_jual[col].map(lambda x: f"Rp{x:,.0f}")
                for col in ["Turun dari Puncak (%)", "P&L Saat Ini (%)"]:
                    tampil_jual[col] = tampil_jual[col].map(lambda x: f"{x:+.2f}%")
                st.dataframe(tampil_jual, use_container_width=True, hide_index=True, key="df_sinyal_jual_kandidat")
                if st.button("🔴 Proses Sinyal Jual Sekarang", key="btn_proses_jual_dini_kandidat"):
                    with st.spinner("Menutup posisi yang memenuhi Sinyal Jual Dini..."):
                        diproses = gj.auto_close_positions(price_lookup_kandidat, hl_lookup_kandidat)
                    if diproses:
                        st.success(f"✅ Ditutup: {', '.join(diproses)}")
                        st.rerun()
                    else:
                        st.info("Tidak ada yang berubah (harga mungkin sudah bergerak sejak tabel di atas dimuat).")

    st.divider()
    st.markdown("### Kirim ke Jurnal Real")
    st.caption("Pilih saham dari tabel di atas, lalu data akan otomatis terisi di tab Jurnal Real")
    cat1, cat2, cat3 = st.columns([2, 1, 1])
    with cat1:
        pilih_catat = st.selectbox("Pilih Saham:", options=["-- Pilih Saham --"] + (show["Kode"].drop_duplicates().tolist() if not picks.empty else []), key="pilih_catat_kandidat")
    with cat2:
        lot_catat = st.number_input("Lot", min_value=1, value=10, step=1, key="lot_catat_kandidat")
    with cat3:
        setup_catat = st.selectbox("Setup", options=rj.SETUP_OPTIONS, index=0, key="setup_catat_kandidat")
    if st.button("Kirim ke Jurnal Real", type="primary", use_container_width=True, key="btn_catat_kandidat"):
        if pilih_catat == "-- Pilih Saham --":
            st.error("⚠️ Pilih saham terlebih dahulu!")
        else:
            row_data = show[show["Kode"] == pilih_catat].iloc[0]
            def clean_number(value):
                if isinstance(value, (int, float)):
                    return float(value)
                if isinstance(value, str):
                    cleaned = value.replace("Rp", "").replace(",", "").replace(" ", "").strip()
                    try:
                        return float(cleaned)
                    except:
                        return 0.0
                return 0.0
            st.session_state['auto_fill_trade'] = {
                'kode': pilih_catat,
                'entry': clean_number(row_data.get('Entry', row_data.get('Harga', 0))),
                'stop_loss': clean_number(row_data.get('Stop Loss', 0)),
                'target': clean_number(row_data.get('Target', 0)),
                'setup': setup_catat,
                'lot': lot_catat,
                'rekomendasi': row_data.get('Signal', ''),
                'rr': clean_number(row_data.get('RR', 0))
            }
            st.success(f"✅ Data {pilih_catat} siap! Buka tab **Jurnal Real**.")
            st.info(f"📊 Entry: Rp{st.session_state['auto_fill_trade']['entry']:,.0f} | SL: Rp{st.session_state['auto_fill_trade']['stop_loss']:,.0f} | Target: Rp{st.session_state['auto_fill_trade']['target']:,.0f}")
    st.caption("Buka posisi OTOMATIS utk semua kandidat Swing sekaligus (bukan pilih manual) → tab **🚀 Performance**.")

    st.divider()
    st.markdown("### 📈 Chart TradingView")
    chart_kode = st.selectbox("Pilih saham untuk melihat chart:", options=["-- Pilih Saham --"] + (show["Kode"].drop_duplicates().tolist() if not picks.empty else []), key="chart_selector")
    if chart_kode and chart_kode != "-- Pilih Saham --":
        embed_tradingview_chart(chart_kode, height=500)

# ============================================================================
# TAB: PELUANG (2026-12-04) - kandidat "mau naik" (breakout ATAU belum) + status IHSG tiga keadaan + forward test mandiri.
# User: layar lama (breakout hari itu + RR dari lebar channel) hanya menandai ~1,5 saham/hari & ~2% saham yang kemudian naik
# besar; yang lolos sudah terbang (median +73%/20 hari). User juga menilai peluang justru muncul saat IHSG mulai rebound.
# Logika & bukti di peluang.py (teruji, README > "Tab Peluang"). Tab ini MURNI TAMPILAN + log: TIDAK membuka posisi otomatis dan
# TIDAK menyentuh jurnal Google Sheets (jurnal lama berbasis TP/SL tetap, sedangkan aturan keluar tab ini trailing tanpa target).
# ============================================================================
@st.cache_data(ttl=300, show_spinner=False)
def _peluang_hitung(_price_data, _ihsg_df, kunci: str, nama_sektor: dict, total_equity, risk_pct: float, sertakan_awal: bool,
                    maks_posisi_pct: float, maks_likuid_pct: float):
    # `kunci` (jumlah saham + tanggal bar terakhir) yang menentukan cache; _price_data/_ihsg_df tidak di-hash (besar).
    return pel.cari_kandidat(_price_data, _ihsg_df, nama_sektor=nama_sektor, total_equity=total_equity, risk_pct=risk_pct,
                             sertakan_awal=sertakan_awal, maks_posisi_pct=maks_posisi_pct, maks_likuid_pct=maks_likuid_pct)


@st.cache_data(ttl=300, show_spinner=False)
def _pantauan_hitung(_price_data, kunci: str, kode_peluang: tuple, nama_sektor: dict):
    # Peringkat Top Gainer/Value/Volume hari bursa terbaru + label dari uji historis (peluang.pantauan_pasar). Cache seperti _peluang_hitung.
    return pel.pantauan_pasar(_price_data, kode_peluang=kode_peluang, nama_sektor=nama_sektor, top_n=20)


with t_peluang:
    st.markdown("### 🎯 Peluang: saham yang 'mau naik' (sudah breakout atau belum)")
    st.caption("Mencari saham yang **mulai naik**, baik yang **sudah menembus puncak 20 hari (breakout)** maupun yang **baru naik dari dasar dan belum breakout**. "
               "Setiap nama diberi tingkat keyakinan dari **hasil uji historis**, bukan perasaan. Hasil uji historis, **bukan saran investasi**.")
    _ihsg_pel = fetch_ihsg_history(period="2y")
    _tgl_pel = max((df.index[-1] for df in price_data.values() if df is not None and not df.empty), default=None)
    pc1, pc2 = st.columns([2, 3])
    _awal_pel = pc2.checkbox("Tampilkan juga 'Pivot awal (pantau)' - baru naik 5-20% dari pivot (di uji MERUGI, hanya untuk dipantau)", value=False, key="pel_awal")
    _sektor_map = dict(zip(universe["Kode"], universe["Sektor"]))
    with st.expander("⚙️ Batas lot dan rencana beli (pengaman)"):
        st.caption("Lot dihitung dari risiko (Total Equity x Risiko per Trade / jarak ke stop), lalu **dipotong** oleh dua batas pertama supaya satu posisi tidak terlalu besar "
                   "terhadap modal dan tidak lebih besar dari yang bisa dijual tanpa menggeser harga. Tiga batas berikutnya menentukan **nama mana yang masuk rencana beli** "
                   "(kolom *Urutan Beli*). Semua angka bawaan adalah pilihan pengaman, **bukan hasil uji**; ubah sesuai kebutuhan.")
        bl1, bl2 = st.columns(2)
        _mx_posisi = bl1.number_input("Maks nilai satu posisi (% Total Equity)", min_value=1.0, max_value=100.0, value=float(pel.MAKS_POSISI_PCT), step=1.0, key="pel_mx_posisi")
        _mx_likuid = bl2.number_input("Maks nilai satu posisi (% nilai transaksi harian saham itu)", min_value=0.1, max_value=20.0, value=float(pel.MAKS_LIKUID_PCT), step=0.5, key="pel_mx_likuid")
        bl3, bl4, bl5 = st.columns(3)
        _mx_n = bl3.number_input("Maks jumlah posisi dalam rencana", min_value=1, max_value=30, value=int(pel.MAKS_POSISI_RENCANA), step=1, key="pel_mx_n")
        _mx_rt = bl4.number_input("Maks total rugi bila semua stop kena (% Total Equity)", min_value=0.5, max_value=50.0, value=float(pel.MAKS_RISIKO_TOTAL_PCT), step=0.5, key="pel_mx_rt")
        _mx_sek = bl5.number_input("Maks nama per sektor", min_value=1, max_value=10, value=int(pel.MAKS_PER_SEKTOR), step=1, key="pel_mx_sek")
    st_ih, tabel_pel = _peluang_hitung(price_data, _ihsg_pel, f"{len(price_data)}|{_tgl_pel}", _sektor_map,
                                       total_equity_now, float(risk_pct_per_trade), bool(_awal_pel), float(_mx_posisi), float(_mx_likuid))
    tabel_pel = pel.pilih_portofolio(tabel_pel, total_equity_now, int(_mx_n), float(_mx_rt), int(_mx_sek))
    _ke = st_ih["keadaan"]
    _label = {"BULL": "📈 BULL", "REBOUND": "🌱 REBOUND", "BEAR": "📉 BEAR (masih turun/datar)", "TANPA DATA": "⚠️ TANPA DATA"}[_ke]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Keadaan IHSG", _label)
    if st_ih["close"] is not None:
        m2.metric("IHSG vs MA200", f"{st_ih['close']:,.0f}", f"{(st_ih['close'] / st_ih['ma200'] - 1) * 100:+.1f}% dari MA200")
        m3.metric("Pivot low 40 hari", f"{st_ih['pivot']:,.0f}", f"{st_ih['naik_dari_pivot_pct']:+.1f}% · {st_ih['hari_sejak_pivot']} hari lalu")
        m4.metric("Jarak dari puncak 52 minggu", f"{st_ih['dd_puncak_pct']:.1f}%")
    {"BULL": st.success, "REBOUND": st.info, "BEAR": st.error, "TANPA DATA": st.warning}[_ke](st_ih["catatan"])

    with st.container(border=True):
        st.markdown("**Seberapa layak dipercaya? (jawaban jujur)**")
        st.markdown(
            "- **Dari mana angkanya:** aturan ini diuji ke belakang pada 891 saham IDX likuid dari 2014 sampai 2026, sudah memperhitungkan biaya jual-beli.\n"
            "- **Hasil terbaik di pengujian:** rata-rata untung sekitar 0,2 sampai 0,3 kali jumlah yang dipertaruhkan per transaksi. Itu kecil. Hanya kelompok *Momentum terkuat* saat IHSG bagus yang cukup meyakinkan; kelompok lain tidak bisa dibedakan dari untung-untungan.\n"
            "- **Yang harus siap diterima:** dari 10 transaksi, hanya sekitar 2-3 yang untung. Untungnya datang dari sedikit transaksi yang naik besar, dan rugi 5-8 kali berturut-turut itu wajar. Tahun 2026 sulit untuk semua cara yang diuji.\n"
            "- **Bukti nyata (live):** *belum ada*. Karena itu tab ini diuji berdampingan dengan Kandidat lama (lihat 🧪 Uji bersamaan di bawah). Anggap ini alat bantu memilih yang masih diuji, bukan tanda pasti naik.")

    # Log gabungan dua sistem untuk uji bersamaan: Peluang (semua tingkat keyakinan, tanpa filter tampilan) + Kandidat lama (daftar yang
    # memang tampil di tab Kandidat; kosong bila IHSG Bearish dan Mode Pemulihan mati).
    _log_pel = pel.buat_log(tabel_pel, st_ih)
    _log_lama = pel.buat_log_kandidat_lama(cands_swing_all if market_ok else cands_swing_all.iloc[0:0], st_ih, price_data)
    _log_gab = pd.concat([_log_pel, _log_lama], ignore_index=True)

    if tabel_pel.empty:
        st.info("Tidak ada kandidat yang memenuhi syarat hari ini. Itu jawaban yang sah: lebih baik kosong daripada memaksa nama.")
    else:
        _tingkat = st.multiselect("Tingkat keyakinan", ["Tinggi", "Sedang", "Rendah"], default=["Tinggi", "Sedang", "Rendah"], key="pel_tingkat")
        _t = (tabel_pel[tabel_pel["Keyakinan"].isin(_tingkat)] if _tingkat else tabel_pel).reset_index(drop=True)
        _lengkap = st.checkbox("Tampilkan semua kolom teknis", value=False, key="pel_lengkap")
        if _lengkap:
            _kolom = [k for k in ["Urutan Beli", "Kode", "Sektor", "Setup", "Breakout?", "Keyakinan", "Harga", "Stop Awal", "Risiko %", "Risiko Lebar",
                                  "Trailing (low 10 hari)", "Lot", "Lot Dibatasi Oleh", "Nilai Posisi (Rp)", "Rugi bila Stop (Rp)", "Naik dari Pivot %", "Umur Pivot (hari)", "Pivot Low", "Momentum 60h %",
                                  "Peringkat Momentum", "RS vs IHSG 60h %", "Volume x", "ATR %", "Nilai Transaksi (Rp M)", "Top-5 Momentum", "Bukti"]
                      if k in _t.columns]
            _tampil = _t[_kolom]
        else:
            _tampil = pd.DataFrame({
                "Urutan Beli": _t["Urutan Beli"], "Kode": _t["Kode"], "Status": [pel.status_ringkas(r) for _, r in _t.iterrows()], "Harga": _t["Harga"],
                "Stop": _t["Stop Awal"], "Rugi bila kena stop %": _t["Risiko %"], "Keyakinan": _t["Keyakinan"]})
        st.caption(f"{len(_t)} kandidat · data sampai {_tgl_pel.date() if _tgl_pel is not None else '-'} · urut: keyakinan lalu momentum 60 hari · "
                   "klik satu baris untuk penjelasan dan chart")
        _ev = st.dataframe(_tampil, use_container_width=True, hide_index=True, height=min(520, 60 + 36 * len(_tampil)), on_select="rerun",
                           selection_mode="single-row", key="pel_tabel")
        _baris = _ev.selection.rows[0] if _ev and hasattr(_ev, "selection") and _ev.selection.rows else 0
        if len(_t):
            _r = _t.iloc[min(_baris, len(_t) - 1)]
            _p = pel.penjelasan_kandidat(_r, _ke)
            with st.container(border=True):
                st.markdown(f"**{_r['Kode']}** · {pel.status_ringkas(_r)} · keyakinan **{_r['Keyakinan']}**")
                st.markdown(f"**Kenapa muncul:** {_p['kenapa']}")
                st.markdown(f"**Rencana (sesuai yang diuji):** {_p['rencana']}")
                if _p.get("contoh"):   # .get: tahan bila modul peluang di memori server masih versi lama (belum di-reboot setelah deploy)
                    with st.expander("🧮 Contoh: bagaimana batas rugi bergerak (pengandaian pakai angka saham ini)"):
                        st.markdown(_p["contoh"])
                if _r.get("Lot") is not None and pd.notna(_r.get("Lot")):
                    _ket = {"Risiko": "dihitung dari Risiko per Trade dibagi jarak ke stop", "Modal": f"dipotong batas {_mx_posisi:.0f}% Total Equity per posisi",
                            "Likuiditas": f"dipotong batas {_mx_likuid:.1f}% nilai transaksi harian saham ini"}.get(_r.get("Lot Dibatasi Oleh"), "")
                    st.markdown(f"**Jumlah:** {int(_r['Lot'])} lot ({_ket}). Nilai posisi Rp{float(_r['Nilai Posisi (Rp)']):,.0f}; "
                                f"bila stop kena, rugi sekitar Rp{float(_r['Rugi bila Stop (Rp)']):,.0f} ditambah biaya.")
                elif total_equity_now:
                    st.markdown(f"**Jumlah:** kurang dari 1 lot setelah dibatasi ({_r.get('Lot Dibatasi Oleh') or 'risiko'}) - tidak dibeli dengan aturan ini.")
                else:
                    st.markdown("**Jumlah:** isi Total Equity di tab Equity > Catat Snapshot agar lot terhitung.")
                st.markdown("**Hati-hati:**\n" + "\n".join(f"- {x}" for x in _p["hati_hati"]))
                st.caption(f"Bukti uji untuk kombinasi ini: {_p['bukti']}")
            with st.expander("📈 Chart TradingView"):
                embed_tradingview_chart(_r["Kode"], height=420)
        _rp = pel.ringkas_portofolio(tabel_pel, total_equity_now)
        if _rp:
            st.success(f"**Rencana beli:** {_rp['n']} nama ({', '.join(_rp['kode'])}) · nilai total Rp{_rp['nilai']:,.0f} ({_rp['nilai_pct']:.0f}% Total Equity) · "
                       f"bila semua stop kena, rugi sekitar Rp{_rp['rugi']:,.0f} ({_rp['rugi_pct']:.1f}% Total Equity) ditambah biaya. "
                       "Nama lain di daftar BUKAN rencana: tidak dibeli.")
        elif total_equity_now:
            st.info("Tidak ada nama yang memenuhi syarat rencana beli (hanya tingkat Tinggi/Sedang, punya lot, dalam batas posisi, sektor, dan total risiko).")
        else:
            st.info("Isi Total Equity di tab Equity > Catat Snapshot agar lot dan rencana beli terhitung. Tanpa itu, daftar ini hanya kandidat.")
        st.caption("Aturan keluar yang diuji: masuk di **harga buka hari bursa berikutnya** (jangan mengejar bila buka melonjak jauh); stop naik mengikuti harga "
                   "terendah 10 hari dan tidak pernah turun; tanpa target tetap; paling lama 90 hari. ⚠️ di tabel lengkap = jarak stop > 12%.")
        st.download_button("⬇️ Download Excel (tabel)", to_excel_bytes(_tampil, "Peluang"),
                           file_name=f"peluang_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME, key="pel_dl_xlsx")

    with st.expander("📡 Pantauan pasar: Top Gainer, Top Value, Top Volume (seperti di Stockbit)", expanded=False):
        st.markdown("Daftar ini **hanya peringkat kejadian hari ini**, sama seperti preset Stockbit: saham yang sudah naik pasti ada di sini, apa pun sebabnya. "
                    "Ini **bukan kandidat beli**. Setiap nama diberi label dari hasil uji historis supaya kelihatan mana yang realistis dan mana yang tidak. "
                    "Hasil uji historis, **bukan saran investasi**. Bila dibuka saat jam bursa, angka hari ini belum final (volume dan nilai transaksi masih berjalan), "
                    "jadi daftar paling berguna dibaca setelah pasar tutup.")
        if not hasattr(pel, "pantauan_pasar"):
            st.warning("Modul belum dimuat ulang di server. Buka Manage app > Reboot app.")
        else:
            _kode_pel = tuple(sorted(tabel_pel["Kode"])) if not tabel_pel.empty else ()
            _pan = _pantauan_hitung(price_data, f"{len(price_data)}|{_tgl_pel}", _kode_pel, _sektor_map)
            _pil = st.radio("Daftar", list(pel.DAFTAR_PANTAUAN), horizontal=True, key="pan_daftar")
            _tp = _pan[_pil]
            if _tp.empty:
                st.info("Tidak ada data peringkat hari ini.")
            else:
                _hit = _tp["Label"].value_counts()
                st.caption(f"Data sampai {_tgl_pel.date() if _tgl_pel is not None else '-'} · {len(_tp)} teratas · " +
                           " · ".join(f"{k}: {int(_hit.get(k, 0))}" for k in [pel.LABEL_PUNCAK, pel.LABEL_REBOUND, pel.LABEL_SEPI, pel.LABEL_CAMPUR]))
                _kol = [k for k in ["Kode", "Sektor", "Harga", "Naik %", "Volume x", "Nilai Hari Ini (Rp M)", "Nilai Rata-rata 20h (Rp M)",
                                    "Jarak Puncak Sebelum Naik %", "Label", "Arah Bukti", "Kandidat Peluang"] if k in _tp.columns]
                st.dataframe(_tp[_kol], use_container_width=True, hide_index=True, height=min(760, 60 + 36 * len(_tp)))
            with st.expander("Arti label dan buktinya"):
                for _lab in [pel.LABEL_PUNCAK, pel.LABEL_REBOUND, pel.LABEL_SEPI, pel.LABEL_CAMPUR]:
                    _arah, _uraian = pel.BUKTI_PANTAUAN[_lab]
                    st.markdown(f"- **{_lab}** ({_arah}): {_uraian}")
                st.caption("Uji: beli di harga buka hari bursa berikutnya setelah saham naik >=10% dengan volume >=2x rata-rata dan tutup dekat puncak hari itu, "
                           "data 2014-2026, sudah dipotong biaya dan selip. Label berlaku paling dekat untuk saham yang naik >=10% di Top Gainer; "
                           "di Top Value dan Top Volume label hanya menunjukkan kondisi saham, bukan hasil uji langsung. Hasil per transaksi sangat lebar "
                           "dan data lama condong ke saham yang masih tercatat.")

    with st.expander("🧪 Uji bersamaan: Peluang vs Kandidat lama (bukti live)", expanded=False):
        st.markdown("**Cara jalan:** bila log otomatis aktif (lihat bawah), tidak ada yang perlu dilakukan harian. Unduhan manual ini hanya cadangan: setelah pasar tutup, unduh log dan simpan di satu folder. Log memuat daftar **Peluang** dan "
                    "**Kandidat lama** hari itu. Setelah beberapa minggu, unggah semua log sekaligus: tiap sinyal disimulasikan dengan **aturan keluar yang sama** "
                    "(masuk buka berikutnya, stop awal, stop naik mengikuti low 10 hari, maks 90 hari, biaya 0,4% + selip 0,25%/sisi), jadi perbandingannya adil. "
                    "Kandidat lama memakai Stop Loss miliknya sebagai stop awal; target-nya diabaikan di sini (jurnal lamanya tetap menilai dengan target).")
        st.download_button(f"⬇️ Unduh log hari ini ({len(_log_pel)} Peluang + {len(_log_lama)} Kandidat lama)", _log_gab.to_csv(index=False).encode("utf-8"),
                           file_name=f"uji_bersama_{datetime.now().strftime('%Y%m%d')}.csv", mime="text/csv", key="pel_dl_log", disabled=_log_gab.empty)
        if _log_lama.empty:
            st.caption("Kandidat lama hari ini kosong" + (" (IHSG Bearish, filter pasar aktif)." if not market_ok else "."))
        st.markdown("**Kapan boleh menyimpulkan:** minimal **100 trade tutup per sistem** dan minimal 3 bulan. Sistem baru dianggap lebih baik hanya jika rata-rata R-nya lebih tinggi "
                    "**dan** selang kepercayaannya tidak mencakup nol; sebelum itu, hasilnya cuma gambaran awal. Bila Peluang tidak lebih baik dari Kandidat lama, "
                    "jangan dipertahankan hanya karena lebih banyak nama.")
        def _tampil_evaluasi(_gab):
            _kurang = [k for k in pel.KOLOM_LOG_WAJIB if k not in _gab.columns]
            if _kurang:
                st.error(f"Kolom log kurang: {', '.join(_kurang)}")
                return
            if "Sistem" not in _gab.columns:
                _gab = _gab.assign(Sistem=pel.SISTEM_PELUANG)
            _gab = _gab.drop_duplicates(subset=["Tanggal Sinyal", "Sistem", "Kode", "Setup"])
            _det, _ring = pel.evaluasi_log(_gab, price_data)
            st.caption(f"{len(_gab)} sinyal dari {_gab['Tanggal Sinyal'].nunique()} hari ({_gab['Tanggal Sinyal'].min()} s.d. {_gab['Tanggal Sinyal'].max()})")
            st.markdown("**Perbandingan per sistem**")
            st.dataframe(pel.bandingkan_sistem(_det), use_container_width=True, hide_index=True)
            st.markdown("**Per setup dan keadaan IHSG**")
            st.dataframe(_ring, use_container_width=True, hide_index=True)
            with st.expander("Rincian per sinyal"):
                st.dataframe(_det, use_container_width=True, hide_index=True)
            st.caption("Hanya saham yang ikut ter-scan dan punya data harga 1 tahun terakhir yang bisa dievaluasi. **<30 trade tutup per kelompok = jangan disimpulkan.**")

        import gsheet_journal as _gjp
        if _gjp.is_configured():
            st.markdown("**Log otomatis:** GitHub Actions mencatat sinyal tiap hari bursa pukul 17:30 WIB ke worksheet `LOG_PELUANG` (workflow *Log Harian Peluang*).")
            if st.button("📥 Muat & evaluasi log otomatis dari Google Sheets", key="pel_muat_otomatis"):
                try:
                    import peluang_gsheet as _pg
                    _lg = _pg.muat_log()
                    if _lg.empty:
                        st.info("Worksheet LOG_PELUANG masih kosong atau belum ada. Jalankan workflow *Log Harian Peluang* (tab Actions di GitHub) atau tunggu jadwal berikutnya.")
                    else:
                        _tampil_evaluasi(_lg)
                except Exception as e:
                    st.error(f"Log otomatis tidak dapat dimuat: {e}")
        _up = st.file_uploader("Atau unggah satu atau beberapa log CSV (log lama tanpa kolom Sistem dianggap Peluang)", type="csv", accept_multiple_files=True, key="pel_upload")
        if _up:
            try:
                _tampil_evaluasi(pd.concat([pd.read_csv(f) for f in _up], ignore_index=True))
            except Exception as e:
                st.error(f"Log tidak dapat dibaca: {e}")

    with st.expander("📚 Dasar bukti & keterbatasan"):
        _b = pd.DataFrame([{"Keadaan IHSG": k[0], "Setup": k[1], "Keyakinan": v[0], "Bukti uji historis": v[1]} for k, v in pel.BUKTI.items()]
                          + [{"Keadaan IHSG": "semua", "Setup": pel.TIPE_AWAL, "Keyakinan": pel.BUKTI_AWAL[0], "Bukti uji historis": pel.BUKTI_AWAL[1]}])
        st.dataframe(_b, use_container_width=True, hide_index=True)
        st.markdown("- **Keadaan IHSG:** BULL = di atas MA200; REBOUND = di bawah MA200 tetapi pivot low 40 hari terbentuk 3-30 hari lalu, naik >=5% darinya dan di atas MA20; "
                    "BEAR = lainnya. Aturan: bila IHSG menutup di bawah pivot low-nya, rebound gagal - hentikan entri baru.\n"
                    "- **Hanya ~10 episode rebound** sejak 2014; selang kepercayaan di atas mengacak per bulan sehingga masih terlalu optimis untuk data yang berkelompok.\n"
                    "- **Survivorship bias** (daftar ticker = yang masih tercatat), **ARA/ARB, antrean order, tick size belum dimodelkan**; selip saham tipis tidak realistis, "
                    "makanya saham dengan nilai transaksi < Rp5 M/hari dibuang.\n"
                    "- **2026 sulit untuk semua cara** (hampir semua bulan negatif); keunggulan sangat tidak merata antar tahun.\n"
                    "- **Pivot awal** (naik 5-20% dari pivot) di uji merugi: masuk terlalu dini bukan keunggulan.")

# ============================================================================
# TAB: SCREENER SEDERHANA (pembanding) - user: "apakah perlu buat screener pembanding.
# mungkin lebih sederhana tapi bisa winrate lebih tinggi dan buy/sellnya tepat", lalu
# "target saya yang penting profit dengan risk rendah, tetap profesional", diminta jadi
# "sistem screener terpisah yang jalan live" (bukan cuma backtest). Entry HANYA 3 syarat
# (breakout + posisi 52-minggu + volume rendah, TANPA Score komposit) - lihat
# screener.py::build_simple_candidates(). Jurnal & sheet Google Sheets TERPISAH
# (simple_journal.py, "POSISI_SEDERHANA") - supaya bisa dibandingkan apel-ke-apel dgn
# sistem utama scr live, bukan cuma backtest sekali jalan.
#
# TAMPILAN SENGAJA MINIMAL (user: "mungkin versi baru tidak perlu banyak header, kecuali
# sudah sukses bisa migrasi yang lama") - kolom secukupnya saja, BUKAN semua kolom yang
# ada di tab Kandidat. Baru ditambah kalau screener ini terbukti bagus & dipertimbangkan
# utk migrasi sistem utama.
# ============================================================================
with t_sederhana:
    st.markdown("### 🔬 Screener Sederhana (Pembanding)")
    # ZigZag DIHAPUS (2026-09-01, user: "hapus zigzat, kalau itu yang terbaik") - sempat
    # ada jalur entry KEDUA (pivot reversal), TAPI skrip backtest yg memvalidasinya
    # ternyata ada bug lookahead (pivot dikonfirmasi pakai data 3 tahun ke depan) yg
    # melebih-lebihkan frekuensi sinyalnya 6x. Diuji ULANG walk-forward yg benar: ZigZag
    # SENDIRIAN cuma N=23/3th (langka), PF 2,40, win rate 39,1%, paruh kedua malah NEGATIF
    # - sampel terlalu kecil utk dipercaya. Breakout (yg SEKARANG satu-satunya jalur di
    # sini) jauh lebih kuat & stabil.
    # SYARAT "CLOSE SOLID" DITAMBAHKAN (2026-09-12, user tunjukkan MGNA: puncak intraday
    # +33,8%, tutup cuma +4,41% - "fade" besar) - Close hari breakout wajib di 30% teratas
    # rentang High-Low hari itu (ARA/limit terkunci dihitung solid). DIUJI: PF 12,49->18,33
    # (+47%), avg +18,51%->+22,71%, win rate 70%->76%, N 204->169 (18,5% hari ada sinyal),
    # split-half MEMBAIK di kedua paruh (+21,7%/+23,8%). Detail lengkap di screener.py::
    # build_simple_candidates() & README.
    # Statistik SL cap di bawah BELUM diuji ulang dgn syarat close_pos ini (masih dari
    # sebelum 2026-09-12) - anggap sbg estimasi arah, bukan angka final - README > "SL
    # Cap: Trade-off Risk vs Return".
    _stat_sl_cap = {
        3: "avg +14,44%/trade, win rate 62,3%, Profit Factor 12,27, paling stabil (+14,38%/+14,51%) (blm diuji ulang dgn syarat Close solid)",
        5: "avg +22,71%/trade, win rate 76%, Profit Factor 18,33 (SUDAH termasuk syarat Close solid)",
        10: "avg +25,55%/trade, win rate 74,1% (tertinggi), Profit Factor 10,76 (blm diuji ulang dgn syarat Close solid)",
    }
    _stat_sl_cap_teks = _stat_sl_cap.get(
        sl_cap_pct_sederhana_persen,
        "belum diuji persis di angka ini - arah umumnya: makin longgar (mendekati 10%) "
        "winrate & avg return naik tapi PF & rugi terburuk memburuk, makin ketat "
        "(mendekati 1%) sebaliknya (lihat 3%/5%/10% di bawah sbg titik acuan)")
    st.caption("Entry: **Breakout** (harga > Donchian High 20-hari + posisi 52-minggu "
               f"wajib lolos + Volume Ratio <= {volume_ratio_max_sederhana:.1f} (bisa "
               "diubah di sidebar - volume RENDAH, bukan tinggi) + Close solid/tidak fade "
               "- di 30% teratas rentang High-Low hari itu), RR minimum 1,5x. Target = "
               "proyeksi 0,5x rentang Donchian. "
               f"SL dibatasi {sl_cap_pct_sederhana*100:.0f}% (bisa diubah di "
               "sidebar). Keluar: Sinyal Jual Dini (turun >=5% dari puncak sejak dibeli, "
               "sambil masih profit) + kunci untung 2 lapis (sebelum & sesudah Target "
               "tercapai). Diuji dgn batas realistis 5 posisi baru/hari (336 "
               f"saham/3 tahun, walk-forward): {_stat_sl_cap_teks}. "
               "Dibandingkan LIVE di sini dgn jurnal & sheet Google Sheets terpisah dari "
               "sistem utama.")

    cands_sederhana = build_simple_candidates(
        table, price_data, top_n=int(jumlah_kandidat_tampil),
        total_equity=total_equity_now, risk_pct=risk_pct_per_trade,
        min_value_traded=(DEFAULT_PARAMS["min_value_traded"] if filter_likuiditas_sederhana else 0),
        sl_cap_pct=sl_cap_pct_sederhana,
        volume_ratio_max=volume_ratio_max_sederhana,
    )
    if cands_sederhana.empty:
        st.info("Tidak ada kandidat Breakout + posisi 52-minggu hari ini.")
    else:
        tampil_sederhana = cands_sederhana.rename(columns={"Saham": "Kode"})
        st.caption("💧 **Hari Likuid (20h)**: dari 20 hari bursa terakhir, berapa hari Value Traded "
                   "HARIANNYA SENDIRI (bukan rata-rata) sudah >= Rp3 M - rendah = kemungkinan "
                   "likuiditasnya 'meledak sewaktu-waktu', lebih sulit keluar posisi. INFO saja, "
                   "nilai sendiri sebelum beli.")
        kolom_tampil_sederhana = [c for c in ["Kode", "Tipe Sinyal", "Entry", "Target", "Stop Loss", "% SL", "RR", "Hari Likuid (20h)", "Lot", "Chart"]
                                  if c in tampil_sederhana.columns]
        dataframe_with_chart(tampil_sederhana[kolom_tampil_sederhana], kode_col="Kode",
                              height=350, key="df_sederhana")
        overlay_fundamental_arb(cands_sederhana, "Saham", "Entry", "sederhana")

        # Checklist per kandidat (2026-09-01, user cerita sering RAGU membeli walau
        # sistem sudah teruji, minta "kiat" -> ditawarkan checklist otomatis, user: "mau").
        # Tujuannya BEHAVIORAL, bukan filter tambahan (semua baris di sini SUDAH lolos
        # SEMUA syarat scr program, checklist ini cuma menampilkan itu EKSPLISIT satu-satu)
        # - biar user tidak perlu "mengevaluasi ulang" scr mental tiap kali mau beli, yang
        # justru berisiko jadi keputusan LUAR sistem yang belum teruji (lihat README >
        # "Bug Lookahead..." soal 'jangan tambah pertimbangan yang belum diuji'). Sengaja
        # default collapsed - checklist SUSULAN, bukan ganti tabel di atas.
        for _, _row in cands_sederhana.iterrows():
            with st.expander(f"📋 Checklist: {_row['Saham']}"):
                _lot_line = (f"\n- ✅ **Lot: {int(_row['Lot'])}** sesuai Risiko per Trade "
                             f"Anda ({risk_pct_per_trade:.1f}% dari equity)" if "Lot" in _row and pd.notna(_row.get("Lot")) else "")
                st.markdown(
                    f"- ✅ **Breakout**: Harga (Rp{_row['Entry']:,.0f}) sudah menembus Donchian High 20-hari\n"
                    f"- ✅ **Posisi 52-minggu (Minervini)**: lolos\n"
                    f"- ✅ **Volume rendah**: hari ini di bawah rata-rata 20 hari\n"
                    f"- ✅ **Close solid**: penutupan di 30% teratas rentang High-Low hari ini "
                    "(bukan fade/dibuang sebelum tutup)\n"
                    f"- ✅ **RR {_row['RR']}x** (minimum 1,5x)\n"
                    f"- ✅ **Stop Loss Rp{_row['Stop Loss']:,.0f}** ({_row['% SL']}% risiko dari entry)"
                    f"{_lot_line}\n\n"
                    "Semua syarat di atas sudah lolos otomatis - saham ini TIDAK butuh "
                    "pertimbangan tambahan dari Anda. Sistem ini teruji PF 18,33, win rate "
                    "76% dari 169 sinyal nyata (336 saham/3 tahun, walk-forward). Kalau "
                    "ragu: keraguan yang tidak berdasar aturan di atas justru menjalankan "
                    "strategi LAIN yang belum diuji, bukan strategi yang PF 18,33 ini."
                )
                # Peringatan pasang Stop Order SUNGGUHAN (2026-09-09, user cerita nyata:
                # floating loss FPNI -17%/MDIA -10% jauh melewati SL manapun yang diuji,
                # krn SL-nya "di kepala" - dipantau manual, begitu lepas pantau harga
                # terjun tanpa ada yang mengeksekusi. SL cap berapa pun (2%/5%/10%) TIDAK
                # ada gunanya kalau bukan ORDER SUNGGUHAN ke broker - beda dari poin
                # checklist lain di atas (yang soal KRITERIA sinyal), ini soal EKSEKUSI.
                st.warning(
                    f"⚠️ **Pasang Stop Order SEKARANG di Rp{_row['Stop Loss']:,.0f}** - jangan "
                    "andalkan pantau manual. SL cuma efektif kalau jadi order SUNGGUHAN ke "
                    "broker (Stop Order/Trigger Order), bukan rencana di kepala - begitu Anda "
                    "lepas pantau, tidak ada yang mengeksekusi rencana itu."
                )

    # VCP (Volatility Contraction Pattern) - jalur entry TERPISAH dari Breakout di atas
    # (2026-09-06, user cerita kisah sukses "David Noah, beli saat masih konsolidasi").
    # DIUJI gabung dgn Breakout (share slot) TERBUKTI mengencerkan Breakout - user pilih
    # "opsi 3": tetap TERPISAH, TIDAK berbagi slot/tabel, supaya Breakout di atas TIDAK
    # terpengaruh sama sekali (termasuk saat syarat "Close solid" ditambahkan belakangan
    # ke Breakout, 2026-09-12 - VCP TIDAK ikut berubah). Lihat screener.py::
    # build_vcp_candidates() utk detail lengkap hasil uji (PF 1,89, N=549, median POSITIF
    # +0,77% - lebih lemah dari Breakout tapi genuinely stabil, bukan noise).
    st.divider()
    with st.expander("🔎 VCP (Konsolidasi) - Opsional, Terpisah dari Breakout di Atas"):
        st.caption("Entry saat saham SEDANG konsolidasi kuat (rentang harian menyempit "
                   ">=30% dibanding 10 hari sebelumnya) + posisi 52-minggu + volume rendah, "
                   "RR minimum 1,5x - SAMA syarat dgn Breakout (KECUALI syarat Close solid, "
                   "belum diuji utk VCP), cuma beda pemicu (konsolidasi, bukan tembus high). "
                   "Diuji (336 saham/3 tahun, walk-forward): N=549, avg "
                   "+1,42%/trade, median +0,77%, win rate 54,6%, Profit Factor 1,89, stabil "
                   "membaik di kedua paruh waktu - JAUH lebih lemah dari Breakout (PF 18,33) "
                   "TAPI genuinely positif, bukan sekadar kebetulan sampel kecil. Jurnal & "
                   "Lot TIDAK otomatis tercatat terpisah - kalau mau eksekusi, catat manual "
                   "di Jurnal Real dgn kode saham yang sama.")
        cands_vcp = build_vcp_candidates(
            table, price_data, top_n=int(jumlah_kandidat_tampil),
            total_equity=total_equity_now, risk_pct=risk_pct_per_trade,
            min_value_traded=(DEFAULT_PARAMS["min_value_traded"] if filter_likuiditas_sederhana else 0),
            sl_cap_pct=sl_cap_pct_sederhana,
        )
        if cands_vcp.empty:
            st.info("Tidak ada kandidat VCP hari ini.")
        else:
            tampil_vcp = cands_vcp.rename(columns={"Saham": "Kode"})
            kolom_tampil_vcp = [c for c in ["Kode", "Tipe Sinyal", "Entry", "Target", "Stop Loss", "% SL", "RR", "Hari Likuid (20h)", "Lot", "Chart"]
                                 if c in tampil_vcp.columns]
            dataframe_with_chart(tampil_vcp[kolom_tampil_vcp], kode_col="Kode",
                                  height=300, key="df_vcp")

    # SINYAL JUAL (SAMA fitur dgn tab Kandidat, README > "Sinyal Jual Tampil Langsung di
    # Tab Kandidat") - user: "lakukan juga discreener sederhana."
    if simple_journal.is_configured():
        try:
            price_lookup_sj = dict(zip(table["Kode"], table["Harga"])) if not table.empty else {}
            hl_lookup_sj = {kode: (float(df["High"].iloc[-1]), float(df["Low"].iloc[-1]))
                            for kode, df in price_data.items() if df is not None and not df.empty}
            sinyal_jual_ss = simple_journal.preview_sinyal_jual_dini(price_lookup_sj, hl_lookup_sj)
        except Exception as e:
            sinyal_jual_ss = pd.DataFrame()
            st.divider()
            st.error(f"❌ Gagal memuat Sinyal Jual: {e}")
        else:
            st.divider()
            st.markdown("""<div style="background:#7f1d1d;border-radius:8px;padding:10px 14px;margin-bottom:10px;border:1px solid #dc2626;">
<div style="font-size:16px;font-weight:800;color:#fff;letter-spacing:0.3px;">🔴 SINYAL JUAL - Posisi Sudah Profit, Mulai Turun</div>
<div style="font-size:12px;color:#fecaca;margin-top:3px;">Saham ini pernah muncul BUY di sini & masih OPEN - harga sekarang sudah turun cukup jauh dari puncaknya sejak dibeli, TAPI masih untung. Berpotensi lanjut turun - segera evaluasi.</div>
</div>""", unsafe_allow_html=True)
            if sinyal_jual_ss.empty:
                st.info("Tidak ada posisi OPEN yang memenuhi kriteria Sinyal Jual Dini saat ini "
                        "(turun >=5% dari puncak sejak dibeli, sambil masih profit).")
            else:
                tampil_jual_ss = sinyal_jual_ss.copy()
                for col in ["Harga Beli", "Harga Sekarang", "Puncak Sejak Beli"]:
                    tampil_jual_ss[col] = tampil_jual_ss[col].map(lambda x: f"Rp{x:,.0f}")
                for col in ["Turun dari Puncak (%)", "P&L Saat Ini (%)"]:
                    tampil_jual_ss[col] = tampil_jual_ss[col].map(lambda x: f"{x:+.2f}%")
                st.dataframe(tampil_jual_ss, use_container_width=True, hide_index=True, key="df_sinyal_jual_sederhana")
                if st.button("🔴 Proses Sinyal Jual Sekarang (Sederhana)", key="btn_proses_jual_dini_sederhana"):
                    with st.spinner("Menutup posisi yang memenuhi Sinyal Jual Dini..."):
                        diproses_ss = simple_journal.auto_close_positions(price_lookup_sj, hl_lookup_sj)
                    if diproses_ss:
                        st.success(f"✅ Ditutup: {', '.join(diproses_ss)}")
                        st.rerun()
                    else:
                        st.info("Tidak ada yang berubah (harga mungkin sudah bergerak sejak tabel di atas dimuat).")

    st.divider()
    if not simple_journal.is_configured():
        st.warning("Jurnal Screener Sederhana disimpan di Google Sheets - belum terhubung. "
                   "Isi `gcp_service_account` dan `GOOGLE_SHEET_ID` di Settings > Secrets.")
    else:
        col_ss1, col_ss2 = st.columns(2)
        with col_ss1:
            if st.button("🟢 Buka Posisi (Sederhana)", key="btn_buka_sederhana"):
                with st.spinner("Membuka posisi..."):
                    try:
                        opened = simple_journal.open_positions_from_candidates(
                            cands_sederhana, max_new_per_day=int(max_posisi_per_hari))
                        st.success(f"✅ Dibuka: {', '.join(opened)}" if opened else "Tidak ada posisi baru dibuka.")
                    except Exception as e:
                        st.error(f"Gagal buka posisi: {e}")
        with col_ss2:
            if st.button("🔴 Cek TP/SL (Sederhana)", key="btn_cek_sederhana"):
                with st.spinner("Mengecek posisi..."):
                    try:
                        price_lookup_ss = dict(zip(table["Kode"], table["Harga"]))
                        hl_lookup_ss = {kode: (float(df_p["High"].iloc[-1]), float(df_p["Low"].iloc[-1]))
                                        for kode, df_p in price_data.items() if df_p is not None and not df_p.empty}
                        closed = simple_journal.auto_close_positions(price_lookup_ss, hl_lookup_ss)
                        st.success(f"✅ Ditutup: {', '.join(closed)}" if closed else "Tidak ada posisi yang perlu ditutup.")
                    except Exception as e:
                        st.error(f"Gagal cek posisi: {e}")

        positions_sederhana = simple_journal.load_positions()
        if not positions_sederhana.empty:
            stats_sederhana = simple_journal.summarize(positions_sederhana)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Total Posisi", stats_sederhana["total"])
            c2.metric("OPEN", stats_sederhana["open"])
            c3.metric("Win Rate", f"{stats_sederhana['winrate']:.1f}%")
            c4.metric("Total P&L (%)", f"{stats_sederhana['total_pnl_pct']:+.1f}%")
            st.dataframe(positions_sederhana.sort_values("Tanggal Open", ascending=False),
                        use_container_width=True, hide_index=True, height=350)
        else:
            st.info("Belum ada posisi tercatat di jurnal Screener Sederhana.")

# ============================================================================
# TAB: OPEN=LOW (Shaven Bottom) - EKSPLORATIF. Konfirmasi order book "Makan Kanan"
# TIDAK bisa dibacktest (tidak ada di data historis), TAPI arah return next-day SUDAH
# dibacktest (README > "Backtest Open=Low") - edge-nya JAUH lebih kecil dari Gap Up
# (+0,26-0,30% gross vs +2,82%) dan TIDAK menutup fee round-trip (0,4%) kalau exit
# dipaksa 1 hari - makanya TIDAK diberi filter keras seperti Gap Up, tetap eksploratif.
# ============================================================================
with t_openlow:
    st.caption("🕯️ **Pola Open=Low (Shaven Bottom)** - EKSPLORATIF, VERIFIKASI ORDER BOOK SENDIRI. "
               "Dibacktest (615 saham/5 tahun): Setup A avg gross **+0,26%**/hari, Setup B+Trend "
               "Aligned avg **+0,30%** - konsisten arah di 2 periode TAPI lebih kecil dari fee "
               "round-trip (0,4%) kalau exit 1 hari saja - net-nya NEGATIF. Jauh lebih lemah dari "
               "Gap Up (+2,82%), kemungkinan edge sesungguhnya ada di konfirmasi order book "
               "real-time & exit multi-hari yang tidak bisa diuji dgn data historis. WAJIB cek "
               "sendiri: volume asli, tidak di pucuk rally, jarak ke ARA masih cukup (min 3-5%).")
    col_a, col_b = st.columns(2)
    with col_a:
        st.markdown("**✅ Setup A: Breakout + Volume Tinggi**")
        st.caption("Open=Low + breakout Donchian + volume >1.5x rata-rata - paling 'aman' menurut referensi. "
                   "Sudah disaring likuiditas (kriteria SAMA dgn Kandidat: min Rp3M/hari).")
        setup_a = (table[(table["Setup A Breakout"] == True) & (table["Layak Likuiditas"] == True)].copy()
                   if "Setup A Breakout" in table.columns else pd.DataFrame())
        if setup_a.empty:
            st.caption("Tidak ada saat ini.")
        else:
            setup_a["Harga"] = setup_a["Harga"].map(lambda x: f"Rp{x:,.0f}")
            setup_a["Volume Ratio"] = setup_a["Volume Ratio"].map(lambda x: f"{x:.1f}x")
            setup_a["Value Traded (Rp)"] = setup_a["Value Traded (Rp)"].map(lambda x: f"Rp{x/1e9:,.1f} M")
            st.dataframe(setup_a[["Kode", "Nama", "Harga", "Volume Ratio", "Value Traded (Rp)"]],
                         use_container_width=True, hide_index=True, height=350)
    with col_b:
        st.markdown("**🕯️ Open=Low (tanpa breakout)**")
        st.caption("Shaven bottom tapi belum breakout. 'Trend Aligned' (Harga>MA20>MA50>MA200) = "
                   "avg return naik dari -0,05% (tanpa filter) jadi +0,30% (dgn filter) - info "
                   "tambahan saja, BUKAN sinyal beli (masih di bawah fee). Sudah disaring likuiditas.")
        open_low_only = (table[(table["Open=Low"] == True) & (table["Setup A Breakout"] == False) & (table["Layak Likuiditas"] == True)].copy()
                          if "Open=Low" in table.columns else pd.DataFrame())
        if open_low_only.empty:
            st.caption("Tidak ada saat ini.")
        else:
            open_low_only["Harga"] = open_low_only["Harga"].map(lambda x: f"Rp{x:,.0f}")
            open_low_only["Volume Ratio"] = open_low_only["Volume Ratio"].map(lambda x: f"{x:.1f}x")
            open_low_only["Value Traded (Rp)"] = open_low_only["Value Traded (Rp)"].map(lambda x: f"Rp{x/1e9:,.1f} M")
            open_low_only["Trend Aligned"] = open_low_only["Open=Low Trend Aligned"].map(lambda x: "✅ Ya" if x else "-")
            st.dataframe(open_low_only[["Kode", "Nama", "Harga", "Volume Ratio", "Value Traded (Rp)", "Trend Aligned"]],
                         use_container_width=True, hide_index=True, height=350)
    st.caption("⚠️ BUKAN sinyal auto-trade. Tidak bisa dikirim otomatis ke Jurnal Backtest - "
               "kalau mau eksekusi, catat manual lewat tab Jurnal Real setelah Anda verifikasi "
               "sendiri kondisi order book & konteksnya.")

# ============================================================================
# TAB: GAP UP/DOWN - proxy dari data EOD (Gap%, konfirmasi Close, susunan MA), BUKAN
# sistem intraday (opening range/VWAP) yg butuh data real-time yang tidak tersedia
# gratis. SUDAH dibacktest (615 saham/5 tahun, README > "Backtest Gap Up/Down"):
# - Volume Ratio DIUJI 2x (single-day & rata-rata 5 hari) sbg filter tambahan - KEDUANYA
#   TERBUKTI MELEMAHKAN sinyal, jadi TIDAK dipakai (kebalikan dari saran umum "volume
#   tinggi = kualitas lebih baik").
# - "Gap Trend Aligned" (Harga>MA20>MA50>MA200, no lookahead) TERBUKTI kuat & konsisten
#   utk Gap Up (avg +2,82%/hari berikutnya vs +1,42% tanpa filter tren) - jadi Gap Up
#   DIFILTER dgn syarat ini SECARA DEFAULT, atas permintaan user awal ("hanya sedikit yang
#   boleh masuk screener"). Filter ini dibuat OPSIONAL (checkbox, default ON) atas permintaan
#   user berikutnya: MA200 lamban mengikuti perubahan rezim, jadi saat IHSG baru berbalik dari
#   bearish ke bullish, banyak saham yg sudah uptrend blm lolos syarat ini krn MA200 masih
#   "mengingat" rezim lama - matikan checkbox utk lihat kandidat lbh banyak (edge lbh lemah,
#   +1,42% blm sekonsisten +2,82%). Versi simetris (bearish) utk Gap Down TIDAK terbukti,
#   jadi Gap Down TETAP tanpa filter tren (informasional saja).
# ============================================================================
with t_gap:
    st.caption("📊 **GAP UP/DOWN** - Gap% = selisih Open hari ini vs Close kemarin. Ambang minimal "
               "**3%**. Gap Up disaring: Konfirmasi (Close tidak membalik) wajib, + susunan MA penuh "
               "bullish (Harga>MA20>MA50>MA200, dihitung dari kemarin - no lookahead) - avg "
               "**+2,82%/hari berikutnya** (vs baseline pasar +0,09%, konsisten 2 periode: +2,91%/"
               "+2,74%) kalau filter tren AKTIF. Filter Volume Ratio DIUJI 2x, TERBUKTI melemahkan "
               "sinyal - TIDAK dipakai. Disaring likuiditas juga. Masih info tambahan, BUKAN sinyal "
               "auto-trade.")
    wajib_trend_aligned = st.checkbox(
        "Wajib Trend Aligned (MA20>MA50>MA200)", value=True, key="gap_wajib_trend_aligned",
        help="MA200 itu rata-rata 200 hari - LAMBAN mengikuti perubahan rezim. Saat IHSG baru "
             "berbalik dari bearish ke bullish, saham yang harganya sudah uptrend bisa saja belum "
             "lolos syarat ini karena MA200-nya masih 'mengingat' rezim lama. Matikan filter ini "
             "saat kondisi seperti itu utk melihat kandidat lebih banyak - tapi sinyalnya lebih "
             "lemah & belum konsisten tervalidasi (avg +1,42%/hari berikutnya tanpa filter tren, "
             "vs +2,82% dgn filter tren aktif).")
    gcol_a, gcol_b = st.columns(2)
    with gcol_a:
        label_filter = "Konfirmasi + Trend Aligned - filter ketat" if wajib_trend_aligned else "Konfirmasi saja - filter longgar, edge lebih lemah"
        st.markdown(f"**🟢 Gap Up** ({label_filter})")
        gap_mask = (table["Gap Type"] == "GAP UP") & (table["Layak Likuiditas"] == True) & (table["Gap Konfirmasi"] == True)
        if wajib_trend_aligned:
            gap_mask = gap_mask & (table["Gap Trend Aligned"] == True)
        gap_up = table[gap_mask].copy() if "Gap Type" in table.columns else pd.DataFrame()
        if gap_up.empty:
            kriteria = "Konfirmasi + Harga>MA20>MA50>MA200" if wajib_trend_aligned else "Konfirmasi saja"
            st.caption(f"Tidak ada saat ini (kriteria: {kriteria}).")
        else:
            gap_up = gap_up.sort_values("Gap %", ascending=False)
            gap_up["Harga"] = gap_up["Harga"].map(lambda x: f"Rp{x:,.0f}")
            gap_up["Gap %"] = gap_up["Gap %"].map(lambda x: f"+{x:.2f}%")
            gap_up["Volume Ratio"] = gap_up["Volume Ratio"].map(lambda x: f"{x:.1f}x")
            gap_up["Breakout"] = gap_up["Gap Breakout"].map(lambda x: "✅ Ya" if x else "-")
            gap_up["Trend Aligned"] = gap_up["Gap Trend Aligned"].map(lambda x: "✅ Ya" if x else "-")
            kolom_gap_up = ["Kode", "Nama", "Harga", "Gap %", "Volume Ratio", "Breakout"]
            if not wajib_trend_aligned:
                kolom_gap_up.append("Trend Aligned")
            st.dataframe(gap_up[kolom_gap_up], use_container_width=True, hide_index=True, height=350)
    with gcol_b:
        st.markdown("**🔴 Gap Down**")
        st.caption("Konfirmasi=Ya (lanjut turun) = momentum turun beneran (avg -2,02% hari berikutnya). "
                   "Konfirmasi=Tidak BUKAN sinyal rebound valid - backtest tidak konsisten (berbalik arah antar periode). "
                   "Filter tren MA TIDAK berlaku di sisi ini (diuji, tidak terbukti) - tidak difilter ketat spt Gap Up.")
        gap_down = (table[(table["Gap Type"] == "GAP DOWN") & (table["Layak Likuiditas"] == True)].copy()
                    if "Gap Type" in table.columns else pd.DataFrame())
        if gap_down.empty:
            st.caption("Tidak ada saat ini.")
        else:
            gap_down = gap_down.sort_values("Gap %")
            gap_down["Harga"] = gap_down["Harga"].map(lambda x: f"Rp{x:,.0f}")
            gap_down["Gap %"] = gap_down["Gap %"].map(lambda x: f"{x:.2f}%")
            gap_down["Volume Ratio"] = gap_down["Volume Ratio"].map(lambda x: f"{x:.1f}x")
            gap_down["Konfirmasi"] = gap_down["Gap Konfirmasi"].map(lambda x: "✅ Ya (lanjut turun)" if x else "❔ Tidak (arah tidak jelas)")
            st.dataframe(gap_down[["Kode", "Nama", "Harga", "Gap %", "Volume Ratio", "Konfirmasi"]],
                         use_container_width=True, hide_index=True, height=350)
    st.caption("⚠️ BUKAN sinyal auto-trade, tidak masuk Kandidat/Score/Signal tervalidasi walau "
               "sudah dibacktest - RR/Entry/SL sendiri belum diuji utk gap (baru arah returnnya). "
               "Detail metodologi backtest di README > 'Backtest Gap Up/Down'.")

# ============================================================================
# TAB 2: SEMUA SAHAM
# ============================================================================
with t_semua:
    colf1, colf2, colf3 = st.columns([2, 1, 1])
    with colf1:
        search = st.text_input("Cari kode/nama saham", "")
    with colf2:
        sig_filter = st.multiselect("Filter Signal", options=sorted(table["Signal"].unique().tolist()), default=[])
    with colf3:
        sektor_filter = st.multiselect("🏷️ Filter Sektor", options=sorted(table["Sektor"].dropna().unique().tolist()), default=[], key="sektor_tab2")
    view = table.copy()
    if search:
        mask = view["Kode"].str.contains(search.upper()) | view["Nama"].str.upper().str.contains(search.upper())
        view = view[mask]
    if sig_filter:
        view = view[view["Signal"].isin(sig_filter)]
    if sektor_filter:
        view = view[view["Sektor"].isin(sektor_filter)]
    view_display = view.copy()
    view_display["Harga"] = view_display["Harga"].map(lambda x: f"Rp{x:,.0f}")
    view_display["Perubahan %"] = (view_display["Perubahan %"] * 100).map(lambda x: f"{x:+.2f}%")
    view_display["Value Traded (Rp)"] = view_display["Value Traded (Rp)"].map(lambda x: f"Rp{x/1e9:,.1f} M")
    view_display["Volume Ratio"] = view_display["Volume Ratio"].map(lambda x: f"{x:.1f}x")
    kolom_tampil2 = ["Kode", "Nama", "Signal", "Score", "Quality", "Quality Score", "Trend", "Smart Money", "Momentum", "Harga", "Tanggal Harga", "Perubahan %", "Volume Ratio", "Value Traded (Rp)", "Status Breakout", "Layak Likuiditas"]
    kolom_tampil2.insert(2, "Sektor")
    kolom_tampil2 = [col for col in kolom_tampil2 if col in view_display.columns]
    dataframe_with_chart(view_display[kolom_tampil2], kode_col="Kode", height=520, key="df_semua")
    st.caption(f"Menampilkan {len(view)} dari {len(table)} saham")
    st.download_button("⬇️ Download Excel", to_excel_bytes(view_display[kolom_tampil2]), file_name=f"semua_saham_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME)

    # ------------------------------------------------------------------------
    # Scanner Lonjakan Volume - diminta user setelah lihat tampilan scanner eksternal
    # (mis. berdagangangka.id, kolom "Tria" mereka) yg sortir saham dgn rasio volume/value
    # di atas rata-ratanya. "Volume Ratio" (Volume/rata-rata 20D) sudah ada di sistem ini
    # sejak awal (bahkan sudah masuk Score) - ini cuma TAMPILAN baru yg menonjolkannya,
    # bukan indikator baru. CATATAN JUJUR: kita tidak tahu formula pasti "Tria" mereka
    # (proprietary) - Volume Ratio di sini dihitung dari VOLUME lembar saham, bukan Value
    # Rupiah, jadi kemungkinan beda basis hitung meski konsepnya serupa.
    st.divider()
    with st.expander("🔥 Scanner Lonjakan Volume (gaya 'Tria' - Volume Ratio > 1)", expanded=False):
        st.caption("Volume Ratio = Volume hari ini ÷ rata-rata Volume 20 hari. >1 = volume di atas "
                   "kebiasaan (mirip filter 'Tria > 1' yang dicari di scanner eksternal) - BUKAN "
                   "formula identik, cuma konsep serupa. Range % = rentang High-Low hari ini / Close.")
        scan = table[table["Volume Ratio"] > 1].copy()
        if scan.empty:
            st.info("Tidak ada saham dgn Volume Ratio > 1 saat ini pada saham yang dipindai.")
        else:
            sc1, sc2 = st.columns(2)
            scan_cols = ["Kode", "Nama", "Harga", "Perubahan %", "Range %", "Volume Ratio", "Value Traded (Rp)"]
            with sc1:
                st.markdown("**📈 Naik + Volume Tinggi**")
                naik = scan[scan["Perubahan %"] > 0].sort_values("Volume Ratio", ascending=False).head(20).copy()
                if naik.empty:
                    st.caption("Tidak ada.")
                else:
                    naik["Harga"] = naik["Harga"].map(lambda x: f"Rp{x:,.0f}")
                    naik["Perubahan %"] = (naik["Perubahan %"] * 100).map(lambda x: f"{x:+.2f}%")
                    naik["Range %"] = naik["Range %"].map(lambda x: f"{x:.2f}%")
                    naik["Volume Ratio"] = naik["Volume Ratio"].map(lambda x: f"{x:.2f}x")
                    naik["Value Traded (Rp)"] = naik["Value Traded (Rp)"].map(lambda x: f"Rp{x/1e9:,.1f} M")
                    st.dataframe(naik[scan_cols], use_container_width=True, hide_index=True, height=400)
            with sc2:
                st.markdown("**📉 Turun + Volume Tinggi**")
                turun = scan[scan["Perubahan %"] < 0].sort_values("Volume Ratio", ascending=False).head(20).copy()
                if turun.empty:
                    st.caption("Tidak ada.")
                else:
                    turun["Harga"] = turun["Harga"].map(lambda x: f"Rp{x:,.0f}")
                    turun["Perubahan %"] = (turun["Perubahan %"] * 100).map(lambda x: f"{x:+.2f}%")
                    turun["Range %"] = turun["Range %"].map(lambda x: f"{x:.2f}%")
                    turun["Volume Ratio"] = turun["Volume Ratio"].map(lambda x: f"{x:.2f}x")
                    turun["Value Traded (Rp)"] = turun["Value Traded (Rp)"].map(lambda x: f"Rp{x/1e9:,.1f} M")
                    st.dataframe(turun[scan_cols], use_container_width=True, hide_index=True, height=400)
        st.caption("⚠️ Lonjakan volume BUKAN sinyal beli/jual otomatis - ini cuma penyaring awal "
                   "(saham yang lagi 'ramai'), belum divalidasi sbg strategi trading tersendiri. "
                   "Cek Score/Signal/Rekomendasi di tabel utama sebelum memutuskan.")

# ============================================================================
# TAB 3: GRAFIK SAHAM
# ============================================================================
with t_grafik:
    pilih = st.selectbox("Pilih saham", options=table["Kode"].tolist())
    if pilih in price_data:
        df_full = price_data[pilih]
        df = df_full.tail(90)
        row = table[table["Kode"] == pilih].iloc[0]
        chart_mode = st.radio("Sumber grafik", ["Dashboard (Plotly + Donchian + Swing HL)", "TradingView Live (tertanam di halaman ini)"], horizontal=True, label_visibility="collapsed")
        if chart_mode.startswith("TradingView"):
            embed_tradingview_chart(pilih)
            st.caption("Chart TradingView muncul langsung di halaman ini (tidak pindah tab) - bisa ganti timeframe/indikator langsung di dalam chart-nya.")
            sh, sl_pts = ind.find_swing_points(df_full, order=3)
            swing_df = ind.classify_swings(sh, sl_pts)
        else:
            fig = go.Figure()
            fig.add_trace(go.Candlestick(x=df.index, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"], name=pilih))
            ma_colors = {5: "#facc15", 20: "#38bdf8", 50: "#a78bfa"}
            for p, c in ma_colors.items():
                if len(df_full) >= p:
                    ma_line = df_full["Close"].rolling(p).mean().tail(90)
                    fig.add_trace(go.Scatter(x=ma_line.index, y=ma_line, mode="lines", name=f"MA{p}", line=dict(width=1.4, color=c)))
            fig.add_hline(y=row["Donchian High"], line_dash="dash", line_color="#22c55e", annotation_text=f"Donchian High {int(donchian_lb)}D")
            fig.add_hline(y=row["Donchian Low"], line_dash="dash", line_color="#ef4444", annotation_text=f"Donchian Low {int(donchian_lb)}D")
            sh, sl_pts = ind.find_swing_points(df_full, order=3)
            swing_df = ind.classify_swings(sh, sl_pts)
            swing_recent = swing_df[swing_df["Tanggal"] >= df.index.min()]
            for _, sp in swing_recent.iterrows():
                color = "#22c55e" if sp["Label"] in ("HH", "HL") else "#ef4444"
                fig.add_annotation(x=sp["Tanggal"], y=sp["Harga"], text=sp["Label"], showarrow=True, arrowhead=1, arrowcolor=color, font=dict(color=color, size=10), ay=-25 if sp["Tipe"] == "H" else 25)
            fig.update_layout(height=520, template="plotly_dark", xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10), title=f"{pilih} — {row['Nama']}", legend=dict(orientation="h", yanchor="bottom", y=1.02))
            st.plotly_chart(fig, use_container_width=True)
        cols = st.columns(4)
        cols[0].metric("Harga", f"Rp{row['Harga']:,.0f}", f"{row['Perubahan %']*100:+.2f}%")
        cols[1].metric("Signal", row["Signal"])
        cols[2].metric("Score", int(row["Score"]))
        cols[3].metric("Breakout", row["Status Breakout"])
        st.divider()
        if len(df_full) >= 50:
            ma_table, ma_sum = ind.moving_averages_panel(df_full)
            ti_table, ti_sum = ind.technical_indicators_panel(df_full)
            score = ind.smart_score(ma_sum, ti_sum)
            overall = ind.overall_summary(ma_sum, ti_sum)
            badge_class = {"Buy": "badge-buy", "Sell": "badge-sell", "Neutral": "badge-neutral"}[overall]
            sc1, sc2 = st.columns([1, 3])
            with sc1:
                st.metric("Smart Score", f"{score}/100")
            with sc2:
                st.markdown(f"**Summary** &nbsp; <span class='{badge_class}'>{overall}</span>", unsafe_allow_html=True)
                st.caption(f"Moving Averages: **{ma_sum['overall']}** (Buy {ma_sum['buy']} · Sell {ma_sum['sell']}) · Technical Indicators: **{ti_sum['overall']}** (Buy {ti_sum['buy']} · Neutral {ti_sum['neutral']} · Sell {ti_sum['sell']})")
            def _color_action(val):
                color = {"Buy": "#16a34a", "Sell": "#dc2626", "Neutral": "#6b7280"}.get(val, "")
                return f"background-color:{color}; color:white; font-weight:600;" if color else ""
            def _color_combined(val):
                val = str(val)
                if val.endswith("Buy"): color = "#16a34a"
                elif val.endswith("Sell"): color = "#dc2626"
                elif val.endswith("Neutral"): color = "#6b7280"
                else: return ""
                return f"background-color:{color}; color:white; font-weight:600;"
            def _style_table(df_in, subset_cols, color_fn=_color_action):
                styler = df_in.style
                if hasattr(styler, "map"): return styler.map(color_fn, subset=subset_cols)
                return styler.applymap(color_fn, subset=subset_cols)
            mcol, tcol = st.columns(2)
            with mcol:
                st.markdown("**Moving Averages**")
                st.dataframe(_style_table(ma_table[["MA", "Simple", "Exponential"]], ["Simple", "Exponential"], _color_combined), use_container_width=True, hide_index=True, height=250)
            with tcol:
                st.markdown("**Technical Indicators**")
                st.dataframe(_style_table(ti_table, ["Action"], _color_action), use_container_width=True, hide_index=True, height=340)
        else:
            st.info("Panel MA/Technical Indicators butuh minimal 50 hari data historis (saat ini baru tersedia sebagian) - akan lengkap otomatis saat data historis bertambah.")
        st.markdown("**Swing High/Low Terakhir**")
        if not swing_df.empty:
            st.dataframe(swing_df.tail(6).sort_values("Tanggal", ascending=False), use_container_width=True, hide_index=True, height=210)
        else:
            st.caption("Belum ada swing point terdeteksi pada rentang data ini.")
    else:
        st.info("Data grafik untuk saham ini belum tersedia di batch saat ini.")

# ============================================================================
# TAB 4: KALKULATOR (100% dari app.py asli)
# (Tab "Backtest" & "Top 10" lama sudah digabung ke Tab 1: Kandidat - lihat komentar
# di st.tabs() di atas)
# ============================================================================
with t_kalk:
    st.subheader("🧮 Kalkulator Profit & Risiko")
    kalk_col1, kalk_col2 = st.columns(2)
    with kalk_col1:
        st.subheader("🧮 Kalkulator Profit Saham")
        st.caption("Hitung untung/rugi transaksi, termasuk komisi beli & jual.")
        # Bug nyata dari laporan user: pilih saham di dropdown TIDAK mengisi Harga Beli/Jual
        # otomatis - `number_input(..., value=harga_acuan, key="hb")` cuma dipakai Streamlit
        # SEKALI di render PERTAMA; render berikutnya (termasuk setelah ganti pilihan
        # dropdown) session_state["hb"] yang lama MENANG, `value=` baru diabaikan. Fix:
        # `on_change` di selectbox yang TULIS LANGSUNG ke session_state SEBELUM number_input
        # dirender, dan `value=` dihapus dari number_input (session_state jadi satu-satunya
        # sumber, tidak ada konflik dgn Streamlit).
        def _isi_harga_profit():
            kode = st.session_state.kalk_profit_pilih
            if kode:
                harga = float(table.loc[table["Kode"] == kode, "Harga"].values[0])
                st.session_state["hb"] = harga
                st.session_state["hj"] = round(harga * 1.05, 2)
        pilih_isi = st.selectbox("Isi harga otomatis dari saham (opsional)", options=[""] + table["Kode"].tolist(),
                                  key="kalk_profit_pilih", format_func=lambda k: "-- pilih manual --" if k == "" else k,
                                  on_change=_isi_harga_profit)
        cp1, cp2 = st.columns(2)
        harga_beli_in = cp1.number_input("Harga Beli (Rp)", min_value=0.0, step=1.0, key="hb")
        harga_jual_in = cp2.number_input("Harga Jual (Rp)", min_value=0.0, step=1.0, key="hj")
        lot_in = st.number_input("Lot (1 lot = 100 lembar)", min_value=1, value=10, step=1, key="lot")
        cp3, cp4 = st.columns(2)
        komisi_beli_in = cp3.number_input("Komisi Beli (%)", min_value=0.0, value=0.15, step=0.01, key="kb", help="Umumnya 0.15%-0.19% tergantung broker.")
        komisi_jual_in = cp4.number_input("Komisi Jual (%)", min_value=0.0, value=0.25, step=0.01, key="kj", help="Umumnya 0.25%-0.29% (sudah termasuk pajak final penjualan 0.1%).")
        if st.button("Hitung Profit", type="primary", use_container_width=True):
            r = calc.profit_calculator(harga_beli_in, harga_jual_in, lot_in, komisi_beli_in, komisi_jual_in)
            rc1, rc2 = st.columns(2)
            rc1.metric("Total Beli", f"Rp{r['total_beli']:,.0f}")
            rc2.metric("Total Jual", f"Rp{r['total_jual']:,.0f}")
            rc3, rc4 = st.columns(2)
            rc3.metric("Total Untung/Rugi", f"Rp{r['untung_rugi_rp']:,.0f}")
            rc4.metric("Total Untung/Rugi (%)", f"{r['untung_rugi_pct']:+.2f}%")
            if r["bep"]:
                st.info(f"💡 **Break Even Price**: Rp{r['bep']:,.2f} — harga jual minimum supaya impas (sudah memperhitungkan komisi beli & jual).")
    with kalk_col2:
        st.subheader("🛡️ Kalkulator Manajemen Risiko")
        st.caption("Hitung ukuran posisi ideal berdasar modal & toleransi risiko.")
        def _isi_harga_risiko():
            kode = st.session_state.kalk_risk_pilih
            if kode:
                st.session_state["hs"] = float(table.loc[table["Kode"] == kode, "Harga"].values[0])
        pilih_isi2 = st.selectbox("Isi harga saham otomatis (opsional)", options=[""] + table["Kode"].tolist(),
                                   key="kalk_risk_pilih", format_func=lambda k: "-- pilih manual --" if k == "" else k,
                                   on_change=_isi_harga_risiko)
        modal_in = st.number_input("Total Modal (Rp)", min_value=0.0, value=10_000_000.0, step=500_000.0, key="modal")
        resiko_in = st.number_input("Resiko per Transaksi (%)", min_value=0.1, value=1.0, step=0.1, key="resiko", help="Berapa % dari modal yang rela hilang kalau kena Stop Loss. Umumnya 1-2%.")
        sl_in = st.number_input("Persen Stop Loss (%)", min_value=0.1, value=5.0, step=0.5, key="slpct")
        rr_in = st.number_input("Risk Reward Ratio", min_value=0.5, value=2.0, step=0.5, key="rrin")
        harga_saham_in = st.number_input("Harga Saham (Rp) - opsional, untuk hasil dalam LOT", min_value=0.0, step=1.0, key="hs")
        if st.button("Hitung Manajemen Risiko", type="primary", use_container_width=True):
            r2 = calc.risk_management_calculator(modal_in, resiko_in, sl_in, rr_in, harga_saham_in if harga_saham_in > 0 else None)
            if "error" in r2:
                st.error(r2["error"])
            else:
                if r2["dibatasi_modal"]:
                    st.warning("⚠️ Ukuran posisi ideal melebihi modal - dibatasi otomatis ke total modal yang ada.")
                rc1, rc2, rc3 = st.columns(3)
                rc1.metric("Resiko (Rp)", f"Rp{r2['resiko_rp']:,.0f}")
                rc2.metric("Maksimal Beli (Rp)", f"Rp{r2['maksimal_beli_rp']:,.0f}")
                rc3.metric("Target Profit (%)", f"{r2['take_profit_pct']:.1f}%")
                if "lot" in r2:
                    rc4, rc5, rc6 = st.columns(3)
                    rc4.metric("Jumlah Lot", f"{r2['lot']} lot ({r2['lembar']:,} lembar)")
                    rc5.metric("Stop Loss (Rp)", f"Rp{r2['stop_loss_price']:,.0f}")
                    rc6.metric("Take Profit (Rp)", f"Rp{r2['take_profit_price']:,.0f}")
                    st.caption(f"Total dana terpakai: Rp{r2['total_saham_rp']:,.0f} · Risiko aktual (sudah dibulatkan ke lot): Rp{r2['risiko_aktual_rp']:,.0f}")
                else:
                    st.caption("Isi 'Harga Saham' di atas untuk mendapat hasil dalam satuan LOT, harga Stop Loss & Take Profit riil.")
    st.divider()
    st.subheader("📉📈 Kalkulator Average Down / Average Up")
    st.caption("Average Down = beli tambahan saat harga TURUN untuk menurunkan harga rata-rata. Average Up = beli tambahan saat harga NAIK (menambah posisi pemenang). Rumus tertimbang standar: Avg Baru = (Modal Awal + Modal Tambahan) / (Lot Awal + Lot Tambahan).")
    avg_tab1, avg_tab2 = st.tabs(["🧮 Hitung Average", "🎯 Simulasi Lot Tambahan (target average)"])
    with avg_tab1:
        pilih_isi3 = st.selectbox("Isi harga sekarang otomatis (opsional)", options=[""] + table["Kode"].tolist(), key="kalk_avg_pilih", format_func=lambda k: "-- pilih manual --" if k == "" else k)
        harga_now = float(table.loc[table["Kode"] == pilih_isi3, "Harga"].values[0]) if pilih_isi3 else 0.0
        ac1, ac2 = st.columns(2)
        with ac1:
            st.markdown("**Posisi Awal (yang sudah dimiliki)**")
            harga_awal_in = st.number_input("Harga Beli Awal (Rp)", min_value=0.0, value=1000.0, step=1.0, key="avg_ha")
            lot_awal_in = st.number_input("Lot Awal", min_value=0.0, value=10.0, step=1.0, key="avg_la")
        with ac2:
            st.markdown("**Pembelian Tambahan**")
            harga_tambah_in = st.number_input("Harga Beli Tambahan (Rp)", min_value=0.0, value=harga_now if harga_now else 900.0, step=1.0, key="avg_ht")
            lot_tambah_in = st.number_input("Lot Tambahan", min_value=0.0, value=10.0, step=1.0, key="avg_lt")
        if st.button("Hitung Average", type="primary", use_container_width=True, key="btn_avg"):
            ra = calc.average_calculator(harga_awal_in, lot_awal_in, harga_tambah_in, lot_tambah_in)
            if "error" in ra:
                st.error(ra["error"])
            else:
                badge = "📉 AVERAGE DOWN" if ra["tipe"] == "AVERAGE DOWN" else ("📈 AVERAGE UP" if ra["tipe"] == "AVERAGE UP" else "⚪ HARGA SAMA")
                st.markdown(f"**{badge}**")
                rac1, rac2, rac3 = st.columns(3)
                rac1.metric("Harga Rata-Rata Baru", f"Rp{ra['avg_baru']:,.2f}", f"{ra['selisih_pct']:+.2f}%")
                rac2.metric("Total Lot", f"{ra['total_lot']:,.0f} lot")
                rac3.metric("Total Modal", f"Rp{ra['total_modal']:,.0f}")
                st.caption("Setelah average, harga saham cukup naik/turun ke angka Harga Rata-Rata Baru di atas untuk balik modal (belum termasuk komisi transaksi).")
    with avg_tab2:
        st.caption("Isi target harga rata-rata yang diinginkan, kalkulator hitung berapa lot tambahan yang dibutuhkan di harga tertentu untuk mencapainya.")
        sc1, sc2 = st.columns(2)
        with sc1:
            sim_harga_awal = st.number_input("Harga Beli Awal (Rp)", min_value=0.0, value=4500.0, step=1.0, key="sim_ha")
            sim_lot_awal = st.number_input("Lot Awal", min_value=0.0, value=10.0, step=1.0, key="sim_la")
        with sc2:
            sim_harga_tambah = st.number_input("Harga Beli Tambahan Rencana (Rp)", min_value=0.0, value=3700.0, step=1.0, key="sim_ht")
            sim_target_avg = st.number_input("Target Harga Rata-Rata (Rp)", min_value=0.0, value=4000.0, step=1.0, key="sim_ta")
        if st.button("Hitung Lot Tambahan", type="primary", use_container_width=True, key="btn_sim"):
            rs = calc.average_lot_simulator(sim_harga_awal, sim_lot_awal, sim_target_avg, sim_harga_tambah)
            if "error" in rs:
                st.error(rs["error"])
            else:
                rsc1, rsc2 = st.columns(2)
                rsc1.metric("Lot Tambahan Dibutuhkan", f"{rs['lot_tambahan']:,} lot")
                rsc2.metric("Modal Tambahan Dibutuhkan", f"Rp{rs['modal_tambahan_dibutuhkan']:,.0f}")
                st.caption(f"Hasil akhir: rata-rata jadi **Rp{rs['avg_hasil']:,.2f}** dengan total **{rs['total_lot_hasil']:,.0f} lot**.")

# ============================================================================
# TAB 7: PERFORMANCE (BACKTEST) (100% dari app.py asli)
# ============================================================================
with t_perf:
    st.markdown("### 🤖 Buka Posisi Otomatis (Jurnal Backtest Sistem)")
    st.caption("BEDA dari 'Kirim ke Jurnal Real' di tab Kandidat: tombol ini membuka posisi "
               "OTOMATIS utk SEMUA kandidat Swing (bukan pilih manual 1 saham), tercatat di "
               "sheet POSISI (Google Sheets) terpisah dari Jurnal Real - itulah data yang jadi "
               "sumber ringkasan performa di bawah.")
    if not gj.is_configured():
        st.warning("Jurnal backtest belum terhubung ke Google Sheets. Isi `gcp_service_account` dan `GOOGLE_SHEET_ID` di Settings > Secrets. Langkah lengkap ada di README bagian 'Setup Google Sheets untuk Jurnal Backtest'.")
    else:
        try:
            test_conn = gj.load_positions()
            st.success(f"✅ Google Sheets terhubung - {len(test_conn)} posisi tercatat")
        except Exception as e:
            st.error(f" Error koneksi: {str(e)}")
        else:
            price_lookup_bpo = dict(zip(table["Kode"], table["Harga"]))
            # High/Low HARI INI (dari price_data, sudah difetch utk screener) - dipakai
            # auto_close_positions() supaya TP/SL dicek dari rentang harga hari itu (SAMA
            # dgn metodologi backtest yg sudah divalidasi: High>=Target / Low<=SL), bukan
            # cuma 1 titik harga (Close) yg bisa MELEWATKAN TP/SL yg sebenarnya tersentuh
            # intraday lalu harga balik lagi sebelum sempat dicek. Lihat README.
            hl_lookup_bpo = {kode: (float(df["High"].iloc[-1]), float(df["Low"].iloc[-1]))
                             for kode, df in price_data.items() if df is not None and not df.empty}
            try:
                with st.spinner("🔍 Mengecek auto-close otomatis (TP/SL/Force-Sell)..."):
                    auto_closed = gj.auto_close_positions(price_lookup_bpo, hl_lookup_bpo)
                if auto_closed:
                    st.success(f" Auto-close otomatis: {', '.join(auto_closed)}")
                    st.balloons()
                    st.rerun()
            except Exception as e:
                st.error(f"❌ Error auto-close otomatis: {str(e)}")
                import traceback
                st.code(traceback.format_exc())
            st.write(f" **Kandidat Swing Trading tersedia:** {len(cands_swing_all)}")
            # Deteksi klik tombol di dalam kolom (biar 2 tombol tetap berjejer rapi), tapi
            # PROSES & TAMPILKAN hasilnya di LUAR kolom (lebar penuh halaman) - dulu hasilnya
            # (termasuk tabel debug "Posisi yang dicek") kejepit di 1/3 lebar halaman krn
            # dirender di dalam blok kolom yang sama dgn tombolnya.
            # BUY manual digate JAM YANG SAMA dgn auto_run.py (hour>=12 WIB) - root cause
            # komplain user awal ("klik mungkin waktunya, SLIS kena SL, beli diharga agak
            # tinggi") justru tombol MANUAL ini, bukan cron GitHub Actions - cron sudah
            # digate lebih dulu tapi tombol dashboard ini TIDAK, jadi klik pagi tetap bisa
            # "mengejar" harga yg belum terkoreksi. SELL/Force-Sell TETAP boleh kapan saja
            # (soal keluar posisi tidak ada alasan ditunda).
            buy_time_ok = datetime.now(WIB).hour >= 12
            colb2, colb3 = st.columns(2)
            with colb2:
                klik_open_swing = st.button("🟢 Buka Posisi Swing Trading", use_container_width=True,
                                             key="btn_open_swing", disabled=not buy_time_ok)
            with colb3:
                klik_check_close = st.button("🔴 Cek TP/SL & Force-Sell", use_container_width=True, key="btn_check_close")
            if not buy_time_ok:
                st.caption("⏰ BUY dinonaktifkan sampai jam 12:00 WIB - pagi hari rawan 'mengejar' "
                           "harga yg belum terkoreksi (sama disiplin dgn jadwal otomatis). "
                           "Cek TP/SL & Force-Sell tetap boleh kapan saja.")

            if klik_open_swing:
                try:
                    with st.spinner("Membuka posisi Swing Trading..."):
                        if cands_swing_all.empty:
                            st.warning("⚠️ **Tidak ada kandidat Swing Trading!**")
                            st.info("""
                            Kemungkinan penyebab:
                            1. Belum ada saham yang lolos screening untuk Swing
                            2. Filter RR (Risk:Reward) terlalu ketat - coba turunkan di sidebar
                            3. Donchian lookback terlalu panjang - coba turunkan di sidebar
                            4. IHSG sedang Bearish dan filter pasar aktif
                            **Solusi:**
                            - Turunkan "Minimum Risk:Reward (RR)" di sidebar (mis. dari 2.0 ke 1.5)
                            - Refresh data live
                            - Lihat tabel Kandidat di tab Kandidat untuk kandidat yg tersedia sekarang
                            """)
                        else:
                            st.write("🎯 **Kandidat yang akan dibuka:**")
                            st.dataframe(cands_swing_all[["Saham", "Entry", "Stop Loss", "Target", "RR"]].head(10))
                            # Mode Pemulihan: Tipe terpisah "SWING-PEMULIHAN" + batas posisi baru/hari lebih kecil, supaya
                            # Papan Skor menilainya terpisah dari sistem Swing biasa.
                            opened = gj.open_positions_from_candidates(
                                cands_swing_all, TIPE_SWING_PEMULIHAN if mode_pemulihan_aktif else "SWING",
                                max_new_per_day=(min(max_posisi_per_hari, MAKS_POSISI_BARU_PEMULIHAN) if mode_pemulihan_aktif else max_posisi_per_hari))
                            if opened:
                                st.success(f"✅ Berhasil dibuka: {', '.join(opened)}")
                                st.balloons()
                                st.rerun()
                            else:
                                st.warning(f"⚠️ Tidak ada posisi baru dibuka (semua sudah ada di sheet, ATAU sudah "
                                           f"mencapai batas {max_posisi_per_hari} posisi baru/hari)")
                except Exception as e:
                    st.error(f"❌ Error buka Swing Trading: {str(e)}")
                    import traceback
                    st.code(traceback.format_exc())

            if klik_check_close:
                try:
                    with st.spinner("Mengecek posisi OPEN..."):
                        positions_bpo = gj.load_positions()
                        open_positions = positions_bpo[positions_bpo["Status"] == "OPEN"] if not positions_bpo.empty else pd.DataFrame()
                        st.write(f"📋 Total posisi: {len(positions_bpo)}")
                        st.write(f"🟢 Posisi OPEN: {len(open_positions)}")
                        closed = []
                        if open_positions.empty:
                            st.info("ℹ️ Tidak ada posisi OPEN untuk dicek")
                        else:
                            # Pakai enrich_price_lookup()/enrich_hl_lookup() yang SAMA dgn
                            # yang dipakai auto_close_positions() di baliknya - dulu tabel
                            # debug ini baca price_lookup MENTAH (belum dilengkapi), jadi
                            # kelihatan "N/A" utk saham di luar window scan padahal logika
                            # penutupan yang sebenarnya sudah benar (dua sumber data yang
                            # beda, membingungkan). check_status() di bawah juga HARUS pakai
                            # High/Low & urutan cek (SL dulu) yang SAMA dgn auto_close_positions() -
                            # kalau tidak, tabel debug ini bisa bilang "HOLD" padahal sistem
                            # sebenarnya SUDAH menutup posisi itu (atau sebaliknya).
                            price_lookup_cek = gj.enrich_price_lookup(price_lookup_bpo, open_positions["Saham"].unique())
                            hl_lookup_cek = gj.enrich_hl_lookup(hl_lookup_bpo, open_positions["Saham"].unique())
                            st.write("**📊 Posisi yang dicek:**")
                            debug_df = open_positions[["Saham", "Harga Beli", "TP", "SL", "Tipe", "Lot", "Tanggal Open"]].copy()
                            debug_df["Harga Sekarang"] = debug_df["Saham"].map(lambda x: f"Rp{price_lookup_cek.get(x, 0):,.0f}" if x in price_lookup_cek else "N/A")
                            def check_status(row):
                                saham = row["Saham"]
                                if saham not in price_lookup_cek: return "⚠️ Harga tidak tersedia"
                                current = price_lookup_cek[saham]
                                hl = hl_lookup_cek.get(saham)
                                today_high, today_low = hl if hl is not None else (current, current)
                                tp = float(row["TP"]) if pd.notna(row["TP"]) else None
                                sl = float(row["SL"]) if pd.notna(row["SL"]) else None
                                if sl and today_low <= sl: return f"❌ HIT SL"
                                elif tp and today_high >= tp: return f"✅ HIT TP"
                                else: return f"⏳ HOLD"
                            debug_df["Status"] = debug_df.apply(check_status, axis=1)
                            st.dataframe(debug_df, use_container_width=True)
                            st.write("\n🔄 **Memproses penutupan posisi...**")
                            closed = gj.auto_close_positions(price_lookup_cek, hl_lookup_cek)
                        if closed:
                            st.success(f"✅ Berhasil ditutup: {', '.join(closed)}")
                            st.balloons()
                            st.rerun()
                        else:
                            st.info("ℹ️ Belum ada yang perlu ditutup (belum kena TP/SL atau belum waktunya force-sell)")
                except Exception as e:
                    st.error(f"❌ Error cek TP/SL: {str(e)}")
                    import traceback
                    st.code(traceback.format_exc())
            st.caption("Aturan force-sell otomatis: SWING maksimal 15 hari, BPJS maksimal 1 hari, BSJP maksimal 2 hari kalau belum kena TP/SL. Auto-close sekarang juga berjalan otomatis saat tab ini dibuka.")
    st.divider()

    if not gj.is_configured():
        st.warning("Performance dihitung dari sheet POSISI (Google Sheets). Belum terhubung - isi `gcp_service_account` dan `GOOGLE_SHEET_ID` di Settings > Secrets.")
    else:
        positions_perf = gj.load_positions()
        if positions_perf.empty:
            st.info("Belum ada transaksi tercatat di sheet POSISI.")
        else:
            for col in ["Harga Beli", "Harga Jual", "Lot", "P&L (Rp)", "P&L (%)", "TP", "SL"]:
                if col in positions_perf.columns:
                    positions_perf[col] = pd.to_numeric(positions_perf[col], errors="coerce")
            is_open_mask = positions_perf["Status"].astype(str).str.upper().str.strip() == "OPEN"
            open_df = positions_perf[is_open_mask].copy()
            closed_df = positions_perf[~is_open_mask].copy()

            # Bug nyata "dijual di HARI YANG SAMA dibeli" (README > "Bug Serius: Posisi
            # Dijual di HARI YANG SAMA Dibeli") - trade LAMA yang kena bug ini hasilnya TIDAK
            # VALID (dievaluasi pakai High/Low yang SEBAGIAN sudah terjadi SEBELUM posisi
            # dibeli), mencemari Win Rate/rata2 return kalau ikut dihitung. Diidentifikasi
            # langsung dari data (tanggal KALENDER Open == tanggal KALENDER Close pada trade
            # yang BUKAN force-sell), bukan cutoff tanggal deploy - supaya tetap benar
            # walaupun user tidak tahu persis kapan fix ini di-deploy. Dgn fix ini aktif,
            # pola ini TIDAK BISA terjadi lagi utk trade baru (kecuali user tutup manual di
            # hari yang sama, sengaja) - jadi DEFAULT dikecualikan, user bisa matikan utk
            # lihat datanya. User (2026-08-19): "kita tidak boleh kalah dgn sistem yang
            # kemarin saya kirimkan" - Win Rate/return HARUS dihitung dari data yang bersih
            # dulu sebelum dibandingkan.
            if "Tanggal Open" in closed_df.columns and "Tanggal Close" in closed_df.columns:
                tgl_open_closed = pd.to_datetime(closed_df["Tanggal Open"], errors="coerce")
                tgl_close_closed = pd.to_datetime(closed_df["Tanggal Close"], errors="coerce")
                is_bug_hari_sama = (tgl_open_closed.notna() & tgl_close_closed.notna()
                                     & (tgl_open_closed.dt.date == tgl_close_closed.dt.date))
            else:
                is_bug_hari_sama = pd.Series([False] * len(closed_df), index=closed_df.index)
            n_bug_hari_sama = int(is_bug_hari_sama.sum())

            st.markdown("### ⚙️ Parameter Backtest")
            col_m1, col_m2, col_m3 = st.columns(3)
            with col_m1:
                # BUG NYATA yg ditemukan dari laporan user (screenshot "Kurva Ekuitas Backtest"
                # -29,62%/-40,92% yang mengkhawatirkan, ternyata SEBAGIAN artefak salah penyebut):
                # Lot posisi DIHITUNG pakai `total_equity_now` (modal RIIL dari snapshot Equity,
                # mis. Rp35,55 juta) - P&L Rupiah yang dihasilkan otomatis SEBESAR itu juga. Tapi
                # default "Modal Awal Backtest" di sini SELALU 10 juta, TIDAK ADA hubungannya dgn
                # total_equity_now - jadi drawdown % yang ditampilkan salah skala (P&L dari modal
                # 35jt dibagi 10jt, kelihatan JAUH lebih parah dari kenyataan - -40,92% padahal
                # rasio thd modal riil cuma sekitar -10 s.d -14%). Fix: default sekarang PAKAI
                # total_equity_now kalau ada snapshot Equity (paling representatif thd modal yg
                # BENAR-BENAR dipakai sizing Lot), fallback 10 juta cuma kalau belum ada snapshot
                # sama sekali. TETAP bisa diubah manual (mis. utk uji skenario modal lain).
                default_modal_bt = int(total_equity_now) if total_equity_now else 10_000_000
                modal_awal_bt = st.number_input(
                    "Modal Awal Backtest (Rp)", min_value=1_000_000, value=default_modal_bt, step=1_000_000,
                    help="Default = Total Equity riil dari snapshot terbaru (tab Equity) kalau ada - "
                         "SAMA modal yang dipakai sistem menghitung Lot posisi, supaya drawdown % di "
                         "bawah tidak salah skala. Ubah manual kalau mau uji skenario modal lain.")
            with col_m2:
                include_open = st.checkbox("Sertakan Floating P/L (posisi OPEN)", value=True, help="Centang untuk hitung unrealized P/L posisi terbuka.")
            with col_m3:
                show_all_trades = st.checkbox("Tampilkan semua trade", value=True)
            exclude_bug_hari_sama = st.checkbox(
                f"Kecualikan trade 'jual hari sama dgn beli' - bug look-ahead, sudah diperbaiki ({n_bug_hari_sama} trade lama terpengaruh)",
                value=True,
                help="Trade lama yang closed di TANGGAL KALENDER sama dgn Tanggal Open dievaluasi "
                     "pakai High/Low yang sebagian sudah terjadi SEBELUM posisi dibeli - hasilnya "
                     "tidak valid, jangan ikut dihitung ke Win Rate/rata2 return. Matikan kalau "
                     "ingin lihat data mentah aslinya.")
            if exclude_bug_hari_sama and n_bug_hari_sama > 0:
                closed_df = closed_df[~is_bug_hari_sama].copy()
            # User (2026-09-12, sambil investigasi CSV export performance): "mungkin
            # sekalian hapus saja data trade sebelum dioptimal backtest, biar bersih dan
            # bisa diuji kedepannya" - TIDAK dihapus sungguhan dari sheet (data trade riil,
            # penghapusan permanen berisiko & tidak reversibel - lihat juga README >
            # "Investigasi Performance Live" utk bukti kenapa: 25 trade lama malah jadi
            # bukti penting kalau mekanisme lama itu buruk). Sebagai gantinya: filter
            # CUTOFF TANGGAL yang SAMA pola dgn "exclude_bug_hari_sama" di atas - data lama
            # tetap ada & bisa dilihat (matikan checkbox), tapi TIDAK ikut Win Rate/PF/
            # equity curve kalau checkbox aktif (default ON). Default cutoff 31 Agu 2026 =
            # tanggal Partial-Lock + Sinyal Jual Dini (mekanisme exit yg SEKARANG dipakai)
            # mulai aktif - lihat README utk data pendukung (era ini era 62,3% WR, era
            # sebelumnya cuma 3,6%-22,7%).
            cutoff_aktif = st.checkbox(
                "Mulai hitung SEJAK tanggal tertentu (skip trade lama sebelum mekanisme exit dioptimalkan)",
                value=True,
                help="TIDAK menghapus data dari sheet POSISI - cuma dikecualikan dari Win Rate/"
                     "Profit Factor/equity curve di bawah, biar performance yg ditampilkan "
                     "mencerminkan mekanisme exit yg SEKARANG dipakai (Target-Lock + Sinyal "
                     "Jual Dini + Partial-Lock), bukan tercampur data dari mekanisme lama yg "
                     "sudah terbukti buruk & sudah diperbaiki. Riwayat lengkap tetap ada di "
                     "tabel 'Riwayat Semua Trade' di bawah (tidak difilter cutoff ini).")
            if cutoff_aktif:
                cutoff_tgl = st.date_input(
                    "Hitung performance sejak Tanggal Open >=", value=datetime(2026, 8, 31),
                    key="perf_cutoff_tgl")
                if "Tanggal Open" in closed_df.columns:
                    tgl_open_utk_cutoff = pd.to_datetime(closed_df["Tanggal Open"], errors="coerce")
                    n_sebelum_cutoff = int((tgl_open_utk_cutoff.notna() & (tgl_open_utk_cutoff.dt.date < cutoff_tgl)).sum())
                    closed_df = closed_df[tgl_open_utk_cutoff.notna() & (tgl_open_utk_cutoff.dt.date >= cutoff_tgl)].copy()
                    if n_sebelum_cutoff > 0:
                        st.caption(f"ℹ️ {n_sebelum_cutoff} trade dgn Tanggal Open sebelum "
                                   f"{cutoff_tgl.strftime('%d %b %Y')} dikecualikan dari ringkasan di bawah.")
            price_lookup = dict(zip(table["Kode"], table["Harga"])) if not table.empty else {}
            realized_total = closed_df["P&L (Rp)"].sum() if not closed_df.empty and "P&L (Rp)" in closed_df.columns else 0
            floating_total = 0
            floating_list = []
            if include_open and not open_df.empty:
                for _, row in open_df.iterrows():
                    saham = str(row.get("Saham", "")).strip().upper()
                    entry = float(row["Harga Beli"]) if pd.notna(row.get("Harga Beli")) else 0
                    lot = int(row["Lot"]) if pd.notna(row.get("Lot")) else 0
                    current = price_lookup.get(saham, 0)
                    if current > 0 and entry > 0 and lot > 0:
                        fl = (current - entry) * lot * 100
                        floating_total += fl
                        floating_list.append({"Saham": saham, "Entry": entry, "Current": current, "Lot": lot, "Floating (Rp)": fl})
            n_open, n_closed = len(open_df), len(closed_df)
            # Bug nyata dari laporan user: "Win Rate 2,1%" (1 WIN, 47 LOSS) bikin kaget -
            # ternyata dari 48 closed, cuma 28 yang BENAR SL (rugi -3% s.d -10%), 19 SISANYA
            # BREAKEVEN (SL berhasil ditrail ke breakeven, P&L cuma -0,4% = ongkos fee) - tapi
            # dihitung SAMA PERSIS spt LOSS penuh krn cuma dicek tanda P&L (Rp) < 0 tanpa
            # bedakan Status "BREAKEVEN" dari "LOSS (SL)". Akibatnya trailing-stop yang
            # BEKERJA BENAR (melindungi modal) malah bikin gambaran performa jauh lebih buruk
            # dari kenyataan. Fix: BREAKEVEN dipisah jadi kategori TERSENDIRI (bukan menang
            # ATAU kalah - modal kembali minus fee), Win Rate & Profit Factor dihitung dari
            # WIN vs LOSS ASLI saja (BREAKEVEN tidak masuk keduanya).
            status_str_perf = closed_df["Status"].astype(str) if "Status" in closed_df.columns else pd.Series([""] * len(closed_df))
            is_breakeven_perf = status_str_perf.str.contains("BREAKEVEN", case=False, na=False)
            breakeven_df = closed_df[is_breakeven_perf]
            winloss_df = closed_df[~is_breakeven_perf]
            n_breakeven = len(breakeven_df)
            n_win = int((winloss_df["P&L (Rp)"] > 0).sum()) if not winloss_df.empty and "P&L (Rp)" in winloss_df.columns else 0
            n_loss = int((winloss_df["P&L (Rp)"] < 0).sum()) if not winloss_df.empty and "P&L (Rp)" in winloss_df.columns else 0
            winrate = (n_win / (n_win + n_loss) * 100) if (n_win + n_loss) > 0 else 0
            gross_profit = winloss_df.loc[winloss_df["P&L (Rp)"] > 0, "P&L (Rp)"].sum() if n_win > 0 else 0
            gross_loss = abs(winloss_df.loc[winloss_df["P&L (Rp)"] < 0, "P&L (Rp)"].sum()) if n_loss > 0 else 0
            pf = gross_profit / gross_loss if gross_loss > 0 else float("inf")
            pf_str = "∞" if pf == float("inf") else f"{pf:.2f}"
            equity_now = modal_awal_bt + realized_total + (floating_total if include_open else 0)
            total_return = ((equity_now / modal_awal_bt) - 1) * 100
            st.markdown("### 📊 Ringkasan Performance Backtest")
            st.caption("Win Rate & Profit Factor dihitung dari WIN vs LOSS asli saja - BREAKEVEN "
                       "(SL berhasil ditrail, cuma rugi tipis krn fee) TIDAK dihitung sbg kalah.")
            if exclude_bug_hari_sama and n_bug_hari_sama > 0:
                st.caption(f"ℹ️ {n_bug_hari_sama} trade lama (jual di hari sama dgn beli - bug sudah "
                           f"diperbaiki 19 Agu 2026) dikecualikan dari ringkasan di bawah ini.")
            c1, c2, c3, c4, c5, c6 = st.columns(6)
            c1.metric("Total Posisi", n_open + n_closed); c2.metric("OPEN", n_open); c3.metric("CLOSED", n_closed)
            c4.metric("WIN", n_win); c5.metric("LOSS", n_loss); c6.metric("BREAKEVEN", n_breakeven)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Win Rate", f"{winrate:.1f}%"); m2.metric("Profit Factor", pf_str); m3.metric("Realized P/L", f"Rp{realized_total:,.0f}"); m4.metric("Floating P/L", f"Rp{floating_total:,.0f}")
            st.divider()
            st.markdown("### 📈 Kurva Ekuitas Backtest")
            tgl_col = next((c for c in ["Tanggal Close", "TanggalClose", "Tgl Close"] if c in closed_df.columns), None)
            # Titik START harus di tanggal transaksi PERTAMA sungguhan ("Tanggal Open"
            # paling awal di seluruh posisi), BUKAN "30 hari lalu dari sekarang" yg
            # di-hardcode - kalau ada trade yg closed-nya > 30 hari lalu, START palsu itu
            # akan terurut SESUDAH trade lama itu (bukan sebelumnya), equity curve & Max
            # Drawdown jadi salah baca. Fallback ke 30 hari cuma kalau kolom "Tanggal Open"
            # tidak ada/semua NaT (data korup).
            tgl_open_all = pd.to_datetime(positions_perf.get("Tanggal Open"), errors="coerce") if "Tanggal Open" in positions_perf.columns else None
            tgl_start = tgl_open_all.min() if tgl_open_all is not None and tgl_open_all.notna().any() else (datetime.now() - pd.Timedelta(days=30))
            eq_points = [{"Tanggal": tgl_start, "Equity": modal_awal_bt, "Label": "START"}]
            if not closed_df.empty and tgl_col:
                closed_df[tgl_col] = pd.to_datetime(closed_df[tgl_col], errors="coerce")
                closed_sorted = closed_df.sort_values(tgl_col).copy()
                closed_sorted["Cum_PnL"] = closed_sorted["P&L (Rp)"].cumsum()
                for _, row in closed_sorted.iterrows():
                    eq_points.append({"Tanggal": row[tgl_col], "Equity": modal_awal_bt + row["Cum_PnL"], "Label": f"{row.get('Saham','')} ({row['P&L (Rp)']:+.0f})"})
            if include_open and floating_total != 0:
                eq_points.append({"Tanggal": datetime.now(), "Equity": modal_awal_bt + realized_total + floating_total, "Label": f"FLOATING ({floating_total:+.0f})"})
            eq_df_perf = pd.DataFrame(eq_points).sort_values("Tanggal")
            if len(eq_df_perf) > 1:
                eq_df_perf["Peak"] = eq_df_perf["Equity"].cummax()
                eq_df_perf["Drawdown %"] = (eq_df_perf["Equity"] - eq_df_perf["Peak"]) / eq_df_perf["Peak"] * 100
                max_dd = eq_df_perf["Drawdown %"].min()
                fig = go.Figure()
                fig.add_trace(go.Scatter(x=eq_df_perf["Tanggal"], y=eq_df_perf["Equity"], mode="lines+markers", name="Equity", line=dict(color="#4ade80", width=2.5), fill="tozeroy", fillcolor="rgba(74,222,128,0.10)", hovertemplate="%{y:,.0f}<br>%{text}", text=eq_df_perf["Label"]))
                fig.add_hline(y=modal_awal_bt, line_dash="dash", line_color="#6b7280", annotation_text="Modal Awal")
                fig.update_layout(height=400, template="plotly_dark", margin=dict(l=10, r=10, t=30, b=10), yaxis_title="Equity (Rp)", showlegend=False, hovermode="x unified")
                st.plotly_chart(fig, use_container_width=True)
                r1, r2, r3, r4 = st.columns(4)
                r1.metric("Modal Awal (BT)", f"Rp{modal_awal_bt:,.0f}"); r2.metric("Equity Sekarang", f"Rp{eq_df_perf['Equity'].iloc[-1]:,.0f}", f"{total_return:+.2f}%"); r3.metric("Max Drawdown", f"{max_dd:.2f}%"); r4.metric("Peak Equity", f"Rp{eq_df_perf['Peak'].max():,.0f}")
            if floating_list:
                st.divider()
                st.markdown("**📉 Posisi OPEN & Floating P/L**")
                fl_df = pd.DataFrame(floating_list)
                fl_df["Floating (Rp)"] = fl_df["Floating (Rp)"].map(lambda x: f"Rp{x:,.0f}")
                st.dataframe(fl_df, use_container_width=True, hide_index=True)
            # ------------------------------------------------------------------------------------------------
            # PAPAN SKOR SISTEM (2026-11-17, user: "penyempurnaan sampai sistem bisa bermanfaat utk keuntungan"):
            # bukti LIVE per sistem dari jurnal, dipecah menurut kondisi IHSG saat entry, dgn tanda jujur bila sampel kecil.
            # Logika di scorecard.py (teruji). Memakai filter cutoff/bug hari-sama yang sama dgn ringkasan di atas.
            # ------------------------------------------------------------------------------------------------
            st.divider()
            st.markdown("### 🧮 Papan Skor Sistem (bukti LIVE dari jurnal)")
            try:
                _ihsg_sc = fetch_ihsg_history(period="1y")
                _kolom_tipe = positions_perf["Tipe"].astype(str).str.upper().str.strip() if "Tipe" in positions_perf.columns else pd.Series("SWING", index=positions_perf.index)

                def _filter_papan(d, hari_sama=False):
                    d = d.copy()
                    if "Tanggal Open" not in d.columns:
                        return d
                    to = pd.to_datetime(d["Tanggal Open"], errors="coerce")
                    if hari_sama and exclude_bug_hari_sama and "Tanggal Close" in d.columns:
                        tc = pd.to_datetime(d["Tanggal Close"], errors="coerce")
                        d = d[~(to.notna() & tc.notna() & (to.dt.date == tc.dt.date))]
                        to = pd.to_datetime(d["Tanggal Open"], errors="coerce")
                    if cutoff_aktif:
                        d = d[to.notna() & (to.dt.date >= cutoff_tgl)]
                    return d

                _sistem = {"Kandidat Swing (SWING)": _filter_papan(positions_perf[_kolom_tipe == "SWING"], hari_sama=True),
                           "Kandidat Mode Pemulihan (SWING-PEMULIHAN)": _filter_papan(positions_perf[_kolom_tipe == TIPE_SWING_PEMULIHAN], hari_sama=True)}
                try:
                    _sistem["Screener Sederhana"] = _filter_papan(simple_journal.load_positions()) if simple_journal.is_configured() else pd.DataFrame()
                except Exception:
                    _sistem["Screener Sederhana"] = pd.DataFrame()
                _ps = papan_skor(_sistem, _ihsg_sc["Close"] if not _ihsg_sc.empty else pd.Series(dtype=float))
                _ps_tampil = pd.DataFrame({
                    "Sistem": _ps["Sistem"], "Regime saat Entry": _ps["Regime Entry"], "N Tutup": _ps["N"].fillna(0).astype(int),
                    "Win Rate (CI 95%)": [("-" if pd.isna(w) else f"{w:.0f}% ({lo:.0f}-{hi:.0f}%)") for w, lo, hi in zip(_ps["Win Rate %"], _ps["WR CI Bawah %"], _ps["WR CI Atas %"])],
                    "Profit Factor": [("-" if pd.isna(p) else ("∞" if p == float("inf") else f"{p:.2f}")) for p in _ps["Profit Factor"]],
                    "Rata2 %": _ps["Rata2 %"], "Median %": _ps["Median %"], "Terburuk %": _ps["Terburuk %"],
                    "Total P&L (Rp)": _ps["Total P&L (Rp)"], "Status Data": _ps["Status Data"]})
                st.dataframe(_ps_tampil, use_container_width=True, hide_index=True)
                st.download_button("⬇️ Download Excel (Papan Skor)", to_excel_bytes(_ps_tampil, "Papan Skor"),
                                   file_name=f"papan_skor_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME, key="dl_papan_skor_xlsx")
                st.caption("Hanya posisi yang SUDAH ditutup, sesuai filter cutoff/bug hari-sama di atas. **Regime saat entry** = kondisi IHSG "
                           "hari bursa SEBELUM entry: BULLISH (>MA50), PEMULIHAN (<=MA50 tapi rebound >=8% dari dasar 20 hari), BEARISH. "
                           "**CI 95%** = rentang kemungkinan win rate sebenarnya - dgn 10 trade lebarnya ~30-83%, jadi 'Belum cukup' (<30 "
                           "trade/kelompok) berarti JANGAN disimpulkan apa-apa dulu. Pembanding backtest (bukan janji): Kandidat dgn exit "
                           "sekarang WR ~60% & PF ~2,05 (614 sinyal/3 th; bullish 2,27, bearish 1,50); Screener Sederhana PF 18,3 (3 th) "
                           "tetapi ~6,8 di 10 th. Hasil live biasanya lebih rendah dari backtest (eksekusi, slippage).")
            except Exception as e:
                st.caption(f"⚠️ Papan Skor tidak dapat dihitung: {e}")

            if show_all_trades:
                st.divider()
                st.markdown("**🏅 Riwayat Semua Trade**")
                # User (2026-09-12, sambil analisa CSV export sendiri): "sebaiknya ada juga
                # tanggal beli dan mungkin kondisi IHSG saat itu" - dulu tabel ini SENGAJA
                # tidak menampilkan "Tanggal Open"/"Hari" walau kolomnya ADA di sheet POSISI
                # (lihat gsheet_journal.py > HEADERS), jadi kalau di-download lewat toolbar
                # bawaan st.dataframe (nama file "<timestamp>_export.csv"), user tidak bisa
                # tahu KAPAN posisi dibuka atau kondisi IHSG-nya - butuh export ulang manual
                # tiap mau analisa. Ditambah di sini, plus kolom baru "IHSG saat Entry" (Close
                # & regime Bullish/Bearish thd MA50 di TANGGAL OPEN - definisi regime SAMA
                # persis dgn screener.py::market_regime() yg dipakai filter live) supaya
                # analisa "apakah floating loss besar krn dibeli pas IHSG lagi jelek" bisa
                # langsung dari 1 file, tidak perlu tanya balik/export ulang.
                ihsg_ctx_df = fetch_ihsg_history(period="1y")
                positions_disp = positions_perf.copy()
                if not ihsg_ctx_df.empty and "Tanggal Open" in positions_disp.columns:
                    ihsg_ctx = ihsg_ctx_df[["Close"]].copy()
                    ihsg_ctx["MA50"] = ihsg_ctx["Close"].rolling(50).mean()
                    ihsg_ctx.index = pd.to_datetime(ihsg_ctx.index)
                    if ihsg_ctx.index.tz is not None:
                        ihsg_ctx.index = ihsg_ctx.index.tz_localize(None)
                    ihsg_ctx = ihsg_ctx.sort_index()

                    def _ihsg_saat_entry(tgl):
                        if pd.isna(tgl):
                            return "-"
                        try:
                            ts = pd.Timestamp(tgl).normalize()
                            row = ihsg_ctx.asof(ts)
                            if row is None or pd.isna(row.get("Close")):
                                return "-"
                            close_v = float(row["Close"])
                            ma_v = row.get("MA50")
                            if pd.isna(ma_v):
                                return f"{close_v:,.0f}"
                            regime_v = "🟢 Bullish" if close_v > ma_v else "🔴 Bearish"
                            return f"{close_v:,.0f} ({regime_v})"
                        except Exception:
                            return "-"

                    positions_disp["IHSG saat Entry"] = pd.to_datetime(
                        positions_disp["Tanggal Open"], errors="coerce"
                    ).map(_ihsg_saat_entry)
                display_cols = ["Saham", "Tipe", "Tanggal Open", "IHSG saat Entry", "Tanggal Close", "Hari",
                                 "Harga Beli", "Harga Jual", "Lot", "P&L (Rp)", "P&L (%)", "Status"]
                display_cols = [c for c in display_cols if c in positions_disp.columns]
                st.dataframe(positions_disp[display_cols], use_container_width=True, hide_index=True, height=350)
                st.download_button("⬇️ Download Excel (Riwayat Semua Trade)", to_excel_bytes(positions_disp[display_cols], "Riwayat Trade"),
                                   file_name=f"riwayat_trade_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME,
                                   key="dl_riwayat_trade_xlsx",
                                   help="Excel asli: tanggal bisa disortir/difilter, angka tidak berupa teks. Ikon unduh kecil di pojok "
                                        "tabel (bawaan Streamlit) selalu CSV - pakai tombol ini utk Excel.")
                st.caption("💡 \"IHSG saat Entry\" = Close IHSG & regime (Bullish/Bearish thd MA50) di "
                           "**tanggal posisi dibuka** - definisi regime sama dgn filter live di tab "
                           "Kandidat, jadi kalau banyak entry dgn regime 🔴 Bearish, itu berarti filter "
                           "regime saat itu belum/tidak aktif atau kondisinya baru berbalik.")

# ============================================================================
# TAB 8: JURNAL REAL (100% dari app.py asli)
# ============================================================================
with t_real:
    st.caption("Catatan transaksi UANG BENERAN Bro - terpisah total dari Jurnal Backtest (simulasi).")
    if not gj.is_configured():
        st.warning("Jurnal Real butuh koneksi Google Sheets. Isi `gcp_service_account` dan `GOOGLE_SHEET_ID` di Settings > Secrets.")
    else:
        # SINYAL JUAL (posisi REAL - lihat catatan lengkap di real_journal.py::
        # preview_sinyal_jual_dini()) - user: "berarti sinyal jual kapan. bagaimana saya
        # menghubungkan antara yang saya beli dengan sistem ini. apakah akan memanfaatkan
        # riwayat trade atau seperti apa." Jawaban: YA, lewat Jurnal Real (trade yang
        # Bro CATAT SENDIRI di sini) - BUKAN sheet POSISI (jurnal backtest otomatis, yang
        # tidak mencerminkan pembelian riil). READ-ONLY - tidak ada tombol tutup otomatis,
        # ini uang beneran, keputusan jual tetap manual lewat sub-tab "Tutup Posisi".
        try:
            trades_sj = rj.load_trades()
            harga_live_lookup_rj = dict(zip(table["Kode"], table["Harga"])) if not table.empty else {}
            sinyal_jual_rj = rj.preview_sinyal_jual_dini(trades_sj, price_data, harga_live_lookup_rj)
        except Exception as e:
            sinyal_jual_rj = pd.DataFrame()
            st.error(f"❌ Gagal memuat Sinyal Jual: {e}")
        else:
            st.markdown("""<div style="background:#7f1d1d;border-radius:8px;padding:10px 14px;margin-bottom:10px;border:1px solid #dc2626;">
<div style="font-size:16px;font-weight:800;color:#fff;letter-spacing:0.3px;">🔴 SINYAL JUAL - Posisi Sudah Profit, Mulai Turun</div>
<div style="font-size:12px;color:#fecaca;margin-top:3px;">Dari trade yang Bro CATAT SENDIRI di bawah (bukan jurnal backtest otomatis) - harga sudah turun cukup jauh dari puncaknya sejak entry, TAPI masih untung. Berpotensi lanjut turun - segera evaluasi & tutup manual kalau perlu di sub-tab "Tutup Posisi".</div>
</div>""", unsafe_allow_html=True)
            if sinyal_jual_rj.empty:
                st.info("Tidak ada posisi OPEN yang memenuhi kriteria Sinyal Jual Dini saat ini "
                        "(turun >=10% dari puncak SEJAK entry, ATAU sudah untung >=0,5x risiko "
                        "awal - dua kriteria supaya untung kecil yg belum sempat jauh dari "
                        "puncak juga tetap dapat peringatan, bukan cuma untung besar).")
            else:
                tampil_jual_rj = sinyal_jual_rj.copy()
                for col in ["Entry (Rp)", "Harga Sekarang", "Puncak Sejak Entry"]:
                    tampil_jual_rj[col] = tampil_jual_rj[col].map(lambda x: f"Rp{x:,.0f}")
                for col in ["Turun dari Puncak (%)", "P&L Saat Ini (%)"]:
                    tampil_jual_rj[col] = tampil_jual_rj[col].map(lambda x: f"{x:+.2f}%")
                st.dataframe(tampil_jual_rj, use_container_width=True, hide_index=True, key="df_sinyal_jual_real")
        st.divider()

        sub1, sub2, sub3, sub4, sub5 = st.tabs(["➕ Catat Trade", "🔓 Tutup Posisi", "Performance Real", "⚙️ Sekuritas", "✏️ Edit/Hapus"])
        with sub1:
            st.markdown("**Catat posisi baru (OPEN)**")
            brokers_df = rj.load_brokers()
            broker_options = brokers_df["Sekuritas"].tolist() if not brokers_df.empty else ["Lainnya"]
            auto_data = st.session_state.get('auto_fill_trade', None)
            if auto_data:
                st.success(f"🎯 Auto-fill aktif: **{auto_data['kode']}** ({auto_data['rekomendasi']})")
                with st.expander("📋 Detail Auto-fill", expanded=True):
                    st.write(f"**Entry:** Rp{auto_data['entry']:,.0f} | **SL:** Rp{auto_data['stop_loss']:,.0f} | **Target:** Rp{auto_data['target']:,.0f} | **RR:** {auto_data['rr']}x | **Setup:** {auto_data['setup']} | **Lot:** {auto_data['lot']}")
                if st.button("🗑️ Batal Auto-fill", key="btn_cancel_autofill"):
                    del st.session_state['auto_fill_trade']
                    for k in ["saham_rj", "setup_rj", "lot_rj", "entry_rj", "sl_rj", "target_rj", "catatan_rj"]:
                        if k in st.session_state: del st.session_state[k]
                    st.rerun()
                st.divider()
            if auto_data:
                st.session_state["saham_rj"] = str(auto_data.get('kode', ''))
                st.session_state["setup_rj"] = auto_data.get('setup', rj.SETUP_OPTIONS[0]) if auto_data.get('setup', rj.SETUP_OPTIONS[0]) in rj.SETUP_OPTIONS else rj.SETUP_OPTIONS[0]
                st.session_state["lot_rj"] = int(auto_data.get('lot', 10))
                st.session_state["entry_rj"] = float(auto_data.get('entry', 0))
                st.session_state["sl_rj"] = float(auto_data.get('stop_loss', 0))
                st.session_state["target_rj"] = float(auto_data.get('target', 0))
                st.session_state["catatan_rj"] = f"Auto-fill dari Kandidat Terbaik - {auto_data.get('rekomendasi', '')}"
                del st.session_state['auto_fill_trade']
            fc1, fc2, fc3 = st.columns(3)
            with fc1: tgl_entry = st.date_input("Tanggal Entry", value=datetime.now(), key="tgl_entry_rj")
            with fc2: sekuritas_in = st.selectbox("Sekuritas", options=broker_options, key="sekuritas_rj")
            with fc3: saham_in = st.text_input("Kode Saham", key="saham_rj").upper()
            fc4, fc5 = st.columns(2)
            with fc4: setup_in = st.selectbox("Setup", options=rj.SETUP_OPTIONS, key="setup_rj")
            with fc5: lot_in2 = st.number_input("Lot", min_value=1, step=1, key="lot_rj")
            fc6, fc7, fc8 = st.columns(3)
            with fc6: entry_in2 = st.number_input("Entry (Rp)", min_value=0.0, step=1.0, key="entry_rj")
            with fc7: sl_in2 = st.number_input("Stop Loss (Rp)", min_value=0.0, step=1.0, key="sl_rj")
            with fc8: target_in2 = st.number_input("Target (Rp)", min_value=0.0, step=1.0, key="target_rj")
            catatan_in = st.text_area("Catatan", height=70, key="catatan_rj")
            # Preview risiko SEBELUM disimpan - risiko trade baru ini digabung dengan semua posisi
            # OPEN yang sudah ada, supaya user tahu total eksposur sebelum klik simpan (bukan cuma
            # tahu belakangan lewat tab Equity > Risk Portofolio).
            if entry_in2 > 0 and sl_in2 > 0 and sl_in2 < entry_in2 and lot_in2 > 0:
                risiko_trade_baru = (entry_in2 - sl_in2) * lot_in2 * 100
                existing_summary = rj.portfolio_risk_summary(rj.load_trades(), None)
                total_risiko_estimasi = existing_summary["total_risk_rp"] + risiko_trade_baru
                st.caption(f"💡 Risiko trade ini: Rp{risiko_trade_baru:,.0f} · Ditambah posisi OPEN lain yang "
                           f"sudah ada: total estimasi Rp{total_risiko_estimasi:,.0f} - cek tab **Equity > "
                           "Risk Portofolio** untuk lihat % dari modal Bro setelah trade ini disimpan.")
            if st.button("💾 Simpan Trade (OPEN)", type="primary", key="btn_open_rj"):
                if not saham_in or entry_in2 <= 0: st.error("Kode saham dan Entry wajib diisi.")
                else:
                    no = rj.open_trade(tgl_entry.strftime("%Y-%m-%d"), sekuritas_in, saham_in, setup_in, entry_in2, sl_in2, target_in2, lot_in2, catatan_in)
                    st.success(f"Trade #{no} ({saham_in}) berhasil dicatat.")
                    for k in ["saham_rj", "setup_rj", "lot_rj", "entry_rj", "sl_rj", "target_rj", "catatan_rj"]:
                        if k in st.session_state: del st.session_state[k]
                    st.rerun()
        with sub2:
            trades_now = rj.load_trades()
            open_trades = trades_now[trades_now["Status"] == "OPEN"] if not trades_now.empty else pd.DataFrame()
            if open_trades.empty: st.info("Tidak ada posisi OPEN saat ini.")
            else:
                st.markdown("**Posisi yang masih terbuka**")
                st.dataframe(open_trades[["No", "Tanggal Entry", "Sekuritas", "Saham", "Setup", "Entry (Rp)", "Stop Loss (Rp)", "Target (Rp)", "Lot"]], use_container_width=True, hide_index=True)
                # Identitas pilihan dropdown pakai INDEX BARIS (bukan "No") - "No" bisa
                # kembar (data lama sblm fix penomoran, lihat real_journal.py > close_trade_at_row())
                # dan kalau dipakai sbg value selectbox, Streamlit tidak bisa membedakan 2
                # pilihan dgn value sama - salah satunya jadi "hilang" dari dropdown. Bug
                # nyata dari laporan user: BWPT tidak muncul krn "No"-nya kembar dgn DOOH.
                pilih_row = st.selectbox("Pilih trade yang mau ditutup", options=open_trades.index.tolist(),
                                          format_func=lambda idx: f"#{open_trades.loc[idx,'No']} - {open_trades.loc[idx,'Saham']}",
                                          key="pilih_no_rj")
                cc1, cc2 = st.columns(2)
                with cc1: tgl_exit_in = cc1.date_input("Tanggal Exit", value=datetime.now(), key="tgl_exit_rj")
                with cc2: exit_price_in = cc2.number_input("Harga Exit (Rp)", min_value=0.0, step=1.0, key="exit_price_rj")
                if st.button("🔓 Tutup Posisi Ini", type="primary", key="btn_close_rj"):
                    if exit_price_in <= 0: st.error("Harga Exit wajib diisi.")
                    else:
                        ok, msg = rj.close_trade_at_row(pilih_row, tgl_exit_in.strftime("%Y-%m-%d"), exit_price_in)
                        if ok: st.success(msg); st.rerun()
                        else: st.error(msg)
        # --- Sub 3: Performance Real ---
        with sub3:
            trades_all = rj.load_trades()
            stats_rj = rj.compute_stats(trades_all)
            if stats_rj["total"] == 0:
                st.info("Belum ada trade tercatat. Mulai dari tab 'Catat Trade'.")
            else:
                r1, r2, r3 = st.columns(3)
                r1.metric("Win Rate", f"{stats_rj['winrate']:.1f}%")
                pf_display = "∞" if stats_rj["profit_factor"] == float("inf") else f"{stats_rj['profit_factor']:.2f}"
                r2.metric("Profit Factor", pf_display)
                r3.metric("Total Trade", f"{stats_rj['total']} ({stats_rj['win']}W · {stats_rj['loss']}L · {stats_rj['open']} OPEN)")
                r4, r5 = st.columns(2)
                r4.metric("Total Transaction Value", f"Rp{stats_rj['total_transaction_value']:,.0f}")
                r5.metric("Net P/L", f"Rp{stats_rj['net_pl']:,.0f}")
                
                st.divider()
                pb1, pb2 = st.columns(2)
                with pb1:
                    st.markdown("**Performance per Sekuritas**")
                    st.dataframe(rj.performance_by_broker(trades_all), use_container_width=True, hide_index=True)
                with pb2:
                    st.markdown("**Performance per Setup**")
                    st.dataframe(rj.performance_by_setup(trades_all), use_container_width=True, hide_index=True)
                
                st.divider()
                
                # =========================================================================
                # GRAFIK 1: Portofolio vs IHSG (Trade-Based)
                # =========================================================================
                try:
                    closed = trades_all[~trades_all["Status"].isin(["OPEN"])].copy()
                    
                    def find_col(candidates, df_cols):
                        for c in candidates:
                            matches = [col for col in df_cols if c.lower() in col.lower()]
                            if matches:
                                return matches[0]
                        return None
                    
                    pl_col = find_col(["net p/l", "p/l", "profit", "pnl"], closed.columns)
                    entry_col = find_col(["entry (rp)", "entry(rp)", "harga beli", "harga_beli"], closed.columns)
                    lot_col = find_col(["lot"], closed.columns)
                    tgl_exit_col = find_col(["tanggal exit", "tgl exit"], closed.columns)
                    
                    if not all([pl_col, entry_col, lot_col, tgl_exit_col]):
                        missing = [n for n, v in zip(["P/L","Entry","Lot","Tgl Exit"], [pl_col, entry_col, lot_col, tgl_exit_col]) if not v]
                        st.caption(f"⚠️ Kolom tidak ditemukan: {missing} — grafik dilewati.")
                    elif closed.empty:
                        st.caption("ℹ️ Belum ada trade tertutup — grafik muncul setelah ada transaksi dengan status PROFIT/LOSS.")
                    else:
                        st.markdown("### 📊 Grafik Portofolio vs IHSG (Trade-Based)")
                        closed[tgl_exit_col] = pd.to_datetime(closed[tgl_exit_col])
                        closed = closed.sort_values(tgl_exit_col)
                        closed["Cum_PnL"] = closed[pl_col].cumsum()
                        first_entry = float(closed.iloc[0][entry_col])
                        first_lot = float(closed.iloc[0][lot_col])
                        modal = first_entry * first_lot * 100
                        if modal <= 0:
                            modal = 1_000_000
                        closed["Port_Return_%"] = ((modal + closed["Cum_PnL"]) / modal - 1) * 100
                        
                        fd = closed[tgl_exit_col].min()
                        ld = closed[tgl_exit_col].max()
                        ihsg_cmp = ihsg_hist.copy()
                        if ihsg_cmp.index.tz is not None:
                            ihsg_cmp.index = ihsg_cmp.index.tz_localize(None)
                        ihsg_range = ihsg_cmp[(ihsg_cmp.index >= fd) & (ihsg_cmp.index <= ld)]
                        
                        if ihsg_range.empty or len(ihsg_range) < 2:
                            st.info(f"ℹ️ Data IHSG tidak tersedia untuk periode {fd.date()} s/d {ld.date()} — grafik dilewati.")
                        else:
                            ihsg_base = float(ihsg_range["Close"].iloc[0])
                            ihsg_range["IHSG_Return_%"] = ((ihsg_range["Close"] / ihsg_base) - 1) * 100
                            fig_cmp = go.Figure()
                            fig_cmp.add_trace(go.Scatter(
                                x=closed[tgl_exit_col],
                                y=closed["Port_Return_%"],
                                mode="lines+markers",
                                name="🟦 Portofolio Jurnal Real",
                                line=dict(color="#38bdf8", width=2.5),
                                fill="tozeroy",
                                fillcolor="rgba(56,189,248,0.10)",
                            ))
                            fig_cmp.add_trace(go.Scatter(
                                x=ihsg_range.index,
                                y=ihsg_range["IHSG_Return_%"],
                                mode="lines",
                                name="🟨 IHSG (Benchmark)",
                                line=dict(color="#fbbf24", width=2.5, dash="dash"),
                            ))
                            fig_cmp.update_layout(
                                height=380,
                                template="plotly_dark",
                                title="📊 Strategy Return (Trade-Based) vs IHSG",
                                yaxis_title="Return Kumulatif (%)",
                                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                                margin=dict(l=10, r=10, t=60, b=10),
                                hovermode="x unified",
                            )
                            st.plotly_chart(fig_cmp, use_container_width=True)
                            
                            lp = closed["Port_Return_%"].iloc[-1]
                            li = ihsg_range["IHSG_Return_%"].iloc[-1]
                            delta = lp - li
                            if delta > 0:
                                st.success(f"🚀 Portofolio mengungguli IHSG sebesar **{delta:+.2f}%** (Portofolio: {lp:+.2f}% vs IHSG: {li:+.2f}%)")
                            else:
                                st.warning(f"📉 Portofolio di bawah IHSG sebesar **{delta:+.2f}%** (Portofolio: {lp:+.2f}% vs IHSG: {li:+.2f}%)")
                except Exception as e:
                    st.error(f"❌ Error grafik perbandingan: {e}")
                    import traceback
                    st.code(traceback.format_exc())
                
                st.divider()
                # Chart "Equity Curve Riil vs IHSG" versi lengkap (starting/latest equity,
                # max drawdown, dst.) SUDAH ADA di tab 💰 Equity > Ringkasan - sumber datanya
                # sama-sama eq.load_equity()/total_equity_over_time(), jadi dulu chart itu
                # ada 2x di 2 tab (temuan audit 2026-09-12). Di sini cukup pointer saja,
                # supaya tidak ada 2 tempat menampilkan grafik yang identik.
                st.caption("💼 **Equity Curve Riil vs IHSG** (starting/latest equity, max drawdown) "
                           "ada di tab **💰 Equity > Ringkasan** - tidak diulang di sini supaya tidak "
                           "ada 2 chart identik dari sumber data yang sama.")

                st.divider()
                st.markdown("**Riwayat Semua Trade**")
                st.dataframe(trades_all, use_container_width=True, hide_index=True, height=350)
                st.download_button(
                    "⬇️ Download Excel", to_excel_bytes(trades_all),
                    file_name=f"jurnal_real_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME,
                    key="dl_jurnal_real",
                )
        # --- Sub 4: Sekuritas ---
        with sub4:
            st.markdown("**Daftar Sekuritas & Biaya Transaksi**")
            brokers_now = rj.load_brokers()
            st.dataframe(brokers_now, use_container_width=True, hide_index=True)
            st.markdown("**Tambah / Update Sekuritas**")
            bc1, bc2, bc3 = st.columns(3)
            with bc1: nama_broker_in = bc1.text_input("Nama Sekuritas", key="nama_broker_rj")
            with bc2: biaya_beli_in2 = bc2.number_input("Biaya Beli (%)", min_value=0.0, value=0.15, step=0.01, key="bb_broker")
            with bc3: biaya_jual_in2 = bc3.number_input("Biaya Jual (%)", min_value=0.0, value=0.25, step=0.01, key="bj_broker")
            if st.button("💾 Simpan Sekuritas", key="btn_save_broker"):
                if not nama_broker_in: st.error("Nama sekuritas wajib diisi.")
                else:
                    rj.add_broker(nama_broker_in, biaya_beli_in2, biaya_jual_in2)
                    st.success(f"Sekuritas '{nama_broker_in}' disimpan.")
        with sub5:
            st.caption("Salah input harga/lot/sekuritas? Pilih nomor trade di bawah, koreksi, lalu simpan.")
            trades_edit = rj.load_trades()
            if trades_edit.empty: st.info("Belum ada trade untuk diedit.")
            else:
                broker_options_edit = rj.load_brokers()["Sekuritas"].tolist()

                # Bug nyata dari laporan user: "saya sudah pilih dooh tapi tidak update kolom
                # untuk hapus/edit" - field2 di bawah (Tanggal Entry, Lot, Entry, dst.) dulu
                # pakai `value=row_edit[...]` pada widget BERKUNCI (key="e_tgl" dkk.) - sesuai
                # pola bug yang SAMA PERSIS dgn Kalkulator (README > "Fix: pilih saham di
                # Kalkulator..."): `value=` cuma berlaku di render PERTAMA widget itu, ganti
                # pilihan dropdown sesudahnya TIDAK mengupdate isi field, cuma dropdown-nya
                # sendiri yang berubah. Fix: `on_change` di selectbox nulis LANGSUNG ke
                # session_state semua field terkait SEBELUM widget2 itu dibuat, `value=`/
                # `index=` dihapus dari semuanya - konsisten dgn pola yg sudah dipakai di
                # Kalkulator.
                def _parse_tanggal_edit(s):
                    """Parse string tanggal tersimpan ("2026-07-30" dkk.) jadi objek date utk
                    st.date_input - fallback ke hari ini kalau kosong/formatnya rusak (drpd
                    crash)."""
                    s = str(s or "").strip()
                    if not s:
                        return datetime.now().date()
                    try:
                        return datetime.strptime(s[:10], "%Y-%m-%d").date()
                    except Exception:
                        return datetime.now().date()

                def _isi_form_edit():
                    idx = st.session_state.get("pilih_edit_no_rj")
                    if idx is None or idx not in trades_edit.index:
                        return
                    row = trades_edit.loc[idx]
                    st.session_state["e_tgl_entry_date"] = _parse_tanggal_edit(row["Tanggal Entry"])
                    st.session_state["e_sek"] = (row["Sekuritas"] if row["Sekuritas"] in broker_options_edit
                                                  else (broker_options_edit[0] if broker_options_edit else ""))
                    st.session_state["e_saham"] = str(row["Saham"])
                    st.session_state["e_setup"] = row["Setup"] if row["Setup"] in rj.SETUP_OPTIONS else rj.SETUP_OPTIONS[0]
                    st.session_state["e_lot"] = float(row["Lot"] or 1)
                    st.session_state["e_entry"] = float(row["Entry (Rp)"] or 0)
                    st.session_state["e_sl"] = float(row["Stop Loss (Rp)"] or 0)
                    st.session_state["e_target"] = float(row["Target (Rp)"] or 0)
                    st.session_state["e_catatan"] = str(row["Catatan"] or "")
                    sudah_closed = bool(str(row["Tanggal Exit"] or "").strip())
                    st.session_state["e_sudah_closed"] = sudah_closed
                    st.session_state["e_tgl_exit_date"] = _parse_tanggal_edit(row["Tanggal Exit"]) if sudah_closed else datetime.now().date()
                    st.session_state["e_exit_price"] = float(row["Exit (Rp)"] or 0)

                # Identitas dropdown pakai INDEX BARIS, bukan "No" - lihat komentar di tab
                # "Tutup Posisi" (app.py) / close_trade_at_row() (real_journal.py) soal kenapa:
                # "No" bisa kembar (data lama), bikin salah satu baris "hilang" dari dropdown.
                pilih_edit_row = st.selectbox("Pilih trade", options=trades_edit.index.tolist(),
                                               format_func=lambda idx: f"#{trades_edit.loc[idx,'No']} - {trades_edit.loc[idx,'Saham']}",
                                               key="pilih_edit_no_rj", on_change=_isi_form_edit)
                if "e_tgl_entry_date" not in st.session_state:
                    _isi_form_edit()  # render PERTAMA (belum pernah ganti dropdown) - isi manual sekali
                row_edit = trades_edit.loc[pilih_edit_row]
                ec1, ec2, ec3 = st.columns(3)
                # Tanggal Entry & Exit dulu text_input polos ("harus diketik" - laporan user) -
                # sekarang date_input (kalender klik) spt di tab Tutup Posisi, KONSISTEN.
                # Tanggal Entry aman langsung date_input (selalu ada, tidak pernah kosong).
                with ec1: e_tgl_entry_date = ec1.date_input("Tanggal Entry", key="e_tgl_entry_date")
                with ec2: e_sekuritas = ec2.selectbox("Sekuritas", options=broker_options_edit, key="e_sek")
                with ec3: e_saham = ec3.text_input("Kode Saham", key="e_saham").upper()
                e_tgl_entry = e_tgl_entry_date.strftime("%Y-%m-%d")
                ec4, ec5 = st.columns(2)
                with ec4: e_setup = ec4.selectbox("Setup", options=rj.SETUP_OPTIONS, key="e_setup")
                with ec5: e_lot = ec5.number_input("Lot", min_value=1.0, step=1.0, key="e_lot")
                ec6, ec7, ec8 = st.columns(3)
                with ec6: e_entry = ec6.number_input("Entry (Rp)", min_value=0.0, step=1.0, key="e_entry")
                with ec7: e_sl = ec7.number_input("Stop Loss (Rp)", min_value=0.0, step=1.0, key="e_sl")
                with ec8: e_target = ec8.number_input("Target (Rp)", min_value=0.0, step=1.0, key="e_target")
                e_catatan = st.text_area("Catatan", height=70, key="e_catatan")
                # Tanggal Exit BEDA dari Entry - bisa KOSONG kalau posisi masih OPEN, dan
                # st.date_input tidak punya konsep "kosong". Diselesaikan lewat checkbox: kalau
                # dicentang baru muncul date_input (klik kalender), kalau tidak dianggap OPEN
                # (Tanggal Exit dikirim "" ke edit_trade_at_row(), SAMA spt sebelumnya).
                e_sudah_closed = st.checkbox("Posisi ini sudah CLOSED (ada Tanggal & Harga Exit)", key="e_sudah_closed")
                ec9, ec10 = st.columns(2)
                with ec9:
                    if e_sudah_closed:
                        e_tgl_exit_date = ec9.date_input("Tanggal Exit", key="e_tgl_exit_date")
                        e_tgl_exit = e_tgl_exit_date.strftime("%Y-%m-%d")
                    else:
                        ec9.caption("Posisi OPEN - tidak ada Tanggal Exit.")
                        e_tgl_exit = ""
                with ec10: e_exit_price = ec10.number_input("Harga Exit (Rp)", min_value=0.0, step=1.0, key="e_exit_price", disabled=not e_sudah_closed)
                bcol1, bcol2 = st.columns(2)
                with bcol1:
                    if st.button("💾 Simpan Perubahan", type="primary", use_container_width=True, key="btn_edit_rj"):
                        if not e_saham or e_entry <= 0: st.error("Kode saham dan Entry wajib diisi.")
                        elif e_sudah_closed and e_exit_price <= 0: st.error("Sudah dicentang CLOSED - Harga Exit wajib diisi.")
                        else:
                            ok, msg = rj.edit_trade_at_row(pilih_edit_row, int(row_edit["No"]), e_tgl_entry, e_sekuritas, e_saham, e_setup, e_entry, e_sl, e_target, e_lot, e_catatan, tanggal_exit=e_tgl_exit if e_sudah_closed else "", exit_price=e_exit_price if e_sudah_closed else None)
                            if ok: st.success(msg)
                            else: st.error(msg)
                with bcol2:
                    if st.button("🗑️ Hapus Trade Ini", use_container_width=True, key="btn_delete_rj"):
                        st.session_state["confirm_delete_rj"] = pilih_edit_row
                if st.session_state.get("confirm_delete_rj") == pilih_edit_row:
                    st.warning(f"Yakin mau hapus trade #{row_edit['No']} ({row_edit['Saham']})? Tidak bisa dibatalkan.")
                    yes_col, no_col = st.columns(2)
                    if yes_col.button("Ya, hapus", type="primary", key="btn_confirm_delete_rj"):
                        ok, msg = rj.delete_trade_at_row(pilih_edit_row)
                        del st.session_state["confirm_delete_rj"]
                        if ok: st.success(msg); st.rerun()
                        else: st.error(msg)
                    if no_col.button("Batal", key="btn_cancel_delete_rj"):
                        del st.session_state["confirm_delete_rj"]
                        st.rerun()

# ============================================================================
# TAB 9: EQUITY (100% dari app.py asli + BUG FIX di Risk Metrics)
# ============================================================================
with t_equity:
    if not gj.is_configured():
        st.warning("Equity Tracking butuh koneksi Google Sheets.")
    else:
        sub_ringkasan, sub_catat, sub_riwayat = st.tabs(["📊 Ringkasan", "➕ Catat Snapshot", "📋 Riwayat"])
        equity_df = eq.load_equity()
        with sub_ringkasan:
            if equity_df.empty:
                st.info("Belum ada data equity. Isi snapshot pertama di tab 'Catat Snapshot'.")
            else:
                total_series = eq.total_equity_over_time(equity_df)
                total_series["Tanggal"] = pd.to_datetime(total_series["Tanggal"])
                total_series = total_series.sort_values("Tanggal")
                latest_broker = eq.latest_per_sekuritas(equity_df)
                if not latest_broker.empty:
                    tgl_unik = latest_broker["Tanggal"].unique()
                    if len(tgl_unik) > 1:
                        st.warning(f"⚠️ Snapshot terbaru tidak konsisten! Ada {len(tgl_unik)} tanggal berbeda: {list(tgl_unik)}. Silakan update semua sekuritas di tanggal yang sama.")
                latest_total = total_series["Total Equity (Rp)"].iloc[-1] if not total_series.empty else 0
                first_total = total_series["Total Equity (Rp)"].iloc[0] if not total_series.empty else 0
                total_return = ((latest_total / first_total - 1) * 100) if first_total > 0 else 0
                st.markdown("### 📊 Ringkasan Portofolio")
                ec1, ec2, ec3 = st.columns(3)
                ec1.metric("Total Equity (Semua Sekuritas)", f"Rp{latest_total:,.0f}")
                ec2.metric("Return Sejak Snapshot Pertama", f"{total_return:+.2f}%")
                ec3.metric("Jumlah Sekuritas Aktif", equity_df["Sekuritas"].nunique())
                if not latest_broker.empty and "Cash (Rp)" in latest_broker.columns and "Invested (Rp)" in latest_broker.columns:
                    latest_broker["Cash (Rp)"] = pd.to_numeric(latest_broker["Cash (Rp)"], errors="coerce").fillna(0)
                    latest_broker["Invested (Rp)"] = pd.to_numeric(latest_broker["Invested (Rp)"], errors="coerce").fillna(0)
                    latest_broker["Total Equity (Rp)"] = pd.to_numeric(latest_broker["Total Equity (Rp)"], errors="coerce").fillna(0)
                    total_cash = latest_broker["Cash (Rp)"].sum()
                    total_invested = latest_broker["Invested (Rp)"].sum()
                    total_all = latest_broker["Total Equity (Rp)"].sum()
                    cash_ratio = (total_cash / total_all * 100) if total_all > 0 else 0
                    invested_ratio = (total_invested / total_all * 100) if total_all > 0 else 0
                    r1, r2, r3 = st.columns(3)
                    r1.metric("Total Cash", f"Rp{total_cash:,.0f}", f"{cash_ratio:.1f}%")
                    r2.metric("Total Invested", f"Rp{total_invested:,.0f}", f"{invested_ratio:.1f}%")
                    if cash_ratio < 5: r3.error(f"⚠️ Cash Ratio {cash_ratio:.1f}% — TERLALU RENDAH!")
                    elif cash_ratio < 10: r3.warning(f"⚡ Cash Ratio {cash_ratio:.1f}% — Rendah. Ideal 10-20%.")
                    elif cash_ratio <= 25: r3.success(f"✅ Cash Ratio {cash_ratio:.1f}% — IDEAL.")
                    else: r3.info(f"💡 Cash Ratio {cash_ratio:.1f}% — Tinggi.")
                st.divider()
                # Risk Portofolio - fungsi rj.portfolio_risk_summary() sudah ada di real_journal.py
                # dari awal (dengan dokumentasi lengkap kenapa ini penting: menjumlahkan risiko SEMUA
                # posisi OPEN, bukan cuma satu-satu di Kalkulator Manajemen Risiko) tapi TIDAK PERNAH
                # dipanggil di UI manapun - fitur "yatim". Disambungkan di sini sesuai desain aslinya.
                st.markdown("### 🛡️ Risk Portofolio (Semua Posisi OPEN)")
                trades_for_risk = rj.load_trades()
                risk_summary = rj.portfolio_risk_summary(trades_for_risk, latest_total if latest_total > 0 else None)
                if risk_summary["n_open"] == 0:
                    st.info("Tidak ada posisi OPEN di Jurnal Real saat ini.")
                else:
                    rp1, rp2, rp3 = st.columns(3)
                    rp1.metric("Total Risiko (Rp)", f"Rp{risk_summary['total_risk_rp']:,.0f}")
                    rp2.metric("Jumlah Posisi OPEN", risk_summary["n_open"])
                    pct = risk_summary["pct_of_equity"]
                    if pct is None:
                        rp3.info("Isi snapshot Equity dulu untuk lihat % dari modal.")
                    else:
                        rp3.metric("% dari Total Equity", f"{pct:.1f}%")
                        if pct >= 20: st.error(f"🚨 Risiko agregat {pct:.1f}% dari modal - SANGAT TINGGI. "
                                                "Banyak trader profesional membatasi total risiko portofolio di bawah 10-20%.")
                        elif pct >= 10: st.warning(f"⚡ Risiko agregat {pct:.1f}% dari modal - cukup tinggi, pertimbangkan "
                                                    "kurangi posisi baru sampai beberapa yang ada ini closed.")
                        else: st.success(f"✅ Risiko agregat {pct:.1f}% dari modal - masih terkendali.")
                    if risk_summary["n_sl_kosong"] > 0:
                        st.warning(f"⚠️ {risk_summary['n_sl_kosong']} posisi OPEN belum diisi Stop Loss - risiko di atas "
                                   "UNDER-ESTIMATE (posisi itu dianggap 0 risiko di total, bukan diabaikan diam-diam).")
                    st.dataframe(risk_summary["detail"], use_container_width=True, hide_index=True)
                st.divider()
                st.markdown("### 📈 Kurva Total Equity vs IHSG")
                fig_eq2 = go.Figure()
                fig_eq2.add_trace(go.Scatter(x=total_series["Tanggal"], y=total_series["Total Equity (Rp)"], mode="lines+markers", name="🟦 Total Equity", line=dict(color="#4ade80", width=2.5), fill="tozeroy", fillcolor="rgba(74,222,128,0.12)"))
                if first_total > 0 and len(total_series) >= 2:
                    days = (total_series["Tanggal"].iloc[-1] - total_series["Tanggal"].iloc[0]).days
                    target_return = (1.10 ** (days / 365) - 1) * 100
                    target_equity = first_total * (1 + target_return / 100)
                    fig_eq2.add_hline(y=target_equity, line_dash="dot", line_color="#a78bfa", annotation_text=f"Target 10% CAGR (Rp{target_equity:,.0f})")
                if not ihsg_hist.empty and len(total_series) >= 2:
                    fd, ld = total_series["Tanggal"].min(), total_series["Tanggal"].max()
                    ihsg_cmp = ihsg_hist.copy()
                    if ihsg_cmp.index.tz is not None: ihsg_cmp.index = ihsg_cmp.index.tz_localize(None)
                    ihsg_r = ihsg_cmp[(ihsg_cmp.index >= fd) & (ihsg_cmp.index <= ld)]
                    if not ihsg_r.empty and len(ihsg_r) >= 2:
                        ihsg_base = float(ihsg_r["Close"].iloc[0])
                        scale_factor = first_total / ihsg_base if ihsg_base > 0 else 1
                        fig_eq2.add_trace(go.Scatter(x=ihsg_r.index, y=ihsg_r["Close"] * scale_factor, mode="lines", name="🟨 IHSG (scaled)", line=dict(color="#fbbf24", width=2, dash="dash")))
                fig_eq2.update_layout(height=400, template="plotly_dark", margin=dict(l=10, r=10, t=30, b=10), yaxis_title="Rp", legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1), hovermode="x unified")
                st.plotly_chart(fig_eq2, use_container_width=True)
                total_series["Peak"] = total_series["Total Equity (Rp)"].cummax()
                total_series["Drawdown %"] = (total_series["Total Equity (Rp)"] - total_series["Peak"]) / total_series["Peak"] * 100
                max_dd = total_series["Drawdown %"].min()
                d1, d2, d3 = st.columns(3)
                d1.metric("Peak Equity", f"Rp{total_series['Peak'].max():,.0f}"); d2.metric("Max Drawdown", f"{max_dd:.2f}%"); d3.metric("Latest Equity", f"Rp{latest_total:,.0f}")
                st.divider()
                # ⚠️ BUG FIX DI SINI: Menggunakan total_series, bukan eq_df
                st.markdown("### 📉 Risk-Adjusted Performance Metrics")
                try:
                    if len(total_series) > 5:
                        eq_returns = total_series["Total Equity (Rp)"].pct_change().dropna()
                        rm = risk_metrics(eq_returns)
                        if rm:
                            rm1, rm2, rm3, rm4 = st.columns(4)
                            sharpe_color = "#16a34a" if rm["sharpe"] > 1.5 else ("#eab308" if rm["sharpe"] > 0.5 else "#dc2626")
                            sortino_color = "#16a34a" if rm["sortino"] > 1.5 else ("#eab308" if rm["sortino"] > 0.5 else "#dc2626")
                            dd_color = "#16a34a" if rm["max_dd"] > -10 else ("#eab308" if rm["max_dd"] > -20 else "#dc2626")
                            vol_color = "#16a34a" if rm["volatility"] < 20 else ("#eab308" if rm["volatility"] < 40 else "#dc2626")
                            rm1.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;border:1px solid {sharpe_color};"><div style="font-size:10px;color:#94a3b8;">SHARPE RATIO</div><div style="font-size:20px;font-weight:700;color:{sharpe_color};">{rm['sharpe']:.2f}</div></div>""", unsafe_allow_html=True)
                            rm2.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;border:1px solid {sortino_color};"><div style="font-size:10px;color:#94a3b8;">SORTINO RATIO</div><div style="font-size:20px;font-weight:700;color:{sortino_color};">{rm['sortino']:.2f}</div></div>""", unsafe_allow_html=True)
                            rm3.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;border:1px solid {dd_color};"><div style="font-size:10px;color:#94a3b8;">MAX DRAWDOWN</div><div style="font-size:20px;font-weight:700;color:{dd_color};">{rm['max_dd']:.1f}%</div></div>""", unsafe_allow_html=True)
                            rm4.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;border:1px solid {vol_color};"><div style="font-size:10px;color:#94a3b8;">VOLATILITY (Ann.)</div><div style="font-size:20px;font-weight:700;color:{vol_color};">{rm['volatility']:.1f}%</div></div>""", unsafe_allow_html=True)
                except Exception as e:
                    st.caption(f"⚠️ Risk metrics tidak dapat dihitung: {str(e)}")
                st.divider()
                st.markdown("### 🏦 Equity per Sekuritas (Snapshot Terbaru)")
                if not latest_broker.empty:
                    bc1, bc2 = st.columns([1.5, 1])
                    with bc1:
                        show_cols = ["Sekuritas", "Tanggal", "Total Equity (Rp)", "Cash (Rp)", "Invested (Rp)", "Cash Ratio %"]
                        lb = latest_broker.copy()
                        lb["Total Equity (Rp)"] = pd.to_numeric(lb["Total Equity (Rp)"], errors="coerce")
                        lb["Cash (Rp)"] = pd.to_numeric(lb["Cash (Rp)"], errors="coerce")
                        lb["Cash Ratio %"] = (lb["Cash (Rp)"] / lb["Total Equity (Rp)"] * 100).round(1)
                        st.dataframe(lb[show_cols], use_container_width=True, hide_index=True)
                    with bc2:
                        fig_pie = go.Figure(data=[go.Pie(labels=latest_broker["Sekuritas"], values=pd.to_numeric(latest_broker["Total Equity (Rp)"], errors="coerce"), hole=0.5, textinfo="percent+label")])
                        fig_pie.update_layout(height=300, template="plotly_dark", margin=dict(l=10, r=10, t=10, b=10), showlegend=True)
                        st.plotly_chart(fig_pie, use_container_width=True)
        with sub_catat:
            st.caption("Isi angka ini dari aplikasi sekuritas Bro. **Catat SEMUA sekuritas di tanggal yang sama.**")
            broker_options_eq = rj.load_brokers()["Sekuritas"].tolist()
            if not broker_options_eq: st.warning("Belum ada sekuritas terdaftar.")
            else:
                sc1, sc2 = st.columns(2)
                with sc1: s_tanggal = sc1.date_input("Tanggal", value=datetime.now(), key="eq_tgl")
                with sc2: s_sekuritas = sc2.selectbox("Sekuritas", options=broker_options_eq, key="eq_sek")
                sc3, sc4, sc5 = st.columns(3)
                with sc3: s_total_equity = sc3.number_input("Total Equity (Rp)", min_value=0.0, step=100000.0, key="eq_total")
                with sc4: s_cash = sc4.number_input("Cash (Rp)", min_value=0.0, step=100000.0, key="eq_cash")
                with sc5: s_invested = sc5.number_input("Invested (Rp)", min_value=0.0, step=100000.0, key="eq_invested")
                sc6, sc7 = st.columns(2)
                with sc6: s_max_risk = sc6.number_input("Max Risk/Trade (%)", min_value=0.0, value=2.0, step=0.5, key="eq_maxrisk")
                with sc7: s_max_pos = sc7.number_input("Max Position/Stock (%)", min_value=0.0, value=20.0, step=1.0, key="eq_maxpos")
                if st.button("💾 Simpan Snapshot", type="primary", key="btn_save_equity"):
                    if s_total_equity <= 0: st.error("Total Equity wajib diisi lebih dari 0.")
                    else:
                        ok, msg = eq.add_equity_snapshot(s_tanggal.strftime("%Y-%m-%d"), s_sekuritas, s_total_equity, s_cash, s_invested, s_max_risk, s_max_pos)
                        if ok: st.success(msg); st.rerun()
                        else: st.error(msg)
        with sub_riwayat:
            if equity_df.empty: st.info("Belum ada riwayat snapshot.")
            else:
                st.dataframe(equity_df.sort_values("Tanggal", ascending=False), use_container_width=True, hide_index=True, height=400)
                st.download_button("⬇️ Download Excel", to_excel_bytes(equity_df), file_name=f"equity_log_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME)
                st.divider()
                st.markdown("**🗑️ Hapus Snapshot**")
                del1, del2 = st.columns(2)
                with del1: del_tgl = del1.selectbox("Tanggal", options=sorted(equity_df["Tanggal"].unique(), reverse=True), key="del_eq_tgl")
                with del2: 
                    opsi_broker_del = equity_df[equity_df["Tanggal"] == del_tgl]["Sekuritas"].tolist()
                    del_sek = del2.selectbox("Sekuritas", options=opsi_broker_del, key="del_eq_sek")
                if st.button("Hapus Snapshot Ini", key="btn_del_equity"):
                    ok, msg = eq.delete_equity_row(del_tgl, del_sek)
                    if ok: st.success(msg); st.rerun()
                    else: st.error(msg)

# ============================================================================
# TAB 10: FUNDAMENTAL ANALYSIS (100% dari app.py asli)
# ============================================================================
with t_fundamental:
    st.markdown("## 📊 Fundamental Analysis Pro")
    st.caption("Metrik value investing: Graham, Buffett, Lynch. Data dari Yahoo Finance.")
    sub_fund, sub_gainer, sub_compare, sub_vshape, sub_rebound, sub_playbook = st.tabs(["🔬 Fundamental Screener", "🏆 Top Gainer/Loser", "⚖️ Perbandingan", "📉 V-Shape Recovery", "🛡️ Rebound Berkualitas", "🚨 Crash Playbook"])
    with sub_fund:
        st.markdown("### 🎯 Filter Saham Fundamental")
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            max_pe = st.number_input("Max P/E", value=15.0, min_value=0.0, step=1.0, key="f_pe")
            min_roe = st.number_input("Min ROE (%)", value=12.0, step=1.0, key="f_roe")
        with c2:
            max_de = st.number_input("Max Debt/Equity", value=0.8, min_value=0.0, step=0.1, key="f_de")
            min_divy = st.number_input("Min Div Yield (%)", value=0.0, step=0.5, key="f_div")
        with c3:
            max_pb = st.number_input("Max P/B", value=2.0, min_value=0.0, step=0.1, key="f_pb")
            min_fcfy = st.number_input("Min FCF Yield (%)", value=0.0, step=0.5, key="f_fcf")
        with c4:
            min_mos = st.number_input("Min Margin of Safety (%)", value=20.0, step=5.0, key="f_mos")
            max_peg = st.number_input("Max PEG Ratio", value=2.0, min_value=0.0, step=0.1, key="f_peg")
        scan_limit = st.slider("Jumlah saham di-scan", 50, 400, 200, key="f_limit")
        @st.cache_data(ttl=3600)
        def fetch_fundamental_batch(ticker_list):
            import yfinance as yf
            results = []
            progress = st.progress(0, text="Mengambil data fundamental...")
            for i, kode in enumerate(ticker_list):
                try:
                    t = yf.Ticker(f"{kode}.JK")
                    info = t.info
                    if not info or len(info) < 5: continue
                    price = info.get("currentPrice", info.get("regularMarketPrice", 0))
                    mc = info.get("marketCap", 0)
                    if price <= 0 or mc <= 0: continue
                    roe = info.get("returnOnEquity", 0) or 0; roa = info.get("returnOnAssets", 0) or 0
                    pe = info.get("trailingPE", 999); pb = info.get("priceToBook", 999); peg = info.get("pegRatio", 999)
                    de = info.get("debtToEquity", 0); de = de / 100 if de else 0
                    current_ratio = info.get("currentRatio", 0)
                    eps = info.get("trailingEps", info.get("forwardEps", 0)) or 0; bvps = info.get("bookValue", 0) or 0
                    fcf = info.get("freeCashflow", 0); div_yield = info.get("dividendYield", 0) or 0; payout = info.get("payoutRatio", 0) or 0
                    earnings_g = info.get("earningsGrowth", 0) or 0; revenue_g = info.get("revenueGrowth", 0) or 0
                    graham = ((22.5 * eps * bvps) ** 0.5) if eps > 0 and bvps > 0 else 0
                    mos = ((graham - price) / graham * 100) if graham > 0 else -999
                    ey = (1 / pe * 100) if pe and pe > 0 else 0; fcfy = (fcf / mc * 100) if fcf and mc else 0
                    q_score = 0
                    if roe > 0.15:
                        q_score += 20
                    elif roe > 0.10: 
                        q_score += 10
                    if de < 0.5: 
                        q_score += 20 
                    elif de < 1.0: 
                        q_score += 10
                    if pe < 15: 
                        q_score += 15
                    elif pe < 25: 
                        q_score += 5
                    if pb < 1.5: 
                        q_score += 15 
                    elif pb < 3: 
                        q_score += 5
                    if earnings_g > 0.10: 
                        q_score += 15 
                    elif earnings_g > 0: 
                        q_score += 5
                    if div_yield > 0.02: 
                        q_score += 15
                    if current_ratio and current_ratio > 1.5: 
                        q_score += 10
                    kategori = "🟦 Dividend Aristocrat" if div_yield > 0.03 and payout < 0.7 and pe < 15 else ("🟥 Deep Value" if mos > 30 and pe < 10 and pb < 1 else ("🟩 GARP" if peg < 1.5 and earnings_g > 0.15 and pe < 25 else ("🟨 Classic Value" if pe < 15 and pb < 1.5 and de < 0.5 else "⬜ Neutral")))
                    results.append({"Kode": kode, "Nama": info.get("longName", kode)[:35], "Harga": price, "Market Cap (T)": round(mc / 1e12, 2), "P/E": round(pe, 1) if pe != 999 else None, "P/B": round(pb, 1) if pb != 999 else None, "PEG": round(peg, 2) if peg != 999 else None, "ROE %": round(roe * 100, 1) if roe else None, "ROA %": round(roa * 100, 1) if roa else None, "Debt/Eq": round(de, 2) if de else None, "Current Ratio": round(current_ratio, 2) if current_ratio else None, "EPS": round(eps, 0) if eps else None, "BVPS": round(bvps, 0) if bvps else None, "Graham Number": round(graham, 0) if graham else None, "Margin of Safety %": round(mos, 1) if mos > -900 else None, "Earnings Yield %": round(ey, 1) if ey else None, "FCF Yield %": round(fcfy, 1) if fcfy else None, "Div Yield %": round(div_yield * 100, 2) if div_yield else 0, "Payout %": round(payout * 100, 1) if payout else None, "Earnings Growth %": round(earnings_g * 100, 1) if earnings_g else None, "Revenue Growth %": round(revenue_g * 100, 1) if revenue_g else None, "Quality Score": q_score, "Kategori": kategori})
                except: continue
                progress.progress((i + 1) / len(ticker_list), text=f"Scanning {kode}... ({i+1}/{len(ticker_list)})")
            progress.empty()
            return pd.DataFrame(results)
        if st.button("🔍 Scan Fundamental", type="primary", use_container_width=True):
            df_fund = fetch_fundamental_batch(tickers[:scan_limit])
            if df_fund.empty: st.error("❌ Tidak ada data fundamental yang berhasil diambil.")
            else:
                filtered = df_fund.copy()
                if max_pe > 0: filtered = filtered[filtered["P/E"].notna() & (filtered["P/E"] <= max_pe)]
                if min_roe > 0: filtered = filtered[filtered["ROE %"].notna() & (filtered["ROE %"] >= min_roe)]
                if max_de > 0: filtered = filtered[filtered["Debt/Eq"].notna() & (filtered["Debt/Eq"] <= max_de)]
                if min_divy > 0: filtered = filtered[filtered["Div Yield %"] >= min_divy]
                if max_pb > 0: filtered = filtered[filtered["P/B"].notna() & (filtered["P/B"] <= max_pb)]
                if min_fcfy > 0: filtered = filtered[filtered["FCF Yield %"].notna() & (filtered["FCF Yield %"] >= min_fcfy)]
                if min_mos > -100: filtered = filtered[filtered["Margin of Safety %"].notna() & (filtered["Margin of Safety %"] >= min_mos)]
                if max_peg > 0: filtered = filtered[filtered["PEG"].notna() & (filtered["PEG"] <= max_peg)]
                filtered = filtered.sort_values(["Margin of Safety %", "Quality Score"], ascending=[False, False])
                st.markdown(f"**📋 Hasil: {len(filtered)} saham lolos dari {len(df_fund)} yang di-scan**")
                if not filtered.empty:
                    display = filtered.copy()
                    for col in ["Harga", "EPS", "BVPS", "Graham Number"]:
                        if col in display.columns: display[col] = display[col].map(lambda x: f"Rp{x:,.0f}" if pd.notna(x) else "-")
                    for col in ["P/E", "P/B", "PEG", "ROE %", "ROA %", "Debt/Eq", "Margin of Safety %", "Earnings Yield %", "FCF Yield %", "Div Yield %", "Payout %", "Earnings Growth %", "Revenue Growth %", "Quality Score"]:
                        if col in display.columns: display[col] = display[col].map(lambda x: f"{x:.1f}" if pd.notna(x) else "-")
                    def color_mos(val):
                        try:
                            v = float(str(val).replace("%", ""))
                            if v >= 50: return "background-color: #065f46; color: white; font-weight: bold;"
                            elif v >= 30: return "background-color: #16a34a; color: white;"
                            elif v >= 10: return "background-color: #eab308; color: black;"
                            else: return "background-color: #7f1d1d; color: white;"
                        except: return ""
                    def color_q(val):
                        try:
                            v = float(str(val))
                            if v >= 80: return "background-color: #065f46; color: white; font-weight: bold;"
                            elif v >= 60: return "background-color: #16a34a; color: white;"
                            elif v >= 40: return "background-color: #eab308; color: black;"
                            else: return "background-color: #7f1d1d; color: white;"
                        except: return ""
                    styler = display.style
                    if "Margin of Safety %" in display.columns: styler = styler.map(color_mos, subset=["Margin of Safety %"])
                    if "Quality Score" in display.columns: styler = styler.map(color_q, subset=["Quality Score"])
                    st.dataframe(styler, use_container_width=True, hide_index=True, height=500)
                    st.download_button("⬇️ Download Excel Fundamental", to_excel_bytes(filtered), file_name=f"fundamental_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME)
                    st.divider()
                    st.markdown("### 💡 Insight")
                    c_ins1, c_ins2, c_ins3 = st.columns(3)
                    with c_ins1: st.metric("Deep Value", len(filtered[filtered["Kategori"] == "🟥 Deep Value"]))
                    with c_ins2: st.metric("Dividend Aristocrat", len(filtered[filtered["Kategori"] == "🟦 Dividend Aristocrat"]))
                    with c_ins3: st.metric("GARP", len(filtered[filtered["Kategori"] == "🟩 GARP"]))
                else: st.info("Tidak ada saham yang lolos filter. Coba longgarkan kriteria.")
    with sub_gainer:
        st.markdown("### 🏆 Top Gainer & Loser")
        periode = st.selectbox("Periode", ["1 Hari", "1 Minggu", "1 Bulan", "3 Bulan", "6 Bulan", "1 Tahun"], index=2)
        top_n = st.slider("Jumlah saham", 5, 50, 10)
        period_map = {"1 Hari": 2, "1 Minggu": 6, "1 Bulan": 22, "3 Bulan": 66, "6 Bulan": 132, "1 Tahun": 252}
        with st.spinner(f"Menghitung {periode.lower()}..."):
            gainer_data = []
            lookback = period_map[periode]
            for kode in tickers[:300]:
                try:
                    df = price_data.get(kode)
                    if df is not None and len(df) >= lookback + 1:
                        old = float(df["Close"].iloc[-lookback - 1]); new = float(df["Close"].iloc[-1])
                        if old > 0: gainer_data.append({"Kode": kode, "Harga Awal": old, "Harga Sekarang": new, "Perubahan %": ((new / old) - 1) * 100})
                except: continue
            if gainer_data:
                df_g = pd.DataFrame(gainer_data).sort_values("Perubahan %", ascending=False)
                col_g1, col_g2 = st.columns(2)
                with col_g1:
                    st.subheader(f"🚀 Top {top_n} Gainer")
                    top = df_g.head(top_n).copy()
                    top["Harga Awal"] = top["Harga Awal"].map(lambda x: f"Rp{x:,.0f}")
                    top["Harga Sekarang"] = top["Harga Sekarang"].map(lambda x: f"Rp{x:,.0f}")
                    top["Perubahan %"] = top["Perubahan %"].map(lambda x: f"{x:+.2f}%")
                    st.dataframe(top, use_container_width=True, hide_index=True)
                with col_g2:
                    st.subheader(f"📉 Top {top_n} Loser")
                    bottom = df_g.tail(top_n).sort_values("Perubahan %").copy()
                    bottom["Harga Awal"] = bottom["Harga Awal"].map(lambda x: f"Rp{x:,.0f}")
                    bottom["Harga Sekarang"] = bottom["Harga Sekarang"].map(lambda x: f"Rp{x:,.0f}")
                    bottom["Perubahan %"] = bottom["Perubahan %"].map(lambda x: f"{x:+.2f}%")
                    st.dataframe(bottom, use_container_width=True, hide_index=True)
                fig_hist = go.Figure()
                fig_hist.add_trace(go.Histogram(x=df_g["Perubahan %"], nbinsx=40, marker_color="#38bdf8", opacity=0.8))
                fig_hist.add_vline(x=0, line_dash="dash", line_color="#ef4444")
                fig_hist.update_layout(height=280, template="plotly_dark", title=f"Distribusi Return {periode}", xaxis_title="Return (%)", yaxis_title="Jumlah Saham", margin=dict(l=10, r=10, t=40, b=10))
                st.plotly_chart(fig_hist, use_container_width=True)
            else: st.info("Data tidak mencukupi.")
    with sub_compare:
        st.markdown("### ⚖️ Perbandingan Multi-Saham")
        pilih_compare = st.multiselect("Pilih saham (max 5)", options=table["Kode"].tolist() if not table.empty else [], default=[], max_selections=5)
        if len(pilih_compare) >= 2:
            with st.spinner("Mengambil data..."):
                import yfinance as yf
                comp_data = []
                for kode in pilih_compare:
                    try:
                        info = yf.Ticker(f"{kode}.JK").info
                        price = info.get("currentPrice", 0); eps = info.get("trailingEps", 0); bvps = info.get("bookValue", 0)
                        graham = ((22.5 * eps * bvps) ** 0.5) if eps > 0 and bvps > 0 else 0
                        mos = ((graham - price) / graham * 100) if graham > 0 else None
                        comp_data.append({"Kode": kode, "Harga": price, "P/E": info.get("trailingPE"), "P/B": info.get("priceToBook"), "ROE %": info.get("returnOnEquity", 0) * 100 if info.get("returnOnEquity") else None, "Debt/Eq": info.get("debtToEquity", 0) / 100 if info.get("debtToEquity") else None, "Div Yield %": info.get("dividendYield", 0) * 100 if info.get("dividendYield") else 0, "Graham Number": graham, "MOS %": mos, "EPS Growth %": info.get("earningsGrowth", 0) * 100 if info.get("earningsGrowth") else None})
                    except: continue
                if comp_data:
                    df_c = pd.DataFrame(comp_data).set_index("Kode").T.reset_index().rename(columns={"index": "Metrik"})
                    st.dataframe(df_c, use_container_width=True, hide_index=True)
                    categories = ["P/E", "P/B", "ROE %", "Div Yield %", "MOS %"]
                    categories = [c for c in categories if c in df_c.columns]
                    if categories:
                        fig_radar = go.Figure()
                        for kode in pilih_compare:
                            values = []
                            for cat in categories:
                                val = df_c[df_c["Metrik"] == cat][kode].values[0] if not df_c[df_c["Metrik"] == cat].empty else 0
                                if cat == "P/E": val = max(0, min(100, (30 - float(val)) / 30 * 100)) if val else 0
                                elif cat == "P/B": val = max(0, min(100, (3 - float(val)) / 3 * 100)) if val else 0
                                elif cat == "ROE %": val = min(100, float(val)) if val else 0
                                elif cat == "Div Yield %": val = min(100, float(val) * 10) if val else 0
                                elif cat == "MOS %": val = max(0, min(100, float(val))) if val else 0
                                values.append(val)
                            fig_radar.add_trace(go.Scatterpolar(r=values + [values[0]], theta=categories + [categories[0]], fill='toself', name=kode))
                        fig_radar.update_layout(polar=dict(radialaxis=dict(visible=True, range=[0, 100])), showlegend=True, height=400, template="plotly_dark", margin=dict(l=40, r=40, t=40, b=10))
                        st.plotly_chart(fig_radar, use_container_width=True)
        else: st.info("Pilih minimal 2 saham untuk perbandingan.")

    # ------------------------------------------------------------------------
    # V-SHAPE RECOVERY (2026-09-12) - user: "saya juga akan mencari saham yang
    # kecenderungan setelah turun dalam dia akan kembali bullish dengan lebih cepat
    # bahkan melebihi harga sebelumnya. ini cocok untuk investasi jangka pendek dibawah
    # 1 tahun", lalu "kita sudah punya header Fundamental, mungkin cocok ditempatkan
    # disitu?" - BEDA TOTAL dari Breakout/VCP/Kandidat (bukan momentum, ini deep value/
    # mean reversion, horizon SAMPAI 1 TAHUN bukan 15 hari) - lihat screener.py::
    # build_v_shape_candidates() utk detail hasil uji lengkap.
    # ------------------------------------------------------------------------
    with sub_vshape:
        st.markdown("### 📉 V-Shape Recovery (Deep Value, Horizon s.d. 1 Tahun)")
        st.caption("Saham yang turun DALAM dari puncak 1 tahun terakhir & mulai stabil (tidak "
                   "bikin low baru) - beli sekarang, target = harga puncak sebelum turun. BEDA "
                   "TOTAL dari tab Kandidat/Screener Sederhana (itu momentum jangka pendek 15 "
                   "hari, ini deep value jangka s.d. 1 tahun) - TIDAK ada SL/target ala swing di "
                   "sini, murni \"beli murah, tunggu pulih\".")
        st.caption("⚠️ **Diuji (336 saham/3 tahun, walk-forward)**: avg +62,16%/trade, win rate "
                   "60,7%, Profit Factor 9,63 - LEBIH BAIK dari beli-tahan acak (avg +48,48%, PF "
                   "6,47), TAPI marginnya moderat (bukan dominan spt Breakout) krn IHSG sendiri "
                   "cenderung naik jangka panjang. Cuma **43,0%** kasus BENAR-BENAR pulih penuh "
                   "ke harga sebelum turun dalam 1 tahun (rata-rata 116 hari kalau pulih) - "
                   "LEBIH DARI SETENGAH TIDAK pulih penuh dlm setahun. Makin dalam turunnya: "
                   "makin besar potensi untung KALAU pulih, TAPI makin kecil peluang pulih & "
                   "makin lama waktunya. README > \"Ide V-Shape Recovery (Deep Value)\".")
        vs_col1, vs_col2, vs_col3 = st.columns(3)
        with vs_col1:
            vs_decline = st.number_input("Min turun dari puncak 252 hari (%)", value=30.0,
                                          min_value=10.0, max_value=80.0, step=5.0, key="vs_decline")
        with vs_col2:
            vs_stabilize = st.number_input("Hari stabil (tidak bikin low baru)", value=10,
                                            min_value=3, max_value=30, step=1, key="vs_stabilize")
        with vs_col3:
            vs_likuid = st.checkbox("Wajib likuiditas tinggi (Value Traded >= Rp 3 M/hari)",
                                     value=True, key="vs_likuid")
        cands_vshape = build_v_shape_candidates(
            price_data, decline_threshold=vs_decline, stabilize_days=int(vs_stabilize),
            min_value_traded=(DEFAULT_PARAMS["min_value_traded"] if vs_likuid else 0),
            top_n=int(jumlah_kandidat_tampil),
        )
        if cands_vshape.empty:
            st.info("Tidak ada saham yang turun dalam & mulai stabil sesuai kriteria hari ini.")
        else:
            dataframe_with_chart(cands_vshape, kode_col="Kode", height=400, key="df_vshape")
            st.download_button("⬇️ Download Excel", to_excel_bytes(cands_vshape),
                               file_name=f"vshape_recovery_{datetime.now().strftime('%Y%m%d')}.xlsx",
                               mime=XLSX_MIME)

    # ------------------------------------------------------------------------
    # REBOUND BERKUALITAS (2026-10-20) - user (IHSG -11,57% 16 Okt krn isu reklasifikasi
    # MSCI, +4,66% 20 Okt): "selalu ada peluang di kondisi apapun market... kesempatan
    # untuk screener saham berfundamental baik... perlu berhati-hati soal aturan ARB (35%)".
    # Tahap 1 (cepat, tanpa jaringan): shortlist HARGA dari price_data yg sudah ada (turun
    # dalam + mulai stabil + likuid - fungsi SAMA dgn V-Shape). Tahap 2 (lambat ~1 detik/saham):
    # fundamental Yahoo Finance HANYA utk shortlist teratas (bukan seluruh universe). Lihat
    # screener.py::build_rebound_berkualitas() utk status validasi (bagian harga diuji di 6
    # episode; bagian fundamental TIDAK bisa diuji) & jadwal ARB (dari berita, bukan primer).
    # ------------------------------------------------------------------------
    with sub_rebound:
        st.markdown("### 🛡️ Rebound Berkualitas - Jatuh Dalam, Fundamental Sehat, Risiko ARB Terkontrol")
        _ih = fetch_ihsg_history(period="1y")
        if not _ih.empty and len(_ih) >= 50:
            _c = _ih["Close"]
            _dd = (float(_c.iloc[-1]) / float(_c.max()) - 1) * 100
            _ma50 = float(_c.rolling(50).mean().iloc[-1])
            _chg = (float(_c.iloc[-1]) / float(_c.iloc[-2]) - 1) * 100
            rb1, rb2, rb3, rb4 = st.columns(4)
            rb1.metric("IHSG", f"{float(_c.iloc[-1]):,.0f}", f"{_chg:+.2f}% hari ini")
            rb2.metric("Dari puncak 1 tahun", f"{_dd:.1f}%")
            rb3.metric("vs MA50", f"{(float(_c.iloc[-1]) / _ma50 - 1) * 100:+.1f}%")
            rb4.metric("Regime", "🔴 BEARISH" if float(_c.iloc[-1]) < _ma50 else "🟢 BULLISH")
        st.warning("⚠️ **Rebound di tengah crash BUKAN konfirmasi dasar pasar.** Diuji di 6 episode "
                   "rebound IHSG sejak 2020 (saham turun >=40% & mulai stabil): di 5 episode naik "
                   "median +17% s.d. +36% dlm 60 hari, TAPI di Apr-2026 (rebound gagal, IHSG bikin low "
                   "baru) SEMUA saham jatuh (median -29%, 87% kena -25%). Hasilnya ditentukan "
                   "APAKAH pasar benar2 bottom, bukan pilihan saham - masuk BERTAHAP & kecil. "
                   "Gerbang FUNDAMENTAL di bawah TIDAK bisa dibacktest (fundamental historis tidak "
                   "tersedia gratis) - pertimbangan akal sehat, bukan terbukti menambah return. "
                   "Data fundamental Yahoo utk saham IDX sering kosong/telat - cek laporan keuangan resmi.")
        st.info("📏 **Aturan ARB (dari berita, BELUM dicek ke pengumuman primer BEI - verifikasi dulu!)**: "
                "harga minimum jadi Rp1 mulai 28 Sep 2026. **Sampai 31 Des 2026**: ARB 15% utk harga >Rp10. "
                "**Mulai 1 Jan 2027** ARA/ARB simetris: Rp11-200 = **35%**, >Rp200-5.000 = 25%, >Rp5.000 = 20%. "
                "Kolom **Lot Maks** menghitung lot terbesar supaya 1 hari ARB penuh (aturan 2027) "
                "rugi <= batas risiko Bro - ini batas ATAS: saat ARB antrean jual bisa tidak terjual sama sekali, "
                "dan 2 hari ARB beruntun bisa -58% di tier 35%.")
        rbc1, rbc2, rbc3, rbc4 = st.columns(4)
        with rbc1:
            rb_turun = st.number_input("Min turun dari puncak (%)", value=30.0, min_value=10.0, max_value=80.0, step=5.0, key="rb_turun")
            rb_stabil = st.number_input("Hari stabil", value=5, min_value=3, max_value=30, step=1, key="rb_stabil")
        with rbc2:
            rb_roe = st.number_input("Min ROE (%)", value=8.0, step=1.0, key="rb_roe")
            rb_der = st.number_input("Max Debt/Equity (non-bank)", value=1.5, min_value=0.0, step=0.1, key="rb_der")
        with rbc3:
            rb_laba = st.checkbox("Wajib laba (EPS & margin > 0)", value=True, key="rb_laba")
            rb_fcf = st.checkbox("Wajib arus kas bebas positif", value=False, key="rb_fcf")
            rb_murah = st.checkbox("Hindari harga <= Rp200 (ARB 35% di 2027)", value=False, key="rb_murah")
        with rbc4:
            rb_modal = st.number_input("Modal utk hitung Lot Maks (Rp)", value=int(total_equity_now) if total_equity_now else 10_000_000, step=1_000_000, key="rb_modal")
            rb_risiko = st.number_input("Maks rugi bila 1 hari ARB (% modal)", value=2.0, min_value=0.1, max_value=20.0, step=0.5, key="rb_risiko")
        rb_n = st.slider("Jumlah saham teratas (berdasar nilai transaksi) yg dicek fundamentalnya", 10, 100, 40, step=10, key="rb_n",
                         help="~1 detik per saham (Yahoo Finance). Saham paling likuid dicek duluan.")
        if st.button("🔍 Cari Rebound Berkualitas", type="primary", use_container_width=True, key="btn_rebound"):
            _cands_rb = build_v_shape_candidates(price_data, decline_threshold=rb_turun, stabilize_days=int(rb_stabil),
                                                  min_value_traded=DEFAULT_PARAMS["min_value_traded"], top_n=1000)
            if _cands_rb.empty:
                st.session_state["rb_hasil"] = ("kosong", None, 0)
            else:
                _short = _cands_rb.sort_values("Nilai Transaksi 20h (Rp M)", ascending=False).head(int(rb_n))
                with st.spinner(f"Mengambil fundamental {len(_short)} saham (shortlist dari {len(_cands_rb)} lolos harga)..."):
                    _f = st.cache_data(ttl=3600, show_spinner=False)(fetch_fundamental_snapshot)(_short["Kode"].tolist())
                _hasil = build_rebound_berkualitas(
                    _short, _f, sektor_map=dict(zip(universe["Kode"], universe["Sektor"])),
                    min_roe=rb_roe, max_der=rb_der, wajib_laba=rb_laba, wajib_fcf_positif=rb_fcf,
                    min_harga=(200.0 if rb_murah else 0.0), modal=rb_modal, risiko_arb_pct=rb_risiko)
                st.session_state["rb_hasil"] = ("ok", _hasil, len(_cands_rb))
        _rb = st.session_state.get("rb_hasil")
        if _rb:
            if _rb[0] == "kosong":
                st.info("Tidak ada saham yang turun sesuai ambang & mulai stabil + likuid saat ini. Turunkan 'Min turun' atau 'Hari stabil'.")
            else:
                _h = _rb[1]
                st.markdown(f"**{int(_h['Lolos Kualitas'].sum())} lolos kualitas** dari {len(_h)} yang dicek fundamental "
                            f"(shortlist harga: {_rb[2]} saham lolos turun-dalam+stabil+likuid).")
                _tek = [c for c in ["Kode", "Signal", "Score", "Trend", "Momentum", "Volume Ratio", "Status Breakout"] if c in table.columns]
                _h = _h.merge(table[_tek], on="Kode", how="left")
                _kol = ["Kode", "Nama", "Sektor", "Harga", "Turun dari Puncak %", "Potensi Return %", "Nilai Transaksi 20h (Rp M)",
                        "Signal", "Score", "Trend", "Momentum", "Volume Ratio", "Status Breakout",
                        "ROE %", "Debt/Equity", "Current Ratio", "P/B", "Tes Kualitas", "Gagal di",
                        "ARB Sekarang %", "ARB 1 Jan 2027 %", "Lot Maks (ARB 2027)", "Chart"]
                _kol = [c for c in _kol if c in _h.columns]
                st.caption("Kolom Signal/Score/Trend/Momentum = sisi TEKNIKAL (dari tabel screener utama) supaya fundamental & teknikal "
                           "terbaca berdampingan. Saat crash, hampir semua Signal HOLD/SELL - wajar; tabel ini bukan sinyal beli, "
                           "melainkan daftar pantau.")
                _tampil = st.radio("Tampilkan", ["Lolos kualitas saja", "Semua yang dicek"], horizontal=True, key="rb_tampil")
                _df_t = _h[_h["Lolos Kualitas"]] if _tampil == "Lolos kualitas saja" else _h
                if _df_t.empty:
                    st.info("Tidak ada yang lolos semua gerbang kualitas. Pilih 'Semua yang dicek' untuk lihat gagal di mana, atau longgarkan ROE/DER.")
                else:
                    dataframe_with_chart(_df_t[_kol], kode_col="Kode", height=420, key="df_rebound")
                    st.download_button("⬇️ Download Excel", to_excel_bytes(_df_t[_kol]),
                                       file_name=f"rebound_berkualitas_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME)

    # ------------------------------------------------------------------------
    # CRASH PLAYBOOK (2026-10-21) - kerangka keputusan beli BERTAHAP saat IHSG panik. Angka dasar:
    # README > "Beli Saat Panik IHSG" (IHSG 1990-2026 sbg proxy keranjang blue chip, sampel kecil).
    # Logika: screener.py::keadaan_ihsg_crash() / rencana_crash() / build_crash_blue_chips().
    # ------------------------------------------------------------------------
    with sub_playbook:
        st.markdown("### 🚨 Crash Playbook - Kerangka Beli Bertahap Saat IHSG Panik")
        _kj = keadaan_ihsg_crash(fetch_ihsg_history(period="1y"))
        if _kj.get("status") == "UNKNOWN":
            st.warning("Data IHSG belum cukup utk menentukan keadaan.")
        else:
            _warna = {"PANIK": "🔴", "TURUN BERTAHAP": "🟠", "BEARISH BIASA": "🟡", "NORMAL": "🟢"}[_kj["status"]]
            pk1, pk2, pk3, pk4 = st.columns(4)
            pk1.metric("Keadaan IHSG", f"{_warna} {_kj['status']}")
            pk2.metric("IHSG", f"{_kj['close']:,.0f}", f"{_kj['ret_hari_ini']:+.2f}% hari ini")
            pk3.metric("Dari puncak 20 hari", f"{_kj['dd20']:.1f}%")
            pk4.metric("Dari puncak 1 tahun", f"{_kj['dd252']:.1f}%")
            if _kj["status"] == "PANIK":
                st.info(f"📅 Hari panik: **{_kj['panic_date'].strftime('%d %b %Y')}** ({_kj['panic_ret']:+.2f}%, close "
                        f"{_kj['panic_close']:,.0f}). Sejak itu {_kj['hari_sejak_panik']} hari bursa; close terendah "
                        f"{_kj['low_close_sejak']:,.0f}; sekarang {_kj['pct_vs_panic_close']:+.2f}% dari close hari panik.")
        st.warning("⚠️ **Kerangka keputusan, BUKAN ramalan.** Dasarnya statistik IHSG 1990-2026 (sampel kecil: 11 episode "
                   "hari panik) sbg proxy keranjang blue chip - saham individual bisa bergerak lebih dalam (BBRI -14,8% "
                   "saat IHSG -11,6%). Hasil historis bukan jaminan; masuk kecil & bertahap.")
        st.markdown("**📊 Bukti historis (beli di close hari pemicu, tahan 60 hari bursa)**")
        st.dataframe(pd.DataFrame([
            {"Situasi": "Hari panik (turun >=7% sehari)", "Episode": "11", "Median 60h": "+6,3%", "Positif": "73%",
             "Masih turun >=10% sesudahnya": "4 dari 11", "Catatan": "Beli bertahap: median +9,9%, terburuk -15,2%"},
            {"Situasi": "Turun bertahap >=12% dari puncak 20h", "Episode": "28", "Median 60h": "-3,1%", "Positif": "43%",
             "Masih turun >=10% sesudahnya": "15 dari 28", "Catatan": "TIDAK disarankan beli agresif"},
            {"Situasi": "Semua hari (pembanding)", "Episode": "-", "Median 60h": "+2,5%", "Positif": "59%",
             "Masih turun >=10% sesudahnya": "-", "Catatan": "-"}]), use_container_width=True, hide_index=True)

        st.markdown("**🧮 Rencana beli bertahap**")
        _pb1, _pb2, _pb3 = st.columns(3)
        with _pb1:
            pb_modal = st.number_input("Modal total (Rp)", value=int(total_equity_now) if total_equity_now else 100_000_000,
                                       step=5_000_000, key="pb_modal")
        with _pb2:
            pb_alok = st.number_input("Alokasi dana crash (% modal)", value=20.0, min_value=1.0, max_value=100.0, step=5.0, key="pb_alok",
                                      help="Porsi modal yg Bro SIAP tahan lewat skenario terburuk - bukan seluruh modal.")
        with _pb3:
            pb_t2 = st.number_input("Tahap 2 dipicu bila IHSG turun lagi (%)", value=5.0, min_value=2.0, max_value=15.0, step=1.0, key="pb_t2")
        _rc = rencana_crash(pb_modal, pb_alok, _kj, tahap2_turun_pct=pb_t2) if _kj.get("status") != "UNKNOWN" else {"aktif": False, "alasan": "Data IHSG belum cukup.", "dana_crash": 0}
        if not _rc["aktif"]:
            st.info(f"Rencana belum aktif - {_rc['alasan']} Dana crash yang Bro siapkan: Rp{_rc['dana_crash']:,.0f}.")
        else:
            st.dataframe(pd.DataFrame([
                {"Tahap": "1", "Nominal": f"Rp{_rc['tahap1_nominal']:,.0f}", "Pemicu": "Hari panik / sekarang (separuh dana)",
                 "Status": "Boleh dieksekusi"},
                {"Tahap": "2", "Nominal": f"Rp{_rc['tahap2_nominal']:,.0f}",
                 "Pemicu": f"IHSG close <= {_rc['tahap2_level_ihsg']:,.0f} ({pb_t2:.0f}% di bawah close hari panik)",
                 "Status": "✅ SUDAH terpicu" if _rc["tahap2_terpicu"] else "⏳ Menunggu (jangan dikejar kalau tidak terpicu)"}]),
                use_container_width=True, hide_index=True)
            st.caption(f"Rugi skenario terburuk historis hari panik (-15,2%): **Rp{_rc['rugi_terburuk_rp']:,.0f}** "
                       f"= {_rc['rugi_terburuk_pct_modal']:.1f}% dari modal. Tenggat evaluasi (~60 hari bursa): "
                       f"**{_rc['tenggat'].strftime('%d %b %Y')}**. Kalau angka rugi itu membuat Bro tidak tenang, kecilkan alokasi.")

        st.markdown("**🚪 Aturan jual (diuji di 11 episode hari panik, IHSG sbg proxy)**")
        st.dataframe(pd.DataFrame([
            {"Aturan": "Tahan 60 hari", "Median": "+6,3%", "Positif": "73%", "Terburuk": "-15,2%", "Rata2 hari": 60},
            {"Aturan": "Ambil untung +10%, else tahan 60 hari (disarankan)", "Median": "+10,7%", "Positif": "82%", "Terburuk": "-15,2%", "Rata2 hari": 28},
            {"Aturan": "Stop -10% (else 60 hari)", "Median": "+1,0%", "Positif": "55%", "Terburuk": "-12,1%", "Rata2 hari": 43},
            {"Aturan": "Stop -15% (else 60 hari)", "Median": "+2,3%", "Positif": "64%", "Terburuk": "-18,3%", "Rata2 hari": 50},
            {"Aturan": "Tahan 120 hari", "Median": "+18,3%", "Positif": "64%", "Terburuk": "-23,7%", "Rata2 hari": 120},
            {"Aturan": "Jual saat IHSG >= MA50 (maks 120 hari)", "Median": "+10,0%", "Positif": "64%", "Terburuk": "-25,1%", "Rata2 hari": 34}]),
            use_container_width=True, hide_index=True)
        st.caption("Pelajaran dari tabel: **stop sempit (-10%) MERUSAK hasil** - posisi terpotong di dasar sebelum rebound. "
                   "Pengendali risiko utamanya **ukuran posisi** (alokasi di atas), bukan stop ketat. Aturan yg paling "
                   "seimbang: **jual 1/2 posisi saat untung >=10%, sisanya tahan sampai tenggat 60 hari**. Stop darurat "
                   "(mis. -20%) atau gugurnya alasan beli (laporan keuangan buruk) tetap keputusan Bro - tidak diuji di sini. "
                   "N=11 episode: baca sbg sebaran, bukan angka pasti.")

        st.markdown("**🏦 Daftar pantau blue chip yang ikut jatuh**")
        _pc1, _pc2, _pc3 = st.columns(3)
        with _pc1:
            pb_vt = st.number_input("Min nilai transaksi 20h (Rp miliar/hari)", value=30.0, min_value=5.0, step=5.0, key="pb_vt")
        with _pc2:
            pb_drop = st.number_input("Min turun dari puncak 20 hari (%)", value=10.0, min_value=3.0, step=1.0, key="pb_drop")
        with _pc3:
            pb_maks = st.number_input("Maks dana per saham (% dana crash)", value=25.0, min_value=5.0, max_value=100.0, step=5.0, key="pb_maks")
        _bc = build_crash_blue_chips(price_data, min_value_traded=pb_vt * 1e9, min_drop_20d=pb_drop, top_n=25)
        if _bc.empty:
            st.info("Tidak ada saham likuid yang turun sesuai ambang saat ini.")
        else:
            _bc["ARB 1 Jan 2027 %"] = _bc["Harga"].map(lambda h: arb_limit_pct(h, _date_2027))
            _dana_t1 = (pb_modal * pb_alok / 100) * 0.5
            _bc["Lot Tahap 1 (maks per saham)"] = _bc["Harga"].map(lambda h: int((_dana_t1 * pb_maks / 100) // (h * 100)) if h > 0 else 0)
            dataframe_with_chart(_bc, kode_col="Kode", height=420, key="df_playbook")
            st.caption("Hanya daftar PANTAU berbasis harga & likuiditas - bukan rekomendasi beli. Cek fundamental kandidat dengan "
                       "tombol di bawah sebelum memutuskan.")
            overlay_fundamental_arb(_bc, "Kode", "Harga", "playbook")

        st.markdown("**🛡️ Saham tahan banting - turun LEBIH SEDIKIT saat IHSG turun**")
        st.caption("Skor = rata-rata return saham pada hari-hari IHSG turun >= ambang dlm jendela di bawah. **Diuji walk-forward "
                   "(335 saham, 10 th)**: sifat ini BERTAHAN ke periode berikutnya (korelasi rank +0,37), TAPI kelompok teratas "
                   "rata-rata tetap NEGATIF saat IHSG turun (-0,6%/hari vs universe -1,3%) - mereka **turun lebih sedikit, bukan "
                   "naik** (dari 12 periode IHSG turun >=3%, hanya 1 yg positif). Sebagian besar = beta rendah. Harga yg dibayar "
                   "saat IHSG NAIK (cenderung ketinggalan) belum diukur. Hari tanpa transaksi dibuang supaya saham sepi tidak "
                   "tampak 'tahan' palsu.")
        _tb1, _tb2, _tb3 = st.columns(3)
        with _tb1:
            tb_win = st.number_input("Jendela (hari bursa)", value=120, min_value=40, max_value=240, step=20, key="tb_win")
        with _tb2:
            tb_down = st.number_input("Hari IHSG turun <= (%)", value=-1.0, max_value=-0.3, min_value=-5.0, step=0.5, key="tb_down")
        with _tb3:
            tb_vt = st.number_input("Min nilai transaksi 20h (Rp miliar/hari)", value=10.0, min_value=1.0, step=5.0, key="tb_vt")
        _tb = build_saham_tahan_banting(price_data, fetch_ihsg_history(period="1y"), window=int(tb_win), down_pct=tb_down,
                                         min_value_traded=tb_vt * 1e9, top_n=25)
        if _tb.empty:
            st.info("Belum cukup hari IHSG turun di jendela ini (butuh >= 8 hari) atau tidak ada saham yg memenuhi syarat.")
        else:
            dataframe_with_chart(_tb, kode_col="Kode", height=420, key="df_tahan_banting")
            overlay_fundamental_arb(_tb, "Kode", "Harga", "tahan_banting")


# ============================================================================
# TAB 11: VALUE INVESTING PORTFOLIO (100% dari app.py asli)
# ============================================================================
with t_invest:
    st.markdown("## 🏛️ Value Investing Portfolio")
    st.caption("Analisis berbasis prinsip Warren Buffett & Benjamin Graham.")
    # Temuan audit 2026-09-12: BEDA dari tab Kandidat/Breakout/Gap/V-Shape dkk yang semua
    # sudah dibacktest histori + diberi disclaimer jujur - tab ini BELUM PERNAH diuji ke
    # data histori sama sekali (murni rumus buku Buffett/Graham dari data fundamental live
    # yfinance), tapi tampilannya (STRONG BUY/BUY berwarna, Value Score) sama percaya-diri
    # dengan sistem yang sudah tervalidasi. Diberi peringatan supaya tidak disamakan.
    st.warning("⚠️ **BELUM divalidasi backtest** - label STRONG BUY/BUY/WATCHLIST di bawah murni "
               "dari rumus buku (ROE, Debt/Equity, P/E, Margin of Safety ala Graham), BUKAN hasil "
               "uji ke data histori seperti Kandidat/Breakout/Gap/V-Shape Recovery. Cocok utk "
               "riset awal/watchlist, jangan disamakan tingkat kepercayaannya dgn sistem yg sudah "
               "tervalidasi di tab lain.")
    col_b1, col_b2, col_b3 = st.columns(3)
    with col_b1:
        buffett_min_roe = st.number_input("Min ROE (%)", value=15.0, step=1.0, key="b_roe")
        buffett_max_de = st.number_input("Max Debt/Equity", value=0.5, step=0.1, key="b_de")
    with col_b2:
        buffett_max_pe = st.number_input("Max P/E", value=20.0, step=1.0, key="b_pe")
        buffett_min_eps_g = st.number_input("Min EPS Growth 5Y (%)", value=5.0, step=1.0, key="b_epsg")
    with col_b3:
        buffett_min_mos = st.number_input("Min Margin of Safety (%)", value=25.0, step=5.0, key="b_mos")
        mode_invest = st.selectbox("Strategi", ["🎯 Deep Value (MOS tinggi)", "💎 Quality First (ROE tinggi)", "⚖️ Balanced"], index=2)
    scan_inv = st.slider("Scan saham", 50, 400, 200, key="inv_limit")
    if st.button("🔍 Cari Saham Investasi", type="primary", use_container_width=True):
        with st.spinner("Menganalisis ratusan saham dengan kriteria Buffett..."):
            import yfinance as yf
            invest_results = []
            progress = st.progress(0)
            for i, kode in enumerate(tickers[:scan_inv]):
                try:
                    t = yf.Ticker(f"{kode}.JK")
                    info = t.info
                    if not info: continue
                    price = info.get("currentPrice", info.get("regularMarketPrice", 0)); mc = info.get("marketCap", 0)
                    if price <= 0 or mc <= 0: continue
                    roe = info.get("returnOnEquity", 0) or 0; roa = info.get("returnOnAssets", 0) or 0
                    pe = info.get("trailingPE", 999); pb = info.get("priceToBook", 999)
                    de = info.get("debtToEquity", 0); de = de / 100 if de else 0
                    eps = info.get("trailingEps", 0) or 0; bvps = info.get("bookValue", 0) or 0
                    earnings_g = info.get("earningsGrowth", 0) or 0; div_yield = info.get("dividendYield", 0) or 0; payout = info.get("payoutRatio", 0) or 0; fcf = info.get("freeCashflow", 0)
                    graham = ((22.5 * eps * bvps) ** 0.5) if eps > 0 and bvps > 0 else 0
                    mos = ((graham - price) / graham * 100) if graham > 0 else -999
                    if roe * 100 < buffett_min_roe or pe > buffett_max_pe or de > buffett_max_de or earnings_g * 100 < buffett_min_eps_g or mos < buffett_min_mos: continue
                    score = min(40, max(0, mos) / 50 * 40) + min(20, roe * 100 / 20 * 20) + (min(15, (25 - pe) / 25 * 15) if pe < 25 else 0) + (min(10, (3 - pb) / 3 * 10) if pb < 3 else 0) + min(10, earnings_g * 100 / 20 * 10) + min(5, div_yield * 100)
                    rec = "🟢 STRONG BUY" if mos >= 50 and score >= 70 else ("🟡 BUY" if mos >= 25 and score >= 50 else ("🟠 WATCHLIST" if mos >= 10 else "🔴 AVOID"))
                    invest_results.append({"Kode": kode, "Nama": info.get("longName", kode)[:30], "Rekomendasi": rec, "Value Score": round(score, 1), "Harga": price, "Graham Number": round(graham, 0) if graham else None, "MOS %": round(mos, 1) if mos > -900 else None, "P/E": round(pe, 1) if pe != 999 else None, "P/B": round(pb, 1) if pb != 999 else None, "ROE %": round(roe * 100, 1) if roe else None, "ROA %": round(roa * 100, 1) if roa else None, "Debt/Eq": round(de, 2) if de else None, "EPS": round(eps, 0) if eps else None, "EPS Growth %": round(earnings_g * 100, 1) if earnings_g else None, "Div Yield %": round(div_yield * 100, 2) if div_yield else 0, "FCF (M)": round(fcf / 1e6, 0) if fcf else None, "Market Cap (T)": round(mc / 1e12, 2)})
                except: continue
                progress.progress((i + 1) / scan_inv)
            progress.empty()
            if invest_results:
                df_inv = pd.DataFrame(invest_results)
                if mode_invest == "🎯 Deep Value (MOS tinggi)": df_inv = df_inv.sort_values("MOS %", ascending=False)
                elif mode_invest == "💎 Quality First (ROE tinggi)": df_inv = df_inv.sort_values("ROE %", ascending=False)
                else: df_inv = df_inv.sort_values("Value Score", ascending=False)
                st.markdown(f"**📋 {len(df_inv)} saham lolos filter Buffett**")
                display = df_inv.copy()
                for col in ["Harga", "Graham Number", "EPS"]:
                    if col in display.columns: display[col] = display[col].map(lambda x: f"Rp{x:,.0f}" if pd.notnull(x) else "-")
                fmt_1dec = ["Value Score", "ROE %", "ROA %", "MOS %", "EPS Growth %", "Revenue Growth %", "Div Yield %", "Payout %"]
                fmt_2dec = ["P/E", "P/B", "PEG", "Debt/Eq", "Earnings Yield %", "FCF Yield %"]
                for col in fmt_1dec:
                    if col in display.columns: display[col] = display[col].map(lambda x: f"{x:.1f}".rstrip('0').rstrip('.') if pd.notnull(x) else "-")
                for col in fmt_2dec:
                    if col in display.columns: display[col] = display[col].map(lambda x: f"{x:.2f}".rstrip('0').rstrip('.') if pd.notnull(x) else "-")
                if "Market Cap (T)" in display.columns: display["Market Cap (T)"] = display["Market Cap (T)"].map(lambda x: f"{x:.2f}".rstrip('0').rstrip('.') + " T" if pd.notnull(x) else "-")
                if "FCF (M)" in display.columns: display["FCF (M)"] = display["FCF (M)"].map(lambda x: f"{x:,.0f} M" if pd.notnull(x) else "-")
                def color_rec(val):
                    if "STRONG BUY" in str(val): return "background-color: #065f46; color: white; font-weight: bold;"
                    if "BUY" in str(val): return "background-color: #16a34a; color: white;"
                    if "WATCHLIST" in str(val): return "background-color: #eab308; color: black;"
                    if "AVOID" in str(val): return "background-color: #7f1d1d; color: white;"
                    return ""
                def color_score(val):
                    try:
                        v = float(val)
                        if v >= 70: return "background-color: #065f46; color: white; font-weight: bold;"
                        elif v >= 50: return "background-color: #16a34a; color: white;"
                        elif v >= 30: return "background-color: #eab308; color: black;"
                        else: return "background-color: #7f1d1d; color: white;"
                    except: return ""
                styler = display.style
                if "Rekomendasi" in display.columns: styler = styler.map(color_rec, subset=["Rekomendasi"])
                if "Value Score" in display.columns: styler = styler.map(color_score, subset=["Value Score"])
                st.dataframe(styler, use_container_width=True, hide_index=True, height=500)
                st.download_button("⬇️ Download Value Portfolio", to_excel_bytes(df_inv), file_name=f"value_portfolio_{datetime.now().strftime('%Y%m%d')}.xlsx", mime=XLSX_MIME)
                st.divider()
                st.markdown("### 📊 Ringkasan Portofolio Value")
                r1, r2, r3, r4 = st.columns(4)
                strong = len(df_inv[df_inv["Rekomendasi"] == "🟢 STRONG BUY"])
                buy = len(df_inv[df_inv["Rekomendasi"] == "🟡 BUY"])
                watch = len(df_inv[df_inv["Rekomendasi"] == "🟠 WATCHLIST"])
                r1.metric("STRONG BUY", strong); r2.metric("BUY", buy); r3.metric("WATCHLIST", watch); r4.metric("Rata-rata MOS", f"{df_inv['MOS %'].mean():.1f}%")
                fig_cat = go.Figure(data=[go.Pie(labels=["STRONG BUY", "BUY", "WATCHLIST"], values=[strong, buy, watch], hole=0.4, marker_colors=["#16a34a", "#eab308", "#f97316"])])
                fig_cat.update_layout(height=250, template="plotly_dark", showlegend=True, margin=dict(l=10, r=10, t=10, b=10), title="Distribusi Rekomendasi")
                st.plotly_chart(fig_cat, use_container_width=True)
                st.divider()
                st.markdown("### ✅ Buffett Checklist\n1. **ROE > 15%**\n2. **Debt/Equity < 0.5**\n3. **P/E < 20**\n4. **Margin of Safety > 25%**\n5. **EPS Growth konsisten**\n6. **Dividend (opsional)**")
            else: st.info("Tidak ada saham yang lolos kriteria Buffett. Coba longgarkan filter.")

# ============================================================================
# TAB 12: IHSG ANALYSIS (Dari app_premium_complete.py)
# ============================================================================
with t_ihsg:
    st.markdown("## 📊 IHSG Analysis — Gann Square of 9 + Time Cycle")
    st.caption("Analisis matematis berbasis W.D. Gann & Astronacci. Auto-detect pivot low/high dari data historis.")
    if ihsg_gann_data is None:
        st.warning("Data IHSG tidak tersedia untuk analisis Gann.")
    else:
        g = ihsg_gann_data['gann']; c = ihsg_gann_data['current']; h = ihsg_gann_data['high_1y']; l = ihsg_gann_data['low_1y']
        pl_idx, pl_price = ihsg_gann_data['pivot_low']; ph_idx, ph_price = ihsg_gann_data['pivot_high']
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("IHSG", f"{c:,.0f}"); m2.metric("1Y High", f"{h:,.0f}"); m3.metric("1Y Low", f"{l:,.0f}")
        m4.metric("Recovery", f"{((c-l)/l*100):+.1f}%"); m5.metric("From High", f"-{((h-c)/h*100):.1f}%")
        st.divider()
        st.warning("⚠️ **Sudah diuji secara historis** (IHSG 10 tahun, forward return 5 hari): menyentuh "
                   "level Resistance di bawah rata-rata return sesudahnya +0.123% (baseline semua hari "
                   "+0.056%) - BUKAN turun/reversal seperti prediksi teori Gann. Menyentuh level Support "
                   "rata-rata -0.004% - BUKAN naik seperti prediksinya. Arahnya malah TERBALIK dari teori,"
                   " dan levelnya sendiri tersentuh 55-66% dari SEMUA hari (karena dihitung selalu dekat "
                   "harga kemarin) - jadi bukan level istimewa. Anggap ini referensi angka bulat/psikologis "
                   "biasa, bukan level dengan bukti statistik.")
        gcol1, gcol2 = st.columns([1, 1.5])
        with gcol1:
            st.markdown("### 🔷 Gann Square of 9 Levels")
            st.markdown("**📈 Resistance**")
            for k, v in g['resistance'].items():
                color = "#f87171" if v > c else "#4ade80"; status = "⬆️ ABOVE" if v > c else "✅ CROSSED"
                st.markdown(f"<div style='display:flex;justify-content:space-between;background:#0f172a;padding:6px 10px;border-radius:6px;margin-bottom:4px;'><span style='color:#94a3b8;font-size:12px;'>{k}</span><span style='color:{color};font-weight:600;font-size:13px;'>{v:,.0f} {status}</span></div>", unsafe_allow_html=True)
            st.markdown("**📉 Support**")
            for k, v in g['support'].items():
                color = "#4ade80" if v < c else "#f87171"; status = "⬇️ BELOW" if v < c else "⚠️ BROKEN"
                st.markdown(f"<div style='display:flex;justify-content:space-between;background:#0f172a;padding:6px 10px;border-radius:6px;margin-bottom:4px;'><span style='color:#94a3b8;font-size:12px;'>{k}</span><span style='color:{color};font-weight:600;font-size:13px;'>{v:,.0f} {status}</span></div>", unsafe_allow_html=True)
        with gcol2:
            st.markdown("### 📈 IHSG Chart dengan Gann Levels")
            if not ihsg_hist.empty:
                fig_ihsg = go.Figure()
                # TANPA fill='tozeroy' - itu yang dulu memaksa sumbu Y ikut turun sampai 0,
                # menekan pergerakan IHSG (5.000-7.200) jadi pita tipis di atas dan level
                # Gann/pivot sulit terbaca. Chart index/harga (beda dgn bar chart perbandingan
                # nilai) standarnya di-zoom ke rentang datanya, bukan mulai dari 0 - sama
                # seperti TradingView/Bloomberg.
                fig_ihsg.add_trace(go.Scatter(x=ihsg_hist.index, y=ihsg_hist['Close'], mode='lines', name='IHSG Close', line=dict(color='#38bdf8', width=1.5)))
                colors_r = ['#f87171', '#ef4444', '#dc2626', '#991b1b']; colors_s = ['#4ade80', '#22c55e', '#16a34a', '#15803d']
                for i, (k, v) in enumerate(g['resistance'].items()): fig_ihsg.add_hline(y=v, line_dash="dash", line_color=colors_r[i], annotation_text=f"{k} {v:,.0f}", annotation_position="right")
                for i, (k, v) in enumerate(g['support'].items()): fig_ihsg.add_hline(y=v, line_dash="dash", line_color=colors_s[i], annotation_text=f"{k} {v:,.0f}", annotation_position="right")
                fig_ihsg.add_annotation(x=pl_idx, y=pl_price, text="📉 PIVOT LOW", showarrow=True, arrowhead=2, arrowcolor="#f87171", font=dict(color="#f87171", size=11), ay=40)
                fig_ihsg.add_annotation(x=ph_idx, y=ph_price, text="📈 PIVOT HIGH", showarrow=True, arrowhead=2, arrowcolor="#4ade80", font=dict(color="#4ade80", size=11), ay=-40)
                # Rentang sumbu Y: zoom ke harga+level Gann+pivot yang benar-benar relevan,
                # dengan sedikit padding (0.5%) - bukan dari 0.
                y_candidates = [ihsg_hist['Close'].min(), ihsg_hist['Close'].max(), pl_price, ph_price,
                                 *g['resistance'].values(), *g['support'].values()]
                y_lo, y_hi = min(y_candidates), max(y_candidates)
                y_pad = (y_hi - y_lo) * 0.05 if y_hi > y_lo else y_hi * 0.02
                fig_ihsg.update_layout(height=450, template="plotly_dark", margin=dict(l=10, r=10, t=30, b=10),
                                        yaxis_title="IHSG", yaxis=dict(range=[y_lo - y_pad, y_hi + y_pad]),
                                        showlegend=False, hovermode="x unified")
                st.plotly_chart(fig_ihsg, use_container_width=True)
        st.divider()
        st.markdown("### ⏰ Time Cycle Analysis")
        st.warning("⚠️ **Sudah diuji secara historis** (IHSG 10 tahun, 154 pivot terdeteksi): hari-hari "
                   "Gann Cycle (30/45/60/.../720 hari) & Fibonacci Cycle (8/13/21/.../610 hari) sesudah "
                   "sebuah pivot ternyata TIDAK lebih sering bertepatan dengan reversal dibanding hari "
                   "acak manapun (Gann 40.3%, Fibonacci 40.4%, hari acak 42.9%, baseline semua hari "
                   "42.6% - semuanya setara, bukan Gann/Fib yang menang). Anggap fitur ini eksploratif "
                   "berbasis numerologi klasik Gann, BUKAN sinyal dengan bukti statistik untuk IHSG.")
        with st.expander("ℹ️ Fungsi & cara membaca tabel Time Cycle (ini 'time trading' ala Astronacci)", expanded=False):
            st.markdown(
                "**Apa ini?** Ini versi 'time trading' yang dipakai komunitas seperti Astronacci: dari titik balik "
                "(pivot) terakhir, dihitung HARI KALENDER ke depan memakai angka **Fibonacci** (8, 13, 21, 34, 55, 89...) "
                "dan **Gann** (30, 45, 60, 90, 120...). Tanggal hasil hitungannya dianggap 'rawan pembalikan arah'.\n\n"
                "**Kolom**: `source` = dihitung dari Pivot Low/High terakhir; `type` = metode (Fibonacci/Gann); `days` = "
                "angka hari dari pivot; `date` = tanggal hasil; `days_from_now` = berapa hari lagi; `Status` = seberapa dekat "
                "(merah <7 hari, oranye minggu ini, hijau masih jauh). **Pivot Low** = titik terendah terakhir IHSG, "
                "**Pivot High** = titik tertinggi terakhir. Baris 'DEKAT' berarti tanggal itu tinggal beberapa hari lagi.\n\n"
                "**Cara pakai yang jujur**: hanya sebagai penanda 'tanggal untuk lebih waspada/mengecek ulang', BUKAN sinyal "
                "beli atau jual. **Hasil uji kami**: (1) IHSG 10 tahun, 154 pivot - hari Gann/Fibonacci tidak lebih sering "
                "bertepatan dengan reversal dibanding hari acak. (2) **336 saham x 10 tahun (~205 ribu kejadian)**: setelah "
                "pivot low, peluang harga naik pada hari Fibonacci = **43%** (5 hari), sama dengan hari non-Fibonacci "
                "(43%) dan jauh dari klaim 70%; diuji dengan hitungan hari bursa maupun hari kalender. Manajemen risiko "
                "(stop loss, batas waktu tahan, kunci untung) di sistem ini yang terbukti berguna, bukan tanggal siklusnya.")
        # GRAFIK GARIS SIKLUS (2026-11-16) - user kirim screenshot tabel Time Cycle: "cara Prof Gema Astronacci buat 2 garis
        # vertikal utk tanggal exit & masuk... apakah ini maksud gambar ada". Tabel = daftar tanggal; grafik ini menaruhnya
        # sbg garis vertikal di candle IHSG (tampilan saja - uji: tanggal siklus TIDAK memberi edge, README > "Uji Versi
        # Mekanis Dua Garis"). Pivot bisa DIPILIH krn tanggal bergeser tergantung pivot (mis. low baru 4 Nov 2026).
        with st.expander("📈 Grafik IHSG + garis tanggal siklus (cara 'dua garis vertikal' ala Astronacci)", expanded=False):
            _gh = fetch_ihsg_history(period="1y")
            _sp = status_pivot_low(_gh)
            _opsi = ["Pivot Low di tabel (terkonfirmasi)", "Low terendah terbaru", "Pivot High di tabel", "Tanggal sendiri"]
            _cg1, _cg2, _cg3 = st.columns([2, 2, 1])
            with _cg1:
                _pilih = st.radio("Hitung dari", _opsi, key="cg_acuan")
            with _cg2:
                _jenis = st.multiselect("Jenis siklus", ["Fibonacci", "Gann"], default=["Fibonacci", "Gann"], key="cg_jenis")
                _tgl_sendiri = st.date_input("Tanggal sendiri (bila dipilih)", value=(_sp["tanggal"].date() if _sp else datetime.now().date()), key="cg_tgl")
            with _cg3:
                _hor = st.number_input("Ke depan (hari)", value=60, min_value=15, max_value=200, step=15, key="cg_hor")
            if _pilih == _opsi[0]:
                _acuan, _hrg = pl_idx, pl_price
            elif _pilih == _opsi[1]:
                _acuan, _hrg = (_sp["tanggal"], _sp["harga"]) if _sp else (pl_idx, pl_price)
            elif _pilih == _opsi[2]:
                _acuan, _hrg = ph_idx, ph_price
            else:
                _acuan, _hrg = pd.Timestamp(_tgl_sendiri), None
            _acuan = pd.Timestamp(_acuan)
            if _sp:
                if _sp["terkonfirmasi"]:
                    st.caption(f"✅ Low terendah terbaru {_sp['tanggal'].strftime('%d %b %Y')} @ {_sp['harga']:,.0f} sudah TERKONFIRMASI "
                               f"({_sp['hari_sejak']} hari bursa tanpa low lebih rendah).")
                else:
                    st.warning(f"⚠️ Low terendah terbaru {_sp['tanggal'].strftime('%d %b %Y')} @ {_sp['harga']:,.0f} BELUM terkonfirmasi - "
                               f"baru {_sp['hari_sejak']} hari bursa sejak itu (butuh 10, kurang {_sp['kurang']}). Kalau IHSG bikin low baru, "
                               "tanggal siklus dari titik ini ikut bergeser. Tabel di atas memakai pivot terkonfirmasi yg lebih lama.")
                if _pilih == _opsi[0] and pd.Timestamp(_sp["tanggal"]) > _acuan:
                    st.info(f"ℹ️ Pivot di tabel ({_acuan.strftime('%d %b %Y')}) BUKAN low terendah terbaru - IHSG sudah membuat low lebih rendah "
                            f"pada {_sp['tanggal'].strftime('%d %b %Y')}. Coba pilihan 'Low terendah terbaru' utk membandingkan.")
            _sik = tanggal_siklus(_acuan, tuple(_jenis), int(_hor))
            if not _gh.empty:
                _cd = _gh.tail(100)
                _fg = go.Figure(go.Candlestick(x=_cd.index, open=_cd["Open"], high=_cd["High"], low=_cd["Low"], close=_cd["Close"],
                                               name="IHSG", increasing_line_color="#4ade80", decreasing_line_color="#f87171"))
                _warna = {"Fibonacci": "#38bdf8", "Gann": "#fb923c"}
                _y0, _y1 = float(_cd["Low"].min()) * 0.98, float(_cd["High"].max()) * 1.02
                for _i, _c in enumerate(_sik):
                    _x = pd.Timestamp(_c["Tanggal"])
                    _fg.add_shape(type="line", x0=_x, x1=_x, y0=_y0, y1=_y1, line=dict(color=_warna[_c["Jenis"]], width=1, dash="dot"))
                    _fg.add_annotation(x=_x, y=_y1 if _i % 2 == 0 else _y0, text=f"{_c['Jenis'][:3]} {_c['Hari']}", showarrow=False,
                                       font=dict(size=9, color=_warna[_c["Jenis"]]), yshift=8 if _i % 2 == 0 else -8)
                if _hrg:
                    _fg.add_trace(go.Scatter(x=[_acuan], y=[_hrg], mode="markers+text", text=["acuan"], textposition="bottom center",
                                             marker=dict(size=10, color="#facc15", symbol="triangle-up"), name="Pivot acuan"))
                _fg.update_layout(height=460, template="plotly_dark", xaxis_rangeslider_visible=False, margin=dict(l=10, r=10, t=30, b=10),
                                  yaxis=dict(range=[_y0, _y1]), showlegend=False,
                                  xaxis=dict(range=[_cd.index.min(), pd.Timestamp(datetime.now().date()) + pd.Timedelta(days=int(_hor) + 5)]))
                st.plotly_chart(_fg, use_container_width=True)
            if _sik:
                _tb = pd.DataFrame(_sik)
                _tb["Tanggal"] = _tb["Tanggal"].map(lambda d: d.strftime("%d %b %Y"))
                _tb["Hari Bursa"] = _tb.apply(lambda r: "-" if r["Nama Hari"] not in ("Sabtu", "Minggu") else r["Hari Bursa"].strftime("%a %d %b"), axis=1)
                st.dataframe(_tb.rename(columns={"Hari Bursa": "Bursa buka lagi"}), use_container_width=True, hide_index=True)
            else:
                st.info("Tidak ada tanggal siklus dalam rentang ini.")
            st.caption("📌 **Cara membaca**: garis putus-putus = tanggal hasil hitungan hari KALENDER dari titik acuan (biru Fibonacci, "
                       "oranye Gann). Dua garis berdekatan ala Astronacci = 'waspada/keluar' di garis pertama, 'masuk bila ada candle hijau "
                       "penutupan' di garis kedua - itu tafsiran mereka, bukan keluaran sistem ini. Garis yg jatuh di Sabtu/Minggu: bursa buka "
                       "lagi hari Senin (libur nasional belum dihitung). **Hasil uji**: kombinasi 'keluar di garis 1, masuk di garis 2 saat candle "
                       "hijau' tidak lebih baik dari tanggal acak (336 saham, 10 th). Pakai sbg penanda cek ulang, bukan sinyal.")
        tc_col1, tc_col2 = st.columns(2)
        with tc_col1: st.markdown(f"**📉 Dari Pivot Low**<br><span style='font-size:12px;color:#94a3b8;'>{pl_idx.strftime('%d %b %Y') if hasattr(pl_idx, 'strftime') else str(pl_idx)} @ {pl_price:,.0f}</span>", unsafe_allow_html=True)
        with tc_col2: st.markdown(f"**📈 Dari Pivot High**<br><span style='font-size:12px;color:#94a3b8;'>{ph_idx.strftime('%d %b %Y') if hasattr(ph_idx, 'strftime') else str(ph_idx)} @ {ph_price:,.0f}</span>", unsafe_allow_html=True)
        if isinstance(ph_idx, pd.Timestamp): ph_date = ph_idx.to_pydatetime()
        else: ph_date = datetime.now() - timedelta(days=60)
        cycles_high = GannSquareOf9.time_cycle_analysis(ph_date, ph_price)
        upcoming_high = [c for c in cycles_high if not c['passed'] and c['days_from_now'] <= 90]
        all_cycles = []
        for c_cycle in ihsg_gann_data['cycles']:
            c_copy = c_cycle.copy(); c_copy['source'] = 'Pivot Low'; all_cycles.append(c_copy)
        for c_cycle in upcoming_high[:5]:
            c_copy = c_cycle.copy(); c_copy['source'] = 'Pivot High'; all_cycles.append(c_copy)
        all_cycles.sort(key=lambda x: x['days_from_now'])
        if all_cycles:
            combined_df = pd.DataFrame(all_cycles)
            combined_df['Status'] = combined_df['days_from_now'].apply(lambda x: "🔴 HARI INI" if x == 0 else ("🟠 DEKAT (<7h)" if x <= 7 else ("🟡 MINGGU INI" if x <= 14 else "🟢 AKAN DATANG")))
            styler_comb = combined_df[['source', 'type', 'days', 'date', 'days_from_now', 'Status']].style
            styler_comb = styler_comb.map(lambda val: "background-color:#7f1d1d;color:#fca5a5;font-weight:bold;" if "HARI INI" in val else ("background-color:#7c2d12;color:#fdba74;font-weight:bold;" if "DEKAT" in val else "background-color:#713f12;color:#fde047;" if "MINGGU" in val else "background-color:#0f172a;color:#94a3b8;"), subset=['Status'])
            st.dataframe(styler_comb, use_container_width=True, hide_index=True, height=280)
            same_day = {}
            for c_cycle in all_cycles:
                if c_cycle['days_from_now'] <= 14:
                    d = c_cycle['date']
                    if d not in same_day: same_day[d] = []
                    same_day[d].append(c_cycle)
            convergences = {k: v for k, v in same_day.items() if len(v) >= 2}
            if convergences:
                st.markdown("### ⚠️ CONVERGENCE ALERT")
                st.caption("Beberapa time cycle bertemu di tanggal yang sama — volatilitas ekstrem kemungkinan besar!")
                for date, items in sorted(convergences.items()):
                    sources = ", ".join([f"{i['source']} ({i['type']} {i['days']}D)" for i in items])
                    st.markdown(f"🔴 **{date}** ({items[0]['days_from_now']} hari lagi): {sources}")
        else: st.info("Tidak ada time cycle dalam 90 hari ke depan.")
        st.divider()
        tc1, tc2 = st.columns([2, 1])
        with tc1:
            cycles = ihsg_gann_data['cycles']
            if cycles:
                cycle_df = pd.DataFrame(cycles[:10])
                cycle_df['Status'] = cycle_df['days_from_now'].apply(lambda x: "🔴 HARI INI" if x == 0 else ("🟠 DEKAT (<7h)" if x <= 7 else ("🟡 MINGGU INI" if x <= 14 else "🟢 AKAN DATANG")))
                styler = cycle_df[['type', 'days', 'date', 'days_from_now', 'Status']].style
                styler = styler.map(lambda val: "background-color:#7f1d1d;color:#fca5a5;font-weight:bold;" if "HARI INI" in val else ("background-color:#7c2d12;color:#fdba74;font-weight:bold;" if "DEKAT" in val else "background-color:#713f12;color:#fde047;" if "MINGGU" in val else "background-color:#0f172a;color:#94a3b8;"), subset=['Status'])
                st.dataframe(styler, use_container_width=True, hide_index=True, height=350)
            else: st.info("Tidak ada time cycle dalam 90 hari ke depan.")
        with tc2:
            st.markdown("**📊 Signal Meter**")
            pos = ihsg_gann_data['position_pct']; rsi = ihsg_gann_data['rsi_approx']
            st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:12px;margin-bottom:10px;"><div style="font-size:11px;color:#94a3b8;margin-bottom:4px;">Position in Range</div><div style="background:#0f172a;border-radius:4px;height:20px;overflow:hidden;"><div style="background:linear-gradient(90deg,#f87171,#fbbf24,#4ade80);width:{pos}%;height:100%;border-radius:4px;"></div></div><div style="text-align:right;font-size:12px;color:#38bdf8;font-weight:600;">{pos:.1f}%</div></div>""", unsafe_allow_html=True)
            st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:12px;margin-bottom:10px;"><div style="font-size:11px;color:#94a3b8;margin-bottom:4px;">RSI (Approx)</div><div style="background:#0f172a;border-radius:4px;height:20px;overflow:hidden;"><div style="background:linear-gradient(90deg,#f87171,#fbbf24,#4ade80);width:{rsi}%;height:100%;border-radius:4px;"></div></div><div style="text-align:right;font-size:12px;color:#38bdf8;font-weight:600;">{rsi:.1f}</div></div>""", unsafe_allow_html=True)
            st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:12px;border-left:4px solid #fbbf24;"><div style="font-size:12px;color:#fbbf24;font-weight:700;margin-bottom:4px;">{ihsg_gann_data['bias']}</div><div style="font-size:11px;color:#94a3b8;">{'⚠️ Time cycle aktif — volatilitas tinggi' if ihsg_gann_data['cycle_alert'] else '⏳ Pantau breakout level kunci'}</div></div>""", unsafe_allow_html=True)
        st.divider()
        st.markdown("### 🎯 Trading Recommendation")
        rcol1, rcol2, rcol3 = st.columns(3)
        with rcol1:
            st.markdown("**🟢 BUY Signal**")
            buy_conditions = []
            if c < g['support']['S1_45°'] * 1.01: buy_conditions.append("✅ Di dekat Support Gann")
            if ihsg_gann_data['rsi_approx'] < 35: buy_conditions.append("✅ RSI Oversold")
            if ihsg_gann_data['cycle_alert'] and any(x['days_from_now'] == 0 for x in cycles[:3]): buy_conditions.append("⚠️ Time Cycle Hari Ini — tunggu konfirmasi")
            if not buy_conditions: buy_conditions.append("❌ Belum ada sinyal beli kuat")
            for bc in buy_conditions: st.markdown(f"<div style='font-size:12px;color:#cbd5e1;margin-bottom:4px;'>{bc}</div>", unsafe_allow_html=True)
        with rcol2:
            st.markdown("**🔴 SELL / CUT LOSS Signal**")
            sell_conditions = []
            if c > g['resistance']['R1_45°'] * 0.99: sell_conditions.append("⚠️ Dekat Resistance — jangan FOMO beli")
            if c < g['support']['S3_180°']: sell_conditions.append("❌ Break Support Major — consider cut loss")
            if ihsg_gann_data['rsi_approx'] > 70: sell_conditions.append("⚠️ RSI Overbought — profit taking zone")
            if not sell_conditions: sell_conditions.append("⏳ Belum ada sinyal jual kuat")
            for sc in sell_conditions: st.markdown(f"<div style='font-size:12px;color:#cbd5e1;margin-bottom:4px;'>{sc}</div>", unsafe_allow_html=True)
        with rcol3:
            st.markdown("**📋 Action Plan**")
            st.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;border:1px solid #334155;"><div style="font-size:12px;color:#94a3b8;line-height:1.6;">1. <b>Entry:</b> Tunggu break above R1 ({g['resistance']['R1_45°']:,.0f}) dengan volume<br>2. <b>Stop Loss:</b> Di bawah S2 ({g['support']['S2_90°']:,.0f})<br>3. <b>Target:</b> R3 ({g['resistance']['R3_180°']:,.0f}) atau R4 ({g['resistance']['R4_360°']:,.0f})<br>4. <b>Risiko:</b> Jangan all-in saat time cycle aktif</div></div>""", unsafe_allow_html=True)
        st.divider()
        st.caption("🔮 **Disclaimer:** Gann & Time Cycle adalah probabilitas, bukan ramalan pasti. Selalu gunakan stop loss dan manajemen risiko.")

        # ------------------------------------------------------------------------
        # Efek Musiman (Seasonality) - beda kelas dgn Gann/Time Cycle di atas: ini pola
        # NYATA dari data harga historis (bukan numerologi), diminta user setelah nonton
        # klaim "Juli selalu hijau" di YouTube - dicek dulu ke 36 tahun data IHSG asli
        # (1990-sekarang) sebelum dibangun, ternyata BENAR ada tendensi (bukan "selalu",
        # tapi Juli 67.6% tahun hijau - salah satu yang terkuat, walau Desember lebih
        # kuat lagi 86.1%). Lihat README > "Efek Musiman".
        st.divider()
        st.markdown("### 📅 Efek Musiman IHSG (Seasonality)")
        ihsg_long = fetch_ihsg_history(period="max")
        season = ihsg_seasonality(ihsg_long)
        if season.empty:
            st.info("Data historis panjang belum tersedia utk analisis musiman.")
        else:
            st.caption(f"Return bulanan rata-rata per bulan kalender, dari {int(season['n_tahun'].max())} "
                       "tahun histori IHSG (1990-sekarang). Pola NYATA dari data harga asli - bukan "
                       "numerologi seperti Gann/Astronacci - TAPI ~36 titik data per bulan itu kecil, "
                       "jadi win rate mentah bisa menyesatkan. Kolom Signifikansi (t-test + cek "
                       "konsistensi paruh 1 vs paruh 2 sejarah) memisahkan mana yang benar-benar valid.")

            def _label_signifikansi(p, konsisten):
                if pd.isna(p):
                    return "⚪ N/A"
                if p < 0.05 and konsisten:
                    return "🟢 Signifikan & konsisten"
                if p < 0.10:
                    return "🟡 Ada tendensi, tapi tidak konsisten" if not konsisten else "🟡 Marginal (p<0.10)"
                return "⚪ Tidak signifikan"

            bulan_ini_idx = datetime.now().month - 1
            bulan_ini = season.iloc[bulan_ini_idx]
            sig_label = _label_signifikansi(bulan_ini["p_value"], bulan_ini["split_half_konsisten"])
            st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid #334155;margin-bottom:12px;"><div style="font-size:12px;color:#94a3b8;">BULAN INI: {bulan_ini['Bulan'].upper()}</div><div style="font-size:16px;font-weight:700;color:#38bdf8;margin-top:4px;">{sig_label}</div><div style="font-size:12px;color:#cbd5e1;margin-top:4px;">Rata-rata return: {bulan_ini['avg_return']:+.1f}% &middot; Win rate: {bulan_ini['win_rate']:.1f}% dari {int(bulan_ini['n_tahun'])} tahun &middot; p-value: {bulan_ini['p_value']:.3f}</div></div>""", unsafe_allow_html=True)

            season_disp = season.copy()
            season_disp["Signifikansi"] = season_disp.apply(lambda r: _label_signifikansi(r["p_value"], r["split_half_konsisten"]), axis=1)
            season_disp["avg_return"] = season_disp["avg_return"].map(lambda x: f"{x:+.1f}%")
            season_disp["win_rate"] = season_disp["win_rate"].map(lambda x: f"{x:.1f}%")
            season_disp["p_value"] = season_disp["p_value"].map(lambda x: f"{x:.3f}" if pd.notna(x) else "-")
            season_disp = season_disp[["Bulan", "avg_return", "win_rate", "n_tahun", "p_value", "Signifikansi"]]
            season_disp.columns = ["Bulan", "Rata-rata Return", "Win Rate", "N Tahun", "p-value", "Signifikansi"]
            def _highlight_bulan_ini(row):
                return ["background-color:#1e3a5f;font-weight:bold;" if row.name == bulan_ini_idx else "" for _ in row]
            st.dataframe(season_disp.style.apply(_highlight_bulan_ini, axis=1), use_container_width=True, hide_index=True, height=460)
            st.caption("🔬 **Kenapa cuma 2 bulan lolos signifikansi**: dari 36 tahun data, uji t-test 1-sample "
                       "cuma Desember (p<0.001) dan Juli (p=0.052, marginal) yang beda nyata dari nol secara "
                       "statistik - 10 bulan lain kelihatan punya tendensi di angka mentah tapi bisa jadi "
                       "kebetulan. Bahkan Juli TIDAK konsisten kalau dipecah dua: paruh 1990-2007 win rate "
                       "cuma 50% (lempar koin), paruh 2008-2026 baru 84% - efek 'Juli hijau' itu seluruhnya "
                       "ditarik oleh 18 tahun terakhir, bukan pola sepanjang sejarah. Desember konsisten di "
                       "kedua paruh (83% & 89%).")
            st.caption("⚠️ **Bukan sinyal trading otomatis** - ini referensi musiman utk pertimbangan tambahan "
                       "Bro sendiri, BUKAN dimasukkan ke logika Score/Signal/Rekomendasi sistem (belum diuji "
                       "cukup ketat sbg strategi trading, beda dgn filter regime IHSG > MA50 yang sudah "
                       "divalidasi lewat backtest realistis + out-of-sample).")

        # ------------------------------------------------------------------------
        # Gap IHSG (2026-09-01, user cerita "gap terisi" bikin dia lebih tenang & sabar
        # saat floating loss, minta ditampilkan) - MURNI INFO/konteks psikologis, BUKAN
        # sinyal beli/jual (diuji 36 tahun histori: gap BUKAN target istimewa - level
        # harga acak malah terisi lebih cepat/sering di semua horizon, README > "Analisis
        # Gap IHSG (fill rate)") - caption di bawah menyampaikan itu apa adanya, supaya
        # ketenangannya berdasar data yang benar ("biasanya akhirnya terisi"), bukan
        # ilusi "gap = target pasti tercapai".
        st.divider()
        st.markdown("### 🕳️ Gap IHSG - Fill Rate & Gap yang Masih Terbuka")
        gap_stats = ihsg_gap_fill_stats(ihsg_long)
        open_gaps = detect_open_ihsg_gaps(ihsg_long)
        gb = gap_stats["Gabungan"]
        if gb["n"] > 0:
            st.caption(f"Dari {gb['n']} gap IHSG sepanjang histori ({int(gap_stats['NAIK']['n'])} NAIK, "
                       f"{int(gap_stats['TURUN']['n'])} TURUN): median waktu sampai terisi "
                       f"**{gb['median_hari']:.0f} hari bursa**. **Bukan sinyal trading** - level harga "
                       "acak (bukan gap) justru terisi LEBIH cepat & lebih sering di semua horizon waktu "
                       "(dicek terpisah, README > \"Analisis Gap IHSG\"), jadi gap bukan \"target "
                       "istimewa\" - tapi karakter IHSG memang cenderung akhirnya melewati lagi harga-harga "
                       "lama, bukan cuma menjauh selamanya. Berguna sbg konteks saat floating loss & acuan "
                       "jangka panjang, bukan alasan menambah posisi atau menunggu target pasti tercapai.")
            fill_rate_rows = []
            for label, _ in [("~1 bulan", 20), ("~3 bulan", 60), ("~6 bulan", 120), ("~1 tahun", 250),
                              ("Selamanya (s.d. data terakhir)", None)]:
                fill_rate_rows.append({
                    "Horizon": label,
                    "Gap NAIK": f"{gap_stats['NAIK'][label]:.1f}%" if gap_stats['NAIK'][label] is not None else "-",
                    "Gap TURUN": f"{gap_stats['TURUN'][label]:.1f}%" if gap_stats['TURUN'][label] is not None else "-",
                    "Gabungan": f"{gb[label]:.1f}%" if gb[label] is not None else "-",
                })
            st.dataframe(pd.DataFrame(fill_rate_rows), use_container_width=True, hide_index=True)
        st.markdown("#### Gap yang Masih Terbuka Sekarang")
        if open_gaps.empty:
            st.info("Tidak ada gap yang masih terbuka dalam ~2 tahun terakhir.")
        else:
            harga_ihsg_now = float(ihsg_long["Close"].iloc[-1])
            open_gaps_disp = open_gaps.sort_values("Tanggal", ascending=False).copy()
            open_gaps_disp["Jarak dari Harga Sekarang"] = open_gaps_disp["Level"].map(
                lambda lvl: f"{(lvl - harga_ihsg_now) / harga_ihsg_now * 100:+.1f}%")
            open_gaps_disp["Tanggal"] = open_gaps_disp["Tanggal"].dt.strftime("%d %b %Y")
            open_gaps_disp["Level"] = open_gaps_disp["Level"].map(lambda x: f"{x:,.0f}")
            st.dataframe(open_gaps_disp, use_container_width=True, hide_index=True, height=min(400, 50 + 35 * len(open_gaps_disp)))

# ============================================================================
# TAB 13: CORRELATION MATRIX (Dari app_premium_complete.py)
# ============================================================================
with t_corr:
    st.markdown("## 🔗 Correlation Matrix — Diversifikasi Portofolio")
    st.caption("Korelasi antar saham (60 hari). Hindari saham dengan korelasi >0.80 untuk diversifikasi optimal.")
    corr_limit = st.slider("Jumlah saham untuk analisis korelasi", 10, 100, 30, key="corr_limit")
    corr_tickers = []
    if not table.empty:
        buy_signals = table[table["Signal"].isin(["STRONG BUY", "BUY"])]["Kode"].tolist()[:15]
        corr_tickers.extend(buy_signals)
    remaining = [t for t in tickers if t not in corr_tickers]
    corr_tickers.extend(remaining[:corr_limit - len(corr_tickers)])
    corr_tickers = list(dict.fromkeys(corr_tickers))[:corr_limit]
    if st.button("🔍 Hitung Correlation Matrix", type="primary", use_container_width=True, key="btn_corr"):
        with st.spinner(f"Menghitung korelasi {len(corr_tickers)} saham..."):
            corr_df = correlation_matrix(price_data, corr_tickers, period=60)
            if corr_df is not None and not corr_df.empty:
                fig_corr = go.Figure(data=go.Heatmap(z=corr_df.values, x=corr_df.columns, y=corr_df.index, colorscale=[[0, "#dc2626"], [0.3, "#f87171"], [0.5, "#1e293b"], [0.7, "#4ade80"], [1, "#16a34a"]], zmid=0, text=np.round(corr_df.values, 2), texttemplate="%{text}", textfont={"size": 9}, hovertemplate="%{x} vs %{y}<br>Correlation: %{z:.3f}<extra></extra>"))
                fig_corr.update_layout(height=600, template="plotly_dark", margin=dict(l=10, r=10, t=30, b=10), title="📊 60-Day Correlation Heatmap")
                st.plotly_chart(fig_corr, use_container_width=True)
                high_corr = []
                for i in range(len(corr_df.columns)):
                    for j in range(i+1, len(corr_df.columns)):
                        val = corr_df.iloc[i, j]
                        if abs(val) > 0.80: high_corr.append({"Saham A": corr_df.columns[i], "Saham B": corr_df.columns[j], "Korelasi": round(val, 3), "Risk": "⚠️ TINGGI — Jangan beli bersamaan" if val > 0.85 else "🟡 Waspada"})
                if high_corr:
                    st.markdown("### ⚠️ Pasang Saham dengan Korelasi Tinggi")
                    st.caption("Hindari membeli saham-saham ini bersamaan karena bergerak searah.")
                    st.dataframe(pd.DataFrame(high_corr), use_container_width=True, hide_index=True)
                else: st.success("✅ Tidak ada pasang saham dengan korelasi >0.80 — portofolio Anda sudah diversifikasi dengan baik!")
                avg_corr = corr_df.values[np.triu_indices_from(corr_df.values, k=1)].mean()
                div_score = "🟢 EXCELLENT" if avg_corr < 0.3 else ("🟡 GOOD" if avg_corr < 0.5 else ("🟠 MODERATE" if avg_corr < 0.7 else "🔴 POOR"))
                div_color = "#16a34a" if avg_corr < 0.3 else ("#eab308" if avg_corr < 0.5 else ("#f97316" if avg_corr < 0.7 else "#dc2626"))
                st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid {div_color};margin-top:12px;"><div style="font-size:13px;color:{div_color};font-weight:700;">Diversifikasi Score: {div_score}</div><div style="font-size:11px;color:#94a3b8;margin-top:4px;">Rata-rata korelasi: {avg_corr:.3f} (semakin rendah semakin baik)</div></div>""", unsafe_allow_html=True)
            else: st.warning("Data tidak cukup untuk menghitung korelasi. Coba refresh data atau kurangi jumlah saham.")

# ============================================================================
# TAB 14: ASTRONACCI (Dari app_premium_complete.py)
# ============================================================================
with t_astro:
    st.markdown("## 🌙 Astronacci — Astro-Cycle Analysis")
    st.caption("Kombinasi Astronomi + Fibonacci + Gann. Fase bulan dan posisi planet mempengaruhi sentimen pasar.")
    astro = astro_cycle_analysis(datetime.now())
    ac1, ac2 = st.columns([1, 1.5])
    with ac1:
        st.markdown("### 🌙 Fase Bulan Hari Ini")
        moon = astro["moon"]
        st.markdown(f"""<div style="background:#1e293b;border-radius:12px;padding:16px;border:1px solid #334155;text-align:center;"><div style="font-size:48px;margin-bottom:8px;">{moon['name'].split()[0]}</div><div style="font-size:14px;font-weight:700;color:#fbbf24;">{moon['name']}</div><div style="font-size:12px;color:#94a3b8;margin-top:8px;">Umur: {moon['age']:.1f} hari (siklus 29.5 hari)</div><div style="background:#0f172a;border-radius:6px;height:12px;margin-top:10px;overflow:hidden;"><div style="background:linear-gradient(90deg,#1e293b,#fbbf24,#1e293b);width:{moon['phase_pct']*100}%;height:100%;"></div></div><div style="font-size:11px;color:#94a3b8;margin-top:4px;">{moon['phase_pct']*100:.1f}% dari siklus</div><div style="font-size:13px;font-weight:600;color:#38bdf8;margin-top:10px;padding:8px;background:#0f172a;border-radius:6px;">{moon['bias']}</div></div>""", unsafe_allow_html=True)
        st.caption("ℹ️ Label bias (BULLISH/BEARISH/NEUTRAL) di atas = tabel tetap per fase bulan, BUKAN analisis harga. Uji IHSG 1990-2026 "
                   "(8.913 hari): fase First Quarter justru rata-rata sedikit NEGATIF (-0,05%/hari, p=0,01) walau berlabel 'neutral-bullish'; "
                   "gabungan hari berlabel BULLISH vs BEARISH tidak beda bermakna (IHSG p=0,11; 336 saham p=0,47) & tidak konsisten antar paruh waktu.")
        st.markdown("### 📅 Astro-Trading Calendar")
        st.caption("Fibonacci days dari New Moon terakhir:")
        if astro["events"]:
            for ev in astro["events"]: st.markdown(f"""<div style="background:#1e293b;border-radius:6px;padding:8px;margin-bottom:4px;border-left:3px solid #fbbf24;"><span style="font-size:11px;color:#fbbf24;font-weight:600;">{ev['type']}</span> <span style="font-size:11px;color:#94a3b8;"> → {ev['date']} ({ev['days_left']} hari)</span></div>""", unsafe_allow_html=True)
        else: st.info("Tidak ada astro-event dalam 7 hari ke depan.")
    with ac2:
        st.markdown("### 🪐 Posisi Planet (Nyata, Geosentris)")
        st.caption("Bujur ekliptika tropis dari elemen orbit JPL (akurasi ~1°) - posisi SEBENARNYA, bukan proxy lagi. "
                   "Hasil uji: posisi/konjungsi planet TIDAK terbukti memprediksi IHSG; tampil sbg informasi astronomi saja.")
        planet_data = []
        for name, deg in astro["planets"].items():
            signs = ["♈ Aries", "♉ Taurus", "♊ Gemini", "♋ Cancer", "♌ Leo", "♍ Virgo", "♎ Libra", "♏ Scorpio", "♐ Sagittarius", "♑ Capricorn", "♒ Aquarius", "♓ Pisces"]
            sign_idx = int(deg / 30) % 12
            planet_data.append({"Planet": name, "Degree": f"{deg:.1f}°", "Zodiac": signs[sign_idx]})
        st.dataframe(pd.DataFrame(planet_data), use_container_width=True, hide_index=True, height=250)
        if astro["conjunctions"]:
            st.markdown("### ⚠️ Konjungsi Planet")
            st.caption("Planet yang berdekatan (<15°) di langit. Klaim 'potensi volatilitas tinggi' dari tradisi astro TIDAK diuji/terbukti - informasi saja.")
            for conj in astro["conjunctions"]: st.markdown(f"<div style='background:#7f1d1d;border-radius:6px;padding:8px;margin-bottom:4px;color:#fca5a5;font-size:12px;'>🔴 {conj}</div>", unsafe_allow_html=True)
        else: st.markdown("<div style='background:#0f172a;border-radius:6px;padding:8px;color:#4ade80;font-size:12px;'>✅ Tidak ada konjungsi planet saat ini</div>", unsafe_allow_html=True)
        st.markdown("### 🔮 Astronacci Synthesis")
        st.caption("Gabungan Gann Time Cycle + Astro Cycle:")
        if ihsg_gann_data and ihsg_gann_data.get('cycle_alert'):
            # Teks lama "HIGH ALERT... Reversal kemungkinan besar! Hindari entry baru" DIGANTI (2026-11-17): fase bulan hanya ditempel di
            # teks (tidak mempengaruhi aturan), dan klaim reversal/hindari entry bertentangan dgn uji - tanggal siklus Gann/Fibonacci
            # tidak lebih sering bertepatan dgn reversal dibanding hari acak (IHSG 154 pivot; 336 saham x 10 th ~43% = baseline).
            st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:12px;border:1px solid #38bdf8;"><div style="font-size:13px;color:#38bdf8;font-weight:700;">📅 TANGGAL SIKLUS DEKAT (info)</div><div style="font-size:12px;color:#cbd5e1;margin-top:4px;">Ada tanggal Gann/Fibonacci dari pivot low dalam ≤7 hari (lihat IHSG Analysis &gt; Time Cycle). Fase bulan: {moon['name']}.<br>Anggap penanda untuk <b>mengecek ulang rencana</b>, bukan sinyal: hasil uji kami tanggal siklus TIDAK lebih sering bertepatan dgn reversal dibanding hari acak. Keputusan tetap dari harga, ukuran posisi & stop.</div></div>""", unsafe_allow_html=True)
        elif "FULL MOON" in moon['name'] or "NEW MOON" in moon['name']:
            st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:12px;border:1px solid #334155;"><div style="font-size:13px;color:#94a3b8;font-weight:700;">🌙 {moon['name']} (info)</div><div style="font-size:12px;color:#94a3b8;margin-top:4px;">Uji IHSG 1990-2026 & 336 saham: tidak ada pengaruh fase bulan yang konsisten pada return. Tidak ada alasan statistik mengubah ukuran posisi karena ini.</div></div>""", unsafe_allow_html=True)
        else:
            st.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:12px;border:1px solid #334155;"><div style="font-size:13px;color:#4ade80;font-weight:700;">✅ Tidak ada penanda tanggal siklus dalam 7 hari</div><div style="font-size:12px;color:#94a3b8;margin-top:4px;">Trading sesuai plan biasa.</div></div>""", unsafe_allow_html=True)
    st.divider()
    st.markdown("### 🪐 Siklus Planet (Synodic)")
    st.warning("⚠️ **Sudah diuji secara historis** (IHSG 10 tahun, 154 pivot terdeteksi, metodologi "
               "sama dgn Time Cycle Gann/Fibonacci di tab IHSG Analysis): siklus sinodik planet "
               "(gaya Sun-Jupiter Cycle/Venus Synodic yang dipakai Astronacci/Eye of Future dkk) "
               "sesudah sebuah pivot TIDAK lebih sering bertepatan dengan reversal dibanding hari "
               "acak manapun (hit rate 40.7%, kontrol acak 42.8%, baseline semua hari 42.6% - "
               "semuanya setara). Anggap ini referensi eksploratif ala astrologi finansial, BUKAN "
               "sinyal dengan bukti statistik untuk IHSG.")
    # Bug produksi nyata: ihsg_gann_data bisa None (analyze_ihsg_gann() return None kalau
    # ihsg_hist kosong/gagal fetch - lihat definisinya) - dulu dipanggil `.get(...)` langsung
    # TANPA guard di sini (beda dgn pemakaian lain di file ini yg sudah dijaga, mis. baris
    # 2523 `if ihsg_gann_data and ...`), jadi AttributeError: 'NoneType' object has no
    # attribute 'get' begitu Yahoo Finance gagal kasih histori IHSG - crash SELURUH tab
    # Astronacci (bukan cuma bagian siklus planet ini).
    if ihsg_gann_data:
        pl_raw, _pl_price_raw = ihsg_gann_data.get('pivot_low', (None, None))
        ph_raw, _ph_price_raw = ihsg_gann_data.get('pivot_high', (None, None))
    else:
        pl_raw, ph_raw = None, None
    pl_date_planet = pl_raw.to_pydatetime() if isinstance(pl_raw, pd.Timestamp) else None
    ph_date_planet = ph_raw.to_pydatetime() if isinstance(ph_raw, pd.Timestamp) else None
    planet_cycles = planetary_cycle_analysis(pl_date_planet, ph_date_planet)
    upcoming_planet = [c for c in planet_cycles if not c['passed'] and c['days_from_now'] <= 180]
    if upcoming_planet:
        planet_df = pd.DataFrame(upcoming_planet[:15])
        planet_df['Status'] = planet_df['days_from_now'].apply(lambda x: "🔴 HARI INI" if x == 0 else ("🟠 DEKAT (<7h)" if x <= 7 else ("🟡 MINGGU INI" if x <= 14 else "🟢 AKAN DATANG")))
        styler_planet = planet_df[['source', 'planet', 'days', 'date', 'days_from_now', 'Status']].style
        styler_planet = styler_planet.map(lambda val: "background-color:#7f1d1d;color:#fca5a5;font-weight:bold;" if "HARI INI" in val else ("background-color:#7c2d12;color:#fdba74;font-weight:bold;" if "DEKAT" in val else "background-color:#713f12;color:#fde047;" if "MINGGU" in val else "background-color:#0f172a;color:#94a3b8;"), subset=['Status'])
        st.dataframe(styler_planet, use_container_width=True, hide_index=True, height=300)
    else:
        st.info("Tidak ada siklus planet dalam 180 hari ke depan.")
    st.divider()
    st.caption("🔮 **Disclaimer:** Astro-cycle adalah probabilitas psikologis/seasonal, bukan sains eksak. "
               "Time Cycle Gann yang jadi salah satu komponennya SUDAH diuji historis untuk IHSG dan hit "
               "rate-nya setara hari acak (lihat tab 'IHSG Analysis') - anggap Astronacci sepenuhnya "
               "eksploratif/hiburan, jangan jadi dasar keputusan entry/exit sendirian.")

# ============================================================================
# TAB 15: SENTIMENT ANALYSIS (Dari app_premium_complete.py)
# ============================================================================
with t_sentiment:
    st.markdown("## 📰 Market Sentiment Analysis")
    st.caption("Agregasi sentimen dari berita pasar modal Indonesia. Update otomatis setiap 30 menit.")
    sentiment = fetch_sentiment_news()
    if sentiment.get("is_fallback"):
        st.warning("⚠️ **Berita di bawah ini CONTOH statis, BUKAN berita live** - `NEWSAPI_KEY` belum "
                   "diisi di Settings > Secrets atau panggilan API gagal. Jangan jadikan headline & "
                   "timestamp di bawah sebagai berita hari ini.")
    s1, s2, s3, s4 = st.columns(4)
    s1.metric("Positive", sentiment["positive"]); s2.metric("Negative", sentiment["negative"]); s3.metric("Neutral", sentiment["neutral"]); s4.metric("Sentiment Score", f"{sentiment['score']:+.1f}")
    st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:14px;border:1px solid {sentiment['color']};margin:12px 0;"><div style="font-size:14px;color:{sentiment['color']};font-weight:700;">Overall Sentiment: {sentiment['overall']}</div></div>""", unsafe_allow_html=True)
    score = sentiment["score"]; gauge_pos = max(0, min(100, 50 + score))
    st.markdown(f"""<div style="background:#0f172a;border-radius:8px;height:24px;overflow:hidden;margin:12px 0;"><div style="background:linear-gradient(90deg,#dc2626,#eab308,#16a34a);width:100%;height:100%;position:relative;"><div style="position:absolute;left:{gauge_pos}%;top:0;bottom:0;width:4px;background:#fff;box-shadow:0 0 8px #fff;"></div></div></div><div style="display:flex;justify-content:space-between;font-size:10px;color:#94a3b8;"><span>🔴 Bearish (-100)</span><span>⚪ Neutral (0)</span><span>🟢 Bullish (+100)</span></div>""", unsafe_allow_html=True)
    st.divider()
    st.markdown("### 📰 Berita Terkini")
    for item in sentiment["items"]:
        color = "#16a34a" if item["sentiment"] == "positive" else ("#dc2626" if item["sentiment"] == "negative" else "#6b7280")
        icon = "🟢" if item["sentiment"] == "positive" else ("🔴" if item["sentiment"] == "negative" else "⚪")
        link = item.get("link", "")
        # Headline jadi <a> yang bisa diklik kalau ada link (RSS/NewsAPI) - target="_blank"
        # (tab baru, tidak keluar dari dashboard). Fallback statis TIDAK punya link sungguhan
        # (headline-nya sendiri contoh, bukan artikel nyata) - tampil sbg teks polos spt sblmnya.
        headline_html = (f'<a href="{link}" target="_blank" style="color:#e2e8f0;text-decoration:none;">{item["headline"]} 🔗</a>'
                          if link else item["headline"])
        st.markdown(f"""<div style="background:#1e293b;border-radius:8px;padding:10px;margin-bottom:6px;border-left:3px solid {color};"><div style="font-size:12px;color:#e2e8f0;">{icon} {headline_html}</div><div style="font-size:10px;color:#94a3b8;margin-top:4px;">{item['source']} · {item['time']}</div></div>""", unsafe_allow_html=True)
    st.divider()
    st.caption("💡 **Tips:** Sentimen negatif yang berlebihan bisa jadi sinyal contrarian (beli saat panic). Sentimen positif ekstrem bisa jadi sinyal distribusi (jual saat euphoria).")

# ============================================================================
# TAB 16: ML SIGNAL (Dari app_premium_complete.py)
# ============================================================================
with t_ml:
    st.markdown("## 🤖 ML Signal — Ensemble Technical (bukan Machine Learning sungguhan)")
    st.caption("Model ensemble sederhana rule-based: Trend (MA) + Momentum + Volume + Volatility - BUKAN model "
               "machine learning yang di-training. Win Rate & Return di bawah adalah hasil BACKTEST WALK-FORWARD "
               "nyata (615 saham x 5 tahun, forward 10 hari, tanpa lookahead), bukan angka karangan.")
    st.warning("⚠️ Skor ini mengukur **kekuatan RELATIF** dibanding rata-rata pasar, bukan prediksi arah mutlak. "
               "Bahkan skor paling rendah secara historis rata-rata return-nya masih POSITIF (+0.52%/10 hari) - "
               "karena universe saham cenderung naik di jendela manapun. Fokus ke PERBEDAAN Win Rate/Return "
               "antar skor, jangan baca skor rendah sebagai \"harga akan jatuh\".")
    st.markdown("### 📊 IHSG Signal")
    ml_ihsg = ml_signal_predict(ihsg_hist, lookback=20)
    if ml_ihsg:
        st.markdown(f"""<div style="background:#1e293b;border-radius:12px;padding:16px;border:1px solid {ml_ihsg['signal_color']};text-align:center;margin-bottom:16px;"><div style="font-size:12px;color:#94a3b8;">IHSG ENSEMBLE SIGNAL</div><div style="font-size:24px;font-weight:700;color:{ml_ihsg['signal_color']};margin:8px 0;">{ml_ihsg['signal']}</div><div style="font-size:14px;color:#38bdf8;">Win Rate Historis (10 hari): {ml_ihsg['hist_win_rate']:.1f}% · Avg Return Historis: {ml_ihsg['hist_avg_return_10d']:+.2f}%</div><div style="background:#0f172a;border-radius:6px;height:10px;margin-top:10px;overflow:hidden;"><div style="background:{ml_ihsg['signal_color']};width:{ml_ihsg['confidence']}%;height:100%;"></div></div></div>""", unsafe_allow_html=True)
        feat = ml_ihsg['features']
        fcol1, fcol2, fcol3, fcol4 = st.columns(4)
        features_display = [("Trend (MA)", feat['Trend'], {1: "🟢 UP", 0: "⚪ FLAT", -1: "🔴 DOWN"}), ("Momentum", feat['Momentum'], {1: "🟢 STRONG", 0: "⚪ MID", -1: "🔴 WEAK"}), ("Volume", feat['Volume'], {1: "🟢 HIGH", 0: "⚪ NORMAL", -1: "🔴 LOW"}), ("Volatility", feat['Volatility'], {1: "🟢 LOW", 0: "⚪ NORMAL", -1: "🔴 HIGH"})]
        for col, (name, val, mapping) in zip([fcol1, fcol2, fcol3, fcol4], features_display):
            with col: st.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;text-align:center;border:1px solid #334155;"><div style="font-size:10px;color:#94a3b8;">{name}</div><div style="font-size:14px;font-weight:600;color:#e2e8f0;margin-top:4px;">{mapping.get(val, '⚪')}</div></div>""", unsafe_allow_html=True)
    else: st.info("Data IHSG tidak cukup untuk ML signal.")
    st.divider()
    st.markdown("### 🎯 ML Signal per Saham (Top 20)")
    st.caption(f"Di-scan dari SEMUA {len(table)} saham yang sedang di-load (sesuai slider \"Jumlah saham "
               "dipindai\" di sidebar) - bukan cuma 50 saham pertama dari daftar seperti sebelumnya (itu bug: "
               "tidak terkait sama sekali dengan saham yang lolos screening di tab lain). Diurutkan dari Score "
               "paling tinggi. Kolom **Kandidat Utama** menandai kalau saham itu JUGA lolos Signal STRONG "
               "BUY/BUY di screener utama - kalau kedua sistem independen ini setuju, itu sinyal konfirmasi "
               "yang lebih kuat daripada cuma satu sumber.")
    kandidat_utama_set = set(table.loc[table["Signal"].isin(["STRONG BUY", "BUY"]), "Kode"])
    ml_candidates = []
    for kode in table["Kode"]:
        df = price_data.get(kode)
        ml = ml_signal_predict(df, lookback=20)
        if ml:
            row = table[table["Kode"] == kode]
            if not row.empty:
                ml_candidates.append({"Kode": kode, "Nama": row["Nama"].values[0] if "Nama" in row.columns else kode,
                                       "Signal": ml['signal'], "Win Rate Historis": ml['hist_win_rate'],
                                       "Avg Return Historis": ml['hist_avg_return_10d'], "Score": ml['score'],
                                       "Harga": row["Harga"].values[0] if "Harga" in row.columns else 0,
                                       "Kandidat Utama": "✅" if kode in kandidat_utama_set else ""})
    if ml_candidates:
        ml_df = pd.DataFrame(ml_candidates).sort_values("Score", ascending=False).head(20)
        def color_ml_signal(val):
            if "SANGAT LEMAH" in val: return "background-color:#7f1d1d;color:#fca5a5;font-weight:bold;"
            if "LEMAH" in val: return "background-color:#dc2626;color:white;"
            if "CUKUP KUAT" in val: return "background-color:#16a34a;color:white;"
            if "KUAT" in val: return "background-color:#065f46;color:white;font-weight:bold;"
            return "background-color:#0f172a;color:#94a3b8;"
        display_ml = ml_df.copy()
        display_ml["Harga"] = display_ml["Harga"].map(lambda x: f"Rp{x:,.0f}")
        display_ml["Win Rate Historis"] = display_ml["Win Rate Historis"].map(lambda x: f"{x:.1f}%")
        display_ml["Avg Return Historis"] = display_ml["Avg Return Historis"].map(lambda x: f"{x:+.2f}%")
        styler_ml = display_ml[["Kode", "Nama", "Signal", "Win Rate Historis", "Avg Return Historis", "Score", "Kandidat Utama", "Harga"]].style
        styler_ml = styler_ml.map(color_ml_signal, subset=["Signal"])
        st.dataframe(styler_ml, use_container_width=True, hide_index=True, height=400)
        n_agree = int((ml_df["Kandidat Utama"] == "✅").sum())
        st.caption(f"🤝 {n_agree}/{len(ml_df)} saham di Top 20 ML Signal ini JUGA masuk Kandidat Utama (kedua sistem sepakat).")
        st.caption("💡 **Cara pakai:** Bandingkan Win Rate/Return ANTAR saham (relatif), jangan anggap satu skor "
                   "\"pasti untung\" - semua kategori historisnya rata-rata masih positif karena tren pasar umum. "
                   "Skor \"KUAT\" secara historis Win Rate & Return-nya lebih tinggi dibanding \"LEMAH\", itu saja "
                   "yang terbukti - bukan prediksi arah harga mutlak.")
    else: st.info("Tidak ada data cukup untuk menghitung ML Signal. Coba refresh data.")
    st.divider()
    st.caption("🤖 **Disclaimer:** ML Signal menggunakan ensemble teknikal sederhana. Bukan deep learning atau AI canggih. Selalu konfirmasi dengan analisis fundamental dan manajemen risiko.")

# ============================================================================
# TAB 17: OPTIONS ANALYSIS (Dari app_premium_complete.py)
# ============================================================================
with t_options:
    st.markdown("## 📉 Options Analysis (Theoretical)")
    st.caption("Analisis opsi teoritis menggunakan Black-Scholes Model. Untuk edukasi & hedging strategy.")
    opt_kode = st.selectbox("Pilih Saham", options=table["Kode"].tolist() if not table.empty else [], key="opt_kode")
    # pd.notna & > 0 - saham dgn histori tipis/gappy (umum sesudah universe diperluas ke 962
    # saham) bisa punya Close terakhir NaN. round(NaN/25) crash ValueError kalau tidak
    # dijaga di sini (S<=0 di black_scholes() TIDAK menangkap NaN krn "NaN <= 0" == False).
    opt_data_valid = opt_kode in price_data and pd.notna(price_data[opt_kode]['Close'].iloc[-1]) and price_data[opt_kode]['Close'].iloc[-1] > 0
    if opt_data_valid:
        df_opt = price_data[opt_kode]
        S = float(df_opt['Close'].iloc[-1])
        # Reset Strike Price ke ATM kalau saham GANTI - widget dgn key="opt_K" tidak pernah
        # membaca ulang value= sesudah render pertama (perilaku standar Streamlit), jadi
        # tanpa ini Strike bisa nyangkut di harga saham SEBELUMNYA sewaktu pindah saham -
        # call/put jadi ekstrem deep ITM/OTM (Delta 1/0, Gamma & Vega ~0) tanpa user sadar
        # itu bukan mispricing, cuma strike yang salah nyangkut.
        if st.session_state.get("_opt_last_kode") != opt_kode:
            st.session_state["opt_K"] = float(round(S / 25) * 25)
            st.session_state["_opt_last_kode"] = opt_kode
        st.markdown("### ⚙️ Parameters")
        oc1, oc2, oc3, oc4 = st.columns(4)
        with oc1: K = st.number_input("Strike Price (Rp)", min_value=0.0, value=float(round(S / 25) * 25), step=25.0, key="opt_K")
        with oc2: days = st.number_input("Days to Expiry", min_value=1, value=30, step=1, key="opt_days")
        with oc3: r = st.number_input("Risk-Free Rate (%)", min_value=0.0, value=6.5, step=0.1, key="opt_r") / 100
        with oc4: vol_input = st.number_input("Volatility (%)", min_value=1.0, value=30.0, step=1.0, key="opt_vol")
        T = days / 365
        call_result = black_scholes(S, K, T, r, vol_input / 100, 'call')
        put_result = black_scholes(S, K, T, r, vol_input / 100, 'put')
        st.divider()
        st.markdown("### 📊 Greeks & Pricing")
        g1, g2 = st.columns(2)
        with g1:
            st.markdown("**🟢 CALL OPTION**")
            if call_result:
                st.markdown(f"""<div style="background:#0f172a;border-radius:10px;padding:14px;border:1px solid #16a34a;"><div style="font-size:24px;font-weight:700;color:#16a34a;">Rp{call_result['price']:,.0f}</div><div style="font-size:11px;color:#94a3b8;margin-top:8px;"><div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span>Delta</span><span style="color:#e2e8f0;">{call_result['delta']:.4f}</span></div><div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span>Gamma</span><span style="color:#e2e8f0;">{call_result['gamma']:.6f}</span></div><div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span>Theta</span><span style="color:#e2e8f0;">{call_result['theta']:.4f}</span></div><div style="display:flex;justify-content:space-between;"><span>Vega</span><span style="color:#e2e8f0;">{call_result['vega']:.4f}</span></div></div></div>""", unsafe_allow_html=True)
                st.caption("💡 **Delta** = sensitivitas harga opsi terhadap harga saham | **Gamma** = perubahan delta | **Theta** = decay waktu/hari | **Vega** = sensitivitas terhadap volatilitas")
        with g2:
            st.markdown("**🔴 PUT OPTION**")
            if put_result:
                st.markdown(f"""<div style="background:#0f172a;border-radius:10px;padding:14px;border:1px solid #dc2626;"><div style="font-size:24px;font-weight:700;color:#dc2626;">Rp{put_result['price']:,.0f}</div><div style="font-size:11px;color:#94a3b8;margin-top:8px;"><div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span>Delta</span><span style="color:#e2e8f0;">{put_result['delta']:.4f}</span></div><div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span>Gamma</span><span style="color:#e2e8f0;">{put_result['gamma']:.6f}</span></div><div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span>Theta</span><span style="color:#e2e8f0;">{put_result['theta']:.4f}</span></div><div style="display:flex;justify-content:space-between;"><span>Vega</span><span style="color:#e2e8f0;">{put_result['vega']:.4f}</span></div></div></div>""", unsafe_allow_html=True)
        st.divider()
        st.markdown("### 📈 Volatility Analysis (IV Rank Proxy)")
        iv_data = calculate_iv_rank(df_opt, window=252)
        if iv_data:
            iv1, iv2, iv3, iv4, iv5 = st.columns(5)
            iv1.metric("Current HV", f"{iv_data['current_hv']:.1f}%"); iv2.metric("52W High", f"{iv_data['52w_high']:.1f}%"); iv3.metric("52W Low", f"{iv_data['52w_low']:.1f}%"); iv4.metric("IV Rank", f"{iv_data['iv_rank']:.0f}%"); iv5.metric("IV Percentile", f"{iv_data['iv_percentile']:.0f}%")
            iv_color = "#16a34a" if iv_data['iv_rank'] > 70 else ("#dc2626" if iv_data['iv_rank'] < 30 else "#eab308")
            st.markdown(f"""<div style="background:#0f172a;border-radius:8px;padding:10px;border-left:4px solid {iv_color};margin-top:8px;"><div style="font-size:13px;color:{iv_color};font-weight:600;">{iv_data['interpretation']}</div><div style="font-size:11px;color:#94a3b8;margin-top:4px;">{'IV tinggi = premium mahal = strategi SELL (Covered Call/Naked Put)' if iv_data['iv_rank'] > 70 else 'IV rendah = premium murah = strategi BUY (Long Call/Long Put)' if iv_data['iv_rank'] < 30 else 'IV normal = strategi spread atau iron condor'}</div></div>""", unsafe_allow_html=True)
        st.divider()
        st.markdown("### 🎯 Expected Move")
        em = expected_move(S, vol_input, days)
        if em:
            st.markdown(f"""<div style="background:#1e293b;border-radius:10px;padding:14px;text-align:center;border:1px solid #334155;"><div style="font-size:12px;color:#94a3b8;">EXPECTED MOVE ({days} HARI)</div><div style="font-size:28px;font-weight:700;color:#38bdf8;margin:8px 0;">±{em['move_pct']:.1f}%</div><div style="font-size:14px;color:#e2e8f0;">Range: {em['range']}</div></div>""", unsafe_allow_html=True)
            st.caption("💡 Expected move dari harga saham berdasarkan volatilitas saat ini. Kalau Anda yakin saham akan bergerak lebih dari ini, strategi options bisa profitable.")
        st.divider()
        st.markdown("### 📋 Theoretical Option Chain")
        with st.expander("Lihat Option Chain (Edukasi)", expanded=False):
            chain = generate_option_chain(S, S, vol_input, r, days)
            if chain:
                chain_df = pd.DataFrame(chain)
                def color_moneyness(val):
                    if "ATM" in val: return "background-color:#1e293b;color:#38bdf8;font-weight:bold;"
                    if "ITM" in val: return "background-color:#065f46;color:#4ade80;"
                    if "OTM" in val: return "background-color:#0f172a;color:#94a3b8;"
                    return ""
                styler_chain = chain_df.style
                if "Moneyness" in chain_df.columns: styler_chain = styler_chain.map(color_moneyness, subset=["Moneyness"])
                st.dataframe(styler_chain, use_container_width=True, hide_index=True, height=400)
        st.divider()
        st.markdown("### 🛠️ Strategy Builder (Edukasi)")
        st.caption("Pilih strategi untuk melihat payoff diagram teoritis")
        strat = st.selectbox("Strategi", ["Long Call (Bullish)", "Long Put (Bearish)", "Covered Call (Income)", "Protective Put (Hedge)", "Bull Call Spread", "Bear Put Spread", "Iron Condor (Sideways)"], key="opt_strat")
        if "Long Call" in strat: st.info("📗 **Long Call**: Beli Call OTM. Profit kalau saham naik > strike + premium. Risiko terbatas = premium yang dibayar.")
        elif "Long Put" in strat: st.info("📕 **Long Put**: Beli Put OTM. Profit kalau saham turun < strike - premium. Risiko terbatas = premium yang dibayar.")
        elif "Covered Call" in strat: st.info("📘 **Covered Call**: Punya saham + jual Call ATM. Income dari premium. Risiko: saham bisa dipanggil kalau naik > strike.")
        elif "Protective Put" in strat: st.info("📙 **Protective Put**: Punya saham + beli Put. Asuransi downside. Biaya = premium put.")
        elif "Bull Call" in strat: st.info("📗 **Bull Call Spread**: Beli Call ITM + jual Call OTM. Biaya lebih murah dari Long Call. Profit terbatas.")
        elif "Bear Put" in strat: st.info("📕 **Bear Put Spread**: Beli Put ITM + jual Put OTM. Biaya lebih murah dari Long Put. Profit terbatas.")
        elif "Iron Condor" in strat: st.info("📊 **Iron Condor**: Jual Call Spread + Jual Put Spread. Profit kalau saham sideways. Risiko terbatas.")
    elif opt_kode in price_data:
        st.warning(f"⚠️ Data harga {opt_kode} tidak valid (kosong/NaN) - tidak bisa menghitung opsi. Coba saham lain.")
    else: st.info("Pilih saham untuk melihat analisis options.")
    st.divider()
    st.caption("⚠️ **Disclaimer:** IDX tidak memiliki options market aktif untuk retail. Modul ini untuk edukasi dan hedging simulation.")

# ============================================================================
# AUTO-REFRESH SCHEDULER & FOOTER
# ============================================================================
if auto_refresh:
    st.markdown("""<script>setTimeout(function() { window.location.reload(); }, 300000);</script>""", unsafe_allow_html=True)

# ============================================================================
# TAB TUTORIAL
# ============================================================================
with t_tutorial:
    show_tutorial()

st.divider()
st.caption("️ Data diambil dari Yahoo Finance (yfinance), bukan API resmi. Bukan rekomendasi keuangan. Selalu lakukan riset & kelola risiko sendiri.")
