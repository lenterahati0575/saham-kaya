"""
Modul screener saham IDX.
Logika skor di sini SENGAJA dibuat identik dengan sheet SAHAM di
IDX_Screener_Bot_diperbaiki.xlsx supaya hasil web dashboard dan Excel konsisten:
- Gate likuiditas (Value Traded = Harga x Avg Volume 20D)
- Skor momentum berbasis perubahan % (skala desimal, bukan persen bulat)
- Skor volume ratio (volume hari ini / rata-rata 20 hari)
- Veto crash (penalti besar untuk penurunan tajam)
- Bonus/penalti Donchian Breakout 20 hari (TIDAK termasuk candle hari ini,
  sesuai prinsip 4-Weeks Rule Richard Donchian)

TAMBAHAN: Quality Validator dengan analisis Akumulasi/Distribusi, Trend Strength, 
Consecutive Higher Closes, dan Rekomendasi Trading Otomatis.
"""

import pandas as pd
import numpy as np
import yfinance as yf
import streamlit as st

DEFAULT_PARAMS = {
    "min_value_traded": 3_000_000_000,   # Rp 3 miliar/hari - gate likuiditas
    "crash_veto": -0.05,                 # -5% - ambang veto crash
    "donchian_lookback": 20,             # 4 minggu bursa (~20 hari)
    "score_strong_buy": 7,
    # score_buy=5 (bukan 4) - divalidasi lewat backtest realistis 615 saham/5 tahun +
    # walk-forward out-of-sample (split IS/OOS temporal): skor 4 menyertakan sinyal BUY
    # marginal yang net RUGI setelah fee di kedua periode uji, skor 5 net PROFIT di
    # keduanya. Lihat catatan di README bagian "Backtest Historis".
    "score_buy": 5,
    "score_sell": -2,
    "score_strong_sell": -4,
    # ambang minimal Gap Up/Down (%) - dinaikkan dari 2.0 ke 3.0 setelah backtest (615
    # saham/5 tahun, README > "Backtest Gap Up/Down") menunjukkan menaikkan ambang MEMPERKUAT
    # sinyal (bukan cuma kurangi jumlah): GAP UP+Konfirmasi avg return next-day naik dari
    # +0,85% (ambang 2%) jadi +1,42% (ambang 3%), konsisten di 2 periode. Filter Volume Ratio
    # (saran umum di materi trading gap) TERBUKTI TIDAK membantu - malah melemahkan sinyal
    # terbaik (Gap Up+Konfirmasi+volume tinggi cuma +0,45% vs +1,22% tanpa filter volume) -
    # makanya tidak dipakai, walau intuitif masuk akal.
    "gap_min_pct": 3.0,
}


# ============================================================================
# QUALITY VALIDATOR FUNCTIONS
# ============================================================================

def _detect_accumulation_distribution(df: pd.DataFrame, period: int = 20) -> dict:
    """
    Deteksi fase Akumulasi atau Distribusi menggunakan metode profesional.
    Kombinasi: Price Action + Volume + Close Position + OBV
    """
    if len(df) < period:
        return {
            "phase": "INSUFFICIENT_DATA",
            "signal": "NEUTRAL",
            "score": 0,
            "details": {}
        }
    
    recent = df.tail(period).copy()
    
    # === 1. VOLUME-PRICE RELATIONSHIP ===
    price_changes = recent["Close"].pct_change().dropna()
    volume_changes = recent["Volume"].pct_change().dropna()
    
    common_idx = price_changes.index.intersection(volume_changes.index)
    if len(common_idx) >= 5:
        correlation = price_changes[common_idx].corr(volume_changes[common_idx])
    else:
        correlation = 0
    
    # === 2. CLOSE POSITION IN CANDLE ===
    candle_range = recent["High"] - recent["Low"]
    candle_range = candle_range.replace(0, np.nan)
    close_position = (recent["Close"] - recent["Low"]) / candle_range
    close_position = close_position.fillna(0.5)
    avg_close_position = close_position.mean()
    
    # === 3. HIGHER LOWS ===
    highs = recent["High"].values
    lows = recent["Low"].values
    
    higher_lows = 0
    for i in range(1, len(lows)):
        if lows[i] > lows[i-1]:
            higher_lows += 1
    
    hl_ratio = higher_lows / (len(lows) - 1) if len(lows) > 1 else 0.5
    
    # === 4. ON BALANCE VOLUME (OBV) TREND ===
    obv = 0
    obv_values = []
    
    for i in range(len(recent)):
        if i == 0:
            obv_values.append(0)
            continue
        
        if recent["Close"].iloc[i] > recent["Close"].iloc[i-1]:
            obv += recent["Volume"].iloc[i]
        elif recent["Close"].iloc[i] < recent["Close"].iloc[i-1]:
            obv -= recent["Volume"].iloc[i]
        
        obv_values.append(obv)
    
    if len(obv_values) >= 5:
        obv_trend = 1 if obv_values[-1] > obv_values[-5] else -1
    else:
        obv_trend = 0
    
    # === SCORING SYSTEM ===
    total_score = 0
    
    vol_price_score = ((correlation + 1) / 2) * 100
    total_score += vol_price_score * 0.30
    
    close_score = avg_close_position * 100
    total_score += close_score * 0.25
    
    hl_score = hl_ratio * 100
    total_score += hl_score * 0.25
    
    obv_score = 100 if obv_trend > 0 else 0
    total_score += obv_score * 0.20
    
    # === KLASIFIKASI ===
    if total_score >= 65:
        phase = "ACCUMULATION"
        signal = "STRONG_BUY"
    elif total_score >= 50:
        phase = "ACCUMULATION"
        signal = "BUY"
    elif total_score >= 40:
        phase = "NEUTRAL"
        signal = "HOLD"
    elif total_score >= 25:
        phase = "DISTRIBUTION"
        signal = "SELL"
    else:
        phase = "DISTRIBUTION"
        signal = "STRONG_SELL"
    
    return {
        "phase": phase,
        "signal": signal,
        "score": round(total_score, 1),
        "details": {
            "correlation": round(correlation, 3),
            "close_position": round(avg_close_position, 3),
            "higher_lows_ratio": round(hl_ratio, 3),
            "obv_trend": "RISING" if obv_trend > 0 else "FALLING",
            "vol_price_score": round(vol_price_score, 1),
            "close_score": round(close_score, 1),
            "hl_score": round(hl_score, 1),
        }
    }


def _validate_trend_strength(df: pd.DataFrame, period: int = 10) -> dict:
    """
    Validasi kekuatan trend menggunakan multi-timeframe MA analysis.
    """
    if len(df) < 50:
        return {"strength": "INSUFFICIENT", "score": 0, "stars": 0}
    
    closes = df["Close"]
    current_price = float(closes.iloc[-1])
    
    ma5 = closes.rolling(5).mean()
    ma20 = closes.rolling(20).mean()
    ma50 = closes.rolling(50).mean()
    
    ma5_current = ma5.iloc[-1]
    ma20_current = ma20.iloc[-1]
    ma50_current = ma50.iloc[-1]
    
    score = 0
    stars = 0
    
    # === 1. PRICE POSITION (0-40 points) ===
    if current_price > ma5_current:
        score += 10
    if current_price > ma20_current:
        score += 15
    if current_price > ma50_current:
        score += 15
    
    # === 2. MA ALIGNMENT (0-35 points) ===
    if ma5_current > ma20_current > ma50_current:
        score += 35
        stars = 3
    elif ma5_current > ma20_current:
        score += 20
        stars = 2
    elif ma20_current > ma50_current:
        score += 10
        stars = 1
    elif ma5_current < ma20_current < ma50_current:
        score += 0
        stars = 0
    else:
        score += 5
        stars = 1
    
    # === 3. MOMENTUM (0-25 points) ===
    distance_from_ma20 = ((current_price - ma20_current) / ma20_current) * 100
    
    if distance_from_ma20 >= 10:
        score += 25
    elif distance_from_ma20 >= 5:
        score += 20
    elif distance_from_ma20 >= 2:
        score += 12
    elif distance_from_ma20 >= 0:
        score += 5
    
    # === KLASIFIKASI ===
    if score >= 75:
        strength = "VERY_STRONG"
    elif score >= 55:
        strength = "STRONG"
    elif score >= 35:
        strength = "MODERATE"
    elif score >= 15:
        strength = "WEAK"
    else:
        strength = "NO_TREND"
    
    return {
        "strength": strength,
        "score": round(score, 1),
        "stars": stars,
        "details": {
            "distance_from_ma20_pct": round(distance_from_ma20, 2),
            "ma_alignment": "BULLISH" if ma5_current > ma20_current > ma50_current else "BEARISH" if ma5_current < ma20_current < ma50_current else "MIXED"
        }
    }


def _count_consecutive_higher_closes(df: pd.DataFrame, max_lookback: int = 10) -> dict:
    """
    Hitung jumlah hari berturut-turut dengan close lebih tinggi.
    Indikator momentum jangka pendek.
    """
    if len(df) < 2:
        return {
            "streak": 0,
            "type": "NONE",
            "strength": "NONE",
            "score": 0,
            "volume_support": False
        }
    
    closes = df["Close"].tail(max_lookback + 1).values
    volumes = df["Volume"].tail(max_lookback + 1).values
    
    current_streak = 0
    streak_type = "NONE"
    
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] > closes[i-1]:
            if streak_type == "LOWER":
                break
            streak_type = "HIGHER"
            current_streak += 1
        elif closes[i] < closes[i-1]:
            if streak_type == "HIGHER":
                break
            streak_type = "LOWER"
            current_streak += 1
        else:
            continue
    
    volume_support = False
    if current_streak > 0 and len(volumes) > current_streak:
        streak_volumes = volumes[-current_streak-1:-1] if current_streak > 0 else volumes[-1:]
        pre_streak_volumes = volumes[:-current_streak-1] if len(volumes) > current_streak + 1 else volumes
        
        if len(pre_streak_volumes) > 0:
            avg_streak_vol = np.mean(streak_volumes)
            avg_pre_vol = np.mean(pre_streak_volumes)
            volume_support = avg_streak_vol > avg_pre_vol
    
    score = 0
    if streak_type == "HIGHER":
        if current_streak >= 5 and volume_support:
            score = 100
            strength = "VERY_STRONG"
        elif current_streak >= 5:
            score = 80
            strength = "STRONG"
        elif current_streak >= 3 and volume_support:
            score = 70
            strength = "STRONG"
        elif current_streak >= 3:
            score = 50
            strength = "MODERATE"
        elif current_streak >= 2:
            score = 30
            strength = "WEAK"
        else:
            score = 10
            strength = "VERY_WEAK"
    else:
        strength = "VERY_WEAK"
        score = 0
    
    return {
        "streak": current_streak,
        "type": streak_type,
        "strength": strength,
        "score": score,
        "volume_support": volume_support
    }


def get_quality_rating(df: pd.DataFrame) -> dict:
    """
    FUNGSI UTAMA - Gabungkan semua analisis menjadi satu rating kualitas.
    """
    acc_dist = _detect_accumulation_distribution(df, period=20)
    trend = _validate_trend_strength(df, period=10)
    momentum = _count_consecutive_higher_closes(df, max_lookback=10)
    
    overall_score = (
        acc_dist["score"] * 0.40 +
        trend["score"] * 0.35 +
        momentum["score"] * 0.25
    )
    
    if overall_score >= 70:
        rating = "HIGH"
        emoji = "✅"
        color = "#16a34a"
    elif overall_score >= 45:
        rating = "MODERATE"
        emoji = "⚠️"
        color = "#eab308"
    else:
        rating = "LOW"
        emoji = "❌"
        color = "#dc2626"
    
    return {
        "rating": rating,
        "emoji": emoji,
        "color": color,
        "score": round(overall_score, 1),
        "trend_stars": trend["stars"],
        "smart_money_status": acc_dist["phase"],
        "momentum_strength": momentum["strength"],
        "details": {
            "accumulation_score": acc_dist["score"],
            "trend_score": trend["score"],
            "momentum_score": momentum["score"],
            "consecutive_closes": momentum["streak"],
            "volume_support": momentum["volume_support"]
        }
    }


def get_trade_recommendation(quality: dict) -> dict:
    """
    Rekomendasi EKSPLORATIF - beda total dari Score/Signal & build_trade_candidates()
    yang tervalidasi lewat backtest resmi (backtest.py). Output berupa AKSI (bukan
    deskripsi kondisi - itu sudah ada di kolom Quality/Trend/Smart Money/Momentum
    terpisah): SWING TRADE / WAIT / AVOID. Dulu ada "DAY TRADE" sbg aksi ke-4 (momentum
    kuat + akumulasi + trend) - dihapus krn Day Trading terbukti tidak konsisten profit
    di sistem ini (README > "Day Trading: Bukan Soal Parameter, Tapi Desain Sinyal");
    kasus itu digabung ke SWING TRADE, dibedakan lewat `confidence` (bukan label kata
    baru) supaya tidak bertabrakan makna dgn kolom Momentum (deskripsi kondisi).

    SWING TRADE sekarang HANYA confidence 85/70 (README > "Backtest Confidence Tier
    SWING TRADE" - 615 saham/5 tahun, walk-forward, 1.323 trade): keduanya konsisten
    net-profit di 2 paruh waktu, avg return bersih 1.27%/1.94%. Confidence 55 (smart_money
    NETRAL, bukan Akumulasi) DIDOWNGRADE ke WAIT krn WR cuma 29.7%, avg return 0.43%,
    dan arahnya BERBALIK antar split-half (rugi paruh 1, untung paruh 2) - tidak layak
    jadi aksi beli. Cabang WAIT/AVOID lain BELUM diuji dgn metode yang sama.
    """
    try:
        rating = quality.get("rating", "LOW")
        trend_stars = quality.get("trend_stars", 0)
        smart_money = quality.get("smart_money_status", "N/A")
        momentum = quality.get("momentum_strength", "NONE")
        score = quality.get("score", 0)

        recommendation = "WAIT"
        confidence = 0
        reason = ""
        color = "#6b7280"
        emoji = "⏸️"

        if (momentum in ["VERY_STRONG", "STRONG", "MODERATE"] and
            rating in ["HIGH", "MODERATE"] and
            smart_money == "ACCUMULATION" and
            trend_stars >= 2):
            recommendation = "SWING TRADE"
            confidence = 85
            reason = "Trend + Akumulasi + momentum harga aktif (naik beruntun & volume)"
            color = "#2563eb"
            emoji = "🌊"

        elif (rating in ["HIGH", "MODERATE"] and
              smart_money == "ACCUMULATION" and
              trend_stars >= 2):
            recommendation = "SWING TRADE"
            confidence = 70
            reason = "Trend + Akumulasi solid, momentum belum aktif (co: pullback)"
            color = "#2563eb"
            emoji = "🌊"

        # === WAIT (dulu SWING TRADE conf 55, didowngrade): trend solid tapi akumulasi
        # belum jelas - backtest 615 saham/5 tahun (README > "Backtest Confidence Tier
        # SWING TRADE") menemukan tier ini WR 29.7%, avg return bersih cuma 0.43%, DAN
        # arahnya BERBALIK antar split-half (rugi di paruh 1, untung di paruh 2) - tidak
        # cukup diyakini utk jadi aksi beli, beda dgn 85/70 yg konsisten positif di kedua
        # paruh. ===
        elif (rating in ["HIGH", "MODERATE"] and
              smart_money == "NEUTRAL" and
              trend_stars >= 2):
            recommendation = "WAIT"
            confidence = 40
            reason = "Trend solid, tapi akumulasi belum jelas - tunggu konfirmasi smart money"
            color = "#f59e0b"
            emoji = "⏸️"

        # === WAIT: Akumulasi ada tapi trend lemah ===
        elif (smart_money == "ACCUMULATION" and 
              (rating == "LOW" or trend_stars < 2)):
            recommendation = "WAIT"
            confidence = 45
            reason = "Ada akumulasi tapi trend belum konfirmasi"
            color = "#eab308"
            emoji = "⏸️"
        
        # === WAIT: Momentum lemah ===
        elif momentum in ["VERY_WEAK", "WEAK"] and rating in ["MODERATE", "LOW"]:
            recommendation = "WAIT"
            confidence = 35
            reason = "Momentum lemah, tunggu konfirmasi"
            color = "#f59e0b"
            emoji = "⏸️"
        
        # === AVOID: Distribusi ===
        elif smart_money == "DISTRIBUTION":
            recommendation = "AVOID"
            confidence = 80
            reason = "Institusi distribusi - risiko tinggi!"
            color = "#dc2626"
            emoji = "🚫"
        
        # === WAIT: Default ===
        else:
            recommendation = "WAIT"
            confidence = 30
            reason = "Sinyal tidak cukup kuat"
            color = "#6b7280"
            emoji = "⏸️"
        
        return {
            "recommendation": recommendation,
            "confidence": confidence,
            "reason": reason,
            "color": color,
            "emoji": emoji,
            "display": f"{emoji} {recommendation}"
        }
        
    except Exception as e:
        return {
            "recommendation": "ERROR",
            "confidence": 0,
            "reason": f"Error: {str(e)}",
            "color": "#dc2626",
            "emoji": "❌",
            "display": "❌ ERROR"
        }


def classify_gap(open_: float, prev_close: float, close: float, vol_ratio: float,
                  breakout_status: str, gap_min_pct: float = 3.0,
                  ma20_prev: float | None = None, ma50_prev: float | None = None,
                  ma200_prev: float | None = None) -> dict:
    """
    Deteksi Gap Up/Gap Down - proxy dari data EOD (harian) SAJA, beda dari materi trading
    gap yang umum (Opening Range 5-15 menit, VWAP, reaksi harga menit-per-menit) yang butuh
    data INTRADAY REAL-TIME yang TIDAK tersedia gratis (lihat README > "Day Trading: Bukan
    Soal Parameter, Tapi Desain Sinyal"). SUDAH dibacktest (615 saham/5 tahun, README >
    "Backtest Gap Up/Down") - lihat detail per komponen di bawah.

    - Gap % = (Open - Prev Close) / Prev Close * 100 - selisih harga BUKA hari ini vs
      TUTUP kemarin (beda dari "Perubahan %" yang bandingkan Close vs Prev Close).
    - "confirmed": apakah Close hari itu TIDAK membalik penuh ke arah berlawanan gap.
      Dibacktest: Gap Up+confirmed avg +1,42%/hari berikutnya (ambang 3%), Gap Down+
      confirmed (lanjut turun) avg -2,02% - keduanya konsisten di split-half.
    - "breakout_confirmed": Gap Up yg JUGA breakout Donchian High + volume di atas
      rata-rata. Filter Volume Ratio TERBUKTI melemahkan sinyal (diuji, lihat README) -
      TIDAK dipakai sbg filter utama, cuma info tambahan di field ini.
    - "trend_aligned": susunan MA penuh bullish - Close kemarin (prev_close) > MA20 > MA50
      > MA200 SEMUA URUT (ma20_prev/ma50_prev/ma200_prev dihitung dari histori SEBELUM
      hari ini - no lookahead). Threshold ini datang dari permintaan user ("yang paling
      baik diatas MA200, diatas MA50, diatas MA20... MA20>MA50>MA200") - DIUJI dulu
      sebelum diterapkan (bertahap): harga di atas MA20 saja -> avg +2,36%; di atas
      MA20+MA50+MA200 (urutan MA bebas) -> +2,55%; MA50>MA200 juga -> +2,82%; susunan
      PENUH MA20>MA50>MA200 -> **+2,82%** (N=674, konsisten split-half +2,91%/+2,74%) -
      jauh di atas Gap Up+confirmed tanpa filter tren (+1,42%). SEBALIKNYA kalau
      trend_aligned=False, avg cuma +0,29% - nyaris tidak ada edge. HANYA berlaku utk
      Gap Up - versi simetris utk Gap Down (susunan penuh bearish) DIUJI TAPI TIDAK
      terbukti - malah lebih lemah & tidak konsisten (-2,77% lalu -0,17% antar paruh) -
      makanya "trend_aligned" SELALU False utk Gap Down, jangan dipakai sbg filter
      ketat di sisi itu. Dipakai sbg FILTER KERAS (bukan cuma info) di tab Gap Up/Down
      atas permintaan user ("hanya sedikit yang boleh masuk screener").

    TIDAK dipakai di Score/Signal/Rekomendasi tervalidasi - info tambahan di tabel Gap
    Up/Down, SAMA seperti pola Open=Low (Shaven Bottom).
    """
    if prev_close <= 0 or open_ <= 0:
        return {"type": "NONE", "pct": 0.0, "confirmed": False, "breakout_confirmed": False,
                "trend_aligned": False}

    gap_pct = (open_ - prev_close) / prev_close * 100

    if gap_pct >= gap_min_pct:
        tipe = "GAP UP"
        confirmed = close >= open_
        breakout_confirmed = confirmed and breakout_status == "BREAKOUT" and vol_ratio > 1.5
        trend_aligned = (ma20_prev is not None and ma50_prev is not None and ma200_prev is not None
                          and prev_close > ma20_prev and ma20_prev > ma50_prev and ma50_prev > ma200_prev)
    elif gap_pct <= -gap_min_pct:
        tipe = "GAP DOWN"
        confirmed = close <= open_
        breakout_confirmed = False  # "breakaway" ke bawah tidak relevan utk rebound-hunting
        trend_aligned = False  # versi bearish DIUJI, tidak terbukti - lihat docstring
    else:
        tipe = "NONE"
        confirmed = False
        breakout_confirmed = False
        trend_aligned = False

    return {
        "type": tipe,
        "pct": round(gap_pct, 2),
        "confirmed": confirmed,
        "breakout_confirmed": breakout_confirmed,
        "trend_aligned": trend_aligned,
    }

# ============================================================================
# ORIGINAL SCREENER FUNCTIONS
# ============================================================================

@st.cache_data(show_spinner=False)
def load_ticker_universe(path: str = "tickers_idx.csv") -> pd.DataFrame:
    return pd.read_csv(path)


@st.cache_data(ttl=900, show_spinner=False)
def _fetch_price_history_cached_v2(tickers: list[str], period: str = "1y",
                                    max_retries: int = 3) -> dict[str, pd.DataFrame]:
    """Ambil histori harga batch dari Yahoo Finance, dengan retry+backoff per chunk kalau
    gagal (rate-limit/timeout Yahoo Finance sering & transient - dulu satu chunk gagal
    langsung `continue` diam-diam, saham di chunk itu hilang dari scan TANPA ada yang tahu).

    Nama fungsi ini SENGAJA diberi suffix "_v2" dan dijadikan private (underscore) - supaya
    dapat cache key BARU yang PASTI tidak bisa collide dengan cache lama di bawah nama
    `fetch_price_history` (yang sebelumnya sempat berubah bentuk return-nya dari dict jadi
    tuple lalu balik ke dict lagi - kalau nama fungsi TETAP SAMA, ada risiko nyata cache lama
    dari Streamlit Cloud belum bersih saat redeploy dan bentuknya tidak cocok dengan kode baru
    -> crash produksi. Ini persis yang terjadi & sudah diperbaiki dengan ganti nama ini, BUKAN
    cuma mengandalkan asumsi "harusnya Streamlit auto-invalidate cache kalau kode berubah".
    `fetch_price_history()` di bawah adalah wrapper PUBLIK TIDAK di-cache yang stabil - import
    itu, bukan fungsi ini, dari luar modul."""
    import time

    results: dict[str, pd.DataFrame] = {}
    yf_tickers = [f"{t}.JK" for t in tickers]
    chunk_size = 80
    for i in range(0, len(yf_tickers), chunk_size):
        chunk = yf_tickers[i : i + chunk_size]
        data = None
        for attempt in range(max_retries):
            try:
                # auto_adjust=True: harga disesuaikan terhadap stock split/rights issue/dividen.
                # Dulu False -> lonjakan/anjlok harga akibat aksi korporasi (umum di IDX) terbaca
                # sebagai crash/breakout palsu dan merusak level Donchian/MA/RSI di sekitar tanggal itu.
                data = yf.download(
                    chunk, period=period, interval="1d",
                    group_by="ticker", threads=True, progress=False, auto_adjust=True,
                )
                break
            except Exception:
                if attempt < max_retries - 1:
                    time.sleep(2 ** (attempt + 1))  # backoff 2s, 4s, ...
                continue
        if data is None:
            continue
        for yft in chunk:
            kode = yft.replace(".JK", "")
            try:
                # yfinance terbaru (1.5.x) mengembalikan kolom BERTINGKAT (ticker, Open/High/...) juga untuk SATU ticker bila group_by="ticker".
                # Dulu `else data` dipakai untuk chunk berisi satu ticker -> "Close" tidak ketemu -> saham dianggap GAGAL diambil (mis. cek satu saham,
                # atau satu posisi terbuka di jurnal otomatis). Bentuk lama (kolom datar) tetap didukung.
                df = data[yft] if isinstance(data.columns, pd.MultiIndex) else data
                df = df.dropna(how="all")
                if not df.empty and "Close" in df.columns:
                    # Yahoo Finance kadang kasih baris TERAKHIR dgn OHLC semua NaN tapi Volume
                    # terisi (data sesi terbaru belum settle sempurna di sisi Yahoo, sering
                    # terjadi dini hari sebelum bursa buka) - dropna(how="all") di atas TIDAK
                    # menangkap ini krn Volume-nya non-NaN. Baris begini bikin df['Close'].iloc[-1]
                    # jadi NaN utk MAYORITAS saham serentak - meracuni Market Breadth, Score/Signal
                    # screener, RR Kandidat, dst (semua yang pakai .iloc[-1] tanpa cek). Dibuang di
                    # sini (sumbernya), bukan ditambal satu-satu di tiap tempat yang memakainya.
                    df = df.dropna(subset=["Close"])
                    if not df.empty:
                        results[kode] = df
            except Exception:
                continue
    return results


def fetch_price_history(tickers: list[str], period: str = "1y") -> dict[str, pd.DataFrame]:
    """Wrapper PUBLIK stabil - INI yang diimport dari luar modul, bukan
    `_fetch_price_history_cached_v2` langsung. Selalu return dict SAJA (tidak pernah tuple),
    supaya kalaupun implementasi di baliknya berubah lagi nanti, caller yang cuma butuh dict
    harga tidak perlu ikut berubah."""
    return _fetch_price_history_cached_v2(tickers, period)


def get_price_history_with_report(tickers: list[str], period: str = "1y") -> tuple[dict[str, pd.DataFrame], list[str]]:
    """Sama seperti fetch_price_history(), tapi juga kasih tahu saham mana yang gagal
    diambil (setelah retry) - dict + list terpisah, TIDAK menyentuh cache key
    `_fetch_price_history_cached_v2` sama sekali (fungsi ini sendiri tidak di-cache, murah,
    cuma hitung selisih dua list). Pakai ini di app.py/auto_run.py/backtest.py."""
    results = fetch_price_history(tickers, period)
    failed_tickers = [t for t in tickers if t not in results]
    return results, failed_tickers


def compute_metrics(df: pd.DataFrame, params: dict) -> dict | None:
    """Hitung metrik & skor untuk satu saham dari histori harga."""
    lookback = params["donchian_lookback"]
    if df is None or len(df) < lookback + 2:
        return None

    df = df.dropna(subset=["Close", "High", "Low", "Volume"])
    if len(df) < lookback + 2:
        return None

    last = df.iloc[-1]
    if pd.isna(df.iloc[-2]["Close"]):
        return None
    prev_close = float(df.iloc[-2]["Close"])  # float() eksplisit - tanpa ini numpy.float64
    # bikin hasil perbandingan (dipakai classify_gap()'s trend_aligned) jadi numpy.bool_,
    # bukan bool Python murni, ketahuan lewat test yg assert `is True/False`.
    close = float(last["Close"])
    if prev_close == 0:
        return None

    change_pct = (close - prev_close) / prev_close
    # MA20/50/200 dihitung dari Close SEBELUM hari ini (tidak termasuk baris terakhir) -
    # no lookahead. Dipakai classify_gap() ("trend_aligned") DAN "Open=Low Trend Aligned"
    # di bawah - dihitung sekali di sini, dipakai keduanya.
    close_hist = df["Close"].iloc[:-1]
    ma20_prev = float(close_hist.tail(20).mean()) if len(close_hist) >= 20 else None
    ma50_prev = float(close_hist.tail(50).mean()) if len(close_hist) >= 50 else None
    ma200_prev = float(close_hist.tail(200).mean()) if len(close_hist) >= 200 else None
    trend_aligned_bullish = (ma20_prev is not None and ma50_prev is not None and ma200_prev is not None
                              and prev_close > ma20_prev and ma20_prev > ma50_prev and ma50_prev > ma200_prev)

    # Referensi screener profesional (Mark Minervini - Trend Template/SEPA, William O'Neil -
    # CANSLIM, Volatility Contraction Pattern) - user minta dicek "apakah ada yang perlu
    # disempurnakan krn banyak saham potensial tidak masuk & win rate rendah". DIUJI dulu
    # sebelum diterapkan (350 saham/3 tahun, walk-forward, README > "Referensi Screener
    # Profesional"):
    # 1. Posisi vs 52-week High/Low (Minervini): kandidat yg GAGAL kriteria ini (blm >=25%
    #    dari low 52w ATAU masih >AMBANG_BELOW_HIGH52W di bawah high 52w) terbukti MERUGI
    #    secara konsisten (median -2,85%, rata2 -0,41%, split-half +2,64%/+2,26% utk yg
    #    LOLOS) - beda dari filter tren/RS yg cuma memperbesar untung, ini benar2 menyaring
    #    kandidat yg buruk. Dipakai sbg FILTER KERAS di build_trade_candidates().
    #
    #    Ambang sisi "high" DILONGGARKAN dari 25% jadi 35% (sisi "low" TETAP 25%, sisi paling
    #    bernilai) - user (trader modal kecil, butuh frekuensi transaksi lebih sering,
    #    beda konteks dgn Minervini yg modal besar & sengaja jarang transaksi) minta jalan
    #    tengah drpd hapus filter total. Diuji dulu (350 saham/3 tahun): melonggarkan KEDUA
    #    sisi ke 35% nyaris tidak nambah kandidat (375->370, sisi "low" ternyata yg paling
    #    selektif) - TAPI melonggarkan HANYA sisi "high" ke 35% (sisi "low" ttp 25%) beri
    #    hasil lebih baik: kandidat naik 58%->68% (~17% lebih banyak), avg return tetap kuat
    #    +2,20% (msh jauh di atas baseline tanpa filter +1,25%), kelompok yg masih tersaring
    #    (>35% di bawah high) tetap terbukti rugi rata2 (-0,75%) - perlindungannya tidak
    #    hilang. README > "Referensi Screener Profesional".
    AMBANG_ABOVE_LOW52W = 25
    AMBANG_BELOW_HIGH52W = 35
    hist_before_today = df.iloc[:-1]  # SEMUA data SEBELUM hari ini - no lookahead
    pct_above_low52w = pct_below_high52w = None
    minervini_position_ok = False
    if len(hist_before_today) >= 60:
        lookback_52w = min(252, len(hist_before_today))
        window_52w = hist_before_today.iloc[-lookback_52w:]
        low52w = float(window_52w["Low"].min())
        high52w = float(window_52w["High"].max())
        if low52w > 0 and high52w > 0:
            pct_above_low52w = (close - low52w) / low52w * 100
            pct_below_high52w = (high52w - close) / high52w * 100
            minervini_position_ok = pct_above_low52w >= AMBANG_ABOVE_LOW52W and pct_below_high52w <= AMBANG_BELOW_HIGH52W
    # 2. Volatility Contraction Pattern (VCP) proxy: rasio range harian 10 hari TERAKHIR vs
    #    10 hari SEBELUM itu (SEBELUM hari ini, no lookahead) - <0.7 = kontraksi kuat.
    #    TERBUKTI menaikkan win rate (45,9% vs baseline ~33%) & menurunkan SL rate (46,9% vs
    #    ~57-60%) - TAPI median return kelompok ini TETAP NEGATIF (-1,98%), rata-rata
    #    positifnya ditarik oleh sedikit kemenangan BESAR (FORU +60%, FPNI +56%, dst.) -
    #    pola "sering rugi kecil, sesekali untung besar", BUKAN sinyal "pasti untung stabil".
    #    Karena karakternya beda (bukan filter aman spt Minervini), dipakai sbg INFO + boost
    #    RANKING saja (bukan filter keras) - TIDAK diikutkan ke formula Score supaya
    #    kalibrasi score_buy/score_strong_buy yg sudah divalidasi tidak ikut bergeser.
    vcp_rasio_kontraksi = None
    vcp_kuat = False
    if len(hist_before_today) >= 20:
        range_pct_hist = (hist_before_today["High"] - hist_before_today["Low"]) / hist_before_today["Close"] * 100
        recent10 = range_pct_hist.iloc[-10:].mean()
        prior10 = range_pct_hist.iloc[-20:-10].mean()
        if prior10 and prior10 > 0:
            vcp_rasio_kontraksi = float(recent10 / prior10)
            vcp_kuat = vcp_rasio_kontraksi < 0.7

    # 3. Momentum 5 Hari Beruntun + Volume Naik - pola dari kursus user ("ciri saham yang mau
    #    naik: Close lebih tinggi dari hari sebelumnya selama minimal 5 hari, dengan volume
    #    meningkat"). DIUJI dulu (350 saham/3 tahun, walk-forward): TERVALIDASI KUAT -
    #    Return 1D avg +0,43% (vs baseline +0,10%, 4x lipat), Return 5D avg +1,51% (vs
    #    baseline +0,48%, 3x lipat), win rate 40,6-45,7% (lbh tinggi dari Kandidat biasa
    #    ~30-35%), split-half KONSISTEN POSITIF di kedua paruh (bukan cuma searah, tapi
    #    dua2nya benar2 untung) - lebih solid dari VCP di atas. "Volume meningkat" diuji 2
    #    definisi: LONGGAR (rata2 volume 5 hari > rata2 20 hari SEBELUM streak) tervalidasi
    #    baik; KETAT (volume naik SETIAP hari, monoton) GAGAL split-half (N=78 terlalu
    #    kecil, berbalik arah antar paruh) - jadi definisi LONGGAR yang dipakai di sini.
    #    README > "Referensi Screener Profesional" (bagian Momentum 5 Hari).
    momentum_5hari_naik = False
    if len(df) >= 25:
        window_close_5 = df["Close"].iloc[-5:]
        naik_beruntun_5hari = all(window_close_5.iloc[i] > window_close_5.iloc[i - 1] for i in range(1, 5))
        if naik_beruntun_5hari:
            window_vol_5 = df["Volume"].iloc[-5:]
            vol_sebelum_20 = df["Volume"].iloc[-25:-5].mean()
            momentum_5hari_naik = bool(pd.notna(vol_sebelum_20) and window_vol_5.mean() > vol_sebelum_20)

    volume = float(last["Volume"])
    avg_volume20 = float(df["Volume"].tail(20).mean())
    value_traded = close * avg_volume20
    layak_likuiditas = value_traded >= params["min_value_traded"]
    vol_ratio = (volume / avg_volume20) if avg_volume20 > 0 else 0
    # Range harian (High-Low) sbg % Close - indikator volatilitas intraday hari itu, gaya
    # kolom "Range (%)" di scanner eksternal (mis. berdagangangka.id) yg diminta user dibuat
    # serupa. Beda dari ATR (rata-rata N hari) - ini murni rentang HARI INI saja.
    range_pct = ((float(last["High"]) - float(last["Low"])) / close * 100) if close > 0 else 0

    hist = df.iloc[-(lookback + 1) : -1]
    donchian_high = float(hist["High"].max())
    donchian_low = float(hist["Low"].min())
    if close > donchian_high:
        breakout_status = "BREAKOUT"
    elif close < donchian_low:
        breakout_status = "BREAKDOWN"
    else:
        breakout_status = "NETRAL"

    # Pola "Open=Low" (Shaven Bottom/Bullish Marubozu) - candle tanpa ekor bawah, artinya
    # penjual TIDAK PERNAH menekan harga di bawah Open sepanjang hari. EKSPLORATIF - konfirmasi
    # order book real-time "Makan Kanan" TIDAK bisa dibacktest (tidak ada di data historis),
    # TAPI arah return hari berikutnya SUDAH dibacktest (615 saham/5 tahun, sama metodologi
    # dgn Gap Up/Down, README > "Backtest Open=Low"): Setup A avg gross +0,26%/hari,
    # Setup B+Trend Aligned avg +0,30% - KEDUANYA konsisten arah di split-half TAPI lebih
    # kecil dari fee round-trip (0,4%) - net-nya NEGATIF kalau exit dipaksa 1 hari. Jauh
    # lebih lemah dari Gap Up (+2,82%). TETAP eksploratif - BUKAN sinyal auto-trade, user
    # verifikasi order book & RR/exit sendiri sebelum entry.
    open_ = float(last["Open"])
    is_shaven_bottom = open_ > 0 and float(last["Low"]) >= open_ * (1 - 0.15 / 100)
    # "Setup A: Breakout Driver" dari sistem user - shaven bottom YANG JUGA breakout
    # resistance (Donchian High) dengan volume di atas rata-rata. Kombinasi paling
    # "aman" menurut referensi user, TAPI TETAP eksploratif tanpa order book.
    setup_a_breakout = is_shaven_bottom and breakout_status == "BREAKOUT" and vol_ratio > 1.5
    # "Open=Low Trend Aligned" - susunan MA penuh bullish (SAMA persis dgn "Gap Trend
    # Aligned"), khusus dites di Setup B (tanpa breakout): avg naik dari -0,05% (tanpa
    # filter, nyaris tidak ada edge) jadi +0,30% (dgn filter). Info tambahan saja, BUKAN
    # filter keras spt di Gap Up - magnitude-nya masih di bawah fee.
    open_low_trend_aligned = is_shaven_bottom and trend_aligned_bullish

    # "Naik dari Open %" - seberapa jauh harga SEKARANG sudah lari dari Open HARI INI
    # (beda dari "Perubahan %" yg bandingkan ke Close KEMARIN). Bug nyata dari laporan
    # user: klik "Buka Posisi Swing Trading" di waktu sembarang (bukan pas market baru
    # buka) bisa membeli saham yg SUDAH naik >10% dari Open-nya hari itu - kasus nyata
    # SLIS (beli 88, LOSS SL di 79, -10.63%). Dibacktest (615 saham/5 tahun, walk-forward,
    # README > "Filter Anti-Kejar Harga"): SL Rate naik terus (60%->70%) & avg net return
    # jadi NEGATIF konsisten di 2 periode (-0.18%/-0.20%) begitu naik dari Open > 10% saat
    # entry - dipakai `build_trade_candidates()` sbg filter (`max_naik_dari_open_pct`).
    naik_dari_open_pct = ((close - open_) / open_ * 100) if open_ > 0 else 0.0

    gap = classify_gap(open_, prev_close, close, vol_ratio, breakout_status,
                        params.get("gap_min_pct", 3.0), ma20_prev, ma50_prev, ma200_prev)

    is_crash = change_pct < params["crash_veto"]

    if not layak_likuiditas:
        score = -99
    elif is_crash:
        score = -50
    else:
        score = 0
        score += 1 if change_pct > 0 else 0
        score += 1 if change_pct > 0.02 else 0
        score += 1 if change_pct > 0.05 else 0
        score += -1 if change_pct < 0 else 0
        score += -1 if change_pct < -0.02 else 0
        score += 3 if vol_ratio > 1.5 else (2 if vol_ratio > 1 else 0)
        score += 2 if vol_ratio > 3 else 0
        score += 3 if breakout_status == "BREAKOUT" else (-2 if breakout_status == "BREAKDOWN" else 0)

    if score == -99:
        signal = "SKIP (ILIKUID)"
    elif score == -50:
        signal = "SKIP (CRASH VETO)"
    elif score >= params["score_strong_buy"]:
        signal = "STRONG BUY"
    elif score >= params["score_buy"]:
        signal = "BUY"
    elif score <= params["score_strong_sell"]:
        signal = "STRONG SELL"
    elif score <= params["score_sell"]:
        signal = "SELL"
    else:
        signal = "HOLD"

    return {
        "Harga": close,
        # Tanggal baris valid TERAKHIR yang benar-benar dipakai sbg "Harga" - Yahoo Finance
        # kadang lag sampai ~1 hari bursa utk saham mid/small-cap (data hari terbaru belum
        # settle), jadi "Harga" bisa merujuk ke penutupan KEMARIN/lusa, bukan selalu hari ini.
        # Ditampilkan di UI supaya user tidak mengira ini selalu harga live hari ini.
        "Tanggal Harga": last.name.strftime("%d %b %Y") if hasattr(last.name, "strftime") else "-",
        "Perubahan %": change_pct,
        "Naik dari Open %": round(naik_dari_open_pct, 2),
        "Range %": range_pct,
        "Volume": volume,
        "Avg Volume 20D": avg_volume20,
        "Value Traded (Rp)": value_traded,
        "Volume Ratio": vol_ratio,
        "Donchian High": donchian_high,
        "Donchian Low": donchian_low,
        "Status Breakout": breakout_status,
        "Layak Likuiditas": layak_likuiditas,
        "Score": score,
        "Signal": signal,
        "Open=Low": is_shaven_bottom,
        "Setup A Breakout": setup_a_breakout,
        "Open=Low Trend Aligned": open_low_trend_aligned,
        "Gap %": gap["pct"],
        "Gap Type": gap["type"],
        "Gap Konfirmasi": gap["confirmed"],
        "Gap Breakout": gap["breakout_confirmed"],
        "Gap Trend Aligned": gap["trend_aligned"],
        "Minervini Position OK": minervini_position_ok,
        "Pct Above Low52w": round(pct_above_low52w, 1) if pct_above_low52w is not None else None,
        "Pct Below High52w": round(pct_below_high52w, 1) if pct_below_high52w is not None else None,
        "VCP Kuat": vcp_kuat,
        "VCP Rasio Kontraksi": round(vcp_rasio_kontraksi, 2) if vcp_rasio_kontraksi is not None else None,
        "Momentum 5 Hari": momentum_5hari_naik,
        # Tanggal bar TERAKHIR yang tersedia (raw Timestamp, BUKAN string "Tanggal Harga" yg
        # sudah diformat "%d %b" & kehilangan info tahun) - dipakai build_screener_table() utk
        # mendeteksi saham yg SEDANG SUSPEN/tidak aktif diperdagangkan (README > "Filter Saham
        # Tidak Aktif/Suspen"). Bukan kolom tampilan (tidak ada di `cols`, otomatis hilang
        # setelah proyeksi akhir build_screener_table()).
        "_tanggal_harga_raw": last.name if hasattr(last.name, "strftime") else None,
    }


def build_screener_table(price_data: dict[str, pd.DataFrame], names: pd.DataFrame, params: dict) -> pd.DataFrame:
    rows = []
    name_map = dict(zip(names["Kode"], names["Nama"]))
    
    for kode, df in price_data.items():
        m = compute_metrics(df, params)
        if m is None:
            continue
        
        # === QUALITY VALIDATION ===
        try:
            if len(df) >= 50:
                quality = get_quality_rating(df)
            else:
                quality = {
                    "rating": "INSUFFICIENT",
                    "emoji": "",
                    "score": 0,
                    "trend_stars": 0,
                    "smart_money_status": "N/A",
                    "momentum_strength": "N/A"
                }
        except Exception as e:
            print(f"Error quality validation for {kode}: {e}")
            quality = {
                "rating": "ERROR",
                "emoji": "⚠️",
                "score": 0,
                "trend_stars": 0,
                "smart_money_status": "ERROR",
                "momentum_strength": "ERROR"
            }
        
        # === REKOMENDASI TRADING ===
        try:
            rec = get_trade_recommendation(quality)
        except Exception as e:
            print(f"Error recommendation for {kode}: {e}")
            rec = {
                "recommendation": "ERROR",
                "confidence": 0,
                "reason": "Error",
                "color": "#dc2626",
                "emoji": "❌",
                "display": "❌ ERROR"
            }
        
        m["Kode"] = kode
        m["Nama"] = name_map.get(kode, "")
        
        # Kolom quality
        m["Quality"] = f"{quality['emoji']} {quality['rating']}"
        m["Quality Score"] = round(quality["score"], 1)
        m["Trend"] = "⭐" * quality["trend_stars"]
        m["Smart Money"] = quality["smart_money_status"]
        m["Momentum"] = quality["momentum_strength"]
        
        # Kolom rekomendasi
        m["Rekomendasi"] = rec["display"]
        m["Confidence"] = f"{rec['confidence']}%"
        m["Alasan"] = rec["reason"]
        
        rows.append(m)
        
    if not rows:
        return pd.DataFrame()
        
    out = pd.DataFrame(rows)
    out["Chart"] = out["Kode"].map(tradingview_url)

    # Filter saham TIDAK AKTIF/SUSPEN - laporan user: DOOH suspen tapi masih muncul di
    # screener (bisa jadi kandidat BELI utk saham yg TIDAK BISA ditransaksikan hari itu).
    # Deteksi 2 pola suspen sekaligus (keduanya nyata terlihat dari data histori DOOH):
    # (a) bar hari itu MUNCUL tapi Volume=0 (semua OHLC rata krn tidak ada transaksi sama
    #     sekali - lihat bar 6 Agu DOOH: O=H=L=C=274, Volume=0), (b) bar hari itu BELUM/TIDAK
    #     muncul sama sekali (bar terakhir yg tersedia LEBIH LAMA dari bar terbaru saham lain
    #     di scan yg sama - pasar jelas sudah update, saham ini yg tertinggal). Referensi
    #     "tanggal terbaru pasar" dipakai MAX tanggal bar di seluruh batch scan ini (bukan
    #     hardcode hari ini) - supaya tetap benar kalau scan dijalankan sebelum data market
    #     ter-update semua (semua saham sama2 "tertinggal" 1 hari -> tidak ada yg salah
    #     kefilter). TIDAK menampilkan kolom info terpisah (user minta "tidak masuk screener"
    #     sepenuhnya) - excluded list di-print ke log server saja utk transparansi debug.
    if "_tanggal_harga_raw" in out.columns:
        tanggal_terbaru_pasar = out["_tanggal_harga_raw"].max()
        saham_aktif = (out["_tanggal_harga_raw"] == tanggal_terbaru_pasar) & (out["Volume"] > 0)
        tidak_aktif = out.loc[~saham_aktif, "Kode"].tolist()
        if tidak_aktif:
            print(f"⚠️ Saham tidak aktif/suspen (dikeluarkan dari screener): {tidak_aktif}")
        out = out[saham_aktif].reset_index(drop=True)

    cols = [
        "Kode", "Nama", "Harga", "Tanggal Harga", "Perubahan %", "Naik dari Open %", "Range %", "Volume Ratio", "Value Traded (Rp)",
        "Status Breakout", "Chart", "Layak Likuiditas", "Score", "Signal",
        "Rekomendasi", "Confidence", "Alasan",
        "Quality", "Quality Score", "Trend", "Smart Money", "Momentum",
        "Open=Low", "Setup A Breakout", "Open=Low Trend Aligned",
        "Gap %", "Gap Type", "Gap Konfirmasi", "Gap Breakout", "Gap Trend Aligned",
        "Minervini Position OK", "Pct Above Low52w", "Pct Below High52w", "VCP Kuat", "VCP Rasio Kontraksi",
        "Momentum 5 Hari",
        "Donchian High", "Donchian Low", "Avg Volume 20D", "Volume"
    ]
    
    existing_cols = [c for c in cols if c in out.columns]
    out = out[existing_cols].sort_values("Score", ascending=False).reset_index(drop=True)
    return out


def classify_daytrading_tipe(now=None) -> str:
    """BPJS (Beli Pagi Jual Sore) kalau sekarang pagi WIB, BSJP (Beli Sore Jual Pagi) kalau sore/malam."""
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        now = now or datetime.now(ZoneInfo("Asia/Jakarta"))
    except Exception:
        now = now or datetime.now()
    return "BPJS" if now.hour < 13 else "BSJP"


def tradingview_url(kode: str) -> str:
    return f"https://www.tradingview.com/chart/?symbol=IDX%3A{kode}"


def _donchian_levels(df: pd.DataFrame, lookback: int):
    """Donchian High/Low dari `lookback` hari SEBELUM hari ini (hari ini tidak dihitung)."""
    if df is None or len(df) < lookback + 2:
        return None, None
    hist = df.iloc[-(lookback + 1) : -1]
    return float(hist["High"].max()), float(hist["Low"].min())


def _hitung_hari_likuid(df: pd.DataFrame, min_value_traded: float, window: int = 20) -> int | None:
    """Berapa dari `window` hari TERAKHIR (termasuk hari ini) yang Value Traded HARIAN-nya
    SENDIRI (Close x Volume hari itu, BUKAN rata-rata) sudah >= `min_value_traded` -
    kolom INFO (2026-09-12, user khawatir saham yang "cuma meledak sewaktu-waktu" susah
    dijual lagi setelah volume sepi kembali; gate likuiditas UTAMA pakai RATA-RATA 20
    hari, jadi bisa tertarik naik oleh 1-2 hari lonjakan meski hari lainnya sepi).

    SENGAJA info, BUKAN filter keras - diuji dulu sbg filter (README > "Info Konsistensi
    Likuiditas"): hasil justru MENYESATKAN (grup 'spiky' PF 139 tapi ternyata cuma
    segelintir winner ekstrem terkonsentrasi di 1-2 saham/periode, BUKAN edge sistematis
    - dan backtest MEMANG tidak bisa menguji risiko eksekusi nyata krn selalu asumsi
    order terisi persis di harga manapun). Ditampilkan apa adanya spy user bisa nilai
    sendiri, bukan sistem yang memutuskan."""
    if df is None or len(df) < 1 or min_value_traded is None or min_value_traded <= 0:
        return None
    daily_value = df["Close"] * df["Volume"]
    window_vals = daily_value.tail(window)
    return int((window_vals >= min_value_traded).sum())


def build_trade_candidates(table: pd.DataFrame, price_data: dict, lookback: int, min_rr: float = 2.0,
                            top_n: int = 10, signal_filter=("STRONG BUY", "BUY"),
                            require_bullish_regime: bool = False, regime_status: str | None = None,
                            total_equity: float | None = None, risk_pct: float = 1.0,
                            max_naik_dari_open_pct: float = 10.0,
                            require_minervini_position: bool = True) -> pd.DataFrame:
    """
    Entry = harga sekarang. Stop Loss = Donchian Low (lookback) - stop struktural, bukan persen tetap.
    Target = Donchian High + (Donchian High - Donchian Low) - proyeksi measured-move dari lebar channel.
    RR = (Target-Entry)/(Entry-SL), difilter RR >= min_rr supaya rasio untung:rugi benar-benar >2:1.

    SYARAT "CLOSE SOLID" (2026-09-12, sama temuan dgn build_simple_candidates() - user
    tunjukkan MGNA: puncak intraday +33,8%, tutup cuma +4,41%, "fade" besar; lalu minta
    diterapkan jg ke sini krn Screener Sederhana jarang sinyal): Close hari ini wajib di
    30% teratas rentang High-Low hari itu (ARA/limit terkunci = High==Low dihitung solid,
    bukan dibuang). DIUJI (336 saham/3 tahun, walk-forward, proxy formula fungsi ini -
    target 1,0x, RR>=2,0, SL cap 10%): PF 2,96->3,71 (+25%), avg +6,81%->+9,00%,
    split-half LEBIH konsisten (+9,5%/+8,5% vs +7,9%/+5,7%), N 901->664 (msh 47,8% hari
    ada sinyal, tetap sering muncul).

    require_bullish_regime=True: kembalikan kosong kalau regime_status bukan "BULLISH" (dari
    market_regime()). Divalidasi lewat backtest realistis + walk-forward out-of-sample untuk
    Swing (lookback=20): breakout system ini net RUGI di pasar sideways/bearish IHSG, net
    PROFIT konsisten di kedua periode uji kalau cuma aktif saat IHSG > MA50. TIDAK divalidasi
    untuk Day Trading (lookback pendek) - jangan diaktifkan di sana tanpa bukti serupa.

    max_naik_dari_open_pct: Filter ANTI-KEJAR HARGA - lewati kandidat yg "Harga" (Entry)
    sudah lari > angka ini (%) dari Open HARI ITU. Bug nyata dari laporan user: klik "Buka
    Posisi Swing Trading" di waktu sembarang (bukan pas market baru buka) bisa membeli saham
    yg SUDAH naik >10% dari Open, lalu koreksi kecil langsung kena SL (kasus nyata: SLIS beli
    88, LOSS SL di 79, -10.63%). Dibacktest (615 saham/5 tahun, walk-forward, README > "Filter
    Anti-Kejar Harga"): SL Rate naik 60%->70% & avg net return jadi NEGATIF KONSISTEN di 2
    periode (-0.18%/-0.20%, hampir identik) begitu naik dari Open > 10% saat entry.

    total_equity + risk_pct: kalau total_equity diisi (>0), kolom "Lot" dihitung otomatis dari
    risiko (risk_pct% dari total_equity dibagi jarak Entry-SL dalam Rupiah) - BUKAN lagi angka
    tetap 10 lot untuk semua saham tanpa peduli harga atau modal. Sama seperti rumus
    `calculators.risk_management_calculator()`, cuma dihitung inline di sini. Kalau total_equity
    kosong (default, mis. belum ada snapshot Equity), "Lot" tidak diisi - caller/consumer di
    hilir (open_positions_from_candidates) tetap fallback ke default lama.

    require_minervini_position (default True): filter dari referensi screener profesional
    (Mark Minervini - Trend Template/SEPA) - user minta dicek "apa yang perlu disempurnakan
    krn win rate rendah, banyak saham potensial tidak masuk". Dibacktest (350 saham/3 tahun,
    walk-forward, README > "Referensi Screener Profesional"): kandidat yang GAGAL posisi ini
    (belum >=25% dari low 52 minggu ATAU masih >25% di bawah high 52 minggu) terbukti MERUGI
    secara konsisten (median -2,85%, rata2 -0,41%, split-half +2,64%/+2,26% utk yg lolos) -
    beda dari filter tren MA/RS relatif yg sudah diuji sebelumnya (cuma memperbesar untung,
    TIDAK mengurangi rugi), filter ini benar2 menyaring kandidat yang secara historis buruk.
    """
    if require_bullish_regime and regime_status != "BULLISH":
        return pd.DataFrame()
    rows = []
    picks = table[table["Signal"].isin(signal_filter)]
    for _, r in picks.iterrows():
        kode = r["Kode"]
        naik_dari_open = r.get("Naik dari Open %", 0)
        if pd.notna(naik_dari_open) and naik_dari_open > max_naik_dari_open_pct:
            continue
        if require_minervini_position and not bool(r.get("Minervini Position OK", False)):
            continue
        df = price_data.get(kode)
        dh, dl = _donchian_levels(df, lookback)
        if dh is None or dl is None or dl <= 0:
            continue
        entry = float(r["Harga"])
        # Syarat "Close solid" (2026-09-12, sama temuan dgn build_simple_candidates() di
        # bawah, user minta diterapkan juga ke sini krn Screener Sederhana jarang sinyal)
        # - Close hari ini wajib di 30% teratas rentang High-Low hari itu (ARA/limit
        # terkunci = High==Low dihitung solid, bukan dibuang). DIUJI (336 saham/3 tahun,
        # walk-forward, proxy formula Kandidat - target 1,0x, RR>=2,0, SL cap 10%): PF
        # 2,96->3,71 (+25%), avg +6,81%->+9,00%, split-half LEBIH konsisten (+9,5%/+8,5%
        # vs +7,9%/+5,7%), N 901->664 (msh 47,8% hari ada sinyal, TETAP sering).
        if df is not None and len(df) >= 1:
            today_high = float(df["High"].iloc[-1])
            today_low = float(df["Low"].iloc[-1])
            day_range = today_high - today_low
            close_pos = 1.0 if day_range <= 0 else (entry - today_low) / day_range
            if close_pos < 0.7:
                continue
        # Stop Loss = PALING KETAT dari (Donchian Low, MA20, 10% di bawah entry) yang masih
        # < entry - BUKAN Donchian Low murni. Diuji head-to-head (walk-forward, 615 saham
        # x 5 tahun, regime IHSG>MA50, RR>=1.5, fee dipotong, metodologi sama dgn README >
        # "Backtest Historis"): capped MENANG di SEMUA metrik vs Donchian murni - Total
        # Return Bersih +3025% vs +791% (~4x), Risiko % rata-rata 7.7% vs 15.9%, Risiko %
        # maksimum 10% (dibatasi) vs 65.6% (bisa ekstrem tak masuk akal, mis. jarak SL 43%
        # dari entry). Donchian Low murni dulu dipakai krn itu yg pertama divalidasi, TAPI
        # tidak pernah dibandingkan langsung dgn varian capped ini sampai user tanya "apakah
        # keduanya sudah dibacktest" - ternyata capped jauh lebih baik. Lihat README.
        ma20 = float(df["Close"].rolling(20).mean().iloc[-1]) if df is not None and len(df) >= 20 else dl
        sl_cap = entry * 0.90
        sl_candidates = [x for x in [dl, ma20, sl_cap] if x < entry]
        sl = max(sl_candidates) if sl_candidates else sl_cap
        if entry <= sl:
            continue
        target = dh + (dh - dl)
        risk = entry - sl
        reward = target - entry
        if risk <= 0 or reward <= 0:
            continue
        rr = reward / risk
        if rr < min_rr:
            continue
        row_out = {
            "Saham": kode, "RR": round(rr, 2), "Entry": round(entry, 0),
            "Target": round(target, 0), "Stop Loss": round(sl, 0),
            "Score": int(r["Score"]), "Nilai Transaksi": r["Value Traded (Rp)"],
            "Hari Likuid (20h)": _hitung_hari_likuid(df, DEFAULT_PARAMS["min_value_traded"]),
            "Chart": tradingview_url(kode),
            # VCP Kuat (kontraksi volatilitas sebelum breakout, referensi Minervini/VCP) -
            # TERBUKTI menaikkan win rate (45,9% vs baseline ~33%) & menurunkan SL rate (46,9%
            # vs ~57-60%), TAPI median return kelompoknya TETAP NEGATIF (-1,98%) - rata2
            # positifnya ditarik sedikit kemenangan besar, bukan "pasti untung stabil". Karena
            # karakternya beda dari filter aman Minervini di atas, TIDAK dijadikan filter
            # keras - cuma boost RANKING (diprioritaskan di antara kandidat RR yang sama) &
            # info kolom, TIDAK diikutkan ke Score (jaga kalibrasi score_buy/score_strong_buy
            # yang sudah divalidasi terpisah).
            "VCP Kuat": bool(r.get("VCP Kuat", False)),
            # Momentum 5 Hari Beruntun + Volume Naik (pola dari kursus user) - TERVALIDASI
            # LEBIH KUAT dari VCP di atas: avg return +0,43%/+1,51% (1D/5D) vs baseline
            # +0,10%/+0,48%, split-half KONSISTEN POSITIF di kedua paruh (bukan cuma searah).
            # Diprioritaskan LEBIH TINGGI dari VCP Kuat di sort ranking (README > "Referensi
            # Screener Profesional").
            "Momentum 5 Hari": bool(r.get("Momentum 5 Hari", False)),
        }
        if total_equity and total_equity > 0:
            risiko_rp = total_equity * (risk_pct / 100)
            lembar = risiko_rp / risk  # risk = entry - sl (Rupiah per lembar), sudah divalidasi > 0 di atas
            lot = int(lembar // 100)  # dibulatkan KE BAWAH, sesuai aturan 1 lot = 100 lembar
            if lot < 1:
                # Jarak Entry-SL saham ini terlalu lebar utk risk budget - beli 1 lot pun sudah
                # melebihi risk_pct% dari modal. JANGAN fallback ke lot default (itu justru
                # melanggar batas risiko yang diminta) - lewati saham ini sepenuhnya.
                continue
            row_out["Lot"] = lot
        rows.append(row_out)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    # Urutan sort: RR (utama) -> Momentum 5 Hari (boost KEDUA, bukti lebih kuat & konsisten
    # dari VCP - lihat komentar "Momentum 5 Hari" di atas) -> VCP Kuat (boost KETIGA) -> Score.
    # Kandidat dgn RR sama diprioritaskan yg lolos boost2 ini, TANPA mengubah RR/Score itu
    # sendiri (keduanya cuma boost ranking, bukan filter keras - lihat komentar masing2).
    return out.sort_values(["RR", "Momentum 5 Hari", "VCP Kuat", "Score"],
                            ascending=[False, False, False, False]).head(top_n).reset_index(drop=True)


def compute_zigzag_pivots(close: pd.Series, threshold_pct: float = 10.0) -> list[tuple[int, float, str]]:
    """Rangkaian pivot Zig Zag (index posisi, harga, tipe 'H'/'L') dari seri harga Close.

    Definisi: pivot baru terbentuk begitu harga berbalik >= threshold_pct% dari extreme
    (titik tertinggi/terendah) yang sedang berjalan - memfilter noise kecil, cuma
    menyisakan swing signifikan (standar umum utk indikator Zig Zag saham).

    PERINGATAN WALK-FORWARD (ditemukan 2026-09-01, README > catatan bug lookahead
    ZigZag): fungsi ini AMAN dipakai live HANYA kalau `close` yang diberikan SUDAH
    dipotong pas sampai "hari ini" (spt cara screener.py memanggilnya dulu, price_data
    live memang selalu begitu). KALAU dipanggil dengan seri yang lebih panjang dari itu
    (msl. seluruh histori 3 tahun utk backtest) lalu hasil pivot-nya dicocokkan ke index
    hari T tanpa peduli KAPAN pivot itu SEBENARNYA terkonfirmasi (bisa jauh setelah T,
    memakai data yg belum ada pada hari T) - itu LOOKAHEAD, bukan walk-forward, meski
    kelihatannya aman krn extreme_idx pivot itu sendiri <= T. Ini persis bug yang bikin
    validasi jalur "Zig Zag" di `build_simple_candidates()` (SUDAH DIHAPUS dari sana)
    melebih-lebihkan frekuensi sinyal 6x. Kalau mau backtest walk-forward yang benar,
    hitung ULANG per-hari dgn seri yg dipotong s.d. hari itu saja (atau versi 1-pass
    yang cek konfirmasi TEPAT saat itu terjadi, bukan cek keanggotaan belakangan)."""
    pivots: list[tuple[int, float, str]] = []
    if len(close) < 2:
        return pivots
    direction = None  # None=belum tentu arah, 'up', 'down'
    extreme_idx = 0
    extreme_price = close.iloc[0]
    for i in range(1, len(close)):
        price = close.iloc[i]
        if direction in (None, "up"):
            if price > extreme_price:
                extreme_price = price
                extreme_idx = i
            drop_pct = (extreme_price - price) / extreme_price * 100
            if direction == "up" and drop_pct >= threshold_pct:
                pivots.append((extreme_idx, extreme_price, "H"))
                direction = "down"
                extreme_price = price
                extreme_idx = i
            elif direction is None:
                rise_pct = (price - close.iloc[0]) / close.iloc[0] * 100
                if rise_pct >= threshold_pct:
                    direction = "up"
                elif price < extreme_price:
                    extreme_price = price
                    extreme_idx = i
        if direction in (None, "down"):
            if price < extreme_price:
                extreme_price = price
                extreme_idx = i
            rise_pct = (price - extreme_price) / extreme_price * 100
            if direction == "down" and rise_pct >= threshold_pct:
                pivots.append((extreme_idx, extreme_price, "L"))
                direction = "up"
                extreme_price = price
                extreme_idx = i
    return pivots


def build_simple_candidates(table: pd.DataFrame, price_data: dict, lookback: int = 20,
                             min_rr: float = 1.5, top_n: int = 20,
                             require_bullish_regime: bool = False, regime_status: str | None = None,
                             total_equity: float | None = None, risk_pct: float = 1.0,
                             sl_cap_pct: float = 0.05,
                             min_value_traded: float = 0.0, target_proj_mult: float = 0.5,
                             volume_ratio_max: float = 1.0) -> pd.DataFrame:
    """SCREENER SEDERHANA (pembanding) - user: "apakah perlu buat screener pembanding.
    mungkin lebih sederhana tapi bisa winrate lebih tinggi dan buy/sellnya tepat", lalu
    "target saya yang penting profit dengan risk rendah, tetap profesional."

    Entry = **Breakout**: Harga > Donchian High (lookback hari) + wajib lolos Posisi
    52-minggu/Minervini + Volume Ratio <= 1.0 (volume hari ini DI BAWAH rata-rata 20
    hari - KEBALIKAN dari intuisi umum "volume tinggi = konfirmasi kuat", TAPI terbukti
    lebih baik di data) + Close solid (lihat catatan "close_pos" di bawah). DIUJI (336
    saham/3 tahun, walk-forward, batas realistis 5 slot posisi baru/hari, SUDAH termasuk
    syarat close_pos): N=169/3th (18,5% hari ada sinyal), avg +22,71%/trade, win rate
    76%, Profit Factor 18,33, split-half STABIL & MEMBAIK (+21,7%/+23,8%).

    ZIG ZAG DIHAPUS (2026-09-01, user: "hapus zigzat, kalau itu yang terbaik", setelah
    saya laporkan temuan). Riwayat singkat: sempat ditambahkan sbg jalur entry KEDUA
    (pivot reversal 10%, "lebih dini dari breakout") krn user mengeluhkan Breakout
    terlambat menangkap harga yg sudah naik. TAPI skrip backtest yg dipakai memvalidasi
    jalur ini (termasuk semua angka lama di komentar sebelumnya - N=1.035 dst.) ternyata
    punya BUG LOOKAHEAD: pivot dikonfirmasi pakai pengetahuan 3 TAHUN KE DEPAN (bukan
    cuma data s.d. hari itu spt yg dilakukan kode aslinya di sini) - dibuktikan dgn
    sampel 20 saham: metode lookahead bilang 141 hari-sinyal, walk-forward yg BENAR cuma
    24 (6x lipat lebih sedikit). Diuji ULANG dgn walk-forward yg benar: ZigZag SENDIRIAN
    cuma N=23/3th (2,4% hari, sangat langka), avg +4,11%, win rate 39,1%, PF 2,40,
    split-half +11,12%/-2,32% (paruh kedua NEGATIF - tanda sampel terlalu kecil utk
    dipercaya, bukan terbukti bagus ATAU buruk). Dibandingkan Breakout yg jauh lebih kuat
    & stabil di atas, keputusan user: hapus jalur ini sepenuhnya, screener kembali
    Breakout-saja spt sebelum Zig Zag ditambahkan. `compute_zigzag_pivots()` TETAP
    disimpan di file ini (tidak dipakai lagi di sini) - siapa tahu berguna utk fitur lain
    nanti, TAPI JANGAN dipakai lagi utk backtest tanpa memastikan pemanggilnya walk-
    forward yg benar (lihat catatan bug di atas).

    SL dibatasi 5% (sl_cap_pct=0.05, BUKAN 10% seperti build_trade_candidates()) - diuji
    terpisah (user: "apakah rugi terburuk bisa diturunkan misal maksimal 5%") DAN diuji
    ULANG stlh Zig Zag dihapus (Breakout saja, walk-forward benar): 3%->PF 12,27 (N=244,
    plg stabil +14,38%/+14,51%), 5%->PF 12,49 (N=204, TERTINGGI, skrg live default),
    10%->PF 10,76 (N=116, avg/winrate tertinggi tapi PF turun). 5% tetap pilihan terbaik
    scr PF, TAPI ini trade-off jujur (avg return vs frekuensi vs risiko per trade) -
    dibiarkan bisa dipilih user (sl_cap_pct), bukan dipaksa satu angka.

    Exit-nya BUKAN tanggung jawab fungsi ini (Target/SL di sini cuma level AWAL) - lihat
    `simple_journal.py::auto_close_positions()` utk mekanisme Target-Lock + partial-lock
    2-lapis yang dipasangkan dgn screener ini.

    GATE LIKUIDITAS (`min_value_traded`, 2026-08-31): user minta checkbox serupa yg sudah
    ada di tab Kandidat ("Wajib posisi 52-minggu"). Ketemu SAAT itu: fungsi ini TIDAK
    PERNAH cek "Layak Likuiditas" sama sekali (beda dgn `build_trade_candidates()` yg
    dilindungi gate Rp 3 M/hari via Score=-99 di `compute_metrics()`) - saham tidak
    likuid bisa lolos jadi kandidat di sini tanpa disaring. Default 0 (nonaktif, SAMA
    perilaku sblm diperbaiki) - checkbox di app.py mengaktifkannya ke
    `DEFAULT_PARAMS["min_value_traded"]` (Rp 3 M) kalau dicentang.

    Sengaja fungsi TERPISAH dari `build_trade_candidates()` (bukan parameter baru di sana)
    - biar sistem lama TIDAK BERUBAH sama sekali & bisa dibandingkan apel-ke-apel scr live
    lewat jurnal terpisah (`simple_journal.py`, sheet Google Sheets sendiri), bukan cuma
    backtest sekali jalan.

    RR MINIMUM - disweep 1.0-5.0 (Breakout saja, walk-forward benar, 2026-09-01): naik
    MONOTON tanpa goyang (1.0=PF8,54 -> 1.5=10,77 -> 2.0=12,64 -> 2.5=13,86 -> 3.0=13,31
    -> 4.0=17,10 -> 5.0=13,22, N terus menyusut 258->57). Dipertahankan **1.5** - trade-off
    kualitas-vs-frekuensi yg sadar, bukan angka "terbaik" tunggal (README > catatan
    "efek menumpuk 2 pengetatan" - pelajaran dari saat RR & target proyeksi PERNAH
    dinaikkan bersamaan tanpa cek ulang efek frekuensi gabungannya, screener jadi sering
    kosong).

    TARGET PROYEKSI (`target_proj_mult`, default 0,5x) - PERINGATAN: klaim lama di sini
    ("0,5x adalah puncak optimum interior, terbukti bukan overfitting") SALAH, ditemukan
    saat audit ulang 2026-09-01 - klaim itu dihitung dgn sistem yg MASIH menyertakan
    ZigZag yg lookahead-bug (lihat catatan di atas). Diuji ULANG (Breakout saja,
    walk-forward benar): PF naik MONOTON semakin ke bawah (0,25x=13,00 -> 0,3x=12,54 ->
    0,4x=11,67 -> 0,5x=10,77 -> 0,75x=8,00 -> 1,0x=7,50), baru mendatar ~7,8-8,0 di atas
    1,0x - TIDAK ADA puncak interior, ini trade-off kualitas-vs-frekuensi biasa (spt RR
    minimum di atas), bukan optimum objektif. 0,5x dipertahankan sbg titik tengah yg
    wajar (N=227 msh cukup sering), TAPI kalau user mau kualitas lebih tinggi dgn
    konsekuensi sinyal lebih jarang, 0,25-0,3x adalah pilihan sah, bukan "salah".

    LIKUIDITAS (`min_value_traded`) - DIUJI di sistem lama (msh menyertakan ZigZag
    lookahead-bug, BELUM diuji ulang Breakout-saja): OFF (PF 9,00) > ON/Rp 3M (PF 6,76) -
    HATI-HATI, ini BUKAN bukti gate likuiditas buruk. Universe backtest (336 saham) SUDAH
    kurasi ke saham yg reasonably likuid - saham BENAR-BENAR tidak likuid (yg jadi alasan
    gate ini ada, spy tidak salah pilih saham yg mustahil dieksekusi riil) TIDAK terwakili
    di sample ini, jadi hasil "OFF menang" mencerminkan bias sample, BUKAN bukti nyata thd
    risiko eksekusi di dunia nyata (962 saham penuh, byk yg genuinely tidak likuid). Gate
    TETAP dipertahankan aktif (checkbox default ON di app.py) - keputusan ini TIDAK
    diubah oleh temuan backtest ini.

    VOLUME_RATIO_MAX (2026-09-12) - user: "berhari2 saya ikuti screener sederhana hampir
    tidak ada yang tertangkap...mungkin volume rasio perlu dicari idealnya". Diagnostik
    funnel (data fresh, 333 saham/30 hari terakhir) membuktikan syarat volume adalah
    PENGHALANG TERBESAR (-85,7% dari kandidat yg sudah lolos Breakout+Minervini, jauh di
    atas penghalang lain). Diuji SWEEP PENUH (336 saham/3 tahun, walk-forward, formula
    CURRENT - close_pos>=0.7, sl_cap_pct=0.05, target_proj_mult=0.5, exit 2-lapis+Sinyal
    Jual Dini SAMA dgn simple_journal.py live): TRADE-OFF MONOTON MURNI (bukan optimum
    interior spt SL cap/RR/target_proj_mult) - makin longgar ambangnya, makin sering sinyal
    TAPI PF turun terus, tidak ada titik yang menang di KEDUA sisi sekaligus:
        <=0.3: N=47   PF=33,35  |  <=0.5: N=60   PF=27,46  |  <=0.7: N=93   PF=28,71
        <=1.0: N=168  PF=18,33 (DEFAULT)  |  <=1.3: N=260  PF=10,84  |  <=1.5: N=315 PF=9,16
        <=2.0: N=425  PF=6,97  |  tanpa syarat: N=654  PF=5,30
    Volume TINGGI (>=1.0, kebalikannya) diuji sbg pembanding: PF cuma 2,84-3,47 - jauh
    lebih lemah, mengkonfirmasi ULANG (bukan cuma warisan asumsi lama) bahwa volume RENDAH
    saat breakout memang genuine edge. Dipertahankan default 1,0 (titik yg sudah lama
    live & terbukti), TAPI dibuat bisa diatur user (slider di app.py, 0,3-2,0) - user modal
    kecil yang butuh frekuensi lebih sering & rela PF sedikit lebih rendah (msh solid,
    bukan buruk) bisa naikkan ke 1,3-1,5 sendiri. README > "Sweep Volume Ratio Screener
    Sederhana" utk detail lengkap termasuk avg return/win rate per titik."""
    if require_bullish_regime and regime_status != "BULLISH":
        return pd.DataFrame()
    minervini_ok = table["Minervini Position OK"].fillna(False)
    breakout = table["Harga"] > table["Donchian High"]
    volume_rendah = table["Volume Ratio"].fillna(999) <= volume_ratio_max
    # Gate likuiditas OPSIONAL (min_value_traded=0 -> nonaktif, SAMA perilaku sblm ini
    # ditambahkan - lihat catatan checkbox di app.py). BUKAN duplikat gate di
    # compute_metrics() (yang cuma menghukum Score, TIDAK memfilter baris keluar dari
    # `table` - jadi fungsi ini SEBELUMNYA bisa lolos saham tidak likuid sama sekali).
    if min_value_traded and min_value_traded > 0 and "Value Traded (Rp)" in table.columns:
        likuiditas_ok = table["Value Traded (Rp)"].fillna(0) >= min_value_traded
    else:
        likuiditas_ok = pd.Series(True, index=table.index)
    is_breakout_row = breakout & minervini_ok & volume_rendah & likuiditas_ok

    picks = table[is_breakout_row]
    rows = []
    for _, r in picks.iterrows():
        kode = r["Kode"]
        df = price_data.get(kode)
        dh, dl = _donchian_levels(df, lookback)
        if dh is None or dl is None or dl <= 0:
            continue
        entry = float(r["Harga"])
        # Syarat "Close solid" (2026-09-12, user tunjukkan MGNA: puncak intraday +33,8%,
        # tutup cuma +4,41% - "fade" besar, banyak yg jual di harga tinggi) - Close hari
        # breakout HARUS di 30% teratas rentang High-Low hari itu (dekat High = gain
        # dipertahankan, bukan dibuang sebelum tutup). Hari ARA/limit terkunci (High==Low,
        # tidak ada rentang sama sekali) dihitung SOLID (close_pos=1.0), bukan dibuang -
        # gain-nya memang tidak sempat/bisa di-fade krn harga tidak bergerak dari limit.
        # DIUJI (336 saham/3 tahun, walk-forward, sistem gabungan): PF 12,49->18,33 (+47%),
        # avg +18,51%->+22,71%, win rate 70%->76%, split-half MEMBAIK di kedua paruh
        # (+21,7%/+23,8%) - N turun 204->169 (LEBIH SEDIKIT, TAPI lebih berkualitas, bukan
        # trade-off merugikan spt SL cap). README > "Syarat Close Solid (Fade Filter)".
        if df is not None and len(df) >= 1:
            today_high = float(df["High"].iloc[-1])
            today_low = float(df["Low"].iloc[-1])
            day_range = today_high - today_low
            close_pos = 1.0 if day_range <= 0 else (entry - today_low) / day_range
            if close_pos < 0.7:
                continue
        # SL = PALING KETAT dari (Donchian Low, MA20, sl_cap_pct di bawah entry) - SAMA
        # pola dgn build_trade_candidates(), cuma sl_cap_pct=0.05 (bukan 0.10) - lihat
        # komentar diuji di atas.
        ma20 = float(df["Close"].rolling(20).mean().iloc[-1]) if df is not None and len(df) >= 20 else dl
        sl_cap = entry * (1 - sl_cap_pct)
        sl_candidates = [x for x in [dl, ma20, sl_cap] if x < entry]
        sl = max(sl_candidates) if sl_candidates else sl_cap
        if entry <= sl:
            continue
        # TARGET (2026-09-01, user: "uji juga target rr") - dulu proyeksi PENUH (dh+1x
        # range) - diuji ULANG (350 saham/3 tahun, sistem gabungan+slot-cap, RR>=2.0): (1)
        # target RR TETAP (entry+K*risk, K=2-5x) KALAH di semua K vs proyeksi Donchian
        # (PF 6,50-6,71 vs 7,17) - RR seragam bikin prioritas slot kehilangan sinyal
        # kualitas asli. (2) Kelipatan proyeksi (M) DIUJI 0,25x-2,0x - PUNCAK jelas di
        # 0,3-0,5x (BUKAN tren mengejar ekstrem - turun tajam di 0,25x DAN melandai lagi
        # di atas 0,5x, tanda genuine optimum interior, bukan overfitting). Dipilih 0,5x
        # (PF 9,44, avg +10,00%, winrate 74,4%, split-half PALING stabil +11,64%/+8,38% -
        # sedikit di bawah 0,4x tapi lebih konsisten). README > "Target Proyeksi Donchian
        # Diperketat 1,0x->0,5x".
        target = dh + target_proj_mult * (dh - dl)
        risk = entry - sl
        reward = target - entry
        if risk <= 0 or reward <= 0:
            continue
        rr = reward / risk
        if rr < min_rr:
            continue
        row_out = {
            "Saham": kode, "RR": round(rr, 2), "Entry": round(entry, 0),
            "Target": round(target, 0), "Stop Loss": round(sl, 0),
            # Jarak SL dari Entry dlm % - risiko sebenarnya per trade (bisa LEBIH KETAT dari
            # sl_cap_pct kalau Donchian Low/MA20 lebih dekat ke entry & jadi yang mengikat,
            # bukan cap-nya) - user minta ditampilkan biar kelihatan risiko riil, bukan cuma
            # asumsi selalu 5%.
            "% SL": round(risk / entry * 100, 2),
            "Tipe Sinyal": "Breakout",
            "Hari Likuid (20h)": _hitung_hari_likuid(df, DEFAULT_PARAMS["min_value_traded"]),
            "Chart": tradingview_url(kode),
        }
        if total_equity and total_equity > 0:
            risiko_rp = total_equity * (risk_pct / 100)
            lembar = risiko_rp / risk
            lot = int(lembar // 100)
            if lot < 1:
                continue
            row_out["Lot"] = lot
        rows.append(row_out)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("RR", ascending=False).head(top_n).reset_index(drop=True)


def _compute_vcp_kuat_series(df: pd.DataFrame) -> pd.Series:
    """VCP kuat per hari (walk-forward, no lookahead) - PERSIS definisi yang sudah ada di
    `compute_metrics()` (rasio rentang harian High-Low/Close 10 hari TERAKHIR vs 10 hari
    SEBELUM itu, <0.7 = kontraksi >=30%, tanda konsolidasi kuat)."""
    high, low, close = df["High"], df["Low"], df["Close"]
    range_pct = (high - low) / close * 100
    range_pct_hist = range_pct.shift(1)
    recent10 = range_pct_hist.rolling(10).mean()
    prior10 = range_pct_hist.shift(10).rolling(10).mean()
    vcp_rasio = recent10 / prior10
    return ((vcp_rasio < 0.7) & (prior10 > 0)).fillna(False)


def build_vcp_candidates(table: pd.DataFrame, price_data: dict, lookback: int = 20,
                          min_rr: float = 1.5, top_n: int = 20,
                          total_equity: float | None = None, risk_pct: float = 1.0,
                          sl_cap_pct: float = 0.05, min_value_traded: float = 0.0,
                          target_proj_mult: float = 0.5, cooldown_days: int = 10) -> pd.DataFrame:
    """Entry TERPISAH dari `build_simple_candidates()` (Breakout) - VCP (Volatility
    Contraction Pattern): saham lagi konsolidasi kuat. User cerita kisah sukses "David
    Noah, beli saham saat masih konsolidasi" (2026-09-06) - konsep ini TERNYATA sudah
    dipakai sbg info+ranking boost di `compute_metrics()` sejak lama ("VCP Kuat"), TAPI
    belum pernah dijadikan entry trigger sendiri.

    DIUJI (336 saham/3 tahun, walk-forward, +Minervini+volume rendah+RR>=1,5, SAMA gate
    dgn Breakout): N=549, avg +1,42%/trade, median +0,77% (POSITIF - beda dari VCP MENTAH
    tanpa filter yg median NEGATIF -0,69%, pola "sering rugi kecil kadang untung besar"
    spt cerita David Noah, TAPI dgn filter jadi konsisten positif), win rate 54,6%,
    Profit Factor 1,89, split-half STABIL & MEMBAIK (+0,93%/+1,91%) - N besar (549),
    BUKAN kebetulan sampel kecil spt ZigZag/CHoCH yg SUDAH ditolak sebelumnya (README >
    "3 Ide Entry Alternatif Diuji, Tidak Ada yang Lolos").

    DIUJI GABUNGAN dgn Breakout juga (slot cap 5/hari, prioritas RR) - hasilnya
    MENGENCERKAN Breakout (PF 12,49 -> 4,50, 18 dari 204 sinyal Breakout kalah slot lawan
    VCP). User: "opsi 3" - TETAP TERPISAH (fungsi & tampilan sendiri, TIDAK berbagi slot
    dgn Breakout) - Breakout tetap 100% murni tanpa terganggu, VCP jadi pilihan TAMBAHAN
    yang bisa dilihat/dipakai terpisah.

    `cooldown_days` (default 10): jeda minimum sejak hari VCP kuat TERAKHIR - tanpa ini,
    state VCP-kuat naik-turun berkali2 dlm 1 fase konsolidasi yg sama (window rolling
    harian berisik), bikin sinyal duplikat/redundan (TERBUKTI saat diuji: 19% hari
    trigger tanpa cooldown vs 3,4% dgn cooldown 10 hari - jauh lebih masuk akal sbg
    kejadian diskrit)."""
    if table.empty:
        return pd.DataFrame()
    minervini_ok = table["Minervini Position OK"].fillna(False)
    volume_rendah = table["Volume Ratio"].fillna(999) <= 1.0
    if min_value_traded and min_value_traded > 0 and "Value Traded (Rp)" in table.columns:
        likuiditas_ok = table["Value Traded (Rp)"].fillna(0) >= min_value_traded
    else:
        likuiditas_ok = pd.Series(True, index=table.index)
    eligible = minervini_ok & volume_rendah & likuiditas_ok

    vcp_kode: set[str] = set()
    if eligible.any():
        for kode in table.loc[eligible, "Kode"]:
            df = price_data.get(kode)
            if df is None or len(df) < 25:
                continue
            vcp_series = _compute_vcp_kuat_series(df)
            if not bool(vcp_series.iloc[-1]):
                continue
            recent_window = vcp_series.iloc[-(cooldown_days + 1):-1]
            if recent_window.any():
                continue
            vcp_kode.add(kode)

    picks = table[table["Kode"].isin(vcp_kode)]
    rows = []
    for _, r in picks.iterrows():
        kode = r["Kode"]
        df = price_data.get(kode)
        dh, dl = _donchian_levels(df, lookback)
        if dh is None or dl is None or dl <= 0:
            continue
        entry = float(r["Harga"])
        ma20 = float(df["Close"].rolling(20).mean().iloc[-1]) if df is not None and len(df) >= 20 else dl
        sl_cap = entry * (1 - sl_cap_pct)
        sl_candidates = [x for x in [dl, ma20, sl_cap] if x < entry]
        sl = max(sl_candidates) if sl_candidates else sl_cap
        if entry <= sl:
            continue
        target = dh + target_proj_mult * (dh - dl)
        risk = entry - sl
        reward = target - entry
        if risk <= 0 or reward <= 0:
            continue
        rr = reward / risk
        if rr < min_rr:
            continue
        row_out = {
            "Saham": kode, "RR": round(rr, 2), "Entry": round(entry, 0),
            "Target": round(target, 0), "Stop Loss": round(sl, 0),
            "% SL": round(risk / entry * 100, 2),
            "Tipe Sinyal": "VCP",
            "Hari Likuid (20h)": _hitung_hari_likuid(df, DEFAULT_PARAMS["min_value_traded"]),
            "Chart": tradingview_url(kode),
        }
        if total_equity and total_equity > 0:
            risiko_rp = total_equity * (risk_pct / 100)
            lembar = risiko_rp / risk
            lot = int(lembar // 100)
            if lot < 1:
                continue
            row_out["Lot"] = lot
        rows.append(row_out)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("RR", ascending=False).head(top_n).reset_index(drop=True)


def build_v_shape_candidates(price_data: dict, decline_threshold: float = 30.0,
                              stabilize_days: int = 10, min_value_traded: float = 0.0,
                              top_n: int = 20) -> pd.DataFrame:
    """V-SHAPE RECOVERY (2026-09-12) - user: "saya juga akan mencari saham yang
    kecenderungan setelah turun dalam dia akan kembali bullish dengan lebih cepat bahkan
    melebihi harga sebelumnya. ini cocok untuk investasi jangka pendek dibawah 1 tahun".

    BEDA TOTAL dari Breakout/VCP di atas: bukan momentum-lanjut, ini beli SAAT SUDAH
    TURUN DALAM & mulai stabil, target = harga puncak SEBELUM turun (bukan proyeksi
    Donchian), horizon SAMPAI 1 TAHUN (bukan 15 hari) - makanya fungsi & tab-nya
    TERPISAH, exit mechanism SAMA SEKALI beda (tidak ada SL/target/partial-lock ala
    swing, murni "beli murah, tunggu pulih").

    Kriteria: Harga turun >= `decline_threshold`% dari Harga TERTINGGI 252 hari bursa
    (~1 tahun) terakhir (SEBELUM hari ini - no lookahead) + hari ini TIDAK membuat Low
    baru dibanding `stabilize_days` hari SEBELUMNYA (proxy "sudah mulai stabil/dasar",
    bukan masih terjun bebas).

    DIUJI (336 saham/3 tahun, walk-forward, cooldown 60 hari/saham spy tidak duplikat):
    N=697, avg +62,16%/trade, median +11,14%, win rate 60,7%, Profit Factor 9,63 - LEBIH
    BAIK dari kontrol acak (beli & tahan 252 hari hari manapun: avg +48,48%, PF 6,47),
    TAPI marginnya moderat (bukan dominan spt Breakout) krn IHSG sendiri cenderung naik
    jangka panjang di periode ini, jadi baseline acaknya SUDAH kuat. Cuma 43,0% kasus
    yang BENAR-BENAR pulih penuh ke harga sebelum turun dalam 1 tahun (rata-rata 116
    hari kalau pulih) - LEBIH DARI SETENGAH TIDAK pulih penuh dlm setahun, meski return
    rata-rata tetap positif (pemulihan sebagian + tren pasar). Makin dalam penurunan:
    makin besar potensi untung KALAU pulih (turun >=50% -> avg +86,86%, median +27,05%)
    TAPI makin kecil peluang pulih penuh (33,5%) & makin lama (143 hari). README > "Ide
    V-Shape Recovery (Deep Value)".

    Tidak ada Entry/SL/Target/RR ala swing - kolom "Target Pemulihan" = harga puncak
    252h (level yg jadi acuan "sudah pulih"), "Potensi Return" = jarak ke situ.

    BUG NYATA yg ditemukan & diperbaiki 2026-09-12 (laporan user: "saya sudah coba ganti
    angka tetapi tidak ada yang tertangkap screener", screenshot tab live SELALU kosong
    apapun parameternya): guard panjang histori dulu `len(df) < 252 + stabilize_days + 1`
    (butuh >=263 baris) - TAPI `price_data` yg dipakai tab ini di app.py di-fetch
    `fetch_price_history(tickers, period="1y")`, yg CUMA balik ~244-249 baris (yfinance
    "1y" bukan PERSIS 252 hari bursa). Akibatnya SEMUA saham gagal guard ini, fungsi
    SELALU return kosong - independen total dari decline_threshold/stabilize_days yang
    diubah user manapun (makanya "ganti angka" tidak berpengaruh sama sekali, root cause-
    nya bukan di parameter). Fix: guard diturunkan ke minimum yg jauh lebih longgar (SAMA
    spirit dgn `min_periods=60` di Minervini/compute_metrics() - lihat di atas), &
    `high.iloc[-252:-1]` DIBIARKAN APA ADANYA - slicing Python otomatis clamp ke awal
    array kalau datanya lebih pendek dari 252 (`arr[-252:-1]` pada array 245-baris = SAMA
    dgn `arr[0:-1]`, otomatis pakai SEMUA histori yg ada, TIDAK perlu logika tambahan).
    Konsekuensi: puncak acuan jadi "puncak SELURUH histori yg tersedia" (~11-11,5 bulan
    dari fetch "1y" standar) bukan PERSIS 252 hari kalender - beda brand jauh di bawah 1
    bulan, dampak praktis diabaikan utk strategi horizon SAMPAI 1 TAHUN ini."""
    MIN_HISTORY_VSHAPE = 60  # sama minimum dgn Minervini (compute_metrics) - bukan 252 penuh
    rows = []
    for kode, df in price_data.items():
        if df is None or len(df) < MIN_HISTORY_VSHAPE + stabilize_days + 1:
            continue
        close = df["Close"]; low = df["Low"]; high = df["High"]; vol = df["Volume"]
        high252 = float(high.iloc[-252:-1].max())  # puncak s.d. 252 hari SEBELUM hari ini
        # (otomatis pakai SEMUA histori tersedia kalau < 252 baris - lihat catatan bug di atas)
        if high252 <= 0:
            continue
        entry = float(close.iloc[-1])
        decline_pct = (high252 - entry) / high252 * 100
        if decline_pct < decline_threshold:
            continue
        low_recent = float(low.iloc[-(stabilize_days + 1):-1].min())
        if float(low.iloc[-1]) < low_recent:
            continue  # masih bikin low baru - belum stabil
        avg_volume20 = float(vol.tail(20).mean())
        value_traded = entry * avg_volume20
        if min_value_traded and min_value_traded > 0 and value_traded < min_value_traded:
            continue
        potensi_return = (high252 - entry) / entry * 100
        rows.append({
            "Kode": kode, "Harga": round(entry, 0), "Target Pemulihan (Puncak 252h)": round(high252, 0),
            "Turun dari Puncak %": round(decline_pct, 1),
            "Potensi Return %": round(potensi_return, 1),
            "Nilai Transaksi 20h (Rp M)": round(value_traded / 1e9, 1),
            "Hari Likuid (20h)": _hitung_hari_likuid(df, DEFAULT_PARAMS["min_value_traded"]),
            "Chart": tradingview_url(kode),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("Turun dari Puncak %", ascending=False).head(top_n).reset_index(drop=True)


# ============================================================================
# REBOUND BERKUALITAS (2026-10-20) - saham jatuh dalam + fundamental sehat + risiko ARB
# ============================================================================
# User (IHSG -11,57% pd 16 Okt 2026 krn kekhawatiran reklasifikasi MSCI, lalu +4,66% pd
# 20 Okt): "selalu ada peluang di kondisi apapun market... kesempatan untuk screener saham
# berfundamental baik... terkait perubahan aturan ARB-ARA, perlu berhati-hati, kalau tidak
# jika ARB sangat dalam 35%".
#
# JADWAL ARB - dari RINGKASAN BERITA (Ajaib, Bisnis, Kabarbursa; pengumuman primer BEI
# BELUM dibaca langsung - halaman Ajaib 403 saat dicoba), HARUS dicek ulang ke pengumuman
# resmi BEI sebelum dijadikan dasar keputusan:
#   - Harga minimum saham diturunkan Rp50 -> Rp1 mulai 28 Sep 2026.
#   - Masa transisi 28 Sep - 31 Des 2026: saham Rp1-Rp10 ARA/ARB nominal Rp1; di atas Rp10
#     ARB TETAP 15% (batas simetris tidak berlaku dulu; ARB 15% dipakai sejak Apr 2025).
#   - Mulai 1 Jan 2027 ARA & ARB simetris: Rp11-Rp200 35%; >Rp200-Rp5.000 25%; >Rp5.000 20%.
#   - Rp1-Rp10 setelah 2027: tidak disebut di ringkasan - diasumsikan TETAP nominal Rp1.
ARB_TRANSISI_SAMPAI = (2026, 12, 31)


def arb_limit_pct(harga: float, tanggal=None) -> float | None:
    """Batas ARB (% turun maksimum SATU hari) utk harga & tanggal tertentu - lihat catatan
    jadwal (dari berita, BUKAN pengumuman primer BEI) di atas. `tanggal` = datetime.date
    (default: hari ini WIB). Return None kalau harga tidak valid."""
    from datetime import date, datetime
    from zoneinfo import ZoneInfo
    if harga is None or pd.isna(harga) or harga <= 0:
        return None
    if tanggal is None:
        tanggal = datetime.now(ZoneInfo("Asia/Jakarta")).date()
    if harga <= 10:
        return round(1.0 / harga * 100, 1)  # ARB nominal Rp1 -> % bisa sangat besar (Rp5 = 20%)
    if tanggal <= date(*ARB_TRANSISI_SAMPAI):
        return 15.0
    if harga <= 200:
        return 35.0
    if harga <= 5000:
        return 25.0
    return 20.0


def lot_maks_arb(modal: float, harga: float, arb_pct: float, risiko_arb_pct: float) -> int | None:
    """Lot MAKSIMAL supaya kalau saham kena ARB penuh SATU hari, kerugiannya <= `risiko_arb_pct`%
    dari `modal` (belum termasuk fee, dan mengasumsikan bisa keluar di harga ARB - kenyataannya
    saat ARB antrean jual bisa tidak terjual sama sekali, jadi ini batas ATAS, bukan jaminan).
    Nilai posisi maks = modal x risiko% / ARB%."""
    if not modal or modal <= 0 or not harga or harga <= 0 or not arb_pct or arb_pct <= 0:
        return None
    nilai_maks = modal * (risiko_arb_pct / 100) / (arb_pct / 100)
    return int(nilai_maks // (harga * 100))


def fetch_fundamental_snapshot(kode_list: list[str]) -> pd.DataFrame:
    """Ambil fundamental SEKARANG dari Yahoo Finance (`Ticker.info`) utk daftar KECIL saham
    (hasil shortlist harga, bukan seluruh universe - 1 request per saham ~0,5-1 detik).
    PERINGATAN KUALITAS DATA: yfinance utk saham IDX sering kosong/telat update/aneh (mis.
    Debt/Equity bank tidak bermakna) - kolom yg tidak tersedia jadi NaN, BUKAN ditebak. Ini
    snapshot TERKINI saja, bukan histori (fundamental point-in-time tidak tersedia gratis -
    makanya kriteria kualitas di bawah TIDAK bisa dibacktest, lihat build_rebound_berkualitas)."""
    rows = []
    for kode in kode_list:
        try:
            info = yf.Ticker(f"{kode}.JK").info or {}
        except Exception:
            info = {}
        if len(info) < 5:
            rows.append({"Kode": kode, "Ada Data Fundamental": False})
            continue
        de = info.get("debtToEquity")
        rows.append({
            "Kode": kode, "Ada Data Fundamental": True,
            "Nama": (info.get("longName") or kode)[:32],
            "ROE %": round(info["returnOnEquity"] * 100, 1) if info.get("returnOnEquity") is not None else np.nan,
            "Debt/Equity": round(de / 100, 2) if de is not None else np.nan,
            "Current Ratio": round(info["currentRatio"], 2) if info.get("currentRatio") is not None else np.nan,
            "EPS": info.get("trailingEps", np.nan),
            "Margin Laba %": round(info["profitMargins"] * 100, 1) if info.get("profitMargins") is not None else np.nan,
            "P/B": round(info["priceToBook"], 2) if info.get("priceToBook") is not None else np.nan,
            "Free Cash Flow": info.get("freeCashflow", np.nan),
        })
    return pd.DataFrame(rows)


def build_rebound_berkualitas(cands: pd.DataFrame, fundamentals: pd.DataFrame,
                               sektor_map: dict | None = None,
                               min_roe: float = 8.0, max_der: float = 1.5,
                               min_current_ratio: float = 1.0, wajib_laba: bool = True,
                               wajib_fcf_positif: bool = False, min_harga: float = 0.0,
                               modal: float | None = None, risiko_arb_pct: float = 2.0,
                               tanggal=None) -> pd.DataFrame:
    """Gabungkan shortlist HARGA (`cands` = output build_v_shape_candidates: turun dalam +
    mulai stabil + likuid) dgn gerbang KUALITAS FUNDAMENTAL (`fundamentals` = output
    fetch_fundamental_snapshot) + kolom risiko ARB & lot maksimal.

    Gerbang kualitas (semua yg BERLAKU harus lolos; data kosong = TIDAK lolos, bukan dianggap
    lolos): laba (EPS>0 & margin laba>0), ROE >= min_roe, Debt/Equity <= max_der, Current
    Ratio >= min_current_ratio, FCF>0 (opsional). Sektor "Financials" (bank/asuransi/
    multifinance) TIDAK dicek Debt/Equity & Current Ratio - tidak bermakna utk lembaga
    keuangan (leverage memang bisnisnya), cuma dicek laba & ROE.

    STATUS VALIDASI (jujur): bagian HARGA diuji sbg proxy di 6 episode rebound IHSG (Mar-2020,
    Nov-2020, Mar-2025, Apr-2025, Apr-2026, Jun-2026): saham turun >=40% & stabil rebound
    median +17% s.d. +36% dlm 60 hari di 5 episode, TAPI di episode Apr-2026 (rebound gagal,
    IHSG bikin low baru) SEMUA kelompok jatuh (median -29%, 87% kena -25%) - hasil
    ditentukan oleh apakah pasar benar2 bottom, BUKAN pemilihan saham. Gerbang FUNDAMENTAL
    TIDAK bisa diuji (fundamental historis point-in-time tdk tersedia gratis; memakai
    fundamental sekarang utk menguji masa lalu = look-ahead bias) - jadi kriteria ini
    pertimbangan akal sehat (hindari yg rugi/berutang berat/arus kas kering), BUKAN terbukti
    menambah return."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    if cands is None or cands.empty:
        return pd.DataFrame()
    if tanggal is None:
        tanggal = datetime.now(ZoneInfo("Asia/Jakarta")).date()
    from datetime import date as _date
    sektor_map = sektor_map or {}
    df = cands.merge(fundamentals, on="Kode", how="left") if fundamentals is not None and not fundamentals.empty \
        else cands.assign(**{"Ada Data Fundamental": False})
    df["Ada Data Fundamental"] = df["Ada Data Fundamental"].fillna(False).astype(bool)
    if min_harga and min_harga > 0:
        df = df[df["Harga"] > min_harga]
    rows = []
    for _, r in df.iterrows():
        sektor = sektor_map.get(r["Kode"], "")
        bank = sektor == "Financials"
        tes = {}
        if r["Ada Data Fundamental"]:
            if wajib_laba:
                tes["Laba"] = bool(pd.notna(r.get("EPS")) and r["EPS"] > 0
                                   and pd.notna(r.get("Margin Laba %")) and r["Margin Laba %"] > 0)
            tes["ROE"] = bool(pd.notna(r.get("ROE %")) and r["ROE %"] >= min_roe)
            if not bank:
                tes["DER"] = bool(pd.notna(r.get("Debt/Equity")) and r["Debt/Equity"] <= max_der)
                tes["CR"] = bool(pd.notna(r.get("Current Ratio")) and r["Current Ratio"] >= min_current_ratio)
            if wajib_fcf_positif:
                tes["FCF"] = bool(pd.notna(r.get("Free Cash Flow")) and r["Free Cash Flow"] > 0)
        lolos = bool(tes) and all(tes.values())
        arb_now = arb_limit_pct(r["Harga"], tanggal)
        arb_2027 = arb_limit_pct(r["Harga"], _date(2027, 1, 1))
        row = r.to_dict()
        row.update({
            "Sektor": sektor or "-",
            "Tes Kualitas": f"{sum(tes.values())}/{len(tes)}" if tes else "tanpa data",
            "Lolos Kualitas": lolos,
            "Gagal di": ", ".join(k for k, v in tes.items() if not v) if tes else "data fundamental kosong",
            "ARB Sekarang %": arb_now, "ARB 1 Jan 2027 %": arb_2027,
        })
        if modal and modal > 0:
            row["Lot Maks (ARB 2027)"] = lot_maks_arb(modal, r["Harga"], arb_2027 or arb_now, risiko_arb_pct)
        rows.append(row)
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    kunci = ["Lolos Kualitas"] + (["ROE %"] if "ROE %" in out.columns else [])
    return out.sort_values(kunci, ascending=False, na_position="last").reset_index(drop=True)


def tambah_fundamental_arb(cands: pd.DataFrame, fundamentals: pd.DataFrame,
                            kode_col: str = "Saham", harga_col: str = "Entry", **kw) -> pd.DataFrame:
    """Tempelkan gerbang KUALITAS FUNDAMENTAL + kolom risiko ARB/Lot Maks ke daftar kandidat
    MANAPUN (Kandidat, Screener Sederhana, dst.) tanpa mengubah urutan/isi daftar aslinya -
    user (2026-10-20): "mungkin digabungkan fundamental dan technical". Peran tiap sisi
    (jujur): keputusan MASUK tetap dari sinyal TEKNIKAL yg sudah divalidasi backtest (Kandidat/
    Screener Sederhana); fundamental di sini cuma LAPISAN KEAMANAN (hindari perusahaan rugi/
    utang berat/arus kas kering) yg belum bisa diuji historis - lihat build_rebound_berkualitas().
    `kw` diteruskan ke build_rebound_berkualitas() (min_roe, max_der, modal, risiko_arb_pct,
    sektor_map, dst.). Hasil: semua baris & kolom `cands` + kolom tambahan; baris tanpa data
    fundamental tetap ada (kolom "Kualitas Fundamental" = tanpa data), TIDAK dibuang."""
    if cands is None or cands.empty:
        return cands
    tmp = cands[[kode_col, harga_col]].rename(columns={kode_col: "Kode", harga_col: "Harga"})
    res = build_rebound_berkualitas(tmp, fundamentals, **kw)
    ekstra = ["Kode", "Lolos Kualitas", "Tes Kualitas", "Gagal di", "ROE %", "Debt/Equity", "Current Ratio",
              "ARB Sekarang %", "ARB 1 Jan 2027 %", "Lot Maks (ARB 2027)"]
    res = res[[c for c in ekstra if c in res.columns]].rename(columns={"Kode": kode_col})
    out = cands.merge(res, on=kode_col, how="left")

    def _label(v, tes):
        if tes == "tanpa data":
            return "❔ Tanpa data"
        return "✅ Lolos" if v is True or v == True else "❌ Gagal"
    out["Kualitas Fundamental"] = [_label(v, t) for v, t in zip(out["Lolos Kualitas"], out["Tes Kualitas"])]
    return out.drop(columns=["Lolos Kualitas"])


# ============================================================================
# CRASH PLAYBOOK (2026-10-21) - kerangka keputusan beli-bertahap saat IHSG panik
# ============================================================================
# User: komunitas trading tenang saat IHSG anjlok ~11%, "beli BRI... untung 12%"; "dengan mereviu IHSG
# kita tahu kapan beli/jual". Dasar angka (README > "Beli Saat Panik IHSG"), IHSG 1990-2026 sbg proxy:
#   - HARI PANIK (turun >=7% sehari, 11 episode): +60 hari median +6,3%, positif 73%, 4/11 masih -10%;
#     beli bertahap (1/2 hari panik + 1/2 di -5% berikutnya) median +9,9%, terburuk -15,2%.
#   - PENURUNAN BERTAHAP (>=12% dari puncak 20 hari, 28 episode): +60 hari median -3,1%, positif 43% ->
#     TIDAK disarankan beli agresif (beda dari hari panik).
#   - Aturan JUAL (11 episode panik): stop sempit -10% MERUSAK hasil (median +1,0% vs +6,3% tahan 60 hari -
#     terpotong sebelum rebound); TP +10% else 60 hari = median +10,7%, positif 82%, rata2 28 hari, terburuk
#     -15,2%; tahan 120 hari median +18,3% tapi terburuk -23,7%. Sampel KECIL - sebaran, bukan angka final.
PANIK_HARIAN_PCT = -7.0


def keadaan_ihsg_crash(ihsg_df: pd.DataFrame, jendela_panik: int = 10) -> dict:
    """Klasifikasi keadaan IHSG utk Crash Playbook: PANIK (ada hari <= -7% dlm `jendela_panik` hari bursa
    terakhir), TURUN BERTAHAP (>=12% di bawah puncak 20 hari TANPA hari panik), BEARISH BIASA (di bawah MA50),
    NORMAL. Return dict (status, close, ma50, dd20, dd252, ret_hari_ini, + detail panik bila ada)."""
    if ihsg_df is None or ihsg_df.empty or len(ihsg_df) < 60:
        return {"status": "UNKNOWN"}
    c = ihsg_df["Close"].astype(float)
    ret = c.pct_change() * 100
    ma50 = float(c.rolling(50).mean().iloc[-1])
    last = float(c.iloc[-1])
    dd20 = (last / float(c.tail(20).max()) - 1) * 100
    dd252 = (last / float(c.tail(252).max()) - 1) * 100
    out = {"close": last, "ma50": ma50, "dd20": round(dd20, 1), "dd252": round(dd252, 1),
           "ret_hari_ini": round(float(ret.iloc[-1]), 2), "panic_date": None}
    recent = ret.tail(jendela_panik)
    panik = recent[recent <= PANIK_HARIAN_PCT]
    if not panik.empty:
        pd_ = panik.index[-1]
        i = c.index.get_loc(pd_)
        sesudah = c.iloc[i + 1:]
        out.update({
            "status": "PANIK", "panic_date": pd_, "panic_ret": round(float(panik.iloc[-1]), 2),
            "panic_close": float(c.iloc[i]), "hari_sejak_panik": int(len(sesudah)),
            "low_close_sejak": float(sesudah.min()) if len(sesudah) else float(c.iloc[i]),
            "pct_vs_panic_close": round((last / float(c.iloc[i]) - 1) * 100, 2),
        })
    elif dd20 <= -12:
        out["status"] = "TURUN BERTAHAP"
    elif last < ma50:
        out["status"] = "BEARISH BIASA"
    else:
        out["status"] = "NORMAL"
    return out


def rencana_crash(modal: float, alokasi_pct: float, keadaan: dict,
                  tahap2_turun_pct: float = 5.0, bobot_tahap1: float = 0.5,
                  skenario_terburuk_pct: float = 15.0) -> dict:
    """Rencana beli BERTAHAP dari `keadaan_ihsg_crash()`. Aktif HANYA kalau status PANIK (bukti historis cuma
    utk hari panik; penurunan bertahap justru negatif). Tahap 1 = `bobot_tahap1` dari dana crash; Tahap 2 =
    sisanya, DIPICU kalau IHSG pernah close >= `tahap2_turun_pct`% di bawah close hari panik. Dana crash =
    modal x alokasi%; rugi skenario terburuk = dana x `skenario_terburuk_pct`% (-15,2% = terburuk historis
    hari panik utk INDEKS - saham individual bisa lebih dalam)."""
    dana = modal * alokasi_pct / 100 if modal and modal > 0 else 0.0
    if keadaan.get("status") != "PANIK":
        return {"aktif": False, "dana_crash": dana,
                "alasan": "Bukan keadaan PANIK - bukti historis beli bertahap hanya utk hari panik (turun >=7% sehari); "
                          "penurunan bertahap/koreksi biasa tidak menguntungkan rata-rata."}
    pc = keadaan["panic_close"]
    t2_level = pc * (1 - tahap2_turun_pct / 100)
    t2_terpicu = keadaan["low_close_sejak"] <= t2_level and keadaan["hari_sejak_panik"] > 0
    return {
        "aktif": True, "dana_crash": dana,
        "tahap1_nominal": dana * bobot_tahap1, "tahap2_nominal": dana * (1 - bobot_tahap1),
        "tahap2_level_ihsg": t2_level, "tahap2_terpicu": bool(t2_terpicu),
        "rugi_terburuk_rp": dana * skenario_terburuk_pct / 100,
        "rugi_terburuk_pct_modal": (alokasi_pct * skenario_terburuk_pct / 100) if modal and modal > 0 else 0.0,
        "tenggat": (keadaan["panic_date"] + pd.Timedelta(days=84)).date(),   # ~60 hari bursa
    }


def build_crash_blue_chips(price_data: dict, min_value_traded: float = 3e10, min_drop_20d: float = 10.0,
                            top_n: int = 20) -> pd.DataFrame:
    """Daftar pantau BLUE CHIP LIKUID yg ikut jatuh dlm crash: nilai transaksi 20h >= `min_value_traded`
    (default Rp30 M/hari - hanya saham besar/likuid) DAN turun >= `min_drop_20d`% dari puncak 20 hari.
    Urut nilai transaksi terbesar. Ini daftar PANTAU berbasis harga - fundamental dicek terpisah."""
    rows = []
    for kode, df in price_data.items():
        if df is None or len(df) < 25:
            continue
        c = float(df["Close"].iloc[-1])
        if not c or np.isnan(c):
            continue
        h20 = float(df["High"].tail(20).max())
        if h20 <= 0:
            continue
        drop = (h20 - c) / h20 * 100
        vt = c * float(df["Volume"].tail(20).mean())
        if drop < min_drop_20d or vt < min_value_traded:
            continue
        l10 = float(df["Low"].tail(10).min())
        prev = float(df["Close"].iloc[-2])
        rows.append({
            "Kode": kode, "Harga": round(c, 0), "Turun dari Puncak 20h %": round(drop, 1),
            "Naik dari Low 10h %": round((c / l10 - 1) * 100, 1) if l10 > 0 else None,
            "Perubahan Hari Ini %": round((c / prev - 1) * 100, 2) if prev else None,
            "Nilai Transaksi 20h (Rp M)": round(vt / 1e9, 1), "Chart": tradingview_url(kode),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("Nilai Transaksi 20h (Rp M)", ascending=False).head(top_n).reset_index(drop=True)


def build_saham_tahan_banting(price_data: dict, ihsg_df: pd.DataFrame, window: int = 120,
                               down_pct: float = -1.0, min_down_days: int = 8,
                               min_value_traded: float = 0.0, top_n: int = 20) -> pd.DataFrame:
    """SAHAM TAHAN BANTING (2026-10-21) - user: "mengecek saham yang kecenderungannya tetap naik saat IHSG
    turun". Skor = rata2 return saham pada hari-hari IHSG <= `down_pct`% dlm `window` hari terakhir.
    UJI (README > "Saham yang Tetap Naik Saat IHSG Turun", walk-forward 335 saham/10 th/30 jendela): sifat ini
    BERTAHAN ke periode berikutnya (korelasi rank +0,365, t=14) - TAPI kelompok paling tahan rata2 tetap
    NEGATIF saat IHSG turun (-0,62%/hari vs universe -1,29%): mereka TURUN LEBIH SEDIKIT, bukan naik (di 12
    jendela IHSG turun >=3%, cuma 1 yg positif). Sebagian besar = beta rendah. Harga yg dibayar saat IHSG NAIK
    BELUM diukur. Hari tanpa transaksi (Volume=0) DIBUANG - harga datar saham sepi bikin saham tampak 'tahan'
    palsu; saham yg >20% hari-nya tanpa transaksi dikeluarkan. Return: Kode, Harga, skor, fraksi hari naik,
    downside beta, jumlah hari IHSG turun yg dipakai, dst. Kosong kalau IHSG turun <= ambang kurang dari
    `min_down_days` hari dlm jendela."""
    if ihsg_df is None or ihsg_df.empty or len(ihsg_df) < 30:
        return pd.DataFrame()
    ih = (ihsg_df["Close"].astype(float).pct_change() * 100).dropna().tail(window)
    down = ih[ih <= down_pct]
    if len(down) < min_down_days:
        return pd.DataFrame()
    rows = []
    for kode, df in price_data.items():
        if df is None or len(df) < window // 2:
            continue
        d = df.dropna(subset=["Close", "Volume"])
        r_all = (d["Close"].pct_change() * 100)
        vol_ok = (d["Volume"] > 0).reindex(ih.index, fill_value=False)
        if vol_ok.mean() < 0.8:
            continue
        c = float(d["Close"].iloc[-1])
        vt = c * float(d["Volume"].tail(20).mean())
        if min_value_traded and vt < min_value_traded:
            continue
        r = r_all.reindex(down.index)
        v = vol_ok.reindex(down.index, fill_value=False)
        obs = r[v].dropna()
        if len(obs) < min_down_days:
            continue
        m = down.reindex(obs.index)
        var = float(m.var())
        beta = float(np.cov(obs, m)[0, 1] / var) if var > 0 else np.nan
        h20 = float(d["High"].tail(20).max()) if "High" in d.columns else c
        rows.append({
            "Kode": kode, "Harga": round(c, 0),
            "Return Rata2 Hari IHSG Turun %": round(float(obs.mean()), 2),
            "Hari Naik Saat IHSG Turun %": round(float((obs > 0).mean() * 100), 0),
            "Downside Beta": round(beta, 2) if not np.isnan(beta) else None,
            "Hari IHSG Turun (dipakai)": int(len(obs)),
            "Perubahan Hari Ini %": round(float(r_all.iloc[-1]), 2),
            "Turun dari Puncak 20h %": round((h20 - c) / h20 * 100, 1) if h20 > 0 else None,
            "Nilai Transaksi 20h (Rp M)": round(vt / 1e9, 1), "Chart": tradingview_url(kode),
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    return out.sort_values("Return Rata2 Hari IHSG Turun %", ascending=False).head(top_n).reset_index(drop=True)


# ============================================================================
# GRAFIK GARIS SIKLUS (2026-11-16) - bantu baca tabel Time Cycle ala "dua garis vertikal" Astronacci
# ============================================================================
# Daftar hari SAMA dgn app.py::GannSquareOf9.time_cycle_analysis (tabel Time Cycle). Hitungan = hari KALENDER.
# Uji (README > "Uji Versi Mekanis Dua Garis"): tanggal siklus TIDAK memberi edge - helper ini hanya utk TAMPILAN.
GANN_HARI = [30, 45, 60, 90, 120, 180, 270, 360, 540, 720]
FIB_HARI = [8, 13, 21, 34, 55, 89, 144, 233, 377, 610]
_NAMA_HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]


def status_pivot_low(ihsg_df: pd.DataFrame, lookback: int = 60, konfirmasi_hari: int = 10) -> dict | None:
    """Low terendah dlm `lookback` hari bursa terakhir + status konfirmasi. Pivot low dianggap TERKONFIRMASI bila
    sudah >= `konfirmasi_hari` hari bursa lewat sejak low itu tanpa low lebih rendah (SAMA dgn jendela 21 hari terpusat
    yg dipakai app.py::detect_pivot_low). Kalau belum, tanggal siklus dari low ini masih bisa bergeser."""
    if ihsg_df is None or ihsg_df.empty or "Low" not in ihsg_df.columns:
        return None
    low = ihsg_df["Low"].astype(float).tail(lookback)
    if low.empty:
        return None
    tgl = low.idxmin()
    sesudah = len(low) - 1 - int(low.index.get_loc(tgl))
    return {"tanggal": tgl, "harga": float(low.min()), "hari_sejak": sesudah,
            "terkonfirmasi": sesudah >= konfirmasi_hari, "kurang": max(0, konfirmasi_hari - sesudah)}


def tanggal_siklus(pivot_date, jenis=("Fibonacci", "Gann"), horizon_hari: int = 75,
                    hari_ini=None, mundur_hari: int = 5) -> list[dict]:
    """Tanggal siklus (hari KALENDER dari `pivot_date`) yg jatuh dari `mundur_hari` hari lalu s.d. `horizon_hari` ke
    depan. Tiap item: Jenis, Hari, Tanggal, Nama Hari, Hari Bursa (Sabtu/Minggu digeser ke Senin; LIBUR NASIONAL tdk
    diperhitungkan), Hari Lagi. Urut tanggal."""
    from datetime import date as _d, datetime as _dt, timedelta as _td
    p = pd.Timestamp(pivot_date).date()
    today = hari_ini or _dt.now().date()
    if isinstance(today, _dt):
        today = today.date()
    out = []
    for nama, daftar in (("Gann", GANN_HARI), ("Fibonacci", FIB_HARI)):
        if nama not in jenis:
            continue
        for n in daftar:
            t = p + _td(days=n)
            sisa = (t - today).days
            if sisa < -mundur_hari or sisa > horizon_hari:
                continue
            bursa = t + _td(days=(7 - t.weekday())) if t.weekday() >= 5 else t
            out.append({"Jenis": nama, "Hari": n, "Tanggal": t, "Nama Hari": _NAMA_HARI[t.weekday()],
                        "Hari Bursa": bursa, "Hari Lagi": sisa})
    return sorted(out, key=lambda x: (x["Tanggal"], x["Jenis"]))


def market_regime(ihsg_df: pd.DataFrame, ma_period: int = 50) -> dict:
    """Tentukan kondisi pasar keseluruhan (regime) dari IHSG."""
    if ihsg_df is None or ihsg_df.empty or len(ihsg_df) < ma_period:
        return {"status": "UNKNOWN", "close": None, "ma": None}
    close = float(ihsg_df["Close"].iloc[-1])
    ma = float(ihsg_df["Close"].rolling(ma_period).mean().iloc[-1])
    if pd.isna(ma):
        return {"status": "UNKNOWN", "close": close, "ma": None}
    status = "BULLISH" if close > ma else "BEARISH"
    return {"status": status, "close": close, "ma": ma}


# ============================================================================
# MODE PEMULIHAN (2026-11-17) - Kandidat saat IHSG di bawah MA50 TAPI sudah rebound dari dasar
# ============================================================================
# User: Kandidat kosong terus setelah crash 16 Okt 2026 (IHSG -11,6%) krn filter regime (IHSG>MA50) - MA50 lamban, butuh
# berbulan2 utk dilewati padahal investor mulai masuk di dasar. TIDAK ADA bukti historis cukup utk melonggarkan filter
# (uji 10 th Screener Sederhana: cuma 7 sinyal di kondisi "pemulihan"), jadi dibuat sbg UJI COBA TERKENDALI, bukan perubahan
# permanen: (1) hanya aktif bila rebound >= REBOUND_PEMULIHAN_PCT dari close terendah 20 hari; (2) ukuran posisi dipotong
# FAKTOR_UKURAN_PEMULIHAN; (3) maks MAKS_POSISI_BARU_PEMULIHAN posisi baru/hari; (4) posisi dicatat dgn Tipe terpisah
# "SWING-PEMULIHAN" di jurnal supaya hasilnya bisa dievaluasi TERPISAH (Papan Skor, scorecard.py) & dibandingkan dgn sistem biasa.
# Filter lain (posisi 52-minggu, RR>=1,5, close solid, likuiditas) TETAP berlaku.
REBOUND_PEMULIHAN_PCT = 8.0
FAKTOR_UKURAN_PEMULIHAN = 0.5
MAKS_POSISI_BARU_PEMULIHAN = 2
TIPE_SWING_PEMULIHAN = "SWING-PEMULIHAN"


def market_regime_pemulihan(ihsg_df: pd.DataFrame, ma_period: int = 50, rebound_pct: float = REBOUND_PEMULIHAN_PCT,
                             low_window: int = 20) -> dict:
    """Seperti market_regime() tapi status BEARISH dipecah: "PEMULIHAN" bila Close < MA50 TETAPI Close >= (1 + rebound_pct%)
    x Close terendah `low_window` hari terakhir (definisi SAMA dgn uji di README > "Mengapa Kandidat Kosong..."). BULLISH/UNKNOWN
    diteruskan apa adanya. Return dict market_regime() + `low20` & `rebound_pct` (None bila bukan kondisi bearish)."""
    out = dict(market_regime(ihsg_df, ma_period))
    out["low20"] = None
    out["rebound_pct"] = None
    if out["status"] != "BEARISH":
        return out
    low = float(ihsg_df["Close"].astype(float).tail(low_window).min())
    reb = (out["close"] / low - 1.0) * 100.0 if low > 0 else 0.0
    out["low20"], out["rebound_pct"] = low, round(reb, 2)
    if reb >= rebound_pct:
        out["status"] = "PEMULIHAN"
    return out


@st.cache_data(ttl=300, show_spinner=False)
def fetch_ihsg_history(period: str = "3mo") -> pd.DataFrame:
    """Ambil histori IHSG (^JKSE) dari Yahoo Finance.

    Bug nyata dari laporan user: "Regime IHSG tidak terhitung (data kurang)" muncul TERUS-
    MENERUS, akibatnya SELURUH tab Kandidat kosong ("tidak ada data yang ditampilkan").
    Root cause: fungsi ini dulu (a) TIDAK di-cache - dipanggil ULANG di SETIAP interaksi di
    seluruh app (fakta arsitektur st.tabs() yang sudah diverifikasi sesi ini - README > "Bug
    Performa"), memperbesar peluang kena rate-limit Yahoo Finance krn dipanggil jauh lebih
    sering dari yang perlu; (b) TIDAK ada retry sama sekali - beda dari fetch harga saham
    biasa (_fetch_price_history_cached_v2) yang SUDAH pakai retry+backoff justru krn
    kegagalan transient Yahoo Finance itu umum & sudah terbukti - begitu SATU kali gagal
    (timeout/rate-limit), fungsi ini nyerah total & balik DataFrame kosong, market_regime()
    jadi "UNKNOWN", dan filter regime (default aktif) menyembunyikan SEMUA kandidat sbg
    "safe default". Fix: cache 5 menit (kurangi frekuensi panggilan drastis) + retry 3x
    dgn backoff 2s/4s/8s (pola SAMA persis dgn fetch saham)."""
    import time
    for attempt in range(3):
        try:
            df = yf.download("^JKSE", period=period, interval="1d", progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.dropna(subset=["Close"])
            if not df.empty:
                return df
        except Exception:
            pass
        if attempt < 2:
            time.sleep(2 ** (attempt + 1))  # backoff 2s, 4s
    return pd.DataFrame()


_BULAN_ID = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def ihsg_seasonality(df_long: pd.DataFrame) -> pd.DataFrame:
    """Ringkas return bulanan IHSG per bulan kalender dari histori panjang (idealnya
    period="max" - dicoba sampai 1990, lihat README > "Efek Musiman"). Return rata-rata
    return bulanan + win rate (% tahun hijau) + p-value (t-test vs 0) + konsistensi
    split-half per bulan Jan-Des, dari histori SEBANYAK yang tersedia.

    CATATAN JUJUR: ~36-37 titik data per bulan itu KECIL - rata-rata/win-rate mentah bisa
    menyesatkan kalau dianggap valid tanpa uji lebih jauh (user langsung menangkap ini: "apakah
    sample per bulan tidak dibuat menyeluruh"). BUKAN dijawab dgn "pool semua saham jadi ribuan
    titik" (itu keliru - 600+ saham bergerak BARENG index di bulan yang sama, jadi bukan sampel
    independen, cuma menyamarkan N kecil yang sebenarnya). Dijawab dgn 2 uji tambahan, metodologi
    SAMA persis dgn yg sudah dipakai utk Gann/momentum di sesi ini:
    1. t-test 1-sample (H0: rata-rata=0) -> p_value. Hasil aktual (36 tahun): cuma Desember
       (p<0.001, kuat) dan Juli (p=0.052, marginal) yang lolos ambang signifikan - 10 bulan
       lain TIDAK beda dari nol secara statistik, walau win rate mentahnya kelihatan tinggi.
    2. Split-half (median tahun) - cek apakah ARAH rata-rata konsisten di kedua paruh sejarah.
       Desember konsisten (+4.7% & +2.9%, dua-duanya positif). Juli TIDAK konsisten (-0.1% di
       1990-2007 vs +3.5% di 2008-2026) - efek "Juli hijau" itu SELURUHNYA ditarik oleh 18
       tahun terakhir, bukan pola sepanjang sejarah.
    """
    if df_long is None or df_long.empty or len(df_long) < 60:
        return pd.DataFrame()
    monthly_close = df_long["Close"].resample("ME").last()
    monthly_ret = monthly_close.pct_change().dropna() * 100
    if monthly_ret.empty:
        return pd.DataFrame()
    tbl = monthly_ret.to_frame("ret")
    tbl["bulan"] = tbl.index.month
    tbl["tahun"] = tbl.index.year

    from scipy import stats
    rows = []
    for m in range(1, 13):
        vals = tbl[tbl["bulan"] == m].sort_values("tahun")
        n = len(vals)
        if n < 2:
            rows.append({"bulan": m, "avg_return": None, "win_rate": None, "n_tahun": n,
                         "p_value": None, "split_half_konsisten": None})
            continue
        avg = vals["ret"].mean()
        win = (vals["ret"] > 0).mean() * 100
        _, p = stats.ttest_1samp(vals["ret"], 0)
        mid = n // 2
        avg1 = vals["ret"].iloc[:mid].mean() if mid >= 1 else None
        avg2 = vals["ret"].iloc[mid:].mean() if (n - mid) >= 1 else None
        konsisten = (avg1 is not None and avg2 is not None and
                     ((avg1 > 0) == (avg2 > 0)) and pd.notna(avg1) and pd.notna(avg2))
        rows.append({"bulan": m, "avg_return": avg, "win_rate": win, "n_tahun": n,
                     "p_value": p, "split_half_konsisten": konsisten})

    summary = pd.DataFrame(rows).set_index("bulan").reindex(range(1, 13))
    summary.index = _BULAN_ID
    summary.index.name = "Bulan"
    return summary.reset_index()


# IDX30 & SRI-KEHATI TIDAK dimasukkan - sudah dicoba beberapa kemungkinan simbol Yahoo
# Finance (^IDX30, ^JKIDX30, ^JKSRI, IDX30.JK) dan semuanya 404/kosong. Cuma 3 index ini
# yang terkonfirmasi punya data historis valid dari Yahoo Finance (gratis).
# IHSG TIDAK di-fetch ulang di sini - dashboard sudah panggil fetch_ihsg_history() terpisah
# (dipakai jg utk MA50/Gann/dst). Fetch ^JKSE dobel di 2 fungsi cache berbeda cuma nambah
# beban ke Yahoo Finance tanpa guna, dan pernah memicu rate-limit yg bikin salah satu
# panggilan pulang kosong (crash IndexError di volatility_regime - lihat README).
_INDEX_TICKERS_TAMBAHAN = {"LQ45": "^JKLQ45", "JII": "^JKII"}


@st.cache_data(ttl=300, show_spinner=False)
def fetch_index_snapshot(ihsg_hist: pd.DataFrame | None = None) -> dict[str, dict]:
    """Ambil harga close + perubahan harian utk index utama (IHSG, LQ45, JII). IHSG diambil
    dari histori yang sudah di-fetch dashboard (`ihsg_hist`, param) - BUKAN request baru ke
    Yahoo Finance - supaya tidak dobel fetch simbol yang sama. LQ45 & JII tetap request baru
    (belum ada yang fetch simbol itu di tempat lain). Index lain (IDX30, SRI-KEHATI, sektor
    IDX-IC resmi) tidak tersedia gratis."""
    out: dict[str, dict] = {}
    if ihsg_hist is not None and not ihsg_hist.empty and len(ihsg_hist) >= 2:
        close = float(ihsg_hist["Close"].iloc[-1])
        prev = float(ihsg_hist["Close"].iloc[-2])
        out["IHSG"] = {"close": close, "change_pct": (close - prev) / prev}
    for label, ticker in _INDEX_TICKERS_TAMBAHAN.items():
        try:
            df = yf.download(ticker, period="5d", interval="1d", progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df.dropna(subset=["Close"])
            if len(df) >= 2:
                close = float(df["Close"].iloc[-1])
                prev = float(df["Close"].iloc[-2])
                out[label] = {"close": close, "change_pct": (close - prev) / prev}
        except Exception:
            continue
    return out


def _find_ihsg_gaps(df: pd.DataFrame):
    """Deteksi SEMUA gap IHSG (Low hari ini > High kemarin = gap NAIK, level = High
    kemarin; High hari ini < Low kemarin = gap TURUN, level = Low kemarin) - fungsi murni
    dipakai bersama oleh `detect_open_ihsg_gaps()` & `ihsg_gap_fill_stats()` di bawah,
    supaya definisi gap-nya konsisten di kedua tempat (bukan didefinisikan 2x terpisah)."""
    highs = df["High"].to_numpy()
    lows = df["Low"].to_numpy()
    gaps = []
    for i in range(1, len(df)):
        prev_high, prev_low = highs[i - 1], lows[i - 1]
        today_low, today_high = lows[i], highs[i]
        if today_low > prev_high:
            gaps.append({"idx": i, "tipe": "NAIK", "level": float(prev_high)})
        elif today_high < prev_low:
            gaps.append({"idx": i, "tipe": "TURUN", "level": float(prev_low)})
    return gaps


def detect_open_ihsg_gaps(df: pd.DataFrame, max_lookback_days: int = 500) -> pd.DataFrame:
    """Gap IHSG yang MASIH TERBUKA (belum pernah tersentuh lagi s.d. baris terakhir `df`).

    User (2026-09-01) merasa lebih tenang mengetahui karakter IHSG cenderung mengisi
    gap-nya (bukan sinyal beli/jual, murni konteks psikologis saat floating loss) - lihat
    README > "Analisis Gap IHSG (fill rate)" utk data lengkapnya: dari 36 tahun histori,
    95,6% gap NAIK & 99,6% gap TURUN akhirnya terisi (median 7-8 hari bursa) - TAPI level
    harga ACAK (bukan gap) ternyata terisi LEBIH CEPAT & LEBIH SERING di semua horizon
    (kontrol 79,7%/1bln vs gap cuma 62-63%/1bln) - gap BUKAN "target istimewa", cuma
    harga lama yang wajar terlewati lagi seperti level manapun di indeks yang naik jangka
    panjang. Ditampilkan sbg INFO, bukan sinyal.

    `max_lookback_days` (default ~2 tahun bursa) membatasi pencarian - gap yang lebih tua
    dari itu praktis pasti sudah terisi (83-87% terisi dlm 1 tahun bursa)."""
    if df is None or len(df) < 2:
        return pd.DataFrame(columns=["Tanggal", "Tipe", "Level", "Hari Sejak Terbentuk"])
    df = df.dropna(subset=["High", "Low"]).tail(max_lookback_days + 1)
    n = len(df)
    highs = df["High"].to_numpy()
    lows = df["Low"].to_numpy()
    gaps = _find_ihsg_gaps(df)
    rows = []
    for g in gaps:
        i, tipe, level = g["idx"], g["tipe"], g["level"]
        filled = False
        for j in range(i + 1, n):
            if tipe == "NAIK" and lows[j] <= level:
                filled = True
                break
            if tipe == "TURUN" and highs[j] >= level:
                filled = True
                break
        if not filled:
            rows.append({"Tanggal": df.index[i], "Tipe": tipe, "Level": round(level, 0),
                         "Hari Sejak Terbentuk": n - 1 - i})
    return pd.DataFrame(rows)


_GAP_HORIZONS = [("~1 bulan", 20), ("~3 bulan", 60), ("~6 bulan", 120), ("~1 tahun", 250),
                  ("Selamanya (s.d. data terakhir)", None)]


def ihsg_gap_fill_stats(df: pd.DataFrame) -> dict:
    """Breakdown lengkap fill-rate gap IHSG - per HORIZON waktu (~1bln/~3bln/~6bln/~1th/
    selamanya) x per TIPE (NAIK/TURUN/Gabungan) - dihitung LIVE dari seluruh histori yang
    diberikan (bukan angka statis), supaya tetap akurat & bisa jadi acuan jangka panjang
    (user, 2026-09-01: "menghitung berapa lama gap tertutup ... ditampilkan datanya
    sepanjang ihsg. mungkin bisa jadi acuan kedepannya"). Lihat `detect_open_ihsg_gaps()`
    di atas & README > "Analisis Gap IHSG (fill rate)" utk definisi, konteks, dan
    peringatan bahwa ini INFO/edukasi (gap BUKAN target istimewa dibanding level acak),
    bukan sinyal trading."""
    empty_row = {"n": 0, "median_hari": None, **{label: None for label, _ in _GAP_HORIZONS}}
    if df is None or len(df) < 2:
        return {"NAIK": dict(empty_row), "TURUN": dict(empty_row), "Gabungan": dict(empty_row)}
    df = df.dropna(subset=["High", "Low"])
    n = len(df)
    highs = df["High"].to_numpy()
    lows = df["Low"].to_numpy()
    gaps = _find_ihsg_gaps(df)

    fill_days_by_tipe = {"NAIK": [], "TURUN": []}
    for g in gaps:
        i, tipe, level = g["idx"], g["tipe"], g["level"]
        filled_at = None
        for j in range(i + 1, n):
            if tipe == "NAIK" and lows[j] <= level:
                filled_at = j - i
                break
            if tipe == "TURUN" and highs[j] >= level:
                filled_at = j - i
                break
        fill_days_by_tipe[tipe].append(filled_at)  # None kalau blm pernah terisi

    def _row(fill_days_list):
        n_gap = len(fill_days_list)
        row = {"n": n_gap}
        finite = [d for d in fill_days_list if d is not None]
        row["median_hari"] = float(pd.Series(finite).median()) if finite else None
        for label, horizon in _GAP_HORIZONS:
            if n_gap == 0:
                row[label] = None
            elif horizon is None:
                row[label] = 100 * sum(1 for d in fill_days_list if d is not None) / n_gap
            else:
                row[label] = 100 * sum(1 for d in fill_days_list if d is not None and d <= horizon) / n_gap
        return row

    naik_row = _row(fill_days_by_tipe["NAIK"])
    turun_row = _row(fill_days_by_tipe["TURUN"])
    gabungan_row = _row(fill_days_by_tipe["NAIK"] + fill_days_by_tipe["TURUN"])
    return {"NAIK": naik_row, "TURUN": turun_row, "Gabungan": gabungan_row}
