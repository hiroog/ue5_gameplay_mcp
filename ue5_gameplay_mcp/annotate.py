# Overlay a normalized coordinate grid on a captured frame.
#
# The labels are the same 0..1 numbers game_mouse takes, so a model can read a
# position off the picture and hand it straight back without doing arithmetic
# against a resolution it cannot see.
# vim:ts=4 sw=4 et:

import io

from PIL import Image, ImageDraw, ImageFont

LINE_DARK = (0, 0, 0, 150)
LINE_LIGHT = (255, 255, 255, 190)
TEXT_FILL = (255, 255, 60, 255)
TEXT_STROKE = (0, 0, 0, 255)


def _font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def add_grid(image_bytes, step=0.1, image_format='jpeg', quality=85):
    """Return `image_bytes` with a labelled normalized grid drawn on it."""
    step = min(0.5, max(0.02, float(step)))

    base = Image.open(io.BytesIO(image_bytes))
    base = base.convert('RGB')
    width, height = base.size

    overlay = Image.new('RGBA', base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = _font(max(11, min(20, width // 70)))

    ticks = []
    value = 0.0
    while value < 1.0 + 1e-6:
        ticks.append(round(value, 4))
        value += step

    for tick in ticks:
        x = min(width - 1, int(round(tick * width)))
        y = min(height - 1, int(round(tick * height)))
        draw.line([(x, 0), (x, height)], fill=LINE_DARK, width=3)
        draw.line([(x, 0), (x, height)], fill=LINE_LIGHT, width=1)
        draw.line([(0, y), (width, y)], fill=LINE_DARK, width=3)
        draw.line([(0, y), (width, y)], fill=LINE_LIGHT, width=1)

    for tick in ticks:
        label = '%.2f' % tick
        x = min(width - 1, int(round(tick * width)))
        y = min(height - 1, int(round(tick * height)))
        # x scale across the top, y scale down the left edge
        draw.text((min(x + 3, width - 30), 2), label, font=font,
                  fill=TEXT_FILL, stroke_width=2, stroke_fill=TEXT_STROKE)
        if tick > 0.0:
            draw.text((2, min(y + 2, height - 16)), label, font=font,
                      fill=TEXT_FILL, stroke_width=2, stroke_fill=TEXT_STROKE)

    composed = Image.alpha_composite(base.convert('RGBA'), overlay).convert('RGB')

    buffer = io.BytesIO()
    if image_format.lower() == 'png':
        composed.save(buffer, format='PNG')
    else:
        composed.save(buffer, format='JPEG', quality=quality)
    return buffer.getvalue()
