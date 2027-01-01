"""Original, dependency-free animated technical backgrounds for missing footage."""
from visual_style import ffmpeg_colour

FPS = 30
RICH_FRAMES = 12 * FPS
ZIGBEE_FRAMES = 8 * FPS


def background_filters(width, height, palette, index, scene=None):
    """Return a lavfi source and video filter; no text, media files or API calls.

    Motion is calculated on a small RGB canvas and upscaled before drawing
    crisp grid/circuit lines. This keeps CPU use down at 1080p.
    """
    # Render gradients at 1/10 resolution; the line work is full resolution.
    w, h = max(32, width // 10), max(32, height // 10)
    w, h = w + w % 2, h + h % 2
    bg = ffmpeg_colour(palette['background'])
    surface = ffmpeg_colour(palette['surface'])
    accent = ffmpeg_colour(palette['accent'])
    coral = ffmpeg_colour(palette.get('accent_secondary', '#FF8A65'))
    scene = scene or {}
    template = scene.get('visual_template') or {
        'opening_hook': 'focus', 'mid_hook': 'signal',
        'audience_question': 'dialogue', 'final_cta': 'dialogue',
    }.get(scene.get('role'))
    muted = ffmpeg_colour(palette.get('muted', palette['surface']))
    variant = index % 3
    phase = variant * 2.0944
    # A broad drifting spotlight and a thin soft diagonal light sweep.
    cx = '(.50+.24*sin(T*.65+%.4f))' % phase
    cy = '(.42+.13*cos(T*.45+%.4f))' % phase
    glow = 'exp(-7*((X/W-%s)^2+(Y/H-%s)^2))' % (cx, cy)
    sweep = 'max(0,1-abs(X/W+.42*Y/H-(.65+.33*sin(T*.55+%.4f)))*7)' % phase

    def rgb(col):
        return tuple(int(col[i:i + 2], 16) for i in (2, 4, 6))

    # A subtle expanding halo frames centred captions. Its radius is based
    # on the shorter canvas side so it remains circular in both orientations.
    scale_x, scale_y = width / min(width, height), height / min(width, height)
    radial = 'sqrt(((X/W-.5)*%.4f)^2+((Y/H-.49)*%.4f)^2)' % (scale_x, scale_y)
    ring = 'max(0,1-abs(%s-(.39+.035*sin(T*.8+%.4f)))*20)' % (radial, phase)

    channels = []
    for name, a, b, c in zip('rgb', rgb(bg), rgb(surface), rgb(accent)):
        # Combine equal glow terms to avoid evaluating the same exponential twice.
        expr = '%.4f+%.4f*%s+(%d-%d)*(.075*%s+.045*%s)' % (
            a + .15 * (b-a), .72 * (b-a) + .12 * (c-a), glow, c, a, sweep, ring)
        channels.append("%s='clip(%s,0,255)'" % (name, expr))
    source = 'color=c=%s:s=%dx%d:r=%d' % (bg, w, h, FPS)
    filters = ['format=gbrp', 'geq=' + ':'.join(channels),
               'scale=%d:%d:flags=bilinear' % (width, height), 'format=yuv420p', 'setsar=1']
    # An uncovered opening is a caption backdrop, without empty diagram frames.
    if scene.get('_opening_subject') is not None:
        return source, ','.join(filters)
    grid = max(24, min(width, height) // 12)
    filters.append('drawgrid=w=%d:h=%d:t=1:c=%s@0.19' % (grid, grid, muted))

    def box(x, y, bw, bh, colour, alpha, thickness='fill'):
        # All coordinates are relative to the final canvas, for both ratios.
        filters.append('drawbox=x=%d:y=%d:w=%d:h=%d:c=%s@%.2f:t=%s' %
                       (round(width*x), round(height*y), max(1, round(width*bw)),
                        max(1, round(height*bh)), colour, alpha, thickness))

    # Sparse abstract circuitry, not a fake factual diagram. Keep the caption
    # zone uncluttered; avoid labels, narration and distracting decorations.
    box(.065, .085, .87, .48, surface, .58, 2)
    box(.065, .085, .16, .004, accent, .86)
    box(.065, .085, .003, .055, accent, .86)
    box(.78, .561, .155, .003, accent, .55)
    box(.932, .512, .003, .052, accent, .55)
    if template == 'focus':
        # Frame the number in the kinetic caption, leaving its centre clear.
        for x, edge, colour in ((.17, .17, coral), (.71, .827, accent)):
            box(x, .155, .12, .005, colour, .94)
            box(edge, .155, .003, .095, colour, .94)
            for n in range(5):
                box(x + n * .028, .285, .006, .018 if n % 2 else .032, colour, .65)
    elif template in ('signal', 'timeline'):
        box(.16, .235, .68, .004, accent, .63)
        for n in range(5):
            x = .16 + n * .17
            colour = coral if n == 2 else accent
            box(x - .018, .215, .036, .044, surface, 1)
            box(x - .018, .215, .036, .044, colour, .95, 2)
            if template == 'signal':
                box(x - .002, .175 if n % 2 else .26, .004, .04, colour, .8)
    elif template == 'comparison':
        # Equal-sized panels avoid implying invented numerical differences.
        for x, colour in ((.13, accent), (.53, coral)):
            box(x, .16, .34, .18, colour, .65, 2)
            box(x, .16, .09, .008, colour, .99)
    elif template == 'dialogue':
        for x, y, colour in ((.27, .14, accent), (.51, .235, coral)):
            box(x, y, .22, .09, colour, .8, 2)
            for n in range(3):
                box(x + .065 + n * .04, y + .04, .01, .01, colour, .9)
    elif variant == 0:
        box(.14, .16, .52, .23, muted, .25, 2)
        box(.14, .16, .18, .004, accent, .62)
        box(.66, .26, .19, .004, accent, .40)
        box(.844, .26, .004, .13, accent, .40)
        box(.70, .412, .15, .018, surface, .8)
    elif variant == 1:
        box(.15, .20, .002, .26, accent, .65)
        box(.15, .20, .55, .003, accent, .65)
        box(.70, .20, .003, .12, accent, .65)
        box(.38, .32, .323, .003, muted, .40)
        box(.38, .32, .003, .14, muted, .40)
        box(.15, .46, .23, .004, accent, .65)
        box(.76, .40, .09, .062, accent, .45, 2)
    else:
        box(.22, .14, .54, .36, surface, .65, 2)
        box(.27, .19, .43, .26, muted, .34, 2)
        box(.27, .19, .17, .003, accent, .76)
        box(.53, .447, .17, .003, accent, .76)
        box(.14, .30, .07, .004, accent, .48)
        box(.77, .30, .09, .004, accent, .48)
    return source, ','.join(filters)
