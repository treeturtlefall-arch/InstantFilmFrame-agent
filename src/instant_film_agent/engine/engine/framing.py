"""
構図・被写体検出・アスペクト適合クロップおよび寸法アライメント。
"""
from typing import Dict, Optional, Tuple
import numpy as np
from PIL import Image


def _align_dimension(val: int, multiple: int = 8) -> int:
    """指定倍数 (default: 8) に切り上げて丸める（余白の安全マージンを確保）"""
    if multiple <= 1:
        return val
    return ((val + multiple - 1) // multiple) * multiple


# 9方向アンカーマッピング (rel_x, rel_y)
CROP_ANCHOR_OFFSETS: Dict[str, Tuple[float, float]] = {
    "Center": (0.5, 0.5),
    "Top": (0.5, 0.0),
    "Bottom": (0.5, 1.0),
    "Left": (0.0, 0.5),
    "Right": (1.0, 0.5),
    "Top-Left": (0.0, 0.0),
    "Top-Right": (1.0, 0.0),
    "Bottom-Left": (0.0, 1.0),
    "Bottom-Right": (1.0, 1.0),
}


def _extract_subject_region(
    img_np: np.ndarray,
    subject_mask: Optional[np.ndarray] = None,
    subject_bbox: Optional[Tuple[float, float, float, float]] = None,
    focus_point: Optional[Tuple[float, float]] = None,
) -> Optional[Dict[str, float]]:
    """
    マスク、またはBBox/注視点から被写体の正規化領域 (cx, cy, x0, y0, x1, y1) を抽出する。
    - 優先度1: subject_bbox または focus_point (AIエージェントCLI用)
    - 優先度2: subject_mask (SAM / 検出器マスク接続時)
    """
    h, w, _ = img_np.shape

    # 優先度1: AIエージェント直接指定
    if subject_bbox is not None:
        x0, y0, x1, y1 = [float(v) for v in subject_bbox]
        x0 = max(0.0, min(1.0, x0))
        y0 = max(0.0, min(1.0, y0))
        x1 = max(x0, min(1.0, x1))
        y1 = max(y0, min(1.0, y1))
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        return {"cx": cx, "cy": cy, "x0": x0, "y0": y0, "x1": x1, "y1": y1}

    if focus_point is not None:
        cx, cy = [float(v) for v in focus_point]
        cx = max(0.0, min(1.0, cx))
        cy = max(0.0, min(1.0, cy))
        return {
            "cx": cx,
            "cy": cy,
            "x0": max(0.0, cx - 0.12),
            "y0": max(0.0, cy - 0.12),
            "x1": min(1.0, cx + 0.12),
            "y1": min(1.0, cy + 0.12),
        }

    # 優先度2: subject_mask (SAM等)
    if subject_mask is not None:
        mask_np = np.asarray(subject_mask, dtype=np.float32)
        if mask_np.ndim == 3:
            mask_np = mask_np[0] if mask_np.shape[0] == 1 else mask_np[:, :, 0]
        mh, mw = mask_np.shape
        if (mh, mw) != (h, w):
            pil_m = Image.fromarray(np.clip(mask_np * 255.0, 0, 255).astype(np.uint8), mode="L")
            resized_m = pil_m.resize((w, h), Image.Resampling.BILINEAR)
            mask_np = np.array(resized_m, dtype=np.float32) / 255.0

        active_indices = np.where(mask_np > 0.08)
        if len(active_indices[0]) > 0:
            weights = mask_np[active_indices]
            sum_w = float(np.sum(weights))
            if sum_w > 1e-4:
                yy, xx = active_indices
                cy = float(np.sum(yy * weights) / sum_w) / max(1.0, float(h))
                cx = float(np.sum(xx * weights) / sum_w) / max(1.0, float(w))
                y0 = float(np.min(yy)) / max(1.0, float(h))
                y1 = float(np.max(yy)) / max(1.0, float(h))
                x0 = float(np.min(xx)) / max(1.0, float(w))
                x1 = float(np.max(xx)) / max(1.0, float(w))
                return {
                    "cx": float(np.clip(cx, 0.0, 1.0)),
                    "cy": float(np.clip(cy, 0.0, 1.0)),
                    "x0": float(np.clip(x0, 0.0, 1.0)),
                    "y0": float(np.clip(y0, 0.0, 1.0)),
                    "x1": float(np.clip(x1, 0.0, 1.0)),
                    "y1": float(np.clip(y1, 0.0, 1.0)),
                }

    return None


def _compute_subject_crop_origin(
    subject_info: Dict[str, float],
    img_w: int,
    img_h: int,
    crop_w: int,
    crop_h: int,
    slack_x: int,
    slack_y: int,
) -> Tuple[float, float]:
    """カメラマン構図ロジック（三分割・上寄り配置 42% とヘッドルーム/はみ出し保護）で基準座標を算出。"""
    cx = subject_info["cx"]
    cy = subject_info["cy"]
    y0 = subject_info["y0"]
    y1 = subject_info["y1"]
    x0 = subject_info["x0"]
    x1 = subject_info["x1"]

    # 理想の開始位置（重心を横50%、縦42%に配置）
    ideal_start_x = cx * img_w - 0.50 * crop_w
    ideal_start_y = cy * img_h - 0.42 * crop_h

    # ヘッドルーム（頭上余白: 窓高の約 6%）保護: 被写体上端が切れるのを防止
    headroom = crop_h * 0.06
    sub_top_px = y0 * img_h
    if ideal_start_y > sub_top_px - headroom:
        ideal_start_y = sub_top_px - headroom

    # 被写体下端保護 (被写体全体の高さが窓に収まる場合)
    sub_bottom_px = y1 * img_h
    sub_h_px = (y1 - y0) * img_h
    if sub_h_px <= crop_h and (ideal_start_y + crop_h) < sub_bottom_px:
        ideal_start_y = sub_bottom_px - crop_h

    # 横方向の被写体はみ出し保護 (被写体全体の幅が窓に収まる場合)
    sub_left_px = x0 * img_w
    sub_right_px = x1 * img_w
    sub_w_px = (x1 - x0) * img_w
    if sub_w_px <= crop_w:
        if ideal_start_x > sub_left_px:
            ideal_start_x = sub_left_px
        elif (ideal_start_x + crop_w) < sub_right_px:
            ideal_start_x = sub_right_px - crop_w

    base_x = float(np.clip(ideal_start_x, 0, max(0, slack_x)))
    base_y = float(np.clip(ideal_start_y, 0, max(0, slack_y)))
    return base_x, base_y


def _crop_and_fit_window(
    img_np: np.ndarray,
    target_aspect: Optional[float],
    crop_position: str = "Center",
    pan_x: float = 0.0,
    pan_y: float = 0.0,
    subject_mask: Optional[np.ndarray] = None,
    subject_bbox: Optional[Tuple[float, float, float, float]] = None,
    focus_point: Optional[Tuple[float, float]] = None,
) -> np.ndarray:
    """
    指定アスペクト比 (w / h)、アンカー位置、パンオフセットに基づいて入力画像を切り抜く。
    - target_aspect が None または <= 0 の場合は、元画像のアスペクト比を維持。
    - crop_position: 9方向 ("Center", "Top", "Top-Right", etc.)
    - pan_x, pan_y: アンカー位置からの微調整 (-1.0 〜 1.0)
    - subject_mask / subject_bbox / focus_point: スマート被写体フレーミング用
    """
    h, w, _ = img_np.shape
    current_aspect = w / h

    eff_aspect = target_aspect if (target_aspect is not None and target_aspect > 0) else current_aspect

    if current_aspect > eff_aspect:
        base_h = h
        base_w = max(2, int(round(h * eff_aspect)))
    else:
        base_w = w
        base_h = max(2, int(round(w / eff_aspect)))

    # 偶数化（Mod-2 アライメント）＆画像境界クリップ
    crop_w = max(2, min(w, base_w - (base_w % 2)))
    crop_h = max(2, min(h, base_h - (base_h % 2)))

    slack_x = w - crop_w
    slack_y = h - crop_h

    subject_info = _extract_subject_region(
        img_np,
        subject_mask=subject_mask,
        subject_bbox=subject_bbox,
        focus_point=focus_point,
    )

    if subject_info is not None:
        base_x, base_y = _compute_subject_crop_origin(
            subject_info, w, h, crop_w, crop_h, slack_x, slack_y
        )
    else:
        rel_x, rel_y = CROP_ANCHOR_OFFSETS.get(crop_position, (0.5, 0.5))
        base_x = rel_x * slack_x
        base_y = rel_y * slack_y

    # パン微調整 (-1.0〜1.0)
    shift_x = pan_x * (slack_x / 2.0)
    shift_y = pan_y * (slack_y / 2.0)

    start_x = int(round(np.clip(base_x + shift_x, 0, max(0, slack_x))))
    start_y = int(round(np.clip(base_y + shift_y, 0, max(0, slack_y))))

    return img_np[start_y : start_y + crop_h, start_x : start_x + crop_w, :]
