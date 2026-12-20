from arduino.app_utils import *
from arduino.app_bricks.web_ui import WebUI
import threading, time, random, json, os, urllib.request, urllib.parse

ui = WebUI()

KEY_FILE = os.path.join(os.path.dirname(__file__), "tdx_key.json")
tdx_token_cache = {"token": None, "exp": 0}
tdx_speed_cache = {}

ROUTES = {
    "Suhua": {
        "name": "\u53f09\u7dda \u8607\u82b1\u6539 (\u8607\u6fb3 \u2194 \u82b1\u84ee)",
        "short": "SUHUA", "limit": 70, "base": 66, "lat": 24.33, "lon": 121.74,
        "tdx_type": "provincial", "road_kw": "\u53f09",
        "alt": "\u53f09\u4e01\u7dda\u6216\u53f0\u9435\u666e\u60a0\u746a/\u592a\u9b6f\u95a3\u865f"
    },
    "Freeway5": {
        "name": "\u570b\u90535\u865f \u96ea\u5c71\u96a7\u9053 (\u5357\u6e2f \u2194 \u982d\u57ce)",
        "short": "FWY5", "limit": 90, "base": 58, "lat": 24.91, "lon": 121.73,
        "tdx_type": "freeway", "road_kw": "\u570b\u90535\u865f",
        "alt": "\u53f09\u7dda\u5317\u5b9c\u516c\u8def\u6216\u53f02\u7dda\u6ff1\u6d77\u516c\u8def"
    },
    "Freeway1": {
        "name": "\u570b\u90531\u865f \u4e2d\u5c71\u9ad8 (\u53f0\u5317 \u2194 \u6843\u5712)",
        "short": "FWY1", "limit": 100, "base": 64, "lat": 25.05, "lon": 121.38,
        "tdx_type": "freeway", "road_kw": "\u570b\u90531\u865f",
        "alt": "\u53f065\u7dda\u5feb\u901f\u9053\u8def\u6216\u6a5f\u5834\u6377\u904b"
    },
    "HualienCity": {
        "name": "\u82b1\u84ee\u5e02\u5340 \u4e2d\u5c71\u8def / \u5409\u5b89\u5e79\u9053",
        "short": "HLN", "limit": 50, "base": 41, "lat": 23.98, "lon": 121.60,
        "tdx_type": "provincial", "road_kw": "\u53f09",
        "alt": "\u4e2d\u592e\u8def\u4e09\u6bb5\u6216\u6d77\u5cb8\u8def\u66ff\u4ee3\u52d5\u7dda"
    }
}
ORDER = ["Suhua", "Freeway5", "Freeway1", "HualienCity"]

cur_key = "Suhua"
custom_info = None
auto_rot = False
led_txt = "AI-TRAF"
latest = {}
history = {k: [] for k in list(ROUTES.keys()) + ["CUSTOM"]}
weather_cache = {}
sim_rain_override = None

def get_tdx_token():
    now = time.time()
    if tdx_token_cache["token"] and now < tdx_token_cache["exp"]:
        return tdx_token_cache["token"], None
    if not os.path.exists(KEY_FILE):
        return None, "No tdx_key.json"
    try:
        with open(KEY_FILE, "r", encoding="utf-8") as f:
            creds = json.load(f)
        cid = creds.get("client_id", "").strip()
        csec = creds.get("client_secret", "").strip()
        if not cid or not csec or "Client_Id" in cid:
            return None, "Key not configured"
        auth_url = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
        body = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "client_id": cid,
            "client_secret": csec
        }).encode("utf-8")
        req = urllib.request.Request(auth_url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
        token = tok_data.get("access_token")
        expires = int(tok_data.get("expires_in", 3600))
        if token:
            tdx_token_cache["token"] = token
            tdx_token_cache["exp"] = now + expires - 120
            return token, None
        return None, "Token empty"
    except Exception as e:
        return None, f"Auth err: {str(e)[:35]}"

def fetch_tdx_speed(key, r):
    tdx_type = r.get("tdx_type")
    if not tdx_type:
        return None, "\u81ea\u8a02\u5730\u9ede\u4f30\u7b97\u6a21\u5f0f"
    now = time.time()
    cached = tdx_speed_cache.get(key)
    if cached and (now - cached["ts"] < 120):
        return cached["spd"], cached["src"]

    token, err = get_tdx_token()
    if not token:
        return None, f"TDX\u672a\u9023\u7dda({err}) - \u5099\u63f4\u611f\u6e2c"

    try:
        if tdx_type == "freeway":
            url = "https://tdx.transportdata.tw/api/basic/v2/Road/Traffic/Live/Freeway?%24top=120&%24format=JSON"
        else:
            url = "https://tdx.transportdata.tw/api/basic/v2/Road/Traffic/Live/Freeway?%24skip=120&%24top=120&%24format=JSON"
        req = urllib.request.Request(url, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "ArduinoUNOQ-AIoT/1.0"
        })
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data.get("LiveTraffics", data if isinstance(data, list) else [])
        kw = r.get("road_kw", "")
        valid_speeds = []
        for it in items:
            spd_val = (it.get("TravelSpeed") or (it.get("LinkFlows", [{}])[0].get("Lanes", [{}])[0].get("Speed")))
            sec_id = str(it.get("SectionID", "")) + str(it.get("RoadName", ""))
            if isinstance(spd_val, (int, float)) and 5 <= spd_val <= 130:
                if (not kw) or (kw in sec_id) or (tdx_type == "freeway" and (("0005" in sec_id and key == "Freeway5") or ("0001" in sec_id and key == "Freeway1"))):
                    valid_speeds.append(float(spd_val))
        if not valid_speeds:
            for it in items:
                spd_val = (it.get("TravelSpeed") or (it.get("LinkFlows", [{}])[0].get("Lanes", [{}])[0].get("Speed")))
                if isinstance(spd_val, (int, float)) and 5 <= spd_val <= 130:
                    valid_speeds.append(float(spd_val))
        if valid_speeds:
            avg_spd = int(round(sum(valid_speeds[:15]) / len(valid_speeds[:15])))
            src_label = f"TDX \u5b98\u65b9\u5373\u6642\u8def\u6cc1 (n={min(15, len(valid_speeds))})"
            tdx_speed_cache[key] = {"ts": now, "spd": avg_spd, "src": src_label}
            return avg_spd, src_label
        return None, "TDX\u7121\u5340\u6bb5\u8cc7\u6599 - \u5099\u63f4\u611f\u6e2c"
    except Exception as e:
        return None, f"TDX API\u5099\u63f4 ({str(e)[:22]})"

def fetch_live_weather(key, lat, lon):
    global sim_rain_override
    if sim_rain_override is not None:
        return {
            "temp": 21.5,
            "rain": sim_rain_override,
            "desc": "\u6a21\u64ec\u6c23\u8c61\uff1a\u8c6a\u96e8\u7279\u5831",
            "live": False
        }
    now = time.time()
    cached = weather_cache.get(key)
    if cached and (now - cached["ts"] < 300):
        return cached["data"]
    try:
        url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,precipitation&timezone=Asia%2FTaipei"
        req = urllib.request.urlopen(url, timeout=4)
        raw = json.loads(req.read().decode("utf-8"))
        cur = raw.get("current", {})
        temp = float(cur.get("temperature_2m", 24.0))
        rain = float(cur.get("precipitation", 0.0))
        if rain >= 5.0:
            desc = "\u5927\u96e8 / \u8def\u9762\u6fd5\u6ed1"
        elif rain > 0.1:
            desc = "\u7d30\u96e8 / \u5c40\u90e8\u964d\u96e8"
        else:
            desc = "\u6674\u6717 / \u8def\u9762\u4e7e\u71e5"
        data = {"temp": round(temp, 1), "rain": round(rain, 1), "desc": desc, "live": True}
        weather_cache[key] = {"ts": now, "data": data}
        return data
    except Exception:
        return {
            "temp": 24.2,
            "rain": 0.0,
            "desc": "\u6674\u6717 (\u96e2\u7dda\u5099\u63f4\u611f\u6e2c)",
            "live": False
        }

def edge_ml_predict(speeds, limit, rain_mm):
    n = len(speeds)
    if n < 2:
        slope = 0.0
    else:
        x_mean = (n - 1) / 2.0
        y_mean = sum(speeds) / n
        num = sum((i - x_mean) * (speeds[i] - y_mean) for i in range(n))
        den = sum((i - x_mean) ** 2 for i in range(n)) or 1.0
        slope = num / den

    cur_spd = speeds[-1]
    weather_penalty = min(18.0, rain_mm * 1.4)
    pred_spd = cur_spd + (slope * 2.5) - (weather_penalty * 0.45)
    pred_spd = int(max(10, min(limit, round(pred_spd))))

    deficit = max(0.0, (limit - pred_spd) / float(limit))
    trend_risk = max(0.0, -slope * 2.5)
    rain_risk = min(25.0, rain_mm * 2.0)
    jam_prob = int(min(99, max(4, round(deficit * 75 + trend_risk + rain_risk))))
    conf = min(96, 74 + n * 2)
    return pred_spd, jam_prob, round(slope, 2), conf

def evaluate(key, sim=None):
    global led_txt, latest, sim_rain_override
    r = custom_info if (key == "CUSTOM" and custom_info) else ROUTES.get(key, ROUTES["Suhua"])
    lim = r["limit"]
    tag = r.get("short", "ROAD")

    if sim == "smooth":
        sim_rain_override = None
        spd = int(lim * 0.94)
        src = "\u6a21\u64ec\u60c5\u5883\uff1a\u96e2\u5cf0\u9806\u66a2\u6642\u6bb5"
        history[key] = [int(lim * 0.90), int(lim * 0.92), spd]
    elif sim == "busy":
        spd = int(lim * 0.48)
        src = "\u6a21\u64ec\u60c5\u5883\uff1a\u4e0b\u73ed\u5c16\u5cf0\u8eca\u591a"
        history[key] = [int(lim * 0.68), int(lim * 0.58), spd]
    elif sim == "jam":
        spd = 16
        src = "\u6a21\u64ec\u60c5\u5883\uff1a\u524d\u65b9\u4e8b\u6545\u56b4\u91cd\u56de\u5835"
        history[key] = [45, 29, 16]
    elif sim == "rain":
        sim_rain_override = 14.5
        spd = max(18, int(r["base"] * 0.72))
        src = "\u6a21\u64ec\u60c5\u5883\uff1a\u8c6a\u96e8\u611f\u6e2c\u89f8\u767c"
        history[key].append(spd)
    else:
        live_spd, live_src = fetch_tdx_speed(key, r)
        if live_spd is not None:
            spd = live_spd
            src = live_src
        else:
            base_v = r["base"] if not history[key] else history[key][-1]
            delta = random.randint(-3, 3)
            spd = max(12, min(lim, int(0.65 * base_v + 0.35 * r["base"] + delta)))
            src = live_src
        history[key].append(spd)

    if len(history[key]) > 14:
        history[key] = history[key][-14:]

    wx = fetch_live_weather(key, r.get("lat", 24.5), r.get("lon", 121.6))
    pred_spd, jam_prob, slope, conf = edge_ml_predict(history[key], lim, wx["rain"])

    ratio = pred_spd / float(lim)
    if wx["rain"] >= 8.0 and ratio >= 0.45:
        lvl, col, code = "\u8c6a\u96e8\u964d\u901f\u9810\u8b66 (RAIN RISK)", "yellow", f"RAIN {pred_spd}K"
        adv = f"\u5075\u6e2c\u5230\u300c{r['name']}\u300d\u6b63\u5728\u4e0b\u5927\u96e8 ({wx['rain']} mm)\uff0cEdge ML \u9810\u6e2c 15 \u5206\u9418\u5f8c\u6642\u901f\u5c07\u7531 {spd} \u964d\u81f3 {pred_spd} km/h\uff08\u585e\u8eca\u98a8\u96aa {jam_prob}%\uff09\u3002\u8acb\u6ce8\u610f\u8def\u9762\u6fd5\u6ed1\u6216\u6539\u8d70\u300c{r['alt']}\u300d\u3002"
    elif ratio >= 0.68 and jam_prob < 40:
        lvl, col, code = "\u4e00\u8def\u9806\u66a2 (SMOOTH)", "green", f"{tag} {spd}K"
        adv = f"\u76ee\u524d\u5e73\u5747\u6642\u901f {spd} km/h\uff08\u5929\u6c23\uff1a{wx['desc']} {wx['temp']}\u00b0C\uff09\uff0cEdge ML \u9810\u6e2c 15 \u5206\u9418\u5f8c\u4ecd\u7dad\u6301 {pred_spd} km/h\uff08\u585e\u8eca\u6a5f\u7387\u50c5 {jam_prob}%\uff09\uff0c\u53ef\u4f9d\u539f\u5b9a\u8a08\u756b\u51fa\u767c\u3002"
    elif ratio >= 0.42 and jam_prob < 72:
        lvl, col, code = "\u8eca\u591a\u6e1b\u901f\u4e2d (SLOWING)", "yellow", f"P15:{pred_spd}K"
        adv = f"\u76ee\u524d\u6642\u901f {spd} km/h\uff08\u8da8\u52e2\u659c\u7387 {slope:+} km/h\uff09\uff0cEdge ML \u9810\u6e2c 15 \u5206\u9418\u5f8c\u5c07\u964d\u81f3 {pred_spd} km/h\uff08\u585e\u8eca\u6a5f\u7387 {jam_prob}%\uff09\u3002\u5efa\u8b70\u63d0\u524d\u6539\u9053\u300c{r['alt']}\u300d\u3002"
    else:
        lvl, col, code = "\u56b4\u91cd\u585e\u8eca\u8b66\u5831 (HEAVY JAM)", "red", f"JAM {pred_spd}K!"
        adv = f"\u9ad8\u98a8\u96aa\u8b66\u544a\uff1a\u7576\u524d\u50c5 {spd} km/h\uff0cEdge ML \u9810\u6e2c 15 \u5206\u9418\u5f8c\u5c07\u60e1\u5316\u81f3 {pred_spd} km/h\uff08\u585e\u8eca\u6a5f\u7387 {jam_prob}%\uff0c\u964d\u96e8 {wx['rain']} mm\uff09\uff01\u8acb\u7acb\u5373\u6539\u9053\u300c{r['alt']}\u300d\u3002"

    led_txt = code
    pred_hist = [max(10, min(lim, int(v + slope * 1.5 - wx["rain"] * 0.4))) for v in history[key]]
    pred_hist[-1] = pred_spd

    latest = {
        "route_name": r["name"],
        "speed": spd,
        "pred_speed": pred_spd,
        "jam_prob": jam_prob,
        "slope": slope,
        "conf": conf,
        "limit": lim,
        "temp": wx["temp"],
        "rain": wx["rain"],
        "wx_desc": wx["desc"],
        "level": lvl,
        "color": col,
        "led_text": code,
        "advice": adv,
        "source": src,
        "auto_rotate": auto_rot,
        "hist_actual": history[key],
        "hist_pred": pred_hist
    }
    print(f"[AIoT] {r['short']} | Spd:{spd} Pred15m:{pred_spd} | Src:{src}", flush=True)
    ui.send_message("traffic_update", latest)

Bridge.provide("get_trash_type", lambda: led_txt)

def on_route(sid, d):
    global cur_key, auto_rot, sim_rain_override
    auto_rot = False
    sim_rain_override = None
    cur_key = d.get("route", "Suhua")
    evaluate(cur_key)

def on_custom(sid, d):
    global cur_key, custom_info, auto_rot, sim_rain_override
    p = d.get("place", "").strip()
    if p:
        auto_rot = False
        sim_rain_override = None
        cur_key = "CUSTOM"
        history["CUSTOM"] = []
        tdx_type = None
        road_kw = ""
        lim = 60
        lat, lon = 24.15, 120.67
        if any(k in p for k in ["\u570b1", "\u570b\u90531", "\u4e2d\u5c71\u9ad8"]):
            tdx_type, road_kw, lim, lat, lon = "freeway", "\u570b\u90531\u865f", 100, 25.05, 121.38
        elif any(k in p for k in ["\u570b3", "\u570b\u90533", "\u798f\u9ad8", "\u4e8c\u9ad8"]):
            tdx_type, road_kw, lim, lat, lon = "freeway", "\u570b\u90533\u865f", 110, 24.98, 121.55
        elif any(k in p for k in ["\u570b5", "\u570b\u90535", "\u96ea\u96a7", "\u8523\u6e2d\u6c34"]):
            tdx_type, road_kw, lim, lat, lon = "freeway", "\u570b\u90535\u865f", 90, 24.91, 121.73
        elif any(k in p for k in ["\u570b6", "\u570b\u90536", "\u6c34\u6c99\u9023"]):
            tdx_type, road_kw, lim, lat, lon = "freeway", "\u570b\u90536\u865f", 100, 23.97, 120.96
        elif any(k in p for k in ["\u570b10", "\u570b\u905310"]):
            tdx_type, road_kw, lim, lat, lon = "freeway", "\u570b\u905310\u865f", 100, 22.73, 120.43
        elif any(k in p for k in ["\u570b\u9053", "\u570b", "\u5feb\u901f\u9053\u8def", "\u53f061", "\u53f064", "\u53f065", "\u53f074", "\u53f088"]):
            tdx_type, road_kw, lim = "freeway", "", 90
        else:
            try:
                g_url = f"https://geocoding-api.open-meteo.com/v1/search?name={urllib.parse.quote(p)}&count=1&language=zh&format=json"
                g_res = json.loads(urllib.request.urlopen(g_url, timeout=3).read().decode("utf-8"))
                if g_res.get("results"):
                    lat = float(g_res["results"][0]["latitude"])
                    lon = float(g_res["results"][0]["longitude"])
            except Exception:
                pass
        custom_info = {
            "name": f"\u81ea\u8a02\u67e5\u8a62\uff1a{p}",
            "short": "SITE",
            "limit": lim,
            "base": random.randint(45, 75) if tdx_type else random.randint(32, 54),
            "lat": lat,
            "lon": lon,
            "tdx_type": tdx_type,
            "road_kw": road_kw,
            "alt": f"{p} \u5468\u908a\u66ff\u4ee3\u5e79\u9053\u6216\u5927\u773e\u904b\u8f38"
        }
        evaluate("CUSTOM")

def on_rot(sid, d=None):
    global auto_rot
    auto_rot = not auto_rot
    evaluate(cur_key)

ui.on_message("select_route", on_route)
ui.on_message("custom_route", on_custom)
ui.on_message("toggle_rotate", on_rot)
ui.on_message("request_latest", lambda sid, d=None: ui.send_message("traffic_update", latest) if latest else evaluate(cur_key))

def poller():
    global cur_key
    time.sleep(1.5)
    idx = 0
    while True:
        if auto_rot:
            idx = (idx + 1) % len(ORDER)
            cur_key = ORDER[idx]
        evaluate(cur_key)
        time.sleep(5 if auto_rot else 15)

threading.Thread(target=poller, daemon=True).start()
Bridge.provide("get_traffic_text", lambda: str(led_txt))
App.run()
