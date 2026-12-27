"""Hoja imprimible del marcador ArUco (A4 a 150 ppp)."""

from __future__ import annotations

import io
import math

from PIL import Image, ImageDraw, ImageFont

from .tracker import ARUCO_DICTIONARY_NAME, generate_marker_bitmap

DPI = 150
PAGE_W, PAGE_H = 1240, 1754  # A4 @ 150 dpi


def _font(size: int) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=int(size))
    except TypeError:  # pragma: no cover - Pillow antiguo
        return ImageFont.load_default()


def _center_text(draw: ImageDraw.ImageDraw, y: int, text: str, font: ImageFont.ImageFont, fill: tuple[int, int, int], stroke_width: int = 0) -> None:
    bbox = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    width = bbox[2] - bbox[0]
    draw.text(((PAGE_W - width) / 2 - bbox[0], y), text, font=font, fill=fill, stroke_width=stroke_width, stroke_fill=fill)


def generate_marker_sheet_png(marker_id: int = 0) -> bytes:
    """Genera una hoja A4 lista para imprimir con el marcador y una flecha de frente."""
    marker_id = int(marker_id)
    bg = (247, 245, 240)
    ink = (24, 29, 36)
    muted = (96, 106, 120)
    orange = (255, 138, 61)
    teal = (32, 148, 136)
    img = Image.new("RGB", (PAGE_W, PAGE_H), bg)
    draw = ImageDraw.Draw(img)

    # Cabecera
    draw.rectangle((0, 0, PAGE_W, 18), fill=orange)
    draw.text((92, 72), "BARREDORA OS", font=_font(26), fill=orange, stroke_width=1, stroke_fill=orange)
    draw.text((92, 108), "Marcador ArUco", font=_font(64), fill=ink, stroke_width=1, stroke_fill=ink)
    draw.text(
        (92, 192),
        f"{ARUCO_DICTIONARY_NAME}  ·  ID {marker_id}  ·  Hoja A4 a 150 ppp",
        font=_font(26),
        fill=muted,
    )
    draw.line((92, 238, PAGE_W - 92, 238), fill=(214, 210, 202), width=2)

    # Flecha de frente
    cx = PAGE_W // 2
    arrow_top, arrow_base = 292, 366
    draw.polygon(
        [(cx, arrow_top), (cx - 58, arrow_base), (cx - 20, arrow_base), (cx - 20, arrow_base + 8),
         (cx + 20, arrow_base + 8), (cx + 20, arrow_base), (cx + 58, arrow_base)],
        fill=orange,
    )
    _center_text(draw, 392, "FRENTE DEL ROBOT", _font(30), orange, stroke_width=0)
    _center_text(draw, 432, "El marcador debe quedar con esta flecha apuntando hacia adelante.", _font(22), muted)

    # Zona de recorte (blanco con borde discontinuo)
    cut_size = 812
    cut_x0 = (PAGE_W - cut_size) // 2
    cut_y0 = 512
    draw.rounded_rectangle((cut_x0, cut_y0, cut_x0 + cut_size, cut_y0 + cut_size), radius=26, fill=(255, 255, 255), outline=(205, 201, 193), width=2)

    marker_px = 704
    marker = generate_marker_bitmap(marker_id, marker_px, border_bits=1)
    marker_img = Image.fromarray(marker, mode="L").convert("RGB")
    mx = (PAGE_W - marker_px) // 2
    my = cut_y0 + (cut_size - marker_px) // 2
    img.paste(marker_img, (mx, my))

    # Guías de corte en las esquinas
    gx0, gy0 = cut_x0 - 14, cut_y0 - 14
    gx1, gy1 = cut_x0 + cut_size + 14, cut_y0 + cut_size + 14
    guide = (170, 176, 184)
    for (px, py, dx, dy) in ((gx0, gy0, 1, 1), (gx1, gy0, -1, 1), (gx1, gy1, -1, -1), (gx0, gy1, 1, -1)):
        draw.line((px, py, px + dx * 54, py), fill=guide, width=2)
        draw.line((px, py, px, py + dy * 54), fill=guide, width=2)

    # Instrucciones
    y = 1356
    draw.text((112, y), "Como colocarlo", font=_font(34), fill=ink, stroke_width=1, stroke_fill=ink)
    steps = [
        "1. Imprime al 100 % (sin ajustar a la pagina) en papel mate o adhesivo.",
        "2. Verifica la barra de escala: debe medir exactamente 5 cm.",
        "3. Pega el marcador plano sobre la parte superior de la barredora.",
        "4. Orienta la flecha naranja hacia el frente real del robot.",
        "5. Mantenlo limpio, sin brillos fuertes ni dobleces.",
    ]
    font_step = _font(25)
    for i, step in enumerate(steps):
        draw.text((112, y + 54 + i * 40), step, font=font_step, fill=(52, 61, 72))

    draw.line((112, 1622, PAGE_W - 112, 1622), fill=(224, 220, 212), width=2)

    # Nota de seguridad (izquierda)
    draw.ellipse((112, 1648, 124, 1660), fill=teal)
    draw.text((136, 1640), "Un solo ID por robot.", font=_font(22), fill=muted)
    draw.text((136, 1670), "La camara debe verlo completo y nitido.", font=_font(22), fill=muted)
    draw.text((136, 1700), "Mide 12,7 cm por lado (incluido el borde negro).", font=_font(20), fill=muted)

    # Barra de escala de 5 cm (derecha)
    bar_w = int(round(5.0 / 2.54 * DPI))  # 295 px
    bar_y = 1672
    bar_x0 = PAGE_W - 112 - bar_w
    draw.text((bar_x0, bar_y - 42), "5 cm", font=_font(24), fill=ink)
    draw.rectangle((bar_x0, bar_y, bar_x0 + bar_w, bar_y + 18), fill=ink)
    draw.rectangle((bar_x0 + bar_w // 2, bar_y, bar_x0 + bar_w, bar_y + 18), fill=bg, outline=ink, width=3)
    draw.text((bar_x0, bar_y + 28), "Control de escala", font=_font(19), fill=muted)

    out = io.BytesIO()
    img.save(out, format="PNG", dpi=(DPI, DPI), optimize=True)
    return out.getvalue()
