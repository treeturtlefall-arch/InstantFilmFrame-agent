"""
フレーム幾何・角丸マスク・窓枠落ち影・余白テキストレイアウト配置。
"""
import math
import random
from typing import Any, Dict, Optional, Tuple
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

try:
    from ..instant_config import (
        DEFAULT_FORMAT_PAPERS,
        DEFAULT_FORMAT_TONES,
        FILM_TONES,
        FRAME_SPECS,
        PAPER_TONES,
        InstantFrameConfig,
        get_handwriting_kinematics,
        get_ink_color_rgb,
        get_ink_physics,
        resolve_date_string,
        resolve_handwriting_font,
        resolve_ink_key,
    )
except (ImportError, ValueError):
    from instant_config import (
        DEFAULT_FORMAT_PAPERS,
        DEFAULT_FORMAT_TONES,
        FILM_TONES,
        FRAME_SPECS,
        PAPER_TONES,
        InstantFrameConfig,
        get_handwriting_kinematics,
        get_ink_color_rgb,
        get_ink_physics,
        resolve_date_string,
        resolve_handwriting_font,
        resolve_ink_key,
    )

from .framing import _align_dimension
from .paper import _composite_text_with_paper_grain
from .typography import (
    _auto_fit_font_and_text,
    _measure_text_width,
    _render_handwritten_text_layer,
)


def _resolve_render_params(img_np: np.ndarray, config: InstantFrameConfig) -> Dict[str, Any]:
    """設定オブジェクトと入力画像比率から実効パラメータ一式を解決する。"""
    eff_format = config.frame_format or "Portrait (Vertical)"
    fit_mode = config.fit_mode or "Crop to Window"

    in_h, in_w, _ = img_np.shape
    in_aspect = in_w / max(1.0, float(in_h))
    if fit_mode == "Auto Aspect":
        if in_aspect < 0.88:
            eff_format = "Portrait (Vertical)"
        elif in_aspect <= 1.15:
            eff_format = "Square (Polaroid)"
        else:
            eff_format = "Landscape (Wide)"

    spec = FRAME_SPECS.get(eff_format, FRAME_SPECS["Portrait (Vertical)"])
    target_aspect = spec["aspect_ratio"] if fit_mode != "Keep Aspect" else None

    tone_key = config.film_tone
    if not tone_key or tone_key == "Auto (Match Format)":
        tone_key = DEFAULT_FORMAT_TONES.get(eff_format, "Modern Clear (instax)")
    tone_profile = FILM_TONES.get(tone_key, FILM_TONES["Modern Clear (instax)"])

    paper_tone_key = config.paper_tone
    if not paper_tone_key or paper_tone_key == "Auto (Match Format)":
        paper_tone_key = DEFAULT_FORMAT_PAPERS.get(eff_format, "Pure White")
    paper_tone = PAPER_TONES.get(paper_tone_key, PAPER_TONES["Pure White"])

    handwriting_style = config.handwriting_style or "Diary Pen (Casual Notes)"
    ink_color_key = resolve_ink_key(config.ink_color)
    layout_mode = config.layout_mode or "Center Caption + Right Date"

    return {
        "eff_format": eff_format,
        "fit_mode": fit_mode,
        "spec": spec,
        "target_aspect": target_aspect,
        "tone_profile": tone_profile,
        "paper_tone": paper_tone,
        "handwriting_style": handwriting_style,
        "layout_mode": layout_mode,
        "ink_rgb": get_ink_color_rgb(ink_color_key),
        "ink_profile": get_ink_physics(ink_color_key),
        "emulation_strength": max(0.0, min(1.0, float(config.emulation_strength) / 100.0)),
        "texture_strength": max(0.0, min(1.0, float(config.paper_texture) / 100.0)),
    }


def _compute_frame_geometry(
    win_w: int,
    win_h: int,
    spec: Dict[str, Any],
    fit_mode: str,
) -> Dict[str, Any]:
    """写真窓サイズと規格スペックから Mod-8 整列済みのフレーム寸法・窓座標を算出。"""
    s_ref = min(win_w, win_h)
    m_top = max(12, int(round(s_ref * spec["margin_top"])))
    m_bottom_raw = max(36, int(round(s_ref * spec["margin_bottom"])))

    if fit_mode == "Keep Aspect" and win_h > win_w:
        m_bottom_raw = max(m_bottom_raw, int(round(win_h * 0.18)))

    m_side_raw = max(10, int(round(s_ref * spec["margin_sides"])))

    canvas_w = _align_dimension(win_w + 2 * m_side_raw, 8)
    total_side = canvas_w - win_w
    m_side_l = total_side // 2
    m_side_r = total_side - m_side_l

    canvas_h = _align_dimension(win_h + m_top + m_bottom_raw, 8)
    m_bottom = canvas_h - win_h - m_top

    win_x0 = m_side_l
    win_y0 = m_top
    win_x1 = win_x0 + win_w
    win_y1 = win_y0 + win_h

    return {
        "s_ref": s_ref,
        "canvas_w": canvas_w,
        "canvas_h": canvas_h,
        "m_top": m_top,
        "m_bottom": m_bottom,
        "m_side_l": m_side_l,
        "m_side_r": m_side_r,
        "win_x0": win_x0,
        "win_y0": win_y0,
        "win_x1": win_x1,
        "win_y1": win_y1,
    }


def _build_inner_window_mask(win_w: int, win_h: int, inner_r: int) -> np.ndarray:
    """内窓のダイカット角丸マスクを四隅パッチ対称コピーで高速生成。"""
    if inner_r <= 0:
        return np.ones((win_h, win_w), dtype=np.float32)

    cw = min(win_w, inner_r + 2)
    ch = min(win_h, inner_r + 2)
    patch_box = Image.new("L", (cw * 2, ch * 2), 0)
    draw_b = ImageDraw.Draw(patch_box)
    draw_b.rounded_rectangle([0, 0, cw * 2 - 1, ch * 2 - 1], radius=inner_r, fill=255)
    tl = np.array(patch_box.crop((0, 0, cw, ch)), dtype=np.float32) / 255.0

    win_cut_arr = np.ones((win_h, win_w), dtype=np.float32)
    win_cut_arr[:ch, :cw] = tl
    win_cut_arr[:ch, -cw:] = tl[:, ::-1]
    win_cut_arr[-ch:, :cw] = tl[::-1, :]
    win_cut_arr[-ch:, -cw:] = tl[::-1, ::-1]
    return win_cut_arr


def _build_outer_card_mask(canvas_w: int, canvas_h: int, outer_r: int) -> np.ndarray:
    """外枠のダイカット角丸カードマスクを2xスーパーサンプリング四隅パッチで生成。"""
    if outer_r <= 0:
        return np.ones((canvas_h, canvas_w), dtype=np.float32)

    cw = min(canvas_w, outer_r + 2)
    ch = min(canvas_h, outer_r + 2)
    patch_box = Image.new("L", (cw * 2, ch * 2), 0)
    draw_b = ImageDraw.Draw(patch_box)
    draw_b.rounded_rectangle([0, 0, canvas_w * 2 - 1, canvas_h * 2 - 1], radius=outer_r * 2, fill=255)
    patch_corner = patch_box.resize((cw, ch), Image.Resampling.LANCZOS)
    tl = np.array(patch_corner, dtype=np.float32) / 255.0

    card_mask = np.ones((canvas_h, canvas_w), dtype=np.float32)
    card_mask[:ch, :cw] = tl
    card_mask[:ch, -cw:] = tl[:, ::-1]
    card_mask[-ch:, :cw] = tl[::-1, :]
    card_mask[-ch:, -cw:] = tl[::-1, ::-1]
    return card_mask


def _build_window_shadow(win_w: int, win_h: int, s_ref: int) -> np.ndarray:
    """窓枠落ち影（左上光源ペナンブラ + 全周密着アンブラ: 1Dプロファイル直積高速化）。"""
    shadow_depth = max(4, int(round(s_ref * 0.015)))
    radius = max(1.0, shadow_depth * 0.32)

    sy = np.ones((win_h, 1), dtype=np.float32)
    for d in range(shadow_depth):
        t = (shadow_depth - d) / shadow_depth
        sy[d, 0] *= 1.0 - 0.28 * (t ** 1.6)
    for d in range(min(3, shadow_depth)):
        t = (min(3, shadow_depth) - d) / min(3, shadow_depth)
        sy[-(d + 1), 0] *= 1.0 - 0.10 * t
    py = Image.fromarray((sy * 255.0).astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(radius=radius))
    sy_soft = np.array(py, dtype=np.float32).ravel() * (1.0 / 255.0)

    sx = np.ones((1, win_w), dtype=np.float32)
    for d in range(shadow_depth):
        t = (shadow_depth - d) / shadow_depth
        sx[0, d] *= 1.0 - 0.24 * (t ** 1.6)
    for d in range(min(3, shadow_depth)):
        t = (min(3, shadow_depth) - d) / min(3, shadow_depth)
        sx[0, -(d + 1)] *= 1.0 - 0.10 * t
    px = Image.fromarray((sx * 255.0).astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(radius=radius))
    sx_soft = np.array(px, dtype=np.float32).ravel() * (1.0 / 255.0)

    return sy_soft[:, None] * sx_soft[None, :]


def _compute_caption_bounds(
    layout_mode: str,
    max_avail_w: int,
    max_avail_h: int,
    chin_h: int,
    safe_pad_y: int,
    layer_date: Optional[Image.Image],
    date_h: int,
) -> Tuple[float, float]:
    """レイアウトモード別のキャプション最大幅・高さを算出。"""
    if layout_mode == "Center Caption + Right Date":
        if layer_date:
            dy_relative = chin_h - max(6, int(chin_h * 0.20)) - date_h
            return max_avail_w, max(12, int(dy_relative - safe_pad_y))
        return max_avail_w, max_avail_h * 0.85

    if layout_mode == "Left Stacked (Caption & Date)":
        if layer_date:
            return max_avail_w, max(12, int(max_avail_h * 0.55))
        return max_avail_w, max_avail_h * 0.85

    if layout_mode == "Date Only (Bottom Right)":
        return 0, 0

    return max_avail_w, max_avail_h * 0.85


def _place_chin_layers(
    pil_chin: Image.Image,
    emboss_chin: np.ndarray,
    layout_mode: str,
    layer_caption: Optional[Image.Image],
    layer_date: Optional[Image.Image],
    geom: Dict[str, Any],
    safe_pad_x: int,
    safe_pad_y: int,
    wobble_strength: float,
    texture_strength: float,
    w_rng: random.Random,
) -> None:
    """余白（アゴ）内へキャプション・日付レイヤーをレイアウト配置＆印画紙シボ連動合成。"""
    canvas_w = geom["canvas_w"]
    m_side_l = geom["m_side_l"]
    m_side_r = geom["m_side_r"]
    chin_h = geom["canvas_h"] - geom["win_y1"]
    chin_w = canvas_w

    safe_min_x = m_side_l + safe_pad_x
    safe_max_x = canvas_w - m_side_r - safe_pad_x
    safe_min_y = safe_pad_y
    safe_max_y = chin_h - safe_pad_y

    cap_fill_ratio = (float(layer_caption.width) if layer_caption else 0.0) / max(1.0, float(safe_max_x - safe_min_x))
    fill_damp = max(0.18, 1.0 - 0.70 * (min(1.0, cap_fill_ratio) ** 1.4))

    if layout_mode == "Center Caption + Right Date":
        date_pos = None
        if layer_date:
            base_dx = canvas_w - m_side_r - layer_date.width - safe_pad_x
            base_dy = chin_h - max(6, int(chin_h * 0.20)) - layer_date.height

            date_dx_jitter = (w_rng.uniform(-safe_pad_x * 0.35, safe_pad_x * 0.80) * wobble_strength) if wobble_strength > 0 else 0.0
            date_dy_jitter = (w_rng.uniform(-chin_h * 0.05, chin_h * 0.05) * wobble_strength) if wobble_strength > 0 else 0.0

            dx = int(round(np.clip(base_dx - date_dx_jitter, safe_min_x, max(safe_min_x, safe_max_x - layer_date.width))))
            dy = int(round(np.clip(base_dy + date_dy_jitter, safe_min_y, max(safe_min_y, safe_max_y - layer_date.height))))
            date_pos = (dx, dy)
            _composite_text_with_paper_grain(pil_chin, layer_date, (dx, dy), emboss_chin, texture_strength)

        if layer_caption:
            base_tx = (chin_w - layer_caption.width) / 2.0
            slack_x = max(0.0, float(safe_max_x - safe_min_x - layer_caption.width))
            cap_dx_jitter = (w_rng.uniform(-0.25, 0.25) * slack_x * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
            tx = int(round(np.clip(base_tx + cap_dx_jitter, safe_min_x, max(safe_min_x, safe_max_x - layer_caption.width))))

            if date_pos is not None:
                dx, dy = date_pos
                available_top = safe_pad_y
                overlaps_x = not (tx + layer_caption.width < dx - safe_pad_x or tx > dx + layer_date.width + safe_pad_x)
                if overlaps_x:
                    cap_max_y = max(safe_min_y, dy - layer_caption.height - max(2, int(safe_pad_y * 0.5)))
                    center_y = (available_top + cap_max_y) / 2.0
                    slack_y = max(0.0, float(cap_max_y - safe_min_y))
                    cap_dy_jitter = (w_rng.uniform(-0.22, 0.22) * slack_y * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
                    ty = int(round(np.clip(center_y + cap_dy_jitter, safe_min_y, max(safe_min_y, cap_max_y))))
                else:
                    center_y = (chin_h * 0.45) - (layer_caption.height / 2.0)
                    slack_y = max(0.0, float(safe_max_y - safe_min_y - layer_caption.height))
                    cap_dy_jitter = (w_rng.uniform(-0.22, 0.22) * slack_y * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
                    ty = int(round(np.clip(center_y + cap_dy_jitter, safe_min_y, max(safe_min_y, safe_max_y - layer_caption.height))))
            else:
                center_y = (chin_h * 0.40) - (layer_caption.height / 2.0)
                slack_y = max(0.0, float(safe_max_y - safe_min_y - layer_caption.height))
                cap_dy_jitter = (w_rng.uniform(-0.22, 0.22) * slack_y * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
                ty = int(round(np.clip(center_y + cap_dy_jitter, safe_min_y, max(safe_min_y, safe_max_y - layer_caption.height))))

            _composite_text_with_paper_grain(pil_chin, layer_caption, (tx, ty), emboss_chin, texture_strength)

    elif layout_mode == "Left Stacked (Caption & Date)":
        base_start_x = m_side_l + safe_pad_x
        cap_x_jitter = (w_rng.uniform(-safe_pad_x * 0.15, safe_pad_x * 0.80) * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
        cap_y_jitter = (w_rng.uniform(-chin_h * 0.04, chin_h * 0.04) * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0

        tx = int(round(np.clip(base_start_x + cap_x_jitter, safe_min_x, max(safe_min_x, safe_max_x - (layer_caption.width if layer_caption else 0)))))
        curr_y = int(round(np.clip((chin_h * 0.18) + cap_y_jitter, safe_min_y, max(safe_min_y, safe_max_y - (layer_caption.height if layer_caption else 0)))))

        if layer_caption:
            _composite_text_with_paper_grain(pil_chin, layer_caption, (tx, curr_y), emboss_chin, texture_strength)
            base_gap = max(4, int(chin_h * 0.06))
            gap_jitter = (w_rng.uniform(-base_gap * 0.20, base_gap * 0.45) * wobble_strength) if wobble_strength > 0 else 0.0
            curr_y += layer_caption.height + max(2, int(round(base_gap + gap_jitter)))

        if layer_date:
            date_indent = (w_rng.uniform(-safe_pad_x * 0.15, safe_pad_x * 1.40) * wobble_strength) if wobble_strength > 0 else 0.0
            dx = int(round(np.clip(base_start_x + date_indent, safe_min_x, max(safe_min_x, safe_max_x - layer_date.width))))
            dy = int(round(np.clip(curr_y, safe_min_y, max(safe_min_y, safe_max_y - layer_date.height))))
            _composite_text_with_paper_grain(pil_chin, layer_date, (dx, dy), emboss_chin, texture_strength)

    elif layout_mode == "Caption Only (Centered)":
        if layer_caption:
            base_tx = (chin_w - layer_caption.width) / 2.0
            base_ty = (chin_h / 2.0) - (layer_caption.height / 2.0)
            slack_x = max(0.0, float(safe_max_x - safe_min_x - layer_caption.width))
            slack_y = max(0.0, float(safe_max_y - safe_min_y - layer_caption.height))
            tx_jitter = (w_rng.uniform(-0.25, 0.25) * slack_x * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
            ty_jitter = (w_rng.uniform(-0.25, 0.25) * slack_y * wobble_strength * fill_damp) if wobble_strength > 0 else 0.0
            tx = int(round(np.clip(base_tx + tx_jitter, safe_min_x, max(safe_min_x, safe_max_x - layer_caption.width))))
            ty = int(round(np.clip(base_ty + ty_jitter, safe_min_y, max(safe_min_y, safe_max_y - layer_caption.height))))
            _composite_text_with_paper_grain(pil_chin, layer_caption, (tx, ty), emboss_chin, texture_strength)

    elif layout_mode == "Date Only (Bottom Right)":
        if layer_date:
            base_dx = canvas_w - m_side_r - layer_date.width - safe_pad_x
            base_dy = (chin_h / 2.0) - (layer_date.height / 2.0)
            slack_y = max(0.0, float(safe_max_y - safe_min_y - layer_date.height))
            dx_jitter = (w_rng.uniform(-safe_pad_x * 0.35, safe_pad_x * 0.90) * wobble_strength) if wobble_strength > 0 else 0.0
            dy_jitter = (w_rng.uniform(-0.30, 0.30) * slack_y * wobble_strength) if wobble_strength > 0 else 0.0
            dx = int(round(np.clip(base_dx - dx_jitter, safe_min_x, max(safe_min_x, safe_max_x - layer_date.width))))
            dy = int(round(np.clip(base_dy + dy_jitter, safe_min_y, max(safe_min_y, safe_max_y - layer_date.height))))
            _composite_text_with_paper_grain(pil_chin, layer_date, (dx, dy), emboss_chin, texture_strength)


def _render_chin_text_layers(
    canvas_np: np.ndarray,
    emboss_height: np.ndarray,
    config: InstantFrameConfig,
    params: Dict[str, Any],
    geom: Dict[str, Any],
) -> str:
    """Stage 4: 余白（アゴ領域）へのキャプション・日付の手書き描画＆インプレース合成。"""
    resolved_date = resolve_date_string(config.date_string, config.seed)
    caption = config.caption_text.strip()

    if not resolved_date and not caption:
        return ""

    chin_y0 = geom["win_y1"]
    chin_y1 = geom["canvas_h"]
    chin_h = chin_y1 - chin_y0
    canvas_w = geom["canvas_w"]

    safe_pad_x = max(8, int(round(geom["s_ref"] * 0.02)))
    safe_pad_y = max(6, int(round(chin_h * 0.08)))
    max_avail_w = max(40, canvas_w - geom["m_side_l"] - geom["m_side_r"] - 2 * safe_pad_x)
    max_avail_h = max(20, chin_h - 2 * safe_pad_y)

    wobble_val = getattr(config, "handwriting_wobble", 50)
    if wobble_val is None:
        wobble_val = 50
    wobble_strength = max(0.0, min(1.0, float(wobble_val) / 100.0))
    w_rng = random.Random((config.seed + 104729) & 0xFFFFFFFF)

    ink_rgb = params["ink_rgb"]
    ink_profile = params["ink_profile"]
    layout_mode = params["layout_mode"]

    font_file, font_norm = resolve_handwriting_font(params["handwriting_style"], getattr(config, "font_choice", None))
    kinematics = get_handwriting_kinematics(font_file, pen_type=ink_profile.get("pen_type", "marker"))

    base_font_size = max(14, int(round(chin_h * 0.25 * config.font_scale * font_norm)))
    date_font_size = max(11, int(round(base_font_size * 0.78)))

    layer_date = None
    date_h = 0
    if resolved_date:
        fit_date_size, clean_date = _auto_fit_font_and_text(
            resolved_date,
            font_file,
            date_font_size,
            max_w=max_avail_w * 0.45,
            max_h=max_avail_h * 0.60,
            min_size=9,
            wobble_strength=wobble_strength,
            font_kinematics=kinematics,
        )
        max_tilt_date = min(1.6, 2.0 * kinematics.get("tilt_mul", 1.0))
        layer_date = _render_handwritten_text_layer(
            clean_date,
            font_file,
            fit_date_size,
            ink_rgb,
            ink_profile,
            seed=config.seed + 37,
            wobble_strength=wobble_strength,
            max_tilt_deg=max_tilt_date,
            is_date=True,
        )
        if layer_date:
            date_h = layer_date.height

    max_caption_w, max_caption_h = _compute_caption_bounds(
        layout_mode, max_avail_w, max_avail_h, chin_h, safe_pad_y, layer_date, date_h
    )

    layer_caption = None
    final_caption_str = caption
    if caption and max_caption_w > 0:
        fit_cap_size, final_caption_str = _auto_fit_font_and_text(
            caption,
            font_file,
            base_font_size,
            max_w=max_caption_w,
            max_h=max_caption_h,
            min_size=7,
            wobble_strength=wobble_strength,
            font_kinematics=kinematics,
        )
        est_cap_w = max(20.0, _measure_text_width(final_caption_str, font_file, fit_cap_size))
        avail_tilt_h = max(3.0, max_caption_h * 0.35)
        max_tilt_cap = min(2.8, math.degrees(math.atan2(avail_tilt_h, est_cap_w)))

        layer_caption = _render_handwritten_text_layer(
            final_caption_str,
            font_file,
            fit_cap_size,
            ink_rgb,
            ink_profile,
            seed=config.seed + 11,
            wobble_strength=wobble_strength,
            max_tilt_deg=max_tilt_cap,
            is_date=False,
        )

    rendered_text = " | ".join(filter(None, [final_caption_str, resolved_date]))
    if layer_date is None and layer_caption is None:
        return rendered_text

    chin_uint8 = (canvas_np[chin_y0:chin_y1, :, :] * 255.0).astype(np.uint8)
    pil_chin = Image.fromarray(chin_uint8, mode="RGB").convert("RGBA")
    emboss_chin = emboss_height[chin_y0:chin_y1, :]

    _place_chin_layers(
        pil_chin=pil_chin,
        emboss_chin=emboss_chin,
        layout_mode=layout_mode,
        layer_caption=layer_caption,
        layer_date=layer_date,
        geom=geom,
        safe_pad_x=safe_pad_x,
        safe_pad_y=safe_pad_y,
        wobble_strength=wobble_strength,
        texture_strength=params["texture_strength"],
        w_rng=w_rng,
    )

    final_chin_rgb = pil_chin.convert("RGB")
    canvas_np[chin_y0:chin_y1, :, :] = np.array(final_chin_rgb, dtype=np.float32) / 255.0
    return rendered_text
