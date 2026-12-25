"""Единая визуальная система muzalinAI. Акцентный цвет намеренно настраиваемый."""

PALETTE = {
    'background': '#101827',
    'surface': '#24344B',
    'accent': '#38BDF8',
    'text': '#F3F6FB',
    'muted': '#94A3B8',
}

def ass_colour(hex_color):
    value = hex_color.lstrip('#')
    if len(value) != 6:
        raise ValueError('Ожидается HEX-цвет формата #RRGGBB')
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return '&H00%02X%02X%02X' % (b, g, r)

def ffmpeg_colour(hex_color):
    value = hex_color.lstrip('#')
    if len(value) != 6 or any(c not in '0123456789abcdefABCDEF' for c in value):
        raise ValueError('Ожидается HEX-цвет формата #RRGGBB')
    return '0x' + value


def get_palette(cfg=None):
    palette = dict(PALETTE)
    custom = (cfg or {}).get('visual_style') or {}
    for key in palette:
        value = custom.get(key)
        if isinstance(value, str) and len(value) == 7 and value.startswith('#'):
            try:
                int(value[1:], 16)
                palette[key] = value.upper()
            except ValueError:
                raise ValueError('Некорректный HEX-цвет visual_style.%s' % key)
    return palette
