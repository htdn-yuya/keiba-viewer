import argparse
import hashlib
import json
import os
from itertools import permutations, product
from pathlib import Path

# ================= デフォルト設定 =================
SCRIPT_DIR = Path(__file__).resolve().parent
PIPELINE_REPORTS_DIR = Path(r"C:\keiba\keiba_pipeline\reports")
DEFAULT_JSON_PATH = (
    SCRIPT_DIR / "latest_prediction.json"
    if (SCRIPT_DIR / "latest_prediction.json").is_file()
    else PIPELINE_REPORTS_DIR / "latest_prediction.json"
)
DEFAULT_WIN5_JSON_PATH = SCRIPT_DIR / "latest_win5.json"
DEFAULT_OUTPUT_HTML = SCRIPT_DIR / "index.html"
ENV_PATH = Path(os.environ.get("KEIBA_ENV_PATH", r"C:\keiba_env\.env"))
# ================================================


def _parse_args():
    parser = argparse.ArgumentParser(description="AI競馬予測ビューアーHTML生成")
    parser.add_argument(
        "--json",
        type=Path,
        default=DEFAULT_JSON_PATH,
        help="入力予測JSONパス（省略時は latest_prediction.json）",
    )
    parser.add_argument(
        "--win5-json",
        type=Path,
        default=DEFAULT_WIN5_JSON_PATH,
        help="WIN5結果JSONパス（省略時は latest_win5.json）",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=DEFAULT_OUTPUT_HTML,
        help="出力HTMLパス（省略時は index.html）",
    )
    return parser.parse_args()


def get_env_value(key_name: str, env_file: Path) -> str:
    if key_name in os.environ:
        return os.environ[key_name]
    if not env_file.is_file():
        raise FileNotFoundError(f"❌ .envファイルが見つかりません: {env_file}")

    with open(env_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == key_name:
                    return v.strip().strip("'\"")

    raise KeyError(f"❌ '{key_name}' が {env_file} 内に見つかりません。")


args = _parse_args()
JSON_PATH = args.json
OUTPUT_HTML = args.out
APP_PASSWORD = get_env_value("APP_PASSWORD", ENV_PATH)
APP_PASSWORD_HASH = hashlib.sha256(APP_PASSWORD.encode("utf-8")).hexdigest()

with open(JSON_PATH, "r", encoding="utf-8") as f:
    races_data = json.load(f)


def compress_win5_combos(combos: list[dict]) -> dict:
    """厳選買い目(combos)を重複・漏れなしでフォーメーション(2点以上)＋単体(1点)に分解する。"""
    remaining: set[tuple[int, ...]] = set()
    for c in combos:
        nums = c.get("nums") if isinstance(c, dict) else None
        if isinstance(nums, list) and len(nums) == 5:
            remaining.add(tuple(int(x) for x in nums))

    formations: list[dict] = []

    while remaining:
        vals_per_axis = [sorted({t[i] for t in remaining}) for i in range(5)]
        best_box: list[list[int]] | None = None
        best_size = 1

        for seed in remaining:
            # seed から単軸だけ変えて remaining に存在する候補のみ抽出（高速化）
            seed_cands = []
            for axis in range(5):
                cands = []
                for v in vals_per_axis[axis]:
                    if v == seed[axis]:
                        cands.append(v)
                    else:
                        t = list(seed)
                        t[axis] = v
                        if tuple(t) in remaining:
                            cands.append(v)
                seed_cands.append(cands)

            expandable = [i for i in range(5) if len(seed_cands[i]) > 1]
            if not expandable:
                continue

            for order in permutations(expandable):
                box = [{seed[i]} for i in range(5)]
                size = 1
                for axis in order:
                    other_axes = [j for j in range(5) if j != axis]
                    other_prods = list(product(*(box[j] for j in other_axes)))
                    for v in seed_cands[axis]:
                        if v in box[axis]:
                            continue
                        ok = True
                        for op in other_prods:
                            cand = [0] * 5
                            cand[axis] = v
                            for idx_pos, j in enumerate(other_axes):
                                cand[j] = op[idx_pos]
                            if tuple(cand) not in remaining:
                                ok = False
                                break
                        if ok:
                            box[axis].add(v)
                    size *= len(box[axis])
                if size > best_size:
                    best_size = size
                    best_box = [sorted(s) for s in box]

        if best_box is None or best_size < 2:
            break

        remaining -= set(product(*best_box))
        formations.append({"legs": best_box, "points": best_size})

    formations.sort(key=lambda x: (-x["points"], x["legs"]))
    singles = [list(t) for t in sorted(remaining)]
    return {"formations": formations, "singles": singles}


# latest_win5.json からWIN5メタデータおよび厳選買い目リスト(combos)をマージ
win5_candidates = [
    args.win5_json,
    Path(r"C:\keiba\keiba_pipeline\reports\latest_win5.json"),
]
win5_global_info = {"enabled": False, "tickets": 0, "formations": [], "singles": []}

for w5_path in win5_candidates:
    if w5_path.is_file():
        try:
            w5_data = json.loads(w5_path.read_text(encoding="utf-8"))
            if w5_data.get("enabled") and isinstance(w5_data.get("by_race_id"), dict):
                by_rid = w5_data["by_race_id"]
                matched_count = 0
                if isinstance(races_data, list):
                    for r in races_data:
                        if not isinstance(r, dict):
                            continue
                        rid = str(r.get("race_id", "")).strip()
                        if rid in by_rid:
                            r["win5_meta"] = by_rid[rid]
                            matched_count += 1
                if matched_count > 0:
                    raw_combos = (
                        w5_data.get("combos", [])
                        if isinstance(w5_data.get("combos"), list)
                        else []
                    )
                    packed = compress_win5_combos(raw_combos)
                    win5_global_info = {
                        "enabled": True,
                        "tickets": len(raw_combos) or w5_data.get("tickets", 0),
                        "odds_mode": w5_data.get("odds_mode"),
                        "min_est_payout": w5_data.get("min_est_payout"),
                        "rank_offset": w5_data.get("rank_offset"),
                        "rank_end": w5_data.get("rank_end"),
                        "pinned_legs": w5_data.get("pinned_legs") or [],
                        "chaotic_leg_count": w5_data.get("chaotic_leg_count"),
                        "max_chaotic_legs": w5_data.get("max_chaotic_legs"),
                        "pop_min": w5_data.get("pop_min"),
                        "pop_max": w5_data.get("pop_max"),
                        "day_grade": w5_data.get("day_grade", ""),
                        "formations": packed["formations"],
                        "singles": packed["singles"],
                    }
                    print(
                        f"🏆 WIN5データ読込完了 ({w5_path.name}): "
                        f"計{win5_global_info['tickets']}点 "
                        f"(フォーメーション {len(packed['formations'])}組 / 単体 {len(packed['singles'])}点)"
                    )
                    break
        except (OSError, json.JSONDecodeError) as exc:
            print(f"⚠️ WIN5 JSONの読み込みをスキップしました ({w5_path}): {exc}")

html_template = f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>AI競馬予測ビューアー</title>
  <style>
    :root {{ --primary: #0f766e; --bg: #f8fafc; --card: #ffffff; --border: #e2e8f0; --text: #0f172a; }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Hiragino Sans", "Yu Gothic UI", "Meiryo", sans-serif; }}
    body {{ background: var(--bg); color: var(--text); padding: 8px; max-width: 900px; margin: auto; font-size: 13px; -webkit-text-size-adjust: 100%; }}

    #lock-modal {{ position: fixed; inset: 0; background: rgba(15,23,42,0.85); display: flex; align-items: center; justify-content: center; z-index: 9999; backdrop-filter: blur(4px); }}
    .lock-box {{ background: white; padding: 24px; border-radius: 12px; max-width: 340px; width: 90%; text-align: center; box-shadow: 0 10px 25px rgba(0,0,0,0.2); }}
    .lock-box input {{ width: 100%; padding: 10px; margin: 12px 0; border: 1px solid #cbd5e1; border-radius: 6px; font-size: 16px; }}
    .lock-box button {{ width: 100%; padding: 10px; background: var(--primary); color: white; border: none; border-radius: 6px; font-weight: bold; cursor: pointer; font-size: 14px; }}

    .header-bar {{ display: flex; gap: 8px; align-items: center; justify-content: space-between; margin-bottom: 8px; background: white; padding: 8px 10px; border-radius: 10px; border: 1px solid var(--border); }}
    select {{ padding: 6px 10px; border-radius: 6px; border: 1px solid #cbd5e1; font-weight: bold; background: white; color: var(--text); font-size: 13px; }}

    .tabs-row {{ display: flex; gap: 5px; overflow-x: auto; padding-bottom: 4px; margin-bottom: 8px; scrollbar-width: none; }}
    .tabs-row::-webkit-scrollbar {{ display: none; }}
    .r-btn {{ padding: 6px 10px; border: 1px solid #cbd5e1; background: white; border-radius: 7px; cursor: pointer; font-weight: 700; white-space: nowrap; color: #334155; font-size: 12px; }}
    .r-btn.active {{ background: var(--primary); color: white; border-color: var(--primary); }}
    .r-btn.is-win5 {{ border-color: #f59e0b; }}
    .r-btn.active.is-win5 {{ border-color: #fde047; }}

    .race-header {{ background: linear-gradient(135deg, #0f766e, #14b8a6); color: #fff; border-radius: 10px; padding: 10px 12px; margin-bottom: 8px; }}
    .race-header h1 {{ font-size: 16px; margin: 0 0 3px; line-height: 1.25; }}
    .race-header p {{ margin: 0; font-size: 11.5px; color: #ecfeff; }}

    .volatility-card {{ border: 1px solid; border-radius: 8px; padding: 7px 10px; margin-bottom: 8px; font-size: 12px; line-height: 1.35; }}
    .volatility-card b {{ font-size: 12.5px; }}
    .volatility-card span {{ font-size: 11.5px; color: #475569; margin-left: 4px; }}

    .sub-tabs {{ display: grid; grid-template-columns: repeat(3, 1fr); border-bottom: 2px solid #cbd5e1; margin-bottom: 10px; }}
    .sub-btn {{ padding: 8px 4px; border: none; background: none; cursor: pointer; font-weight: 700; color: #64748b; white-space: nowrap; font-size: 12.5px; text-align: center; }}
    .sub-btn.active {{ color: var(--primary); border-bottom: 3px solid var(--primary); }}

    .panel {{ background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 10px; margin-bottom: 10px; }}
    .panel h2 {{ margin: 0 0 8px; color: #0f172a; font-size: 13.5px; }}

    /* WIN5カード */
    .win5-card {{ background: linear-gradient(135deg, #fffbeb, #fef3c7); border: 1px solid #fcd34d; border-left: 4px solid #d97706; border-radius: 10px; padding: 10px; margin-bottom: 10px; }}
    .win5-card-head {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 4px; margin-bottom: 7px; }}
    .win5-card-title {{ font-size: 13px; font-weight: 800; color: #92400e; }}
    .win5-card-meta {{ font-size: 11px; font-weight: 700; color: #78350f; background: rgba(255,255,255,0.85); border: 1px solid #f59e0b; border-radius: 999px; padding: 2px 8px; }}
    .win5-picks {{ display: flex; flex-wrap: wrap; gap: 5px; }}
    .win5-pick-chip {{ display: inline-flex; align-items: center; gap: 4px; background: #fff; border: 1px solid #f59e0b; border-radius: 6px; padding: 3px 7px; font-size: 11.5px; color: #0f172a; }}
    .win5-pick-num {{ display: inline-flex; align-items: center; justify-content: center; min-width: 18px; height: 18px; padding: 0 3px; border-radius: 50%; background: #d97706; color: #fff; font-weight: 800; font-size: 10px; }}
    .win5-pick-chip small {{ color: #64748b; font-size: 10.5px; }}
    .win5-combos-details {{ margin-top: 8px; background: rgba(255,255,255,0.88); border: 1px solid #fcd34d; border-radius: 8px; padding: 7px 8px; }}
    .win5-combos-details summary {{ cursor: pointer; font-weight: 700; font-size: 12px; color: #92400e; user-select: none; }}
    .win5-subhead {{ font-size: 11px; font-weight: 800; color: #92400e; margin: 8px 0 4px; }}
    .win5-form-list {{ display: flex; flex-direction: column; gap: 5px; }}
    .win5-form-row {{ background: #fff; border: 1px solid #fde68a; border-radius: 6px; padding: 5px 7px; }}
    .win5-form-top {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 3px; font-size: 11px; }}
    .win5-form-pts {{ background: #fef3c7; color: #92400e; font-weight: 800; padding: 1px 6px; border-radius: 999px; font-size: 10.5px; }}
    .win5-form-legs {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; font-weight: 700; color: #0f172a; word-break: break-all; line-height: 1.4; }}
    .win5-single-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 4px; }}
    .win5-single-item {{ background: #fff; border: 1px solid #fde68a; border-radius: 5px; padding: 4px 6px; font-size: 11.5px; font-weight: 700; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; color: #0f172a; text-align: center; }}

    .metrics {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; margin-bottom: 8px; }}
    .metric-card {{ background: #f8fafc; border: 1px solid #e2e8f0; padding: 6px 4px; border-radius: 7px; text-align: center; }}
    .metric-card small {{ display: block; font-size: 10px; color: #64748b; margin-bottom: 2px; }}
    .metric-card strong {{ display: block; font-size: 12.5px; color: #0f172a; }}

    .candidate-list {{ display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }}
    .candidate-tag {{ display: inline-flex; align-items: center; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; padding: 2px 6px; font-size: 11.5px; }}
    .candidate-tag small {{ margin-left: 3px; color: #64748b; font-size: 10.5px; }}

    .tbl-wrap {{ overflow-x: auto; -webkit-overflow-scrolling: touch; background: white; border-radius: 8px; border: 1px solid var(--border); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 11.5px; white-space: nowrap; background: #fff; }}
    th {{ background: #f1f5f9; color: #334155; font-weight: 700; padding: 6px 4px; border-bottom: 2px solid #cbd5e1; text-align: center; font-size: 11px; }}
    td {{ padding: 6px 4px; border-bottom: 1px solid #e2e8f0; text-align: center; vertical-align: middle; }}
    tr:last-child td {{ border-bottom: 0; }}
    td.left {{ text-align: left; }}
    tr.top-rank td {{ background-color: #f0fdf4; }}
    .rank-cell {{ font-weight: 800; color: #0f766e; }}

    .badge {{ display: inline-block; padding: 2px 6px; border-radius: 999px; font-size: 0.72rem; font-weight: bold; }}
    .badge-iron {{ background:#fef3c7; color:#b45309; border:1px solid #fcd34d; }}
    .badge-hon {{ background:#dcfce7; color:#15803d; border:1px solid #86efac; }}
    .badge-aite {{ background:#e0f2fe; color:#0369a1; border:1px solid #7dd3fc; }}
    .badge-burst {{ background:#ffedd5; color:#c2410c; border:1px solid #fdba74; }}
    .badge-danger {{ background:#fee2e2; color:#b91c1c; border:1px solid #fca5a5; }}
    .badge-solid {{ background:#f3e8ff; color:#6d28d9; border:1px solid #d8b4fe; }}
    .badge-none {{ color:#94a3b8; font-size: 0.8rem; }}

    .num-circle {{ display: inline-flex; align-items: center; justify-content: center; min-width: 21px; height: 21px; padding: 0 3px; border-radius: 50%; background: var(--primary); color: white; font-weight: 800; font-size: 10px; }}
    .style-badge {{ display: inline-block; padding: 2px 5px; border-radius: 5px; background: #e2e8f0; color: #1e293b; font-weight: 700; font-size: 10.5px; }}
    .position-badge {{ display: inline-block; padding: 2px 5px; border-radius: 5px; font-size: 10px; font-weight: 700; }}
    .position-good {{ background: #dcfce7; color: #166534; }}
    .position-warn {{ background: #ffedd5; color: #9a3412; }}
    .position-unknown {{ background: #e2e8f0; color: #475569; }}
    .position-neutral {{ background: #f1f5f9; color: #334155; }}
    .signal-badge {{ display: inline-block; padding: 1px 5px; margin-left: 3px; border-radius: 4px; font-size: 10px; cursor: help; font-weight: 700; }}
    .signal-detail-badge {{ display: inline-block; padding: 2px 7px; border-radius: 4px; font-size: 0.75rem; font-weight: bold; margin-right: 4px; margin-bottom: 3px; }}
    .sig-info {{ background: #f3e8ff; color: #6d28d9; border: 1px solid #d8b4fe; }}
    .sig-pos {{ background: #dcfce7; color: #15803d; border: 1px solid #86efac; }}
    .sig-neg {{ background: #fee2e2; color: #b91c1c; border: 1px solid #fca5a5; }}

    /* 1着時の堅実相手・穴馬推奨チップ */
    .pair-rec-main {{ display: inline-flex; align-items: center; gap: 4px; font-weight: 700; }}
    .pair-rec-sub {{ display: inline-flex; align-items: center; gap: 4px; opacity: 0.72; }}
    .pair-chip {{ display: inline-block; padding: 2px 6px; border-radius: 4px; font-size: 10.5px; font-weight: 700; cursor: help; }}
    .pair-solid {{ background: #e0f2fe; color: #0369a1; border: 1px solid #7dd3fc; }}
    .pair-upset {{ background: #fff7ed; color: #9a3412; border: 1px solid #fed7aa; }}
    .pair-upset-strong {{ background: #fef2f2; color: #b91c1c; border: 1px solid #fca5a5; }}
    .pair-2nd {{ background: #f1f5f9; color: #0f172a; border: 1px solid #cbd5e1; }}
    .pair-3rd {{ background: #fff7ed; color: #9a3412; border: 1px solid #fed7aa; }}
    .pair-arrow {{ color: #94a3b8; font-size: 10px; }}
    tr.selected-winner-row td {{ background-color: #ecfeff; font-weight: 700; }}
    .cond-ctrl {{ display: flex; gap: 6px; align-items: center; }}
    .cond-sort-btn {{ padding: 6px 9px; border: 1px solid #cbd5e1; background: #fff; border-radius: 6px; font-size: 11.5px; font-weight: 700; color: #475569; cursor: pointer; white-space: nowrap; }}
    .cond-sort-btn.active {{ background: var(--primary); color: #fff; border-color: var(--primary); }}

    .box {{ background: white; border: 1px solid var(--border); padding: 14px; border-radius: 10px; margin-bottom: 12px; }}
    .prob-bar-bg {{ background-color: #e2e8f0; height: 8px; border-radius: 4px; width: 80px; margin: 0 auto; overflow: hidden; }}
    .prob-bar-fill {{ background-color: #3b82f6; height: 100%; transition: width 0.3s; }}
    .rank-1 {{ background-color: #ffd700; color: #000; padding: 2px 6px; border-radius: 4px; font-weight: bold; display: inline-block; }}
    .rank-2 {{ background-color: #c0c0c0; color: #000; padding: 2px 6px; border-radius: 4px; font-weight: bold; display: inline-block; }}
    .rank-3 {{ background-color: #cd7f32; color: #fff; padding: 2px 6px; border-radius: 4px; font-weight: bold; display: inline-block; }}
  </style>
</head>
<body>

  <div id="lock-modal">
    <div class="lock-box">
      <h3>🔒 閲覧認証</h3>
      <p style="font-size:0.85rem; color:#64748b; margin-top:4px;">パスワードを入力してください</p>
      <input type="password" id="pwd-input" placeholder="Password">
      <button onclick="checkPassword()">認証して開く</button>
      <p id="pwd-err" style="color:red; font-size:0.8rem; margin-top:8px; display:none;">パスワードが違います</p>
    </div>
  </div>

  <div id="app-root" style="display:none;">
    <div class="header-bar">
      <h2 style="font-size:15px; color:#0f172a;">🏇 AI競馬</h2>
      <select id="venue-select" onchange="onVenueChange()"></select>
    </div>

    <div class="tabs-row" id="race-tabs"></div>
    <div id="race-header-area"></div>

    <div class="sub-tabs">
      <button class="sub-btn active" onclick="switchSubTab('list')">📋 予測</button>
      <button class="sub-btn" onclick="switchSubTab('cond')">🎯 連動</button>
      <button class="sub-btn" onclick="switchSubTab('detail')">🐎 詳細</button>
    </div>

    <div id="view-list" class="tab-content"></div>
    <div id="view-cond" class="tab-content" style="display:none;">
      <div class="box" style="padding:8px;">
        <div class="cond-ctrl">
          <select id="winner-select" style="flex:1; min-width:0;" onchange="renderConditionalList()"></select>
          <button id="sort-solid-btn" class="cond-sort-btn active" onclick="setCondSort('solid')">🛡️軸順</button>
          <button id="sort-upset-btn" class="cond-sort-btn" onclick="setCondSort('upset')">🚀穴順</button>
        </div>
      </div>
      <div id="cond-pair-picks" style="margin-bottom:8px;"></div>
      <div class="tbl-wrap">
        <table>
          <thead>
            <tr>
              <th>軸順</th>
              <th>番</th>
              <th class="left">相手馬</th>
              <th>🛡️軸度</th>
              <th>🚀穴順 / 度</th>
              <th>単勝</th>
            </tr>
          </thead>
          <tbody id="cond-tbody"></tbody>
        </table>
      </div>
    </div>
    <div id="view-detail" class="tab-content" style="display:none;"></div>
  </div>

  <script>
    const RAW_DATA = {json.dumps(races_data, ensure_ascii=False)};
    const WIN5_GLOBAL = {json.dumps(win5_global_info, ensure_ascii=False)};
    const APP_PWD_HASH = "{APP_PASSWORD_HASH}";
    const VENUES = ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"];
    const VENUE_CODES = {{"01":"札幌","02":"函館","03":"福島","04":"新潟","05":"東京","06":"中山","07":"中京","08":"京都","09":"阪神","10":"小倉"}};

    async function sha256Hex(text) {{
      const data = new TextEncoder().encode(String(text || ""));
      const hashBuf = await crypto.subtle.digest("SHA-256", data);
      return Array.from(new Uint8Array(hashBuf))
        .map(b => b.toString(16).padStart(2, "0"))
        .join("");
    }}

    async function checkPassword() {{
      const input = document.getElementById("pwd-input").value;
      const hashed = await sha256Hex(input);
      if (hashed === APP_PWD_HASH) {{
        unlock();
      }} else {{
        document.getElementById("pwd-err").style.display = "block";
      }}
    }}

    function unlock() {{
      document.getElementById("lock-modal").style.display = "none";
      document.getElementById("app-root").style.display = "block";
      initApp();
    }}

    window.addEventListener("DOMContentLoaded", async () => {{
      const params = new URLSearchParams(window.location.search);
      const qPwd = params.get("pwd");
      if (qPwd && (await sha256Hex(qPwd)) === APP_PWD_HASH) {{
        unlock();
      }}
    }});

    let currentVenue = "";
    let currentRaces = [];
    let currentRaceIdx = 0;
    let condSortMode = "solid";

    function setCondSort(mode) {{
      condSortMode = mode;
      document.getElementById("sort-solid-btn").classList.toggle("active", mode === "solid");
      document.getElementById("sort-upset-btn").classList.toggle("active", mode === "upset");
      renderConditionalList();
    }}

    function extractVenue(race) {{
      for (const k of ["venue", "track_name", "track"]) {{
        const v = String(race[k] || "").trim();
        if (VENUES.includes(v)) return v;
      }}
      const text = `${{race.details || ""}}\n${{race.name || ""}}`;
      for (const v of VENUES) {{
        if (text.includes(v)) return v;
      }}
      const rid = String(race.race_id || "").replace(/\\D/g, "");
      if (rid.length >= 10 && VENUE_CODES[rid.slice(4, 6)]) {{
        return VENUE_CODES[rid.slice(4, 6)];
      }}
      return "その他";
    }}

    function formatCleanDetails(details) {{
      const text = String(details || "").replace(/\u00a0|\u3000/g, " ");
      const items = [];
      const track = text.match(/(芝|ダート|ダ|障害)\\s*\\d{{3,4}}\\s*m/i);
      if (track) items.push(track[0].replace(/\\s+/g, "").replace("ダート", "ダ"));
      const course = text.match(/\b(右|左)(?:\\s*(?:外|内))?(?:\\s*[A-D])?\b/);
      if (course) items.push(course[0].replace(/\\s+/g, ""));
      const cond = ["不良", "稍重", "重", "良"].find(v => text.includes(v));
      if (cond) items.push(cond);
      const weather = ["晴", "曇", "小雨", "雨", "雪"].find(v => text.includes(v));
      if (weather) items.push(weather);
      return items.length ? [...new Set(items)].join(" / ") : "条件情報なし";
    }}

    function extractStartTime(details) {{
      const m = String(details || "").match(/(\\d{{1,2}}:\\d{{2}})\\s*発走/);
      return m ? m[1] : "";
    }}

    function shortBadgeText(badge) {{
      const s = String(badge || "—");
      if (s.includes("鉄板")) return "🎯鉄板";
      if (s.includes("本命") && s.includes("中長")) return "👑本命(長)";
      if (s.includes("本命")) return "👑本命";
      if (s.includes("相手")) return "🛡️相手";
      if (s.includes("妙味")) return "🔥妙穴";
      if (s.includes("バースト")) return "🚀爆穴";
      if (s.includes("堅実")) return "💎堅穴";
      if (s.includes("危険")) return "⚠️危険";
      return "—";
    }}

    function shortGradeText(grade) {{
      const s = String(grade || "");
      if (s.includes("勝負日")) return "🔥勝負日";
      if (s.includes("様子見")) return "🟡様子見";
      if (s.includes("見送り") || s.includes("ケン")) return "⏸️ケン";
      return s;
    }}

    function getRaceNum(race, idx) {{
      if (race && race.race_num) return Number(race.race_num);
      if (race && race.race_no) return Number(race.race_no);
      if (race && race.race_id && String(race.race_id).length >= 2) {{
        const lastTwo = parseInt(String(race.race_id).slice(-2), 10);
        if (!isNaN(lastTwo) && lastTwo >= 1 && lastTwo <= 12) return lastTwo;
      }}
      if (idx !== undefined && idx !== null) return idx + 1;
      return 1;
    }}

    function horseKey(val) {{
      const n = parseInt(val, 10);
      return isNaN(n) ? String(val || "").trim() : String(n);
    }}

    function positionBadgeHtml(label) {{
      const text = String(label || "");
      let cls = "position-neutral";
      let shortTxt = text || "—";
      if (text.includes("自在型")) {{ cls = "position-good"; shortTxt = "自在"; }}
      else if (text.includes("脚質適性あり")) {{ cls = "position-good"; shortTxt = "適性○"; }}
      else if (text.includes("不安定")) {{ cls = "position-warn"; shortTxt = "不安定"; }}
      else if (!text || text.includes("判定材料不足")) {{ cls = "position-unknown"; shortTxt = "—"; }}
      return `<span class="position-badge ${{cls}}">${{shortTxt}}</span>`;
    }}

    function pairRecommendationHtml(horse, horses, rank) {{
      const winnerKey = horseKey(horse.num || horse.horse_number);
      if (!winnerKey) return '<span style="color:#64748b;">—</span>';

      const hasBadge = (horse.main_badge && horse.main_badge !== "—");
      const wrapCls = (Number(rank) <= 5 || hasBadge) ? "pair-rec-main" : "pair-rec-sub";

      const detailsMap = horse.conditional_partner_details;
      const picksMap = horse.conditional_partner_picks;
      if (detailsMap && detailsMap[winnerKey]) {{
        const d = detailsMap[winnerKey];
        const s = d.solid || {{}};
        const u = d.upset || {{}};
        const sNum = horseKey(s.num);
        const uNum = horseKey(u.num);
        if (sNum) {{
          const sTitle = `堅実: ${{sNum}}番 ${{s.name || ''}}`;
          const sHtml = `<span class="pair-chip pair-solid" title="${{sTitle}}">🛡️${{sNum}}</span>`;
          let uHtml = "";
          if (uNum) {{
            const uCls = u.is_strong_upset ? "pair-upset-strong" : "pair-upset";
            const uIcon = u.is_strong_upset ? "🔥" : "🚀";
            const uTitle = `穴: ${{uNum}}番 ${{u.name || ''}} (${{Number(u.lift || 1.0).toFixed(2)}}x)`;
            uHtml = `<span class="pair-chip ${{uCls}}" title="${{uTitle}}">${{uIcon}}${{uNum}}</span>`;
          }}
          return `<span class="${{wrapCls}}">${{sHtml}}${{uHtml}}</span>`;
        }}
      }} else if (picksMap && picksMap[winnerKey]) {{
        const sNum = horseKey(picksMap[winnerKey].solid);
        const uNum = horseKey(picksMap[winnerKey].upset);
        if (sNum && uNum) {{
          return `<span class="${{wrapCls}}"><span class="pair-chip pair-solid">🛡️${{sNum}}</span><span class="pair-chip pair-upset">🚀${{uNum}}</span></span>`;
        }}
      }}

      const oldPicks = horse.conditional_pair_picks;
      if (oldPicks && typeof oldPicks === "object" && oldPicks[winnerKey]) {{
        const secNum = horseKey(oldPicks[winnerKey].second);
        const thdNum = horseKey(oldPicks[winnerKey].third);
        if (secNum && thdNum) {{
          return `<span class="${{wrapCls}}"><span class="pair-chip pair-2nd">🥈${{secNum}}</span><span class="pair-chip pair-3rd">🥉${{thdNum}}</span></span>`;
        }}
      }}

      return '<span style="color:#64748b;">—</span>';
    }}

    function formatRankShort(rank) {{
      const colors = {{
        'S': {{ color: '#047857', label: '👑S' }},
        'A': {{ color: '#059669', label: '🟢A' }},
        'B': {{ color: '#d97706', label: '🟡B' }},
        'C': {{ color: '#ea580c', label: '🟠C' }},
        'D': {{ color: '#dc2626', label: '🔴D' }}
      }};
      const conf = colors[rank] || {{ color: '#64748b', label: rank || '—' }};
      return `<span style="color:${{conf.color}}; font-weight:800;">${{conf.label}}</span>`;
    }}

    function formatRank(rank, score) {{
      const scoreNum = parseFloat(score || 0);
      const sign = scoreNum > 0 ? '+' : '';
      return `${{formatRankShort(rank)}} <small style="color:#64748b;">(${{sign}}${{scoreNum.toFixed(2)}})</small>`;
    }}

    function renderWin5CardHtml(w5, horses) {{
      if (!w5 || !Array.isArray(w5.pick_nums) || !w5.pick_nums.length) return "";
      const byNum = {{}};
      horses.forEach(h => {{ byNum[horseKey(h.num)] = h; }});

      const chips = w5.pick_nums.map(n => {{
        const key = horseKey(n);
        const h = byNum[key];
        if (!h) {{
          return `<span class="win5-pick-chip"><span class="win5-pick-num">${{key}}</span><strong>${{key}}番</strong></span>`;
        }}
        return `
          <span class="win5-pick-chip">
            <span class="win5-pick-num">${{h.num}}</span>
            <strong>${{h.name}}</strong>
            <small>${{h.rank}}位</small>
          </span>
        `;
      }}).join("");

      const tickets = w5.tickets || w5.budget || 50;
      const gradeShort = shortGradeText(w5.day_grade);
      const pinTag = w5.is_pinned_single ? " 🔒1点突破" : "";

      const metaParts = [`${{tickets}}点`];
      if (WIN5_GLOBAL && WIN5_GLOBAL.enabled) {{
        if (WIN5_GLOBAL.odds_mode === "preday") metaParts.push("前日");
        else if (WIN5_GLOBAL.odds_mode === "raceday") metaParts.push("当日");
        if (WIN5_GLOBAL.min_est_payout) metaParts.push(`目標${{Math.floor(Number(WIN5_GLOBAL.min_est_payout) / 10000)}}万+`);
        if (WIN5_GLOBAL.rank_offset && WIN5_GLOBAL.rank_end) metaParts.push(`${{WIN5_GLOBAL.rank_offset}}-${{WIN5_GLOBAL.rank_end}}位`);
        if (Array.isArray(WIN5_GLOBAL.pinned_legs) && WIN5_GLOBAL.pinned_legs.length) {{
          metaParts.push(`1点:${{WIN5_GLOBAL.pinned_legs.map(x => `W${{x}}`).join(",")}}`);
        }}
        if (WIN5_GLOBAL.pop_min != null && WIN5_GLOBAL.pop_max != null) {{
          metaParts.push(`人気和${{WIN5_GLOBAL.pop_min}}-${{WIN5_GLOBAL.pop_max}}`);
        }}
      }}
      const metaText = metaParts.join(" / ");

      let buyGuideHtml = "";
      if (WIN5_GLOBAL && WIN5_GLOBAL.enabled) {{
        const forms = Array.isArray(WIN5_GLOBAL.formations) ? WIN5_GLOBAL.formations : [];
        const singles = Array.isArray(WIN5_GLOBAL.singles) ? WIN5_GLOBAL.singles : [];
        const formPts = forms.reduce((a, f) => a + Number(f.points || 0), 0);

        const formsHtml = forms.length ? `
          <div class="win5-subhead">フォーメーション（${{forms.length}}組・${{formPts}}点）</div>
          <div class="win5-form-list">
            ${{forms.map((f, idx) => {{
              const legsStr = (f.legs || []).map(arr => arr.map(x => String(x).padStart(2, '0')).join(',')).join(' - ');
              return `
                <div class="win5-form-row">
                  <div class="win5-form-top"><b>#${{idx + 1}}</b><span class="win5-form-pts">${{f.points}}点</span></div>
                  <div class="win5-form-legs">${{legsStr}}</div>
                </div>
              `;
            }}).join("")}}
          </div>
        ` : "";

        const singlesHtml = singles.length ? `
          <div class="win5-subhead">単体（${{singles.length}}点）</div>
          <div class="win5-single-grid">
            ${{singles.map(arr => `<div class="win5-single-item">${{arr.map(x => String(x).padStart(2, '0')).join('-')}}</div>`).join("")}}
          </div>
        ` : "";

        if (formsHtml || singlesHtml) {{
          buyGuideHtml = `
            <details class="win5-combos-details">
              <summary>🎫 買い方（計${{WIN5_GLOBAL.tickets}}点：F${{forms.length}}組＋単${{singles.length}}点）</summary>
              ${{formsHtml}}
              ${{singlesHtml}}
            </details>
          `;
        }}
      }}

      return `
        <section class="win5-card">
          <div class="win5-card-head">
            <div class="win5-card-title">🏆 WIN5 [${{w5.leg}}/5] ${{gradeShort}}${{pinTag}}</div>
            <div class="win5-card-meta">${{metaText}}</div>
          </div>
          <div class="win5-picks">${{chips}}</div>
          ${{buyGuideHtml}}
        </section>
      `;
    }}

    function initApp() {{
      RAW_DATA.forEach(r => r.venue = extractVenue(r));
      const venues = [...new Set(RAW_DATA.map(r => r.venue))];
      venues.sort((a, b) => {{
        const ia = VENUES.indexOf(a), ib = VENUES.indexOf(b);
        return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
      }});
      const sel = document.getElementById("venue-select");
      sel.innerHTML = venues.map(v => `<option value="${{v}}">${{v}}</option>`).join("");
      currentVenue = venues.includes("東京") ? "東京" : venues[0];
      sel.value = currentVenue;
      onVenueChange();
    }}

    function onVenueChange() {{
      currentVenue = document.getElementById("venue-select").value;
      currentRaces = RAW_DATA.filter(r => r.venue === currentVenue);
      currentRaces.sort((a, b) => getRaceNum(a, 0) - getRaceNum(b, 0));
      currentRaceIdx = 0;
      renderRaceTabs();
      renderCurrentRace();
    }}

    function renderRaceTabs() {{
      const tabsEl = document.getElementById("race-tabs");
      tabsEl.innerHTML = currentRaces.map((r, i) => {{
        const isW5 = Boolean(r.win5_meta);
        const w5Mark = isW5 ? ' 🏆' : '';
        return `
          <button class="r-btn ${{i === currentRaceIdx ? 'active' : ''}} ${{isW5 ? 'is-win5' : ''}}" onclick="selectRace(${{i}})">${{getRaceNum(r, i)}}R${{w5Mark}}</button>
        `;
      }}).join("");
    }}

    function selectRace(idx) {{
      currentRaceIdx = idx;
      renderRaceTabs();
      renderCurrentRace();
    }}

    function switchSubTab(tab) {{
      document.querySelectorAll(".sub-btn").forEach((b, i) => {{
        b.classList.toggle("active", ["list", "cond", "detail"][i] === tab);
      }});
      document.getElementById("view-list").style.display = tab === "list" ? "block" : "none";
      document.getElementById("view-cond").style.display = tab === "cond" ? "block" : "none";
      document.getElementById("view-detail").style.display = tab === "detail" ? "block" : "none";
    }}

    function getSignalCategoryClass(signalStr) {{
      const s = String(signalStr || "");
      if (s.includes("🌍") || s.includes("🔰") || s.includes("データ少") || s.includes("キャリア浅")) {{
        return "sig-info";
      }}
      if (
        s.includes("🩹") || s.includes("🚚") || s.includes("⚠️") ||
        s.includes("🔄") || s.includes("📏") || s.includes("🧱") ||
        s.includes("馬体重増減") || s.includes("休み明け") || s.includes("遠征") ||
        s.includes("大幅増") || s.includes("弱化") || s.includes("延長") || s.includes("昇級")
      ) {{
        return "sig-neg";
      }}
      return "sig-pos";
    }}

    function formatSignalIcons(signals) {{
      if (!signals || !signals.length) return "";
      return signals.map(s => {{
        const str = String(s).trim();
        const icon = str.split(/\\s+/)[0] || str;
        const cls = getSignalCategoryClass(str);
        return `<span class="signal-badge ${{cls}}" title="${{str}}">${{icon}}</span>`;
      }}).join("");
    }}

    function getBadgeClass(badge) {{
      if (badge.includes("鉄板")) return "badge-iron";
      if (badge.includes("本命")) return "badge-hon";
      if (badge.includes("相手")) return "badge-aite";
      if (badge.includes("妙味") || badge.includes("バースト")) return "badge-burst";
      if (badge.includes("堅実")) return "badge-solid";
      if (badge.includes("危険")) return "badge-danger";
      return "badge-none";
    }}

    function renderCurrentRace() {{
      const race = currentRaces[currentRaceIdx];
      if (!race) return;

      const raceNum = getRaceNum(race, currentRaceIdx);
      const cleanDetails = formatCleanDetails(race.details);
      const startTime = extractStartTime(race.details);
      const metaLine = [currentVenue, cleanDetails, startTime].filter(Boolean).join(" / ");

      const vol = race.volatility || {{}};
      const volLabel = vol.label || "🟡 混戦";
      const volDecision = vol.decision || "";
      const volReason = vol.reason || "";
      const volBg = volLabel.includes("堅軸") ? "#f0fdf4" : (volLabel.includes("波乱") ? "#fef2f2" : "#fffbeb");
      const volBorder = volLabel.includes("堅軸") ? "#bbf7d0" : (volLabel.includes("波乱") ? "#fecaca" : "#fde68a");

      document.getElementById("race-header-area").innerHTML = `
        <header class="race-header">
          <h1>${{raceNum}}R ${{race.name}}</h1>
          <p>${{metaLine}}</p>
        </header>
        <section class="volatility-card" style="background:${{volBg}}; border-color:${{volBorder}};">
          <b>${{volLabel}}</b>${{volDecision ? `<span>${{volDecision}}</span>` : ''}}
        </section>
      `;

      const horses = [...(race.horses || [])].sort((a, b) => Number(a.rank || 999) - Number(b.rank || 999));
      const pace = race.pace_forecast || {{}};
      const cands = pace.front_runner_candidates || [];
      const profiles = pace.style_profiles || [];
      const aptByNum = {{}};
      profiles.forEach(p => {{
        const k = horseKey(p.horse_number || p.number || p.num);
        if (k) aptByNum[k] = p.aptitude_label || "";
      }});

      const candsHtml = cands.length ? cands.map(c => `
        <span class="candidate-tag">
          <span class="num-circle" style="min-width:17px; height:17px; font-size:9.5px; margin-right:3px;">${{c.number}}</span>
          <strong>${{c.name}}</strong><small>${{Number(c.pressure || 0).toFixed(1)}}${{c.outside_draw_effort ? '↗' : ''}}</small>
        </span>
      `).join('') : '<span style="color:#94a3b8; font-size:11px;">先行候補なし</span>';

      const win5CardHtml = renderWin5CardHtml(race.win5_meta, horses);

      document.getElementById("view-list").innerHTML = `
        <section class="panel">
          <div class="metrics">
            <div class="metric-card"><small>ペース</small><strong>${{pace.pace || '—'}}</strong></div>
            <div class="metric-card"><small>先行争い</small><strong>${{pace.competition_risk || '—'}}</strong></div>
            <div class="metric-card"><small>先行馬</small><strong>${{pace.candidate_count || 0}}頭</strong></div>
          </div>
          <div class="candidate-list">${{candsHtml}}</div>
        </section>

        ${{win5CardHtml}}

        <section class="panel" style="padding:8px;">
          <div class="tbl-wrap">
            <table>
              <thead>
                <tr>
                  <th>順</th>
                  <th>番</th>
                  <th class="left">馬名</th>
                  <th>評価</th>
                  <th>単勝</th>
                  <th>相手・穴</th>
                  <th>地力</th>
                  <th>条件</th>
                  <th>脚</th>
                  <th>適性</th>
                  <th class="left">騎手</th>
                </tr>
              </thead>
              <tbody>
                ${{horses.map((h, i) => {{
                  const rVal = Number(h.rank || i + 1);
                  const apt = h.aptitude_label || aptByNum[horseKey(h.num)] || '';
                  const badge = h.main_badge || h.tag || '—';
                  const baseHtml = formatRankShort(h.base_rank);
                  const condHtml = formatRankShort(h.cond_rank);
                  const pairHtml = pairRecommendationHtml(h, horses, rVal);
                  const listSignals = Array.isArray(h.summary_signals) ? h.summary_signals : (h.one_change_signals || []);
                  const oddsTxt = (h.odds && h.odds !== 'N/A') ? h.odds : '—';
                  return `
                  <tr class="${{rVal === 1 ? 'top-rank' : ''}}">
                    <td class="rank-cell">${{rVal}}</td>
                    <td><span class="num-circle">${{h.num}}</span></td>
                    <td class="left" style="font-weight:700;">${{h.name}}${{formatSignalIcons(listSignals)}}</td>
                    <td><span class="badge ${{getBadgeClass(badge)}}">${{shortBadgeText(badge)}}</span></td>
                    <td style="font-weight:700; color:var(--primary);">${{oddsTxt}}</td>
                    <td>${{pairHtml}}</td>
                    <td>${{baseHtml}}</td>
                    <td>${{condHtml}}</td>
                    <td><span class="style-badge">${{h.running_style || '—'}}</span></td>
                    <td>${{positionBadgeHtml(apt)}}</td>
                    <td class="left" style="color:#475569;">${{h.jockey || '—'}}</td>
                  </tr>
                `;
                }}).join('')}}
              </tbody>
            </table>
          </div>
        </section>
      `;

      document.getElementById("view-detail").innerHTML = `
        <div style="margin-bottom:12px;">
          <select id="horse-sel" style="width:100%; padding:8px;" onchange="renderHorseDetail()">
            ${{horses.map((h, i) => `<option value="${{i}}">${{h.rank}}位: ${{h.num}}番 ${{h.name}}</option>`).join('')}}
          </select>
        </div>
        <div id="horse-detail-content"></div>
      `;
      renderHorseDetail();

      const winSel = document.getElementById("winner-select");
      winSel.innerHTML = horses.map(h => {{
        const b = h.main_badge && h.main_badge !== '—' ? ` [${{h.main_badge}}]` : '';
        return `<option value="${{h.num}}">${{h.num}}番 ${{h.name}} (AI ${{h.rank}}位)${{b}}</option>`;
      }}).join('');
      renderConditionalList();
    }}

    function renderConditionalList() {{
      const race = currentRaces[currentRaceIdx];
      const winnerNumStr = horseKey(document.getElementById("winner-select").value);
      if (!race || !winnerNumStr) return;

      const horses = [...(race.horses || [])].sort((a, b) => Number(a.rank || 999) - Number(b.rank || 999));
      const byNum = {{}};
      horses.forEach(h => {{ byNum[horseKey(h.num)] = h; }});

      const selectedWinner = byNum[winnerNumStr];
      const detail = (selectedWinner && selectedWinner.conditional_partner_details && selectedWinner.conditional_partner_details[winnerNumStr])
        ? selectedWinner.conditional_partner_details[winnerNumStr]
        : null;

      const pairBox = document.getElementById("cond-pair-picks");
      if (detail && detail.solid) {{
        const s = detail.solid;
        const u = detail.upset;
        const sHorse = byNum[horseKey(s.num)] || {{}};
        const uHorse = u ? (byNum[horseKey(u.num)] || {{}}) : {{}};
        const uBorder = (u && u.is_strong_upset) ? "#dc2626" : "#ea580c";
        const uTitle = (u && u.is_strong_upset) ? "🔥 強穴" : "🚀 穴馬";

        pairBox.innerHTML = `
          <div style="display:grid; grid-template-columns:repeat(2, 1fr); gap:6px;">
            <div class="metric-card" style="border-left:4px solid #0284c7; text-align:left; padding:8px 10px; background:#fff;">
              <small style="color:#0369a1; font-weight:bold;">🛡️ 堅実相手</small>
              <div style="font-size:13px; font-weight:800; color:#0f172a; margin-top:2px;">${{s.num}} ${{s.name}}</div>
              <small style="color:#475569;">${{s.ai_rank}}位 / ${{sHorse.odds || '—'}}倍</small>
            </div>
            ${{u ? `
            <div class="metric-card" style="border-left:4px solid ${{uBorder}}; text-align:left; padding:8px 10px; background:#fff;">
              <small style="color:${{uBorder}}; font-weight:bold;">${{uTitle}}</small>
              <div style="font-size:13px; font-weight:800; color:#0f172a; margin-top:2px;">${{u.num}} ${{u.name}}</div>
              <small style="color:#475569;">${{u.ai_rank}}位 / ${{Number(u.lift || 1.0).toFixed(2)}}x / ${{uHorse.odds || '—'}}倍</small>
            </div>` : ''}}
          </div>
        `;
      }} else {{
        pairBox.innerHTML = '<div class="box" style="color:#94a3b8; font-size:12px; padding:8px;">連動データなし</div>';
      }}

      const tbody = document.getElementById("cond-tbody");
      const rankings = (detail && Array.isArray(detail.rankings)) ? [...detail.rankings] : [];
      if (!rankings.length) {{
        tbody.innerHTML = '<tr><td colspan="6" style="color:#94a3b8; padding:12px;">全頭順位データ未生成（次回予測から反映）</td></tr>';
        return;
      }}

      if (condSortMode === "upset") {{
        rankings.sort((a, b) => {{
          const ua = a.upset_rank != null ? a.upset_rank : 999;
          const ub = b.upset_rank != null ? b.upset_rank : 999;
          return ua !== ub ? ua - ub : (a.solid_rank || 999) - (b.solid_rank || 999);
        }});
      }} else {{
        rankings.sort((a, b) => (a.solid_rank || 999) - (b.solid_rank || 999));
      }}

      tbody.innerHTML = rankings.map(r => {{
        const h = byNum[horseKey(r.num)] || {{}};
        const sharePct = (Number(r.share || 0) * 100).toFixed(1) + '%';
        const isTopSolid = r.solid_rank === 1;
        const solidBadge = isTopSolid
          ? `<span class="pair-chip pair-solid">${{sharePct}}</span>`
          : `<b>${{sharePct}}</b>`;

        let upsetCell = '<span style="color:#cbd5e1;">—</span>';
        if (r.upset_rank != null && r.lift != null) {{
          const uCls = r.is_strong_upset ? "pair-upset-strong" : "pair-upset";
          const uIcon = r.is_strong_upset ? "🔥" : "🚀";
          const liftStr = Number(r.lift).toFixed(2) + 'x';
          upsetCell = (r.upset_rank === 1 || r.is_strong_upset)
            ? `<span class="pair-chip ${{uCls}}">${{uIcon}}${{r.upset_rank}}位 ${{liftStr}}</span>`
            : `${{r.upset_rank}}位 <small style="color:#475569;">${{liftStr}}</small>`;
        }}

        const oddsTxt = (h.odds && h.odds !== 'N/A') ? h.odds : '—';
        const aiRankTxt = h.rank ? `<small style="color:#64748b;">(${{h.rank}})</small>` : '';

        return `
          <tr class="${{isTopSolid ? 'top-rank' : ''}}">
            <td class="rank-cell">${{r.solid_rank}}</td>
            <td><span class="num-circle">${{r.num}}</span></td>
            <td class="left"><b>${{h.name || '不明'}}</b> ${{aiRankTxt}}</td>
            <td>${{solidBadge}}</td>
            <td>${{upsetCell}}</td>
            <td style="color:var(--primary); font-weight:700;">${{oddsTxt}}</td>
          </tr>
        `;
      }}).join("");
    }}

    function renderHorseDetail() {{
      const race = currentRaces[currentRaceIdx];
      const sortedHorses = [...(race.horses || [])].sort((a, b) => Number(a.rank || 999) - Number(b.rank || 999));
      const hIdx = document.getElementById("horse-sel").value;
      const h = sortedHorses[hIdx];
      if (!h) return;

      const baseVal = parseFloat(h.base_score || 0);
      const plusVal = parseFloat(h.plus_sum || 0);
      const minusVal = parseFloat(h.minus_sum || 0);
      const condVal = plusVal + minusVal;
      const totalVal = baseVal + condVal;
      const badge = h.main_badge || h.tag || '—';

      const signals = (h.one_change_signals || []).map(s => `
        <span class="signal-detail-badge ${{getSignalCategoryClass(s)}}">${{s}}</span>
      `).join('') || '<span style="color:#94a3b8; font-size:0.85rem;">なし</span>';

      document.getElementById("horse-detail-content").innerHTML = `
        <div class="box">
          <h3 style="color:var(--primary); margin-bottom:8px;">${{h.num}}番 ${{h.name}} <small style="color:#64748b;">(${{h.rank}}位)</small></h3>
          <p><b>🏷️ 評価:</b> <span class="badge ${{getBadgeClass(badge)}}">${{badge}}</span></p>
          <p style="margin-top:4px;"><b>🏇 騎手 / 脚質:</b> ${{h.jockey}} / ${{h.running_style}}</p>
          <p style="margin-top:4px;"><b>💰 単勝オッズ:</b> ${{h.odds}}倍</p>
          <p style="margin-top:8px;"><b>⚡ 特筆シグナル:</b> ${{signals}}</p>
          <hr style="margin:10px 0; border:0; border-top:1px solid #e2e8f0;">
          <b>📊 スコア内訳:</b>
          <div style="background:#f1f5f9; padding:10px; border-radius:6px; font-size:0.85rem; margin-top:6px; line-height:1.6;">
            • 地力評価: ${{h.base_display || formatRank(h.base_rank, baseVal)}}<br>
            • 条件適性: ${{h.cond_display || formatRank(h.cond_rank, condVal)}} (加点: <span style="color:#047857; font-weight:bold;">${{plusVal > 0 ? '+' : ''}}${{plusVal.toFixed(2)}}</span> / 減点: <span style="color:#b91c1c; font-weight:bold;">${{minusVal.toFixed(2)}}</span>)<br>
            <hr style="margin:4px 0; border:0; border-top:1px dashed #cbd5e1;">
            <b>🎯 最終トータルスコア: ${{totalVal > 0 ? '+' : ''}}${{totalVal.toFixed(2)}}</b>
          </div>
          <div style="margin-top:10px;">
            <b>📈 要因分析:</b>
            <div style="background:#f8fafc; padding:10px; border-radius:6px; font-size:0.85rem; color:#334155; margin-top:4px;">
              ${{h.reasons || '特記事項なし'}}
            </div>
          </div>
        </div>
      `;
    }}
  </script>
</body>
</html>
"""

with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
    f.write(html_template)

print("index.html が正常に生成されました！")
