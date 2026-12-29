"""Единая визуальная система muzalinAI; рабочие цвета можно переопределять в config.yaml."""

PALETTE = {
    'background': '#101827',
    'surface': '#24344B',
    'accent': '#38BDF8',
    'accent_secondary': '#FF8A65',
    'text': '#F3F6FB',
    'muted': '#94A3B8',
}

ANIME_IMAGE_STYLE = (
    'Cinematic anime-inspired technical illustration, midnight navy #101827 and slate #24344B, '
    'cyan #38BDF8 for active signals and coral #FF8A65 for a fault, with warm practical light for contrast.'
)

ANIME_ART_DIRECTION = (
    'For an illustrative establishing shot or a device close-up, optionally set art_direction to brand_anime. '
    + ANIME_IMAGE_STYLE + ' '
    'Keep the subject large, preserve caption space, and use a relevant new view across 1–3 second beats. '
    'Keep real footage when it supplies evidence and use a technical cutaway for an exact mechanism.'
)

ZIGBEE_CUTAWAY = (
    'Use mechanism zigbee_mesh only in a dedicated animated or infographic explanation of a Zigbee mesh: '
    'a wireless wall switch sends to a lamp receiver, its first router goes offline, a second powered router '
    'provides an alternate path, and the lamp turns on after delivery. Keep that order in one scene of '
    'at least eight spoken seconds. Do not imply that the battery switch relays or that the radio paths '
    'are wires. Do not give measured times or imply guaranteed failover.'
)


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
