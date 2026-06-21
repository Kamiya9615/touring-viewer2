# -*- coding: utf-8 -*-
import base64, csv, io, json, math, re, threading
import flet as ft

try:
    import anthropic as _ant; HAS_ANT = True
except ImportError:
    HAS_ANT = False

try:
    import openai as _oai; HAS_OAI = True
except ImportError:
    HAS_OAI = False

# ── テーマカラー ───────────────────────────────────────────────────────────────
BG     = "#1C2833"
PANEL  = "#212F3C"
ACCENT = "#E67E22"
BTN2   = "#2C3E50"
FG     = "#ECF0F1"
DARK   = "#17202A"
MUTED  = "#7F8C8D"
COLORS = ["#E74C3C","#E67E22","#F1C40F","#2ECC71","#1ABC9C",
          "#3498DB","#9B59B6","#E91E63","#FF5722","#00BCD4"]

# ── ユーティリティ ──────────────────────────────────────────────────────────────

def haversine(la1, lo1, la2, lo2):
    R = 6371.0
    f1, f2 = math.radians(la1), math.radians(la2)
    a = math.sin(math.radians(la2-la1)/2)**2 \
      + math.cos(f1)*math.cos(f2)*math.sin(math.radians(lo2-lo1)/2)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))

def total_dist(pts):
    return sum(haversine(pts[i-1][1],pts[i-1][2],pts[i][1],pts[i][2])
               for i in range(1, len(pts)))

def extract_ai_points(text):
    for pat in [r'```(?:json)?\s*(\[.*?\])\s*```',
                r'(?:^|\n)(\[(?:\s*\{[^}]+\}[,\s]*)+\])']:
        for m in re.finditer(pat, text, re.DOTALL | re.IGNORECASE):
            try:
                result = []
                for p in json.loads(m.group(1)):
                    if not isinstance(p, dict): continue
                    name = p.get("name") or p.get("地点名") or ""
                    lat  = p.get("lat") or p.get("latitude") or p.get("緯度")
                    lon  = p.get("lon") or p.get("lng") or p.get("longitude") or p.get("経度")
                    if name and lat is not None and lon is not None:
                        result.append([str(name), float(lat), float(lon)])
                if result: return result
            except Exception:
                pass
    return []

def map_html(pts):
    cl = sum(p[1] for p in pts)/len(pts)
    cn = sum(p[2] for p in pts)/len(pts)
    coords = "[" + ",".join(f"[{p[1]},{p[2]}]" for p in pts) + "]"
    markers = ""
    for i, (name, lat, lon) in enumerate(pts):
        c   = COLORS[i % len(COLORS)]
        num = i + 1
        ds  = f"{haversine(pts[i-1][1],pts[i-1][2],lat,lon):.1f} km" if i else "出発地"
        markers += (
            f'L.marker([{lat},{lon}],{{icon:L.divIcon({{className:"",html:'
            f'"<div style=\\"background:{c};color:#fff;border-radius:50%;'
            f'width:28px;height:28px;display:flex;align-items:center;justify-content:center;'
            f'font-weight:bold;font-size:12px;border:2px solid #fff;\\">{num}</div>",'
            f'iconSize:[28,28],iconAnchor:[14,14]}})}})'
            f'.addTo(map).bindPopup("<b>{num}. {name}</b><br>{ds}");\n'
        )
    return f"""<!DOCTYPE html><html><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>*{{margin:0;padding:0}}body{{background:#1C2833}}
#map{{width:100vw;height:100vh}}</style></head><body>
<div id="map"></div><script>
var map=L.map("map").setView([{cl},{cn}],7);
L.tileLayer("https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png",
  {{attribution:"© OpenStreetMap"}}).addTo(map);
var c={coords};
L.polyline(c,{{color:"#E67E22",weight:3,dashArray:"6,4"}}).addTo(map);
{markers}
map.fitBounds(L.polyline(c).getBounds(),{{padding:[20,20]}});
</script></body></html>"""


# ── メイン ────────────────────────────────────────────────────────────────────

def main(page: ft.Page):
    page.title = "ツーリングルートビューアー"
    page.bgcolor = BG
    page.padding = 0
    page.window_width  = 400
    page.window_height = 780

    # ── 状態 ──────────────────────────────────────────
    pts      = []
    sel      = [-1]          # 選択中インデックス（-1=未選択）
    ai_buf   = [[]]          # AIが提案した地点
    api_keys = {"claude": "", "openai": ""}

    # ── ヘッダー ──────────────────────────────────────
    dirty_txt = ft.Text("", size=11, color="#FFE0A0")
    stats_txt = ft.Text("CSVを読み込んでください", size=12, color="#BDC3C7")

    def set_dirty(v):
        dirty_txt.value = "● 未保存" if v else ""
        dirty_txt.update()

    def upd_stats():
        stats_txt.value = (
            f"地点数：{len(pts)}　総距離：{total_dist(pts):.0f} km" if pts
            else "CSVを読み込んでください"
        )
        stats_txt.update()

    # ── ルート一覧 ────────────────────────────────────
    route_col = ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO)

    def render():
        route_col.controls.clear()
        for i, (name, lat, lon) in enumerate(pts):
            ds  = ("" if i == 0
                   else f" +{haversine(pts[i-1][1],pts[i-1][2],lat,lon):.1f}km")
            c   = COLORS[i % len(COLORS)]
            bg  = BTN2 if sel[0] == i else (PANEL if i % 2 == 0 else DARK)
            idx = i
            route_col.controls.append(
                ft.Container(
                    bgcolor=bg, padding=8,
                    border=ft.border.only(bottom=ft.BorderSide(1, BTN2)),
                    on_click=lambda e, ix=idx: select(ix),
                    content=ft.Row([
                        ft.Container(
                            ft.Text(str(i+1), size=12, weight="bold", color="white"),
                            bgcolor=c, border_radius=14,
                            width=26, height=26, alignment=ft.alignment.center,
                        ),
                        ft.Column([
                            ft.Text(name, size=13, weight="bold", color=FG),
                            ft.Text(f"{lat:.5f}, {lon:.5f}{ds}", size=10, color=MUTED),
                        ], spacing=1, expand=True),
                        ft.IconButton(
                            ft.icons.EDIT_OUTLINED, icon_color=ACCENT, icon_size=18,
                            on_click=lambda e, ix=idx: open_edit(ix),
                        ),
                    ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                )
            )
        route_col.update()
        upd_stats()

    def select(idx):
        sel[0] = idx; render()

    # ── CSV読み込み ────────────────────────────────────
    def on_pick(e: ft.FilePickerResultEvent):
        if not e.files: return
        content = open(e.files[0].path, "rb").read()
        loaded  = []
        for enc in ["utf-8-sig", "utf-8", "shift_jis", "cp932"]:
            try:
                reader = csv.DictReader(io.StringIO(content.decode(enc)))
                for row in reader:
                    nm = row.get("Name") or row.get("name") or ""
                    la = row.get("Latitude") or row.get("latitude") or row.get("lat") or ""
                    lo = (row.get("Longitude") or row.get("longitude")
                          or row.get("lon") or row.get("lng") or "")
                    if nm and la and lo:
                        loaded.append([nm.strip(), float(la), float(lo)])
                if loaded: break
            except Exception:
                continue
        if not loaded:
            snack("CSVの読み込みに失敗しました"); return
        pts.clear(); pts.extend(loaded); sel[0] = -1
        set_dirty(False); render()

    def on_save(e: ft.FilePickerResultEvent):
        if not e.path: return
        path = e.path if e.path.endswith(".csv") else e.path + ".csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["Name","Latitude","Longitude"])
            for p in pts: w.writerow(p)
        set_dirty(False); snack(f"保存しました: {path}")

    fp_open = ft.FilePicker(on_result=on_pick)
    fp_save = ft.FilePicker(on_result=on_save)
    page.overlay.extend([fp_open, fp_save])

    def snack(msg):
        page.snack_bar = ft.SnackBar(ft.Text(msg)); page.snack_bar.open = True; page.update()

    # ── 行操作 ────────────────────────────────────────
    def add_row(e):
        pos = sel[0]+1 if sel[0] >= 0 else len(pts)
        pts.insert(pos, ["新しい地点", 0.0, 0.0])
        sel[0] = pos; set_dirty(True); render(); open_edit(pos)

    def del_row(e):
        if sel[0] < 0: snack("行を選択してください"); return
        if len(pts) <= 1: snack("地点が1件のため削除できません"); return
        nm = pts[sel[0]][0]
        def do(e2):
            if e2.control.text == "削除":
                pts.pop(sel[0]); sel[0] = min(sel[0], len(pts)-1)
                set_dirty(True); render()
            dlg.open = False; page.update()
        dlg = ft.AlertDialog(
            bgcolor=PANEL,
            title=ft.Text("確認", color=ACCENT),
            content=ft.Text(f"「{nm}」を削除しますか？", color=FG),
            actions=[ft.TextButton("キャンセル", on_click=do),
                     ft.TextButton("削除", on_click=do)],
        )
        page.overlay.append(dlg); dlg.open = True; page.update()

    def mv_up(e):
        i = sel[0]
        if i <= 0: return
        pts[i], pts[i-1] = pts[i-1], pts[i]; sel[0] = i-1; set_dirty(True); render()

    def mv_dn(e):
        i = sel[0]
        if i < 0 or i >= len(pts)-1: return
        pts[i], pts[i+1] = pts[i+1], pts[i]; sel[0] = i+1; set_dirty(True); render()

    # ── 地点編集ダイアログ ─────────────────────────────
    ef_name = ft.TextField(label="地点名", bgcolor=BTN2, color=FG,
                            label_style=ft.TextStyle(color=MUTED))
    ef_lat  = ft.TextField(label="緯度", bgcolor=BTN2, color=FG,
                            label_style=ft.TextStyle(color=MUTED),
                            keyboard_type=ft.KeyboardType.NUMBER)
    ef_lon  = ft.TextField(label="経度", bgcolor=BTN2, color=FG,
                            label_style=ft.TextStyle(color=MUTED),
                            keyboard_type=ft.KeyboardType.NUMBER)
    e_idx   = [-1]

    def open_edit(idx):
        e_idx[0] = idx
        ef_name.value = pts[idx][0]
        ef_lat.value  = str(pts[idx][1])
        ef_lon.value  = str(pts[idx][2])
        edit_dlg.open = True; page.update()

    def save_edit(e):
        idx = e_idx[0]
        nm  = ef_name.value.strip()
        try:
            la, lo = float(ef_lat.value), float(ef_lon.value)
        except ValueError:
            snack("緯度・経度は数値で入力してください"); return
        if not nm: snack("地点名を入力してください"); return
        pts[idx] = [nm, la, lo]
        edit_dlg.open = False; set_dirty(True); render()

    edit_dlg = ft.AlertDialog(
        bgcolor=PANEL,
        title=ft.Text("地点を編集", color=ACCENT),
        content=ft.Column([ef_name, ef_lat, ef_lon], spacing=10, width=300),
        actions=[
            ft.TextButton("キャンセル",
                          on_click=lambda e: (setattr(edit_dlg,"open",False), page.update())),
            ft.ElevatedButton("保存", bgcolor=ACCENT, color="white", on_click=save_edit),
        ],
    )
    page.overlay.append(edit_dlg)

    # ── 地図 ──────────────────────────────────────────
    map_wv = ft.WebView("about:blank", expand=True)
    map_layer = ft.Container(
        visible=False, expand=True, bgcolor=BG,
        content=ft.Column([
            ft.Container(
                bgcolor=ACCENT, padding=10,
                content=ft.Row([
                    ft.Text("🗺 ルートマップ", color="white", weight="bold", size=15, expand=True),
                    ft.IconButton(ft.icons.CLOSE, icon_color="white",
                                  on_click=lambda e: toggle_map(False)),
                ]),
            ),
            map_wv,
        ], spacing=0, expand=True),
    )

    def toggle_map(show):
        if show:
            if not pts: snack("CSVを読み込んでください"); return
            html = map_html(pts)
            b64  = base64.b64encode(html.encode()).decode()
            map_wv.src = f"data:text/html;base64,{b64}"
        map_layer.visible = show
        main_scroll.visible = not show
        page.update()

    # ── AI ────────────────────────────────────────────
    prov_grp   = ft.RadioGroup(
        value="claude",
        content=ft.Row([
            ft.Radio(value="claude", label="Claude", label_style=ft.TextStyle(color=FG)),
            ft.Radio(value="openai", label="OpenAI GPT", label_style=ft.TextStyle(color=FG)),
        ]),
    )
    ai_qfield  = ft.TextField(
        hint_text="例：おすすめ観光スポットは？",
        bgcolor=BTN2, color=FG, hint_style=ft.TextStyle(color=MUTED),
        expand=True,
    )
    ai_resp    = ft.Text("", size=12, color=FG, selectable=True)
    ai_status  = ft.Text("例：ガソリンスタンドはどのあたりにある？", size=11, color=MUTED)
    ai_add_btn = ft.ElevatedButton("📍 提案地点を追加", bgcolor=ACCENT, color="white",
                                    visible=False, on_click=lambda e: add_ai_pts())
    ai_prog    = ft.ProgressRing(width=18, height=18, color=ACCENT, visible=False,
                                  stroke_width=2)

    def clear_ai(e):
        ai_resp.value = ""
        ai_qfield.value = ""
        ai_status.value = "例：ガソリンスタンドはどのあたりにある？"
        ai_add_btn.visible = False
        ai_buf[0] = []
        page.update()

    ai_clear_btn = ft.ElevatedButton(
        "🗑 クリア", on_click=clear_ai,
        bgcolor=BTN2, color=MUTED,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=4)),
    )

    # APIキーダイアログ
    key_field = ft.TextField(
        password=True, can_reveal_password=True,
        bgcolor=BTN2, color=FG, label="APIキー", width=300,
    )
    key_dlg = ft.AlertDialog(
        bgcolor=PANEL,
        title=ft.Text("", color=ACCENT),
        content=key_field,
        actions=[
            ft.TextButton("キャンセル",
                          on_click=lambda e: (setattr(key_dlg,"open",False), page.update())),
            ft.ElevatedButton("保存", bgcolor=ACCENT, color="white",
                              on_click=lambda e: save_key()),
        ],
    )
    page.overlay.append(key_dlg)

    def open_key(e):
        p = prov_grp.value
        key_dlg.title.value = ("Anthropic API キー設定" if p == "claude"
                                else "OpenAI API キー設定")
        key_field.value = api_keys[p]
        key_dlg.open = True; page.update()

    def save_key():
        api_keys[prov_grp.value] = key_field.value.strip()
        key_dlg.open = False; page.update()

    def build_context():
        if not pts: return "ルートはまだ読み込まれていません。"
        d = total_dist(pts)
        lines = [f"{i+1}. {p[0]}（緯度:{p[1]:.4f}, 経度:{p[2]:.4f}）"
                 for i, p in enumerate(pts)]
        return f"現在のルート（{len(pts)}地点, 総距離約{d:.0f}km）:\n" + "\n".join(lines)

    def send_ai(e):
        query = ai_qfield.value.strip()
        if not query: return
        p   = prov_grp.value
        key = api_keys[p]
        if not key: open_key(None); return

        ai_resp.value = "回答を生成しています..."
        ai_status.value = "⏳ AIに問い合わせ中..."
        ai_add_btn.visible = False
        ai_prog.visible = True
        ai_buf[0] = []
        page.update()

        system = (
            "あなたは北海道ツーリングのエキスパートアシスタントです。"
            "ユーザーのバイクルートについての質問に日本語で答えてください。\n\n"
            "立ち寄り地点を提案する場合は、必ず回答の最後に提案する地点をすべてまとめて"
            '以下の形式のJSONブロックで出力してください：\n```json\n'
            '[{"name":"地点名","lat":緯度,"lon":経度},...]\n```\n'
            "緯度・経度は日本国内の実際の座標を小数で記入してください。"
        )
        user_msg = build_context() + "\n\n質問: " + query

        def run():
            try:
                if p == "claude":
                    if not HAS_ANT: raise Exception("anthropic パッケージが見つかりません")
                    client = _ant.Anthropic(api_key=key)
                    with client.messages.stream(
                        model="claude-opus-4-8", max_tokens=2048,
                        system=system, messages=[{"role":"user","content":user_msg}]
                    ) as st:
                        final = st.get_final_message()
                    text = next((b.text for b in final.content if b.type=="text"), "")
                else:
                    if not HAS_OAI: raise Exception("openai パッケージが見つかりません")
                    client = _oai.OpenAI(api_key=key)
                    stream = client.chat.completions.create(
                        model="gpt-4o", max_tokens=2048,
                        messages=[{"role":"system","content":system},
                                  {"role":"user","content":user_msg}],
                        stream=True,
                    )
                    text = "".join(
                        (ch.choices[0].delta.content or "") for ch in stream)

                found = extract_ai_points(text)
                ai_buf[0] = found
                ai_resp.value = text
                ai_prog.visible = False
                if found:
                    ai_add_btn.text = f"📍 提案地点を追加（{len(found)}件）"
                    ai_add_btn.visible = True
                    ai_status.value = f"完了 — {len(found)}件の地点が提案されています"
                else:
                    ai_status.value = "完了"
            except Exception as ex:
                ai_resp.value = f"エラーが発生しました:\n{ex}"
                ai_prog.visible = False
                ai_status.value = "エラー — APIキーを確認してください"
            page.update()

        threading.Thread(target=run, daemon=True).start()

    def add_ai_pts():
        for p in ai_buf[0]: pts.append(p)
        cnt = len(ai_buf[0]); ai_buf[0] = []
        ai_add_btn.visible = False
        ai_status.value = f"{cnt}件の地点をルートに追加しました"
        set_dirty(True); render()

    # ── レイアウト ────────────────────────────────────

    def btn(text, on_click, primary=False):
        return ft.ElevatedButton(
            text, on_click=on_click,
            bgcolor=ACCENT if primary else BTN2,
            color="white" if primary else FG,
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=4)),
        )

    main_scroll = ft.Column(
        spacing=0, scroll=ft.ScrollMode.AUTO, expand=True,
        controls=[
            # ── ファイル
            ft.Container(
                bgcolor=PANEL, padding=12,
                margin=ft.margin.only(top=8, left=8, right=8, bottom=4),
                border_radius=6,
                content=ft.Column([
                    ft.Text("📂 ファイル", size=13, weight="bold", color=ACCENT),
                    ft.Row([
                        btn("📂 CSV読み込み", on_click=lambda e: fp_open.pick_files(
                            allowed_extensions=["csv"], dialog_title="CSVを選択"), primary=True),
                        btn("💾 CSV保存", on_click=lambda e: fp_save.save_file(
                            dialog_title="保存先を選択", file_name="ツーリングルート.csv")),
                        btn("🗺 地図", on_click=lambda e: toggle_map(True), primary=True),
                    ], wrap=True, spacing=8),
                ], spacing=8),
            ),
            # ── ルート地点
            ft.Container(
                bgcolor=PANEL, padding=12,
                margin=ft.margin.symmetric(horizontal=8, vertical=4),
                border_radius=6,
                content=ft.Column([
                    ft.Text("📍 ルート地点", size=13, weight="bold", color=ACCENT),
                    ft.Row([
                        btn("➕ 追加", add_row),
                        btn("➖ 削除", del_row),
                        btn("⬆ 上へ", mv_up),
                        btn("⬇ 下へ", mv_dn),
                    ], spacing=6, wrap=True),
                    ft.Container(content=route_col, height=260,
                                 clip_behavior=ft.ClipBehavior.HARD_EDGE,
                                 border_radius=4),
                ], spacing=8),
            ),
            # ── AI
            ft.Container(
                bgcolor=PANEL, padding=12,
                margin=ft.margin.only(left=8, right=8, top=4, bottom=12),
                border_radius=6,
                content=ft.Column([
                    ft.Text("🤖 AI に質問する", size=13, weight="bold", color=ACCENT),
                    ft.Row([
                        prov_grp,
                        btn("🔑 APIキー", open_key),
                    ], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    ft.Row([ai_qfield,
                            btn("送信", send_ai, primary=True),
                            ai_clear_btn], spacing=8),
                    ft.Container(content=ai_resp, bgcolor=DARK,
                                 padding=10, border_radius=4, min_height=60),
                    ft.Row([ai_prog, ai_status], spacing=8,
                           vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ai_add_btn,
                ], spacing=8),
            ),
        ],
    )

    page.add(
        # ヘッダー
        ft.Container(
            bgcolor=ACCENT, padding=ft.padding.symmetric(horizontal=14, vertical=10),
            content=ft.Row([
                ft.Text("🏍 ツーリングルートビューアー",
                        size=15, weight="bold", color="white", expand=True),
                dirty_txt,
            ]),
        ),
        ft.Container(
            bgcolor=DARK, padding=ft.padding.symmetric(horizontal=12, vertical=4),
            content=stats_txt,
        ),
        ft.Stack([main_scroll, map_layer], expand=True),
    )


ft.app(main)
