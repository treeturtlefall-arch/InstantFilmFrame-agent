"""InstantFilmFrame 描画エンジン（ピン留め同梱）ローダ。

同梱エンジンはパッケージ相対インポート（`from .engine import ...` 等）に対応しているため、
`sys.path` を汚染せずパッケージ経由で読み込むことでトップレベル名（特に `engine`）の
モジュール衝突を防ぐ。同梱ファイル自体は改変しない（UPSTREAM.md 参照）。
"""
from __future__ import annotations

import functools
import hashlib
import sys
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
FONTS_DIR = ENGINE_DIR / "fonts"


def ensure_path() -> Path:
    """エンジンのフォルダを sys.path へ（重複挿入はしない）。"""
    p = str(ENGINE_DIR)
    if p not in sys.path:
        sys.path.insert(0, p)
    return ENGINE_DIR


@functools.lru_cache(maxsize=1)
def load():
    """(instant_config, instant_frame) を返す。"""
    from . import instant_config, instant_frame

    return instant_config, instant_frame


# 改行コードの差 (CRLF/LF) をハッシュに持ち込まないテキストファイルの拡張子。
# エンジンの実体 (.py) だけでなく、同梱テキスト (LICENSE 等の .txt) も対象にする。
# Windows (CRLF チェックアウト) と Linux/macOS (LF) で doctor の結果が
# 一致しない事故を防ぐため、マニフェスト側のハッシュも LF 正規化後の値で持つ。
TEXT_SUFFIXES = {".py", ".txt", ".md", ".json"}


def engine_file_sha256(path: Path) -> str:
    """エンジン同梱ファイルの SHA-256 を計算する。
    テキストファイルの場合は CRLF/LF の差分を排除して正規化する。
    """
    if not path.is_file():
        return "missing"
    data = path.read_bytes()
    if path.suffix.lower() in TEXT_SUFFIXES:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()
