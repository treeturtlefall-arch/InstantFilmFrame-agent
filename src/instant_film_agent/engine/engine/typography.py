"""
フォント cmap 解析・混植幅計測・自動フィット・手書きキネマティクス＆インク物理レンダリング。
"""
import functools
import math
import os
import random
import struct
from typing import Any, Dict, List, Optional, Set, Tuple
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

try:
    from ..instant_config import (
        FALLBACK_FONT_FILE,
        FONTS_DIR,
        get_font_norm_factor,
        get_handwriting_kinematics,
    )
except (ImportError, ValueError):
    from instant_config import (
        FALLBACK_FONT_FILE,
        FONTS_DIR,
        get_font_norm_factor,
        get_handwriting_kinematics,
    )


@functools.lru_cache(maxsize=32)
def _get_font_supported_chars(font_file: str) -> Set[int]:
    """
    TTF / OTF ファイルの cmap テーブルをパースし、
    フォントが収録している Unicode コードポイントの集合 (Set[int]) を返す。
    外部ライブラリ非依存（Python標準ライブラリ struct のみで高速動作）。
    """
    font_path = os.path.join(FONTS_DIR, font_file)
    if not os.path.exists(font_path):
        return set()

    chars: Set[int] = set()
    try:
        with open(font_path, "rb") as f:
            f.read(4)  # sfnt_version
            num_tables, = struct.unpack(">H", f.read(2))
            f.seek(12)
            cmap_offset = None
            for _ in range(num_tables):
                tag = f.read(4)
                _, offset, _ = struct.unpack(">III", f.read(12))
                if tag == b"cmap":
                    cmap_offset = offset
                    break
            if not cmap_offset:
                return chars

            f.seek(cmap_offset)
            _, num_subtables = struct.unpack(">HH", f.read(4))
            subtables = []
            for _ in range(num_subtables):
                platform_id, encoding_id, offset = struct.unpack(">HHI", f.read(8))
                subtables.append((platform_id, encoding_id, cmap_offset + offset))

            for _, _, sub_offset in subtables:
                f.seek(sub_offset)
                format_num, = struct.unpack(">H", f.read(2))
                if format_num == 4:
                    _, _, seg_count_x2 = struct.unpack(">HHH", f.read(6))
                    seg_count = seg_count_x2 // 2
                    f.seek(sub_offset + 14)
                    end_codes = struct.unpack(f">{seg_count}H", f.read(seg_count * 2))
                    f.seek(sub_offset + 14 + seg_count * 2 + 2)
                    start_codes = struct.unpack(f">{seg_count}H", f.read(seg_count * 2))
                    id_deltas = struct.unpack(f">{seg_count}h", f.read(seg_count * 2))
                    id_range_offsets_pos = f.tell()
                    id_range_offsets = struct.unpack(f">{seg_count}H", f.read(seg_count * 2))
                    for i in range(seg_count):
                        s = start_codes[i]
                        e = end_codes[i]
                        if s == 0xFFFF:
                            break
                        if id_range_offsets[i] == 0:
                            for c in range(s, e + 1):
                                if (c + id_deltas[i]) & 0xFFFF != 0:
                                    chars.add(c)
                        else:
                            for c in range(s, e + 1):
                                off = id_range_offsets_pos + i * 2 + id_range_offsets[i] + (c - s) * 2
                                f.seek(off)
                                glyph_index, = struct.unpack(">H", f.read(2))
                                if glyph_index != 0 and (glyph_index + id_deltas[i]) & 0xFFFF != 0:
                                    chars.add(c)
                elif format_num == 12:
                    f.seek(sub_offset + 12)
                    num_groups, = struct.unpack(">I", f.read(4))
                    for _ in range(num_groups):
                        start_char, end_char, _ = struct.unpack(">III", f.read(12))
                        for c in range(start_char, end_char + 1):
                            chars.add(c)
    except Exception:
        pass
    return chars


@functools.lru_cache(maxsize=128)
def _get_font_by_file(font_file: str, font_size: int) -> ImageFont.FreeTypeFont:
    """フォントファイル名とサイズからフォントオブジェクトを取得"""
    font_path = os.path.join(FONTS_DIR, font_file)
    if os.path.exists(font_path):
        try:
            return ImageFont.truetype(font_path, font_size)
        except Exception:
            pass
    fallback_path = os.path.join(FONTS_DIR, FALLBACK_FONT_FILE)
    if os.path.exists(fallback_path):
        try:
            return ImageFont.truetype(fallback_path, font_size)
        except Exception:
            pass
    return ImageFont.load_default()


def _measure_char_width(char: str, font: ImageFont.FreeTypeFont) -> float:
    """1文字の横幅 (px) を計測"""
    try:
        return font.getlength(char)
    except Exception:
        bbox = font.getbbox(char)
        return float(bbox[2] - bbox[0]) if bbox else float(font.size * 0.5)


def _measure_text_width(
    text: str,
    primary_font_file: str,
    primary_size: int,
    fallback_font_file: str = FALLBACK_FONT_FILE,
    fallback_size: Optional[int] = None,
) -> float:
    """混植（フォールバック）を考慮してテキスト全体の横幅 (px) を計測する。"""
    clean_text = text.strip()
    if not clean_text:
        return 0.0

    if fallback_size is None:
        fb_norm = get_font_norm_factor(fallback_font_file)
        primary_norm = get_font_norm_factor(primary_font_file)
        fb_size = max(8, int(round(primary_size * (fb_norm / max(0.5, primary_norm)))))
    else:
        fb_size = fallback_size

    primary_chars = _get_font_supported_chars(primary_font_file)
    fallback_chars = _get_font_supported_chars(fallback_font_file)
    p_font = _get_font_by_file(primary_font_file, primary_size)
    f_font = _get_font_by_file(fallback_font_file, fb_size)

    total_w = 0.0
    for char in clean_text:
        c_code = ord(char)
        if primary_chars and (c_code in primary_chars):
            total_w += _measure_char_width(char, p_font)
        elif (not fallback_chars) or (c_code in fallback_chars):
            total_w += _measure_char_width(char, f_font)
        else:
            continue
    return total_w


def _classify_char(ch: str) -> str:
    """文字種を判定: 'kanji', 'kana', 'punct', 'other'"""
    code = ord(ch)
    if (0x4E00 <= code <= 0x9FFF) or (0x3400 <= code <= 0x4DBF):
        return "kanji"
    if (0x3040 <= code <= 0x309F) or (0x30A0 <= code <= 0x30FF):
        return "kana"
    if ch in "!?:;\"'.,~!?！？♡♥☆★♪〜・…":
        return "punct"
    return "other"


def _auto_fit_font_and_text(
    text: str,
    primary_font_file: str,
    base_font_size: int,
    max_w: float,
    max_h: float,
    fallback_font_file: str = FALLBACK_FONT_FILE,
    min_size: int = 7,
    wobble_strength: float = 0.5,
    font_kinematics: Optional[Dict[str, float]] = None,
) -> Tuple[int, str]:
    """
    指定の矩形 (max_w, max_h) に収まるよう、
    フォントサイズを自動縮小 (Auto-fit) し、最小サイズでも溢れる場合は安全に末尾省略する。
    """
    clean_text = text.strip()
    if not clean_text or max_w <= 0 or max_h <= 0:
        return base_font_size, clean_text

    cur_size = base_font_size
    w = max(0.0, min(1.0, float(wobble_strength)))
    kin = font_kinematics or {}
    dx_mul = kin.get("dx_mul", 1.0)
    tilt_mul = kin.get("tilt_mul", 1.0)

    pad_extra = max(6, int(cur_size * (0.35 + 0.12 * dx_mul * w)))
    text_w = _measure_text_width(clean_text, primary_font_file, cur_size, fallback_font_file) + pad_extra

    if text_w > max_w:
        w_without_pad = max(1.0, _measure_text_width(clean_text, primary_font_file, cur_size, fallback_font_file))
        scale_w = max(0.05, (max_w - pad_extra) / w_without_pad)
        cur_size = max(min_size, int(cur_size * scale_w))

    line_h = cur_size * (1.30 + 0.10 * tilt_mul * w)
    if line_h > max_h:
        scale_h = max(0.05, max_h / max(1.0, line_h))
        cur_size = max(min_size, int(cur_size * scale_h))

    pad_extra = max(4, int(cur_size * 0.25))
    available_text_w = max_w - pad_extra
    if _measure_text_width(clean_text, primary_font_file, cur_size, fallback_font_file) > available_text_w:
        ell = "…"
        ell_w = _measure_text_width(ell, primary_font_file, cur_size, fallback_font_file)
        trimmed = clean_text
        while len(trimmed) > 1 and (_measure_text_width(trimmed, primary_font_file, cur_size, fallback_font_file) + ell_w) > available_text_w:
            trimmed = trimmed[:-1]
        clean_text = trimmed + ell

    return cur_size, clean_text


def _scan_composite_chars(
    clean_text: str,
    primary_chars: Set[int],
    fallback_chars: Set[int],
    p_font: ImageFont.FreeTypeFont,
    f_font: ImageFont.FreeTypeFont,
) -> Tuple[List[Dict[str, Any]], float]:
    """混植判定と各文字の送り幅・バウンディングボックスを先行スキャン。"""
    parsed_chars: List[Dict[str, Any]] = []
    total_advance = 0.0
    for char in clean_text:
        c_code = ord(char)
        if primary_chars and (c_code in primary_chars):
            cur_font = p_font
        elif (not fallback_chars) or (c_code in fallback_chars):
            cur_font = f_font
        else:
            continue

        try:
            adv = float(cur_font.getlength(char))
        except Exception:
            bb = cur_font.getbbox(char)
            adv = float(bb[2] - bb[0]) if bb else float(cur_font.size * 0.5)

        is_sp = char.isspace()
        bb = cur_font.getbbox(char) if not is_sp else None
        parsed_chars.append({
            "char": char,
            "font": cur_font,
            "advance": adv,
            "bbox": bb,
            "is_space": is_sp,
            "type": _classify_char(char),
            "cum_x": total_advance,
        })
        total_advance += adv
    return parsed_chars, total_advance


def _apply_ink_physics_to_canvas(
    line_canvas: Image.Image,
    pen_type: str,
    bleed_radius: float,
    unevenness: float,
    glitter: float,
    w: float,
    rng: random.Random,
    np_rng: np.random.RandomState,
) -> Image.Image:
    """インク物理（筆圧ムラ・ボールペンかすれ・ゴム印片当たり・ラメ・滲み）を適用。"""
    arr = np.array(line_canvas, dtype=np.float32) / 255.0
    alpha = arr[:, :, 3]

    if not np.any(alpha > 0.05):
        return line_canvas

    h_arr, w_arr = alpha.shape
    eff_unevenness = unevenness * (0.80 + 0.45 * w)
    if eff_unevenness > 0:
        noise_map = np_rng.uniform(1.0 - eff_unevenness, 1.0 + eff_unevenness * 0.5, alpha.shape).astype(np.float32)
        if pen_type == "ballpoint":
            scratch_amp = 0.70 - 0.15 * w
            scratch = np_rng.uniform(scratch_amp, 1.05, alpha.shape).astype(np.float32)
            alpha = alpha * scratch
        for c in range(3):
            arr[:, :, c] = np.clip(arr[:, :, c] * noise_map, 0.0, 1.0)

    if w > 0.05 and pen_type != "stamp":
        grad_x = np.linspace(1.02, 0.96, w_arr, dtype=np.float32)[None, :]
        alpha = np.clip(alpha * (1.0 - 0.05 * w + 0.05 * w * grad_x), 0.0, 1.0)

    if pen_type == "stamp" and w > 0.02:
        stamp_slant_x = rng.uniform(-0.15, 0.15) * w
        stamp_slant_y = rng.uniform(-0.12, 0.12) * w
        gx = np.linspace(-1.0, 1.0, w_arr, dtype=np.float32)[None, :]
        gy = np.linspace(-1.0, 1.0, h_arr, dtype=np.float32)[:, None]
        stamp_mod = np.clip(1.0 + gx * stamp_slant_x + gy * stamp_slant_y, 0.72, 1.15)
        alpha = np.clip(alpha * stamp_mod, 0.0, 1.0)

    if glitter > 0 and pen_type == "metallic":
        glitter_noise = (np_rng.uniform(0.0, 1.0, alpha.shape) > 0.88).astype(np.float32)
        sparkle = glitter_noise * glitter * alpha
        for c in range(3):
            arr[:, :, c] = np.clip(arr[:, :, c] + sparkle, 0.0, 1.0)

    if bleed_radius > 0 and pen_type in ("marker", "stamp"):
        alpha_pil = Image.fromarray((alpha * 255.0).astype(np.uint8), mode="L")
        bleed_alpha = alpha_pil.filter(ImageFilter.GaussianBlur(radius=bleed_radius))
        alpha_out = np.maximum(alpha, np.array(bleed_alpha, dtype=np.float32) / 255.0 * 0.45)
        arr[:, :, 3] = np.clip(alpha_out, 0.0, 1.0)
    else:
        arr[:, :, 3] = np.clip(alpha, 0.0, 1.0)

    return Image.fromarray((arr * 255.0).astype(np.uint8), mode="RGBA")


def _render_handwritten_text_layer(
    text: str,
    primary_font_file: str,
    font_size: int,
    ink_rgb: Tuple[int, int, int],
    ink_profile: Dict[str, Any],
    fallback_font_file: str = FALLBACK_FONT_FILE,
    seed: int = 0,
    wobble_strength: float = 0.5,
    max_tilt_deg: Optional[float] = None,
    is_date: bool = False,
) -> Optional[Image.Image]:
    """
    混植（フォールバック）対応の余白手書き文字レイヤーレンダリング。
    主フォントにグリフが無い文字（漢字など）は自動的に全水準網羅のフォールバックフォントで描画。
    wobble_strength (0.0〜1.0) に応じて、手首実寸ピボット曲線・AR(1)慣性ドリフト・文字種別リズム・筆記速度インク変調・行傾斜を変調。
    """
    clean_text = text.strip()
    if not clean_text:
        return None

    w = max(0.0, min(1.0, float(wobble_strength)))
    rng = random.Random(seed & 0xFFFFFFFF)
    np_rng = np.random.RandomState(seed & 0xFFFFFFFF)

    pen_type = ink_profile.get("pen_type", "marker")
    base_opacity = int(round(255 * ink_profile.get("opacity", 0.95)))
    bleed_radius = float(ink_profile.get("bleed_radius", 0.5))
    unevenness = float(ink_profile.get("unevenness", 0.15))
    glitter = float(ink_profile.get("glitter", 0.0))

    kinematics = get_handwriting_kinematics(primary_font_file, pen_type=pen_type)
    arc_mul = kinematics.get("arc_mul", 1.0)
    rot_mul = kinematics.get("rot_mul", 1.0)
    dy_mul = kinematics.get("dy_mul", 1.0)
    dx_mul = kinematics.get("dx_mul", 1.0)
    scale_mul = kinematics.get("scale_mul", 1.0)
    tilt_mul = kinematics.get("tilt_mul", 1.0)

    if is_date:
        arc_mul *= 0.25
        rot_mul *= 0.55
        dy_mul *= 0.55
        dx_mul *= 0.50
        scale_mul *= 0.40
        tilt_mul = min(tilt_mul, 0.60)

    primary_chars = _get_font_supported_chars(primary_font_file)
    fallback_chars = _get_font_supported_chars(fallback_font_file)
    p_font = _get_font_by_file(primary_font_file, font_size)

    fb_norm = get_font_norm_factor(fallback_font_file)
    primary_norm = get_font_norm_factor(primary_font_file)
    fb_size = max(8, int(round(font_size * (fb_norm / max(0.5, primary_norm)))))
    f_font = _get_font_by_file(fallback_font_file, fb_size)

    try:
        ascent, descent = p_font.getmetrics()
    except Exception:
        ascent = int(font_size * 0.8)
        descent = int(font_size * 0.2)

    extra_pad_y = max(10, int(round(font_size * 0.65 * w + 10)))
    line_h_ref = ascent + descent + max(14, int(font_size * 0.4)) + extra_pad_y * 2
    base_y_offset = extra_pad_y + max(6, int(font_size * 0.2))

    # 1. 混植判定と送り幅の先行スキャン
    parsed_chars, total_advance = _scan_composite_chars(
        clean_text, primary_chars, fallback_chars, p_font, f_font
    )
    if not parsed_chars or total_advance <= 0:
        return None

    # 2. 手首ピボット曲線パラメータ & AR(1) 運動慣性状態
    wrist_span = max(float(font_size) * 8.5, 120.0)
    len_gate = max(0.0, min(1.0, (total_advance - font_size * 0.8) / max(1.0, font_size * 2.8)))

    arc_amp = rng.uniform(-0.14, 0.14)
    wave_amp = rng.uniform(-0.05, 0.05)
    wave_phase = rng.uniform(0.0, math.pi * 2)

    ar_dy = 0.0
    ar_rot = 0.0
    ar_scale = 0.0

    char_images = []
    total_w = 0
    max_h = 0

    for item in parsed_chars:
        char = item["char"]
        cur_font = item["font"]
        adv = item["advance"]
        bbox = item["bbox"]
        c_type = item["type"]

        if item["is_space"]:
            ar_dy *= 0.25
            ar_rot *= 0.25
            ar_scale *= 0.25
            space_w = max(4, int(round(adv)))
            char_images.append((None, space_w, 0.0))
            total_w += space_w
            continue

        if bbox is None or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]:
            space_w = max(4, int(cur_font.size * 0.32))
            char_images.append((None, space_w, 0.0))
            total_w += space_w
            continue

        char_cx = item["cum_x"] + adv * 0.5
        u = (char_cx - total_advance * 0.5) / wrist_span

        if w > 0.001 and len_gate > 0.0:
            curve_dy = (arc_amp * (u ** 2) + wave_amp * math.sin(math.pi * u * 1.5 + wave_phase)) * float(font_size) * w * arc_mul * len_gate
            d_dy_dx = (2.0 * arc_amp * u + wave_amp * (math.pi * 1.5) * math.cos(math.pi * u * 1.5 + wave_phase)) * (float(font_size) / wrist_span) * w * arc_mul * len_gate
            tangent_deg = math.degrees(math.atan(d_dy_dx))
        else:
            curve_dy = 0.0
            tangent_deg = 0.0

        ar_dy = 0.55 * ar_dy + 0.45 * rng.uniform(-1.0, 1.0)
        ar_rot = 0.45 * ar_rot + 0.55 * rng.uniform(-1.0, 1.0)
        ar_scale = 0.50 * ar_scale + 0.50 * rng.uniform(-1.0, 1.0)

        if c_type == "kanji":
            rot_mod, dy_mod, scale_add = 0.75, 0.75, 0.015 * w
        elif c_type == "kana":
            rot_mod, dy_mod, scale_add = 1.00, 1.00, -0.015 * w
        elif c_type == "punct":
            rot_mod, dy_mod, scale_add = 1.35, 1.25, 0.030 * w
        else:
            rot_mod, dy_mod, scale_add = 1.00, 1.00, 0.0

        if w > 0.001:
            char_rot = tangent_deg + ar_rot * 2.2 * rot_mod * rot_mul * w
            char_dy = curve_dy + ar_dy * (0.035 * float(font_size)) * dy_mod * dy_mul * w
            char_dx = rng.uniform(-0.025, 0.030) * float(font_size) * dx_mul * w
            char_scale = max(0.85, min(1.15, 1.0 + (ar_scale * 0.035 * scale_mul + scale_add) * w))
        else:
            char_rot = 0.0
            char_dy = 0.0
            char_dx = 0.0
            char_scale = 1.0

        pad_x = max(8, int(cur_font.size * 0.40))
        gw = bbox[2] - bbox[0]
        cw = max(int(round(adv)), gw) + pad_x * 2
        ch = line_h_ref

        tmp_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        tmp_draw = ImageDraw.Draw(tmp_img)
        draw_x = pad_x - bbox[0]
        draw_y = base_y_offset
        tmp_draw.text((draw_x, draw_y), char, fill=(*ink_rgb, base_opacity), font=cur_font)

        glyph_cx = draw_x + (bbox[0] + bbox[2]) * 0.5
        glyph_base_y = base_y_offset + ascent

        if abs(char_rot) > 0.08:
            tmp_img = tmp_img.rotate(
                char_rot, resample=Image.Resampling.BICUBIC, expand=False, center=(glyph_cx, glyph_base_y)
            )

        if abs(char_scale - 1.0) > 0.012:
            new_w = max(2, int(round(cw * char_scale)))
            new_h = max(2, int(round(ch * char_scale)))
            resized = tmp_img.resize((new_w, new_h), resample=Image.Resampling.BICUBIC)
            off_x = int(round((new_w - cw) * (glyph_cx / max(1.0, float(cw)))))
            off_y = int(round((new_h - ch) * (glyph_base_y / max(1.0, float(ch)))))
            tmp_img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            tmp_img.paste(resized, (-off_x, -off_y))

        step_w = max(2, int(round(adv + char_dx)))
        total_w += step_w
        max_h = max(max_h, ch)
        char_images.append((tmp_img, step_w, char_dy))

    if not char_images or total_w <= 0:
        return None

    margin_x = max(40, int(font_size * 1.5))
    margin_y = max(40, int(font_size * 1.0))
    line_canvas = Image.new("RGBA", (total_w + margin_x * 2, max_h + margin_y * 2), (0, 0, 0, 0))

    curr_x = margin_x
    for img_c, step_w, dy in char_images:
        if img_c is not None:
            line_canvas.alpha_composite(img_c, (int(round(curr_x)), int(round(margin_y + dy))))
        curr_x += step_w

    line_canvas = _apply_ink_physics_to_canvas(
        line_canvas, pen_type, bleed_radius, unevenness, glitter, w, rng, np_rng
    )

    raw_tilt = rng.uniform(-2.8, 2.8) * w * tilt_mul if w > 0.001 else 0.0
    if max_tilt_deg is not None:
        limit_deg = max(0.0, float(max_tilt_deg))
        line_tilt = float(np.clip(raw_tilt, -limit_deg, limit_deg))
    else:
        line_tilt = raw_tilt

    if abs(line_tilt) > 0.10:
        line_canvas = line_canvas.rotate(line_tilt, resample=Image.Resampling.BICUBIC, expand=True)

    bbox_tight = line_canvas.getbbox()
    if bbox_tight:
        line_canvas = line_canvas.crop(bbox_tight)

    return line_canvas
