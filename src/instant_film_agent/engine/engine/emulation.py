"""
インスタント写真の化学現像 ＆ 光学エミュレーション (5段階パイプライン)。
"""
from typing import Any, Dict
import numpy as np
from PIL import Image, ImageFilter


def _apply_optical_softness(img_np: np.ndarray, softness: float) -> np.ndarray:
    """Step 2.1: プラスチックレンズ光学緩和 (Optical Softness)"""
    if softness <= 0.05:
        return img_np.copy()
    pil_tmp = Image.fromarray((img_np * 255.0).astype(np.uint8))
    blur_radius = max(0.6, 1.6 * softness)
    blurred_pil = pil_tmp.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    blurred_np = np.array(blurred_pil, dtype=np.float32) / 255.0
    soft_blend = min(0.65, 0.65 * softness)
    return img_np * (1.0 - soft_blend) + blurred_np * soft_blend


def _apply_chromatic_aberration(res: np.ndarray, ca_amount: float) -> None:
    """Step 2.2: 水平・周辺微小色収差 (インプレース更新)"""
    shift_px = int(round(ca_amount))
    if shift_px > 0:
        r_shifted = np.pad(res[:, :-shift_px, 0], ((0, 0), (shift_px, 0)), mode="edge")
        b_shifted = np.pad(res[:, shift_px:, 2], ((0, 0), (0, shift_px)), mode="edge")
        res[:, :, 0] = r_shifted
        res[:, :, 2] = b_shifted


def _apply_tone_curve(res: np.ndarray, tone_profile: Dict[str, Any]) -> float:
    """Step 2.3: 化学現像トーンカーブ ＆ スプリットトーニング (インプレース高速化)"""
    black_lift = np.array(tone_profile.get("black_lift", (0.24, 0.18, 0.28)), dtype=np.float32)
    highlight_tint = np.array(tone_profile.get("highlight_tint", (1.00, 0.88, 0.72)), dtype=np.float32)
    contrast = float(tone_profile.get("contrast", 1.22))
    saturation = float(tone_profile.get("saturation", 0.78))

    res *= contrast
    res += 0.45 * (1.0 - contrast)
    np.clip(res, 0.0, 1.0, out=res)

    res *= (1.0 - black_lift)
    res += black_lift
    res *= highlight_tint
    np.clip(res, 0.0, 1.0, out=res)

    luma = 0.299 * res[:, :, 0] + 0.587 * res[:, :, 1] + 0.114 * res[:, :, 2]
    res -= luma[:, :, None]
    res *= saturation
    res += luma[:, :, None]
    np.clip(res, 0.0, 1.0, out=res)
    return saturation


def _apply_vignette_and_roller(res: np.ndarray, vignette_amount: float, roller_unevenness: float) -> None:
    """Step 2.4: ローラー薬液展開ムラ & レンズ周辺減光 (2Dマスク事前統合)"""
    h, w, _ = res.shape
    y_coords = np.linspace(-1.0, 1.0, h, dtype=np.float32)[:, None]
    x_coords = np.linspace(-1.0, 1.0, w, dtype=np.float32)[None, :]
    r_sq = (x_coords ** 2 + y_coords ** 2) * 0.5
    vignette_mask = 1.0 - np.clip(r_sq * vignette_amount, 0.0, 0.88)
    if roller_unevenness > 0:
        roller_grad = 1.0 + roller_unevenness * np.sin(np.linspace(0, np.pi * 1.5, h, dtype=np.float32))[:, None]
        vignette_mask *= roller_grad
    res *= vignette_mask[:, :, None]
    np.clip(res, 0.0, 1.0, out=res)


def _apply_film_grain(
    res: np.ndarray,
    grain_amount: float,
    saturation: float,
    rng: np.random.RandomState,
) -> None:
    """Step 2.5: 輝度連動の色素雲グレイン（白黒は純銀塩輝度ノイズ、カラーは有機的グレイン）"""
    if grain_amount <= 0:
        return
    h, w, _ = res.shape
    cur_luma = 0.299 * res[:, :, 0] + 0.587 * res[:, :, 1] + 0.114 * res[:, :, 2]
    luma_clamped = np.clip(cur_luma, 0.0, 1.0)
    grain_weight = (1.0 - luma_clamped ** 1.3) * (0.35 + 0.65 * np.sqrt(luma_clamped))
    grain_weight = np.clip(grain_weight, 0.0, 1.0)[:, :, None]

    if saturation <= 0.01:
        raw_noise = rng.normal(0.0, grain_amount * 1.4, (h, w, 1)).astype(np.float32)
    else:
        l_noise = rng.normal(0.0, grain_amount * 1.2, (h, w, 1)).astype(np.float32)
        c_noise = rng.normal(0.0, grain_amount * 0.4, (h, w, 3)).astype(np.float32)
        raw_noise = l_noise + c_noise

    res += raw_noise * grain_weight
    np.clip(res, 0.0, 1.0, out=res)


def _apply_instant_emulation(
    img_np: np.ndarray,
    strength: float,
    tone_profile: Dict[str, Any],
    seed: int = 0,
) -> np.ndarray:
    """
    インスタント写真の化学現像 ＆ 光学エミュレーション (5段階パイプライン)
    strength: 0.0 (完全非破壊バイパス) 〜 1.0 (最大化学現像エミュレート)
    """
    if strength <= 0.0:
        return img_np.copy()

    rng = np.random.RandomState(seed & 0xFFFFFFFF)

    res = _apply_optical_softness(img_np, float(tone_profile.get("softness", 0.75)))
    _apply_chromatic_aberration(res, float(tone_profile.get("chroma_aberration", 2.8)))
    saturation = _apply_tone_curve(res, tone_profile)

    vignette_amount = float(tone_profile.get("vignette", 0.68))
    grain_amount = float(tone_profile.get("grain", 3.2)) * 0.01
    roller_unevenness = float(tone_profile.get("roller_unevenness", 0.08))

    _apply_vignette_and_roller(res, vignette_amount, roller_unevenness)
    _apply_film_grain(res, grain_amount, saturation, rng)

    out = img_np * (1.0 - strength) + res * strength
    return np.clip(out, 0.0, 1.0)
