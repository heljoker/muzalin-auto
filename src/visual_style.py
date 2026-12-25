"""Единая визуальная система muzalinAI; рабочие цвета можно переопределять в config.yaml."""

PALETTE = {
    'background': '#101827',
    'surface': '#24344B',
    'accent': '#38BDF8',
    'accent_secondary': '#FF8A65',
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
    if not isinstance(custom, dict):
        raise ValueError('visual_style должен быть объектом конфигурации')
    for key in palette:
        if key not in custom:
            continue
        value = custom[key]
        if not isinstance(value, str) or len(value) != 7 or not value.startswith('#'):
            raise ValueError('Некорректный HEX-цвет visual_style.%s' % key)
        try:
            int(value[1:], 16)
        except ValueError as exc:
            raise ValueError('Некорректный HEX-цвет visual_style.%s' % key) from exc
        palette[key] = value.upper()
    return palette
