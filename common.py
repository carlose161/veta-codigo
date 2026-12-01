"""Utilidades compartidas de la mesa: HTTP (SEC, Yahoo), indicadores y Black-Scholes."""
import json, math, os, time, urllib.request, urllib.parse, http.cookiejar
from datetime import datetime, timezone, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(ROOT, "state")
os.makedirs(STATE, exist_ok=True)
SEC_UA = os.environ.get("SEC_USER_AGENT", "MesaTrading research desk contact@example.com")
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

_cj = http.cookiejar.CookieJar()
_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_cj))
_crumb = None


def http_get(url, ua=BROWSER_UA, tries=4, timeout=30):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
            with _opener.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 * (i + 1)); continue
            raise
        except Exception as e:  # red
            last = e; time.sleep(2 * (i + 1))
    raise last


def get_json(url, ua=BROWSER_UA):
    return json.loads(http_get(url, ua))


def sec_json(url):
    time.sleep(0.12)  # SEC: máx 10 req/s
    return get_json(url, SEC_UA)


# ---------------- Yahoo ----------------
def _yahoo_crumb():
    global _crumb
    if _crumb:
        return _crumb
    try:
        http_get("https://fc.yahoo.com", tries=1)
    except Exception:
        pass  # devuelve 404 pero deja la cookie
    _crumb = http_get("https://query2.finance.yahoo.com/v1/test/getcrumb").decode().strip()
    return _crumb


def daily_bars(symbol, rng="2y", interval="1d"):
    """Velas diarias ajustadas. Devuelve lista de dicts {t,o,h,l,c,v} (t = fecha ISO)."""
    url = (f"https://query2.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
           f"?range={rng}&interval={interval}&includeAdjustedClose=true")
    d = get_json(url)["chart"]["result"][0]
    q = d["indicators"]["quote"][0]
    adj = (d["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    out = []
    for i, ts in enumerate(d.get("timestamp") or []):
        c = q["close"][i]
        if c is None or q["open"][i] is None:
            continue
        f = (adj[i] / c) if adj and adj[i] else 1.0
        out.append({"t": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d"),
                    "o": q["open"][i] * f, "h": q["high"][i] * f, "l": q["low"][i] * f,
                    "c": c * f, "v": q["volume"][i] or 0})
    return out, d["meta"]


def option_chain(symbol, expiration=None):
    c = _yahoo_crumb()
    url = f"https://query2.finance.yahoo.com/v7/finance/options/{urllib.parse.quote(symbol)}?crumb={urllib.parse.quote(c)}"
    if expiration:
        url += f"&date={int(expiration)}"
    return get_json(url)["optionChain"]["result"][0]


def quote_summary(symbol, modules="calendarEvents,price"):
    c = _yahoo_crumb()
    url = (f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{urllib.parse.quote(symbol)}"
           f"?modules={modules}&crumb={urllib.parse.quote(c)}")
    try:
        return get_json(url)["quoteSummary"]["result"][0]
    except Exception:
        return {}


def next_earnings(symbol):
    qs = quote_summary(symbol, "calendarEvents")
    try:
        ds = qs["calendarEvents"]["earnings"]["earningsDate"]
        return datetime.fromtimestamp(ds[0]["raw"], timezone.utc).strftime("%Y-%m-%d") if ds else None
    except Exception:
        return None


# ---------------- indicadores ----------------
def sma(x, n):
    out = [None] * len(x)
    s = 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n: s -= x[i - n]
        if i >= n - 1: out[i] = s / n
    return out


def ema(x, n):
    out, k, e = [None] * len(x), 2 / (n + 1), None
    for i, v in enumerate(x):
        e = v if e is None else v * k + e * (1 - k)
        out[i] = e if i >= n - 1 else None
    return out


def rsi(c, n=14):
    out = [None] * len(c)
    if len(c) <= n: return out
    g = l = 0.0
    for i in range(1, n + 1):
        d = c[i] - c[i - 1]; g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n
    out[n] = 100 - 100 / (1 + g / l) if l else 100
    for i in range(n + 1, len(c)):
        d = c[i] - c[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n; l = (l * (n - 1) + max(-d, 0)) / n
        out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def atr(b, n=14):
    tr = [b[0]["h"] - b[0]["l"]] + [max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"])) for i in range(1, len(b))]
    out, a = [None] * len(b), None
    for i, v in enumerate(tr):
        if i == n - 1: a = sum(tr[:n]) / n
        elif i >= n: a = (a * (n - 1) + v) / n
        out[i] = a
    return out


def adx(b, n=14):
    L = len(b); out = [None] * L
    if L < 2 * n + 1: return out
    pdm, mdm, tr = [0.0], [0.0], [0.0]
    for i in range(1, L):
        up = b[i]["h"] - b[i - 1]["h"]; dn = b[i - 1]["l"] - b[i]["l"]
        pdm.append(up if up > dn and up > 0 else 0.0); mdm.append(dn if dn > up and dn > 0 else 0.0)
        tr.append(max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"])))
    st, sp, sm = sum(tr[1:n + 1]), sum(pdm[1:n + 1]), sum(mdm[1:n + 1])
    dxs = []
    for i in range(n, L):
        if i > n:
            st = st - st / n + tr[i]; sp = sp - sp / n + pdm[i]; sm = sm - sm / n + mdm[i]
        pdi = 100 * sp / st if st else 0; mdi = 100 * sm / st if st else 0
        dx = 100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0
        dxs.append(dx)
        if len(dxs) == n: a = sum(dxs) / n; out[i] = a
        elif len(dxs) > n: a = (a * (n - 1) + dx) / n; out[i] = a
    return out


def hist_vol(c, n=20):
    out = [None] * len(c)
    r = [0.0] + [math.log(c[i] / c[i - 1]) for i in range(1, len(c))]
    for i in range(n, len(c)):
        w = r[i - n + 1:i + 1]; m = sum(w) / n
        out[i] = math.sqrt(sum((x - m) ** 2 for x in w) / (n - 1)) * math.sqrt(252)
    return out


def indicators(bars):
    c = [b["c"] for b in bars]
    m12, m26 = ema(c, 12), ema(c, 26)
    macd = [(a - b) if a is not None and b is not None else None for a, b in zip(m12, m26)]
    valid = [m for m in macd if m is not None]
    sig_raw = ema(valid, 9) if valid else []
    sig = [None] * (len(macd) - len(valid)) + sig_raw
    return {"c": c, "sma20": sma(c, 20), "sma50": sma(c, 50), "sma200": sma(c, 200), "rsi": rsi(c),
            "atr": atr(bars), "adx": adx(bars), "macd": macd, "macd_sig": sig, "hv20": hist_vol(c),
            "vol20": sma([b["v"] for b in bars], 20)}


# ---------------- Black-Scholes ----------------
def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs_price(S, K, T, sigma, r=0.04, kind="call"):
    if T <= 0 or sigma <= 0:
        return max(0.0, S - K) if kind == "call" else max(0.0, K - S)
    d1 = (math.log(S / K) + (r + sigma * sigma / 2) * T) / (sigma * math.sqrt(T)); d2 = d1 - sigma * math.sqrt(T)
    if kind == "call":
        return S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def bs_delta(S, K, T, sigma, r=0.04, kind="call"):
    if T <= 0 or sigma <= 0:
        return (1.0 if S > K else 0.0) if kind == "call" else (-1.0 if S < K else 0.0)
    d1 = (math.log(S / K) + (r + sigma * sigma / 2) * T) / (sigma * math.sqrt(T))
    return _ncdf(d1) if kind == "call" else _ncdf(d1) - 1


def now_ny():
    # EST/EDT aproximado sin zoneinfo externo
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        return datetime.now(timezone.utc) - timedelta(hours=5)


def save(name, obj):
    p = os.path.join(STATE, name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
    return p


def load(name, default=None):
    p = os.path.join(STATE, name)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def implied_vol(price, S, K, T, kind="call", r=0.04):
    """Volatilidad implícita por bisección (para cotizaciones pre-mercado sin IV)."""
    if price <= 0 or T <= 0:
        return None
    intrinsic = max(0.0, S - K) if kind == "call" else max(0.0, K - S)
    if price <= intrinsic:
        return None
    lo, hi = 0.01, 5.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, mid, r, kind) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def opt_quote(o, S, T, kind="call"):
    """Normaliza una fila de la cadena. Antes de la apertura Yahoo da bid/ask/IV en 0:
    entonces usa el último precio negociado y calcula la IV. Devuelve dict o None."""
    bid, ask, iv = o.get("bid") or 0, o.get("ask") or 0, o.get("impliedVolatility") or 0
    if bid > 0 and ask > 0 and iv > 0.01:
        mid = (bid + ask) / 2
        return {"bid": bid, "ask": ask, "iv": iv, "spread": (ask - bid) / mid, "estimado": False}
    last = o.get("lastPrice") or 0
    v = implied_vol(last, S, o["strike"], T, kind) if last > 0 else None
    if not v or v > 3:
        return None
    return {"bid": last, "ask": last, "iv": v, "spread": 0.0, "estimado": True}
