"""
InstantFilmFrame 内部レンダリングエンジンサブパッケージ (NumPy + Pillow のみ、ComfyUI 非依存)。
"""
from .framing import (
    CROP_ANCHOR_OFFSETS,
    _align_dimension,
    _extract_subject_region,
    _crop_and_fit_window,
)
from .emulation import _apply_instant_emulation
from .paper import (
    _norm_std,
    _generate_smooth_field,
    _generate_coated_micro_emboss,
    _generate_scanned_instant_paper,
    _composite_text_with_paper_grain,
)
from .typography import (
    _get_font_supported_chars,
    _get_font_by_file,
    _measure_char_width,
    _measure_text_width,
    _classify_char,
    _auto_fit_font_and_text,
    _render_handwritten_text_layer,
)
from .layout import (
    _resolve_render_params,
    _compute_frame_geometry,
    _build_inner_window_mask,
    _build_outer_card_mask,
    _build_window_shadow,
    _render_chin_text_layers,
)

__all__ = [
    "CROP_ANCHOR_OFFSETS",
    "_align_dimension",
    "_extract_subject_region",
    "_crop_and_fit_window",
    "_apply_instant_emulation",
    "_norm_std",
    "_generate_smooth_field",
    "_generate_coated_micro_emboss",
    "_generate_scanned_instant_paper",
    "_composite_text_with_paper_grain",
    "_get_font_supported_chars",
    "_get_font_by_file",
    "_measure_char_width",
    "_measure_text_width",
    "_classify_char",
    "_auto_fit_font_and_text",
    "_render_handwritten_text_layer",
    "_resolve_render_params",
    "_compute_frame_geometry",
    "_build_inner_window_mask",
    "_build_outer_card_mask",
    "_build_window_shadow",
    "_render_chin_text_layers",
]
