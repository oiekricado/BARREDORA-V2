"""Hoja imprimible del marcador ArUco (A4 a 150 ppp, tamaño configurable)."""

from __future__ import annotations

import io

from PIL import Image, ImageDraw, ImageFont

from .tracker import ARUCO_DICTIONARY_NAME, generate_marker_bitmap

DPI = 150
PAGE_W, PAGE_H = 1240, 1754  # A4 @ 150 dpi
MIN_SIZE_CM = 8.0
MAX_SIZE_CM = 18.0
DEFAULT_SIZE_CM = 15.0


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=int(size))
    except TypeError:  # pragma: no cover - Pillow antiguo
        return ImageFont.load_default()


def _center_text(
    draw: ImageDraw.ImageDraw,
    y: int,
    text: str,
    font: ImageFont.ImageFont,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
) -> None:
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    width = bbox[2] - bbox[0]
    draw.text(((PAGE_W - width) / 2 - bbox[0], y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=fill)


def _size_text(size_cm: float) -> str:
    text = f"{float(size_cm):.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",")


def generate_marker_sheet_png(marker_id: int = 0, size_cm: float = DEFAULT_SIZE_CM) -> bytes:
    """Genera una hoja A4 con el marcador al tamaño físico solicitado (8–18 cm)."""
    marker_id = int(marker_id)
    size_cm = max(MIN_SIZE_CM, min(MAX_SIZE_CM, float(size_cm)))
    size_txt = _size_text(size_cm)

    bg = (247, 245, 240)
    ink = (24, 29, 36)
    muted = (96, 106, 120)
    orange = (255, 138, 61)
    guide = (170, 176, 184)

    img = Image.new("RGB", (PAGE_W, PAGE_H), bg)
    draw = ImageDraw.Draw(img)

    # ------------------------------------------------------------------ cabecera
    draw.rectangle((0, 0, PAGE_W, 16), fill=orange)
    draw.text((92, 48), "BARREDORA OS", font=_font(24), fill=orange, stroke_width=1, stroke_fill=orange)
    draw.text((92, 80), "Marcador ArUco", font=_font(56), fill=ink, stroke_width=1, stroke_fill=ink)
    draw.text(
        (92, 152),
        f"{ARUCO_DICTIONARY_NAME}  ·  ID {marker_id}  ·  Marcador de {size_txt} cm  ·  A4 a 150 ppp",
        font=_font(23),
        fill=muted,
    )
    draw.text(
        (92, 186),
        f"Imprime al 100 % (tamano real). El marcador debe medir {size_txt} cm por lado, borde negro incluido.",
        font=_font(21),
        fill=muted,
    )
    draw.line((92, 224, PAGE_W - 92, 224), fill=(214, 210, 202), width=2)

    # ------------------------------------------------------------ flecha de frente
    cx = PAGE_W // 2
    draw.polygon([(cx, 246), (cx - 54, 304), (cx - 22, 304), (cx - 22, 318), (cx + 22, 318), (cx + 22, 304), (cx + 54, 304)], fill=orange)
    _center_text(draw, 330, "FRENTE DEL ROBOT", _font(28), orange)
    _center_text(draw, 366, "La flecha naranja debe quedar apuntando hacia adelante.", _font(20), muted)

    # ---------------------------------------------------------- marcador a tamaño real
    marker_px = int(round(size_cm / 2.54 * DPI))
    quiet = 42
    cut_size = marker_px + 2 * quiet
    cut_x0 = (PAGE_W - cut_size) // 2
    cut_y0 = 418
    cut_bottom = cut_y0 + cut_size
    draw.rounded_rectangle(
        (cut_x0, cut_y0, cut_x0 + cut_size, cut_bottom),
        radius=24,
        fill=(255, 255, 255),
        outline=(205, 201, 193),
        width=2,
    )

    marker = generate_marker_bitmap(marker_id, marker_px, border_bits=1)
    marker_img = Image.fromarray(marker, mode="L").convert("RGB")
    mx = cut_x0 + (cut_size - marker_px) // 2
    my = cut_y0 + (cut_size - marker_px) // 2
    img.paste(marker_img, (mx, my))

    # Guías de corte
    gx0, gy0 = cut_x0 - 16, cut_y0 - 16
    gx1, gy1 = cut_x0 + cut_size + 16, cut_bottom + 16
    for (px, py, dx, dy) in ((gx0, gy0, 1, 1), (gx1, gy0, -1, 1), (gx1, gy1, -1, -1), (gx0, gy1, 1, -1)):
        draw.line((px, py, px + dx * 48, py), fill=guide, width=2)
        draw.line((px, py, px, py + dy * 48), fill=guide, width=2)

    # ------------------------------------------------------------------- pie
    footer_y = cut_bottom + 28
    steps = [
        "1. Imprime al 100 % (sin ajustar a la pagina) en papel mate o adhesivo.",
        "2. Pega el marcador plano sobre la barredora con la flecha al frente.",
        "3. Verifica la barra de escala: debe medir exactamente 5 cm.",
    ]
    font_step = _font(20)
    for i, step in enumerate(steps):
        draw.text((92, footer_y + i * 30), step, font=font_step, fill=(52, 61, 72))

    # Barra de escala de 5 cm (derecha). 5 cm = 295 px a 150 ppp.
    bar_w = int(round(5.0 / 2.54 * DPI))
    bar_x0 = PAGE_W - 92 - bar_w
    bar_y = footer_y + 24
    draw.text((bar_x0, footer_y - 6), "5 cm", font=_font(23), fill=ink)
    draw.rectangle((bar_x0, bar_y, bar_x0 + bar_w, bar_y + 18), fill=ink)
    draw.rectangle((bar_x0 + bar_w // 2, bar_y, bar_x0 + bar_w, bar_y + 18), fill=bg, outline=ink, width=3)
    draw.text((bar_x0, bar_y + 28), "Control de escala", font=_font(18), fill=muted)

    out = io.BytesIO()
    img.save(out, format="PNG", dpi=(DPI, DPI), optimize=True)
    return out.getvalue()
