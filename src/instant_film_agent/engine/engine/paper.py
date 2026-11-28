"""
印画紙物理テクスチャ・ポリマーコート微細エンボス・紙目合成。
"""
import math
import random
from typing import Any, Dict, Tuple
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

try:
    from ..instant_config import PAPER_TONES
except (ImportError, ValueError):
    from instant_config import PAPER_TONES


def _norm_std(arr: np.ndarray) -> np.ndarray:
    """配列を平均0・標準偏差1.0に正規化するヘルパー"""
    mean = float(np.mean(arr))
    std = float(np.std(arr))
    if std < 1e-6:
        return arr - mean
    return (arr - mean) / std


def _generate_smooth_field(
    h: int,
    w: int,
    rng: np.random.RandomState,
    grid_div: int,
) -> np.ndarray:
    """大域的な滑らかフィールド生成（ブロッチ感のない超低周波グラデーション用）"""
    gh = max(2, int(round(h / grid_div)))
    gw = max(2, int(round(w / grid_div)))
    grid = rng.normal(0.0, 1.0, (gh, gw)).astype(np.float32)
    grid_u8 = np.clip((grid / 5.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    pil_g = Image.fromarray(grid_u8, mode="L").resize((w, h), Image.Resampling.BICUBIC)
    return _norm_std(np.array(pil_g, dtype=np.float32))


def _generate_noise_layer(
    h: int,
    w: int,
    gh: int,
    gw: int,
    rng: np.random.RandomState,
    resample: Image.Resampling,
) -> np.ndarray:
    """指定解像度のガウシアンノイズを (w, h) へリサンプルする共通ヘルパー。"""
    n = rng.normal(0.0, 1.0, (gh, gw)).astype(np.float32)
    p = Image.fromarray(np.clip((n / 5.5 + 0.5) * 255.0, 0, 255).astype(np.uint8), mode="L")
    return np.array(p.resize((w, h), resample), dtype=np.float32)


def _generate_coated_micro_emboss(
    h: int,
    w: int,
    rng: np.random.RandomState,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    ポラロイド/チェキの「ポリマーコート紙・シルク/リネン微細エンボス」を生成する。
    緻密なマット／シルク調エンボス凹凸を法線勾配（Bump Mapping）で計算（高速化版）。
    """
    a1 = _generate_noise_layer(h, w, max(16, int(h * 0.72)), max(16, int(w * 0.72)), rng, Image.Resampling.BILINEAR)
    a2 = _generate_noise_layer(h, w, max(12, int(h * 0.42)), max(12, int(w * 0.42)), rng, Image.Resampling.BICUBIC)
    ax = _generate_noise_layer(h, w, max(16, int(h * 0.80)), max(16, int(w * 0.25)), rng, Image.Resampling.BILINEAR)
    ay = _generate_noise_layer(h, w, max(16, int(h * 0.25)), max(16, int(w * 0.80)), rng, Image.Resampling.BILINEAR)
    am = _generate_noise_layer(h, w, max(8, int(h / 7.0)), max(8, int(w / 7.0)), rng, Image.Resampling.BICUBIC)

    combined = a1 * 0.45
    combined += a2 * 0.25
    combined += (ax + ay) * 0.15
    combined += am * 0.15
    emboss_height = _norm_std(combined)

    light_angle = math.radians(-132.0 + rng.uniform(-12.0, 12.0))
    lx, ly = math.cos(light_angle), math.sin(light_angle)

    # 高速中央差分（フルサイズ np.gradient 2枚の中間メモリ確保を排除）
    diff_x = np.empty_like(emboss_height)
    diff_x[:, 1:-1] = (emboss_height[:, 2:] - emboss_height[:, :-2]) * 0.5
    diff_x[:, 0] = emboss_height[:, 1] - emboss_height[:, 0]
    diff_x[:, -1] = emboss_height[:, -1] - emboss_height[:, -2]

    diff_y = np.empty_like(emboss_height)
    diff_y[1:-1, :] = (emboss_height[2:, :] - emboss_height[:-2, :]) * 0.5
    diff_y[0, :] = emboss_height[1, :] - emboss_height[0, :]
    diff_y[-1, :] = emboss_height[-1, :] - emboss_height[-2, :]

    emboss_relief = _norm_std(diff_x * lx + diff_y * ly)
    return emboss_relief, emboss_height


def _compute_card_3d_geometry(
    canvas_h: int,
    canvas_w: int,
    win_box: Tuple[int, int, int, int],
    x_px: np.ndarray,
    y_px: np.ndarray,
    rng: np.random.RandomState,
) -> Dict[str, Any]:
    """工業的立体構造（薬液ポッド・外枠プレス・ヒートシール・内窓ベベル）を計算。"""
    win_x0, win_y0, win_x1, win_y1 = win_box
    win_w = win_x1 - win_x0
    m_side = win_x0
    m_bottom = canvas_h - win_y1

    chin_y = np.clip((y_px - win_y1) / max(1.0, float(m_bottom)), 0.0, 1.0)
    in_chin = (y_px >= win_y1).astype(np.float32)

    pod_dome_y = np.sin(chin_y * math.pi) ** 1.15
    pod_slope_light = np.cos(chin_y * math.pi) * (np.sin(chin_y * math.pi) ** 0.45) * in_chin

    trap_top_crease = -np.exp(-((chin_y - 0.042) / 0.022) ** 2) * in_chin
    trap_top_ridge = 0.60 * np.exp(-((chin_y - 0.080) / 0.030) ** 2) * in_chin

    seam_jitter_l = rng.uniform(-1.5, 1.5)
    seam_jitter_r = rng.uniform(-1.5, 1.5)
    seam_w = max(2.0, m_side * 0.10)
    crease_l = -np.exp(-((x_px - (win_x0 + seam_jitter_l)) / seam_w) ** 2) + 0.55 * np.exp(
        -((x_px - (win_x0 + seam_jitter_l + seam_w * 0.85)) / seam_w) ** 2
    )
    crease_r = -np.exp(-((x_px - (win_x1 + seam_jitter_r)) / seam_w) ** 2) - 0.55 * np.exp(
        -((x_px - (win_x1 + seam_jitter_r + seam_w * 0.85)) / seam_w) ** 2
    )

    pod_center_norm = (x_px - win_x0) / max(1.0, float(win_w))
    pod_dome_x = np.clip(np.sin(np.clip(pod_center_norm, 0.0, 1.0) * math.pi), 0.0, 1.0) ** 0.6
    pod_bias = 1.0 + rng.uniform(-0.15, 0.15) * (pod_center_norm - 0.5)

    chin_3d_shading = in_chin * (
        0.024 * pod_slope_light * pod_dome_x * pod_bias
        + 0.015 * (pod_dome_y * pod_dome_x - 0.35)
        + 0.022 * (trap_top_crease + trap_top_ridge) * pod_dome_x
        + 0.016 * (crease_l + crease_r) * (pod_dome_y ** 0.6)
    )

    dist_left = x_px
    dist_right = (canvas_w - 1) - x_px
    dist_top = y_px
    dist_bot = (canvas_h - 1) - y_px
    dist_outer = np.minimum(np.minimum(dist_left, dist_right), np.minimum(dist_top, dist_bot))

    d_max = int(dist_outer.max()) + 1
    d_outer_1d = np.arange(d_max, dtype=np.float32)
    outer_idx = dist_outer.astype(np.int32)

    outer_bevel_lut = -0.040 * np.exp(-d_outer_1d / max(1.8, m_side * 0.06))
    seal_pos = max(4.0, m_side * 0.20)
    seal_w = max(1.2, m_side * 0.035)
    heat_seal_lut = -0.014 * np.exp(-((d_outer_1d - seal_pos) / seal_w) ** 2) + 0.010 * np.exp(
        -((d_outer_1d - (seal_pos + seal_w * 1.1)) / seal_w) ** 2
    )

    outer_bevel = outer_bevel_lut[outer_idx]
    heat_seal_line = heat_seal_lut[outer_idx]

    dx_win = np.maximum(0.0, np.maximum(win_x0 - x_px, x_px - (win_x1 - 1)))
    dy_win = np.maximum(0.0, np.maximum(win_y0 - y_px, y_px - (win_y1 - 1)))
    bevel_w = max(2.2, m_side * 0.10)
    d_win_max = int(max(canvas_w, canvas_h))
    d_win_grid = np.arange(d_win_max + 1, dtype=np.float32)
    win_bevel_lut = (
        -0.020 * np.exp(-d_win_grid / bevel_w)
        + 0.014 * np.exp(-((d_win_grid - bevel_w * 1.25) / (bevel_w * 0.75)) ** 2)
    ).astype(np.float32)
    dist_from_win_idx = np.sqrt(dx_win * dx_win + dy_win * dy_win).astype(np.int32)
    win_bevel_shade = win_bevel_lut[dist_from_win_idx]

    return {
        "in_chin": in_chin,
        "pod_dome_y": pod_dome_y,
        "pod_dome_x": pod_dome_x,
        "chin_3d_shading": chin_3d_shading,
        "dist_left": dist_left,
        "dist_right": dist_right,
        "dist_top": dist_top,
        "dist_bot": dist_bot,
        "d_outer_1d": d_outer_1d,
        "outer_idx": outer_idx,
        "outer_bevel": outer_bevel,
        "heat_seal_line": heat_seal_line,
        "win_bevel_shade": win_bevel_shade,
    }


def _compute_macro_curl(xx: np.ndarray, yy: np.ndarray, rng: np.random.RandomState) -> np.ndarray:
    """紙の反り（うねり・波打ち）を加法定理による1D分離で高速算出。"""
    angle1 = rng.uniform(0, math.pi * 2)
    angle2 = angle1 + rng.uniform(1.0, 2.1)
    phase1 = rng.uniform(0, math.pi * 2)
    phase2 = rng.uniform(0, math.pi * 2)
    freq1 = rng.uniform(1.0, 1.6) * math.pi
    freq2 = rng.uniform(1.6, 2.4) * math.pi

    u1 = xx * (freq1 * math.cos(angle1))
    v1 = yy * (freq1 * math.sin(angle1)) + phase1
    wave1 = np.sin(u1) * np.cos(v1) + np.cos(u1) * np.sin(v1)

    u2 = xx * (freq2 * math.cos(angle2))
    v2 = yy * (freq2 * math.sin(angle2)) + phase2
    wave2 = np.cos(u2) * np.cos(v2) - np.sin(u2) * np.sin(v2)

    return _norm_std((wave1 * 0.70 + wave2 * 0.30).astype(np.float32))


def _apply_paper_fibers_and_dust(
    canvas_np: np.ndarray,
    win_box: Tuple[int, int, int, int],
    struct_curve: float,
    aging_curve: float,
    tone_grain_mul: float,
    is_dark: bool,
    py_rng: random.Random,
) -> np.ndarray:
    """エイジング時の微細繊維とスキャナーダストを合成。"""
    if aging_curve <= 0.02:
        return canvas_np

    canvas_h, canvas_w, _ = canvas_np.shape
    win_x0, win_y0, win_x1, win_y1 = win_box

    detail_layer = Image.new("L", (canvas_w, canvas_h), 0)
    draw_det = ImageDraw.Draw(detail_layer)

    num_fibers = int(round((canvas_w * canvas_h) / 36000.0 * (struct_curve * 0.4 + aging_curve * 0.6) * tone_grain_mul))
    for _ in range(num_fibers):
        fx = py_rng.uniform(0, canvas_w - 1)
        fy = py_rng.uniform(0, canvas_h - 1)
        if win_x0 <= fx <= win_x1 and win_y0 <= fy <= win_y1:
            continue
        f_len = py_rng.uniform(2.5, 5.5)
        f_ang = py_rng.uniform(0, math.pi * 2)
        xm = fx + math.cos(f_ang) * (f_len * 0.5) + py_rng.uniform(-0.5, 0.5)
        ym = fy + math.sin(f_ang) * (f_len * 0.5) + py_rng.uniform(-0.5, 0.5)
        fx2 = fx + math.cos(f_ang) * f_len
        fy2 = fy + math.sin(f_ang) * f_len

        alpha = int(py_rng.uniform(10, 24) * min(1.2, aging_curve * 1.5))
        draw_det.line([(fx, fy), (xm, ym), (fx2, fy2)], fill=alpha, width=1)

    num_specks = int(round((canvas_w * canvas_h) / 30000.0 * (0.05 * struct_curve + aging_curve)))
    for _ in range(num_specks):
        sx = py_rng.randint(0, canvas_w - 1)
        sy = py_rng.randint(0, canvas_h - 1)
        if win_x0 <= sx <= win_x1 and win_y0 <= sy <= win_y1:
            continue
        alpha = int(py_rng.uniform(8, 20) * min(1.2, 0.2 * struct_curve + aging_curve))
        draw_det.point((sx, sy), fill=alpha)

    detail_layer = detail_layer.filter(ImageFilter.GaussianBlur(radius=0.35))
    det_a = np.array(detail_layer, dtype=np.float32)[:, :, None] * (1.0 / 255.0)
    dust_rgb = np.array(
        [125 / 255.0, 105 / 255.0, 80 / 255.0] if not is_dark else [200 / 255.0, 195 / 255.0, 190 / 255.0],
        dtype=np.float32,
    )
    return canvas_np * (1.0 - det_a) + dust_rgb * det_a


def _apply_diecut_window_rim(
    canvas_np: np.ndarray,
    win_box: Tuple[int, int, int, int],
    amp: float,
    is_dark: bool,
) -> None:
    """内窓のダイカット断面ハイライト・シェーディングをインプレース適用。"""
    canvas_h, canvas_w, _ = canvas_np.shape
    win_x0, win_y0, win_x1, win_y1 = win_box
    win_w = win_x1 - win_x0
    win_h = win_y1 - win_y0

    rim_px = max(2, int(round(min(win_w, win_h) * 0.0045)))
    if not is_dark:
        for r in range(1, rim_px + 1):
            w_f = ((rim_px + 1 - r) / rim_px) * 0.035 * amp
            if win_y0 - r >= 0:
                canvas_np[win_y0 - r, win_x0:win_x1, :] -= w_f
            if win_x0 - r >= 0:
                canvas_np[win_y0:win_y1, win_x0 - r, :] -= w_f * 0.85
        for r in range(rim_px):
            w_f = ((rim_px - r) / rim_px) * 0.045 * amp
            if win_y1 + r < canvas_h:
                canvas_np[win_y1 + r, win_x0:win_x1, :] += w_f
            if win_x1 + r < canvas_w:
                canvas_np[win_y0:win_y1, win_x1 + r, :] += w_f * 0.85
    else:
        for r in range(rim_px):
            w_f = ((rim_px - r) / rim_px) * 0.065 * amp
            if win_y1 + r < canvas_h:
                canvas_np[win_y1 + r, win_x0:win_x1, :] += w_f
            if win_x1 + r < canvas_w:
                canvas_np[win_y0:win_y1, win_x1 + r, :] += w_f * 0.85


def _generate_scanned_instant_paper(
    canvas_h: int,
    canvas_w: int,
    win_box: Tuple[int, int, int, int],
    paper_tone: Dict[str, Any],
    texture_strength: float,  # 0.0 〜 1.0 (スライダー連動)
    seed: int = 0,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    印画紙キャンバス (canvas_h, canvas_w, 3) と 微細エンボス高さマップ を生成。
    マテリアル質感（滑らかな工業カード感）と エイジング劣化（黄ばみ・カビ・繊維）を二重分離した設計。
    """
    rng = np.random.RandomState((seed * 747796405 + 2891336453) & 0xFFFFFFFF)
    py_rng = random.Random((seed + 98765) & 0xFFFFFFFF)

    m_side = win_box[0]
    raw_base_rgb = np.array(paper_tone["rgb"], dtype=np.float32) / 255.0
    is_dark = bool(paper_tone.get("dark", False))
    tone_grain_mul = float(paper_tone.get("grain", 2.0)) / 2.0

    eff_s = float(np.clip(texture_strength, 0.0, 1.0))
    if eff_s <= 0.001:
        flat = np.zeros((canvas_h, canvas_w, 3), dtype=np.float32)
        flat[:, :] = raw_base_rgb
        return flat, np.zeros((canvas_h, canvas_w), dtype=np.float32)

    struct_curve = eff_s ** 0.70
    aging_curve = 0.0 if eff_s <= 0.08 else ((eff_s - 0.08) / 0.92) ** 1.35

    if not is_dark:
        base_rgb = raw_base_rgb - (0.006 * struct_curve + 0.045 * aging_curve)
    else:
        base_rgb = raw_base_rgb + (0.015 * eff_s)

    y_px = np.arange(canvas_h, dtype=np.float32)[:, None]
    x_px = np.arange(canvas_w, dtype=np.float32)[None, :]
    yy = y_px / max(1.0, float(canvas_h - 1))
    xx = x_px / max(1.0, float(canvas_w - 1))

    # 1. 工業的立体構造
    geo = _compute_card_3d_geometry(canvas_h, canvas_w, win_box, x_px, y_px, rng)

    # 2. 紙の反り（うねり・波打ち）
    macro_curl = _compute_macro_curl(xx, yy, rng)

    # 3. 滑らかなポリマーコート微細シボ ＆ サテン反射
    emboss_relief, emboss_height = _generate_coated_micro_emboss(canvas_h, canvas_w, rng)
    smooth_density = _generate_smooth_field(canvas_h, canvas_w, rng, grid_div=4)

    sheen_field = _norm_std(0.50 * macro_curl + 0.50 * (geo["chin_3d_shading"] * 50.0))
    sheen_highlight = np.clip(sheen_field - 0.05, 0.0, 2.0) ** 1.6

    # 4. 合成
    canvas_np = np.zeros((canvas_h, canvas_w, 3), dtype=np.float32)
    canvas_np[:, :] = base_rgb

    amp = 0.20 + 0.80 * struct_curve
    grain_amp = amp * (0.80 + 0.20 * tone_grain_mul)

    if not is_dark:
        total_struct = geo["chin_3d_shading"] + geo["outer_bevel"] + geo["heat_seal_line"] + geo["win_bevel_shade"]
        curl_scale = 0.005 * struct_curve + 0.030 * aging_curve

        luma_mod = total_struct * (1.00 * amp)
        if curl_scale > 0.0:
            luma_mod += macro_curl * curl_scale
        if struct_curve > 0.0:
            luma_mod += smooth_density * (0.008 * struct_curve)
        luma_mod += emboss_relief * (0.022 * grain_amp)
        canvas_np += luma_mod[:, :, None]

        sheen_rgb = np.array([1.0, 0.99, 0.97], dtype=np.float32)
        sheen_mod = max(0.3, 1.0 - 0.3 * aging_curve)
        canvas_np += sheen_highlight[:, :, None] * sheen_rgb * (0.020 * amp * sheen_mod)

        if aging_curve > 0.001:
            edge_prox_lut = np.exp(-geo["d_outer_1d"] / max(14.0, m_side * 0.85))
            edge_prox = edge_prox_lut[geo["outer_idx"]]
            corner_prox = (
                np.exp(-geo["dist_left"] / (canvas_w * 0.28)) + np.exp(-geo["dist_right"] / (canvas_w * 0.28))
            ) * (
                np.exp(-geo["dist_top"] / (canvas_h * 0.28)) + np.exp(-geo["dist_bot"] / (canvas_h * 0.28))
            )
            aging_asym = np.clip(0.60 + 0.55 * _generate_smooth_field(canvas_h, canvas_w, rng, grid_div=3), 0.15, 1.8)
            oxidation_mask = np.clip((edge_prox * 0.60 + corner_prox * 0.55) * aging_asym, 0.0, 2.0)

            aging_tint = np.array([-0.040, -0.095, -0.210], dtype=np.float32)
            is_pure_white = paper_tone["rgb"] == PAPER_TONES["Pure White"]["rgb"]
            aging_scale = (0.50 if is_pure_white else 0.90 * tone_grain_mul) * (1.20 * aging_curve)
            canvas_np += oxidation_mask[:, :, None] * aging_tint * aging_scale

            pod_stain_tint = np.array([-0.025, -0.060, -0.125], dtype=np.float32)
            pod_bleed_asym = 0.7 + 0.3 * np.sin(x_px / 40.0 + seed)
            canvas_np += (
                geo["in_chin"] * (geo["pod_dome_y"] ** 1.3) * geo["pod_dome_x"] * pod_bleed_asym
            )[:, :, None] * pod_stain_tint * (1.20 * aging_curve * tone_grain_mul)

        if aging_curve > 0.15:
            foxing_noise = np.clip(_generate_smooth_field(canvas_h, canvas_w, rng, grid_div=6) - 0.25, 0.0, 2.0)
            foxing_tint = np.array([-0.020, -0.040, -0.080], dtype=np.float32)
            canvas_np += foxing_noise[:, :, None] * foxing_tint * (aging_curve * 1.10 * tone_grain_mul)

    else:
        total_struct = geo["chin_3d_shading"] + geo["outer_bevel"] * 0.6 + geo["heat_seal_line"] + geo["win_bevel_shade"]
        luma_mod = total_struct * (1.00 * amp)
        luma_mod += macro_curl * (0.008 * struct_curve + 0.020 * aging_curve)
        luma_mod += emboss_relief * (0.022 * grain_amp)
        luma_mod += sheen_highlight * (0.025 * amp)
        canvas_np += luma_mod[:, :, None]
        if aging_curve > 0.001:
            edge_wear_lut = np.exp(-geo["d_outer_1d"] / max(4.0, m_side * 0.25))
            edge_wear = edge_wear_lut[geo["outer_idx"]]
            corner_wear = (np.exp(-geo["dist_left"] / 20.0) + np.exp(-geo["dist_right"] / 20.0)) * (
                np.exp(-geo["dist_top"] / 20.0) + np.exp(-geo["dist_bot"] / 20.0)
            )
            canvas_np += (edge_wear * 0.6 + corner_wear * 0.8)[:, :, None] * (0.100 * aging_curve)

    # 5. 微細繊維・チリ
    canvas_np = np.clip(canvas_np, 0.0, 1.0)
    canvas_np = _apply_paper_fibers_and_dust(
        canvas_np, win_box, struct_curve, aging_curve, tone_grain_mul, is_dark, py_rng
    )

    # 6. 内窓ダイカット断面
    _apply_diecut_window_rim(canvas_np, win_box, amp, is_dark)

    return np.clip(canvas_np, 0.0, 1.0), emboss_height


def _composite_text_with_paper_grain(
    pil_canvas: Image.Image,
    text_layer: Image.Image,
    pos: Tuple[int, int],
    emboss_height: np.ndarray,
    texture_strength: float,
) -> None:
    """
    手書き文字レイヤーを紙面に合成する際、印画紙の微細シボに応じてインクの乗りを変調する。
    """
    tx, ty = pos
    tw, th = text_layer.size
    ch, cw = emboss_height.shape

    x0 = max(0, tx)
    y0 = max(0, ty)
    x1 = min(cw, tx + tw)
    y1 = min(ch, ty + th)
    if x1 <= x0 or y1 <= y0:
        return

    sub_text = text_layer.crop((x0 - tx, y0 - ty, x1 - tx, y1 - ty))
    t_arr = np.array(sub_text, dtype=np.float32) / 255.0
    sub_h = emboss_height[y0:y1, x0:x1]

    aging_fade = max(0.68, 1.0 - 0.25 * (texture_strength ** 1.5))
    grain_mod = np.clip(1.0 + sub_h * (0.16 * texture_strength), 0.70, 1.10) * aging_fade
    t_arr[:, :, 3] = np.clip(t_arr[:, :, 3] * grain_mod, 0.0, 1.0)

    mod_layer = Image.fromarray((t_arr * 255.0).astype(np.uint8), mode="RGBA")
    pil_canvas.alpha_composite(mod_layer, (x0, y0))
