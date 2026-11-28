"""
InstantFilmFrame - コア描画・現像エミュレーションエンジン (NumPy + Pillow)
ComfyUI 非依存で単体動作可能。

各処理ステージは `engine/` サブパッケージへ責務別に分離されており、
本モジュールは公開エントリポイント (`render_instant_film_frame`) と
既存呼び出し元・テスト向け互換ファサードを提供する。
"""
from typing import Tuple
import numpy as np

try:
    from .instant_config import InstantFrameConfig
    from .engine import (
        CROP_ANCHOR_OFFSETS,
        _align_dimension,
        _extract_subject_region,
        _crop_and_fit_window,
        _apply_instant_emulation,
        _norm_std,
        _generate_smooth_field,
        _generate_coated_micro_emboss,
        _generate_scanned_instant_paper,
        _composite_text_with_paper_grain,
        _get_font_supported_chars,
        _get_font_by_file,
        _measure_char_width,
        _measure_text_width,
        _classify_char,
        _auto_fit_font_and_text,
        _render_handwritten_text_layer,
        _resolve_render_params,
        _compute_frame_geometry,
        _build_inner_window_mask,
        _build_outer_card_mask,
        _build_window_shadow,
        _render_chin_text_layers,
    )
except (ImportError, ValueError):
    from instant_config import InstantFrameConfig
    from engine import (
        CROP_ANCHOR_OFFSETS,
        _align_dimension,
        _extract_subject_region,
        _crop_and_fit_window,
        _apply_instant_emulation,
        _norm_std,
        _generate_smooth_field,
        _generate_coated_micro_emboss,
        _generate_scanned_instant_paper,
        _composite_text_with_paper_grain,
        _get_font_supported_chars,
        _get_font_by_file,
        _measure_char_width,
        _measure_text_width,
        _classify_char,
        _auto_fit_font_and_text,
        _render_handwritten_text_layer,
        _resolve_render_params,
        _compute_frame_geometry,
        _build_inner_window_mask,
        _build_outer_card_mask,
        _build_window_shadow,
        _render_chin_text_layers,
    )


def render_instant_film_frame(
    img_np: np.ndarray,
    config: InstantFrameConfig,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, str]:
    """
    入力画像 (H, W, 3) float32 [0.0, 1.0] に対してインスタントフィルム現像・フレーム・手書き文字を合成する。
    Returns:
        out_img: (H_out, W_out, 3) float32 [0.0, 1.0]
        window_mask: (H_out, W_out) float32 [0.0, 1.0] (写真窓領域のマスク)
        card_mask: (H_out, W_out) float32 [0.0, 1.0] (外枠角丸を含むカード本体のマスク)
        rendered_text: 実際に描画されたテキスト (caption + date)
    """
    params = _resolve_render_params(img_np, config)
    spec = params["spec"]

    # Stage 1: 窓トリミング & アスペクト適合
    cropped_np = _crop_and_fit_window(
        img_np,
        params["target_aspect"],
        crop_position=config.crop_position,
        pan_x=config.pan_x,
        pan_y=config.pan_y,
        subject_mask=config.subject_mask,
        subject_bbox=config.subject_bbox,
        focus_point=config.focus_point,
    )
    win_h, win_w, _ = cropped_np.shape

    # Stage 2: 現像エミュレーション (0〜100)
    emulated_np = _apply_instant_emulation(
        cropped_np, params["emulation_strength"], params["tone_profile"], config.seed
    )

    # Stage 3: フレーム寸法・印画紙キャンバス・角丸/影合成
    geom = _compute_frame_geometry(win_w, win_h, spec, params["fit_mode"])
    win_x0, win_y0, win_x1, win_y1 = geom["win_x0"], geom["win_y0"], geom["win_x1"], geom["win_y1"]
    canvas_w, canvas_h = geom["canvas_w"], geom["canvas_h"]
    s_ref = geom["s_ref"]

    canvas_np, emboss_height = _generate_scanned_instant_paper(
        canvas_h,
        canvas_w,
        (win_x0, win_y0, win_x1, win_y1),
        params["paper_tone"],
        texture_strength=params["texture_strength"],
        seed=config.seed,
    )

    inner_r = max(2, int(round(s_ref * spec.get("inner_radius", 0.006))))
    win_cut_arr = _build_inner_window_mask(win_w, win_h, inner_r)
    shadow_soft = _build_window_shadow(win_w, win_h, s_ref)

    emulated_shadowed = emulated_np * shadow_soft[:, :, None]
    alpha_win = win_cut_arr[:, :, None]
    canvas_np[win_y0:win_y1, win_x0:win_x1, :] = (
        canvas_np[win_y0:win_y1, win_x0:win_x1, :] * (1.0 - alpha_win)
        + emulated_shadowed * alpha_win
    )

    outer_r = max(3, int(round(s_ref * spec.get("corner_radius", 0.018))))
    card_mask = _build_outer_card_mask(canvas_w, canvas_h, outer_r)

    if params["texture_strength"] > 0 and outer_r > 0:
        scanner_bg = np.array([22 / 255.0, 23 / 255.0, 26 / 255.0], dtype=np.float32)
        canvas_np = canvas_np * card_mask[:, :, None] + scanner_bg * (1.0 - card_mask[:, :, None])

    window_mask = np.zeros((canvas_h, canvas_w), dtype=np.float32)
    window_mask[win_y0:win_y1, win_x0:win_x1] = win_cut_arr

    # Stage 4: 余白の短文 & 日付の手書き描画
    rendered_text = _render_chin_text_layers(canvas_np, emboss_height, config, params, geom)
    return canvas_np, window_mask, card_mask, rendered_text
