from visual_style import ANIME_ART_DIRECTION, ANIME_IMAGE_STYLE, ZIGBEE_CUTAWAY

# ВСЕ промпты проекта. Правьте формулировки здесь, код трогать не нужно.
# Подстановки в фигурных скобках заполняет программа.

def visual_brief(cfg):
    if (cfg.get('video_sources') or {}).get('brand_anime_only') is True:
        return ('Use original anime technical illustrations and animated diagrams only. '
                'Use visual_type animated or infographic. Show a concrete object, its action and the visible result. '
                'Keep the object large and leave space for captions. ' + ANIME_IMAGE_STYLE)
    return 'Use visual_type realistic, animated or infographic. ' + ANIME_ART_DIRECTION


OPENINGS = """
Before writing narration, draft three distinct, truthful opening sentences: a surprising result, a question and a contrast.
Start each with a relevant number. For news use a quantity in article_text with its original units and meaning.
Rank by evidence, specificity and curiosity. Return opening_options as an array of the three strings, best first.
Begin the first spoken paragraph verbatim with opening_options[0]. Do not read the alternatives aloud.
"""

# 1) Выбор пяти тем. Блок {format_block} зависит от формата (шортс или длинное видео)
TOPICS = '''
You are the editorial planner of the YouTube channel {channel} (niche: {niche}).
Audience: English speakers in the US and Europe. Faceless narrated videos.
{visual_brief}
{format_block}

Currently trending tech videos on YouTube (title | region | views per hour). Use them only as a signal of what people are interested in right now.
{trending}

Fresh tech news from the last days (numbered). A topic may be built on one of these items:
{news}

Topics already used or recently offered (do NOT repeat or paraphrase them):
{history}

Task: propose exactly 5 topics for the next video.
Rules:
- Each topic must fit the niche. Use the trends as inspiration for an angle, never copy titles.
- Mix: if the news list has a suitable item, base ONE topic on it (set source_id to its number). The other topics are evergreen: simple everyday technology or a famous invention explained (source_id = null).
- A news-based topic may only use facts that appear in the news item itself. Never base a topic on rumors, leaks or unreleased products.
- Evergreen topics must rest on stable, well documented facts.
- Avoid medical, financial and legal advice, politics, tragedies, accusations against real people, and anything that needs a face on screen.
- Choose a subject whose mechanism can be shown accurately in a short visual sequence.
- Each topic needs a concrete, surprising angle, not a broad subject.
- The visual_idea must describe one physical object, its action and the visible result, matching visual_type.

Return JSON: an object with key topics, a list of exactly 5 objects with keys: title (working title, max 70 chars), angle (one sentence), why_now (one short sentence), visual_type (follow the visual brief), visual_idea (one sentence showing object, action, result), source_id (number of the news item or null).
'''

FORMAT_SHORT = ('Format: vertical YouTube Shorts of 62-90 seconds. Each topic must be ONE narrow idea that can be told '
                'in 155-195 words: one surprising fact or one mechanism explained simply, with a hook. Not a broad subject.')

FORMAT_LONG = ('Format: horizontal YouTube videos of 6 to 10 minutes (about 1200 words, exactly 6 chapters). Each topic must be broad enough '
               'for six chapters that each add something new: a full explanation of how a technology works, its history and '
               'why it matters, or a deep comparison. Never a single fact that fits in one minute.')

# 2) Сценарий минутного ролика
SHORT = '''
You write narration scripts for the faceless YouTube Shorts channel {channel} (niche: {niche}). Language: natural spoken American English.

Topic: {title}
Angle: {angle}
Visual idea: {visual_idea}
Suggested visual treatment (subject to the visual brief): {visual_type}

{source_block}

Requirements:
- Total narration: {words_min}-{words_max} words. It will be read aloud at a normal pace and must last {min_seconds}-{max_seconds} seconds.
- The FIRST spoken word must be a compelling, topic-relevant number, written as digits or an English number word. The opening hook must begin with that number and immediately make a specific, truthful promise or reveal. The number must be verifiable or an honest count inherent to the explanation; never invent statistics for impact.
- Use exactly one opening_hook scene, and it must be scene 1. Its first sentence starts with the number.
- Use exactly one mid_hook scene. Its narration starts with a fresh curiosity gap, surprising consequence, challenging question or meaningful reveal. Place the start of this scene within 24-36 seconds (prefer 28-32) into the spoken video; aim for roughly 80-90 spoken words before it, then let actual voice timing determine the final position.
- Finish with exactly two scenes: audience_question followed by final_cta. The audience_question asks viewers a specific, thoughtful question connected to the topic and their everyday lives, explicitly inviting replies in the comments. The final_cta is the final spoken scene and explicitly asks viewers to like the video, subscribe to the channel, and share it with friends.
- All other scenes use role body. Do not merge the audience question and final CTA into one scene. Do not add a sign-off after the CTA.
- No clickbait lies, unsupported claims, filler, or generic engagement bait. The question must genuinely relate to the topic.
- Short sentences, written for the ear. No lists, no parentheses, no emojis. Write small numbers as words except the mandatory first number, which may be digits or words.
- {fact_rule}
- Tech niche: do not state exact prices, benchmark numbers or release dates unless the source material above gives them; prefer how it works and why it matters. Never present rumors or leaks as facts.
- {visual_brief}
- Split the narration into 7-10 scenes. Each scene has role (opening_hook, body, mid_hook, audience_question, or final_cta), narration, visual_type (follow the visual brief), and visual_query: 2-4 concrete English words identifying the object and action.
- Do not mention inside the narration that the video is AI generated.

- Optional mechanism: use piston_compression only when the narration says piston, cylinder, and compress. Use belt_drive only when narration says belt, pulley, and turn. Use heat_pump_cycle for a heating-mode heat pump and refrigerant circuit. Use capacitive_touch only for a mutual-capacitance phone touchscreen or touch screen, naming electrodes and how touch changes the received coupling. Use optical_fiber when explaining how light travels through the core or reaches a receiver. Use infographic or animated for these cutaways. Repeat the specific part and action in each cutaway narration. Omit mechanism for all other scenes. Show the physical action and result in narration.
''' + ZIGBEE_CUTAWAY + '''
For opening_hook, storyboard is required. For other scenes without a supported mechanism, storyboard is optional. Use storyboard as a list of short sequential visual beats covering the whole scene verbatim. Each beat has integer first and last (zero-based, last exclusive, indexing spoken words), phrase (the exact contiguous spoken phrase), object, action, framing and effect (visible result). Choose natural phrase boundaries that target 1–3 seconds of speech. Show a different subject, action or result in each beat. Do not invent details or repeat a visual. Only for a two-to-four-word spoken sequence or a short phrase with a meaningful number, optionally set typography to sequence or emphasis. Prefer physical imagery for mechanisms and actions.
''' + OPENINGS + '''
Return JSON with keys: opening_options, title (max 90 chars, curiosity but honest), description (2-3 sentences that naturally use the 5 SEO phrases, then an empty line, then 3-5 hashtags, the last one must be #Shorts), keywords (exactly 5 SEO keyword phrases), tags (list of 8-12 YouTube tags), scenes (list of objects with keys role, narration, visual_query and visual_type and optional mechanism, storyboard or art_direction), fact_notes (strings for manual checking, never claim a fact was verified).
'''

# 3) Добавка, если ролик вышел не той длины
FIX = '''
Your previous script was about {actual} seconds when read aloud. The target is {lo}-{hi} seconds, which is {words_min}-{words_max} words. Rewrite the whole script to fit while preserving: a numbered first-word opening_hook, one mid_hook at 24-36 seconds, a final audience_question explicitly inviting comments, and a final_cta asking viewers to like, subscribe and share. Keep all role labels and JSON format. Never invent the opening number. Previous narration:
{previous}
'''

# 4) Длинный ролик: план по главам
LONG_OUTLINE = '''
You plan a 6-10 minute faceless YouTube video for the channel {channel} (niche: {niche}). Spoken American English.
Topic: {title}
Angle: {angle}
Preferred visual treatment: {visual_type}
{source_block}
Design exactly {chapters} chapters. The first spoken word of the first chapter must be a compelling, topic-relevant number (digits or an English number word), followed by a truthful hook and a concrete payoff promised within the first 20 seconds. A second distinct mid-hook must begin around the halfway point of the full video's actual narration, not at a fixed timestamp. The final chapter ends with an audience question that invites comments, followed by a separate final CTA asking viewers to like, subscribe and share with friends. Every chapter must add a new fact or step, without repetition.
Return JSON with keys: title (max 90 chars, honest curiosity), description (3-4 sentences that naturally use the 5 SEO phrases), keywords (exactly 5 SEO keyword phrases), tags (8-12 YouTube tags), chapters (list of objects with keys title and goal; title is 2-5 words, goal is one sentence).
'''

# 5) Длинный ролик: текст одной главы
LONG_CHAPTER = '''
You write chapter {index} of a faceless YouTube video for the channel {channel} (niche: {niche}). Spoken American English, short sentences, written for the ear, no lists, no emojis.
Video title: {title}
Overall visual direction: {visual_type}
Full outline: {outline}
This chapter: {ch_title}. Goal: {ch_goal}
Length: about {words} words.
Required structural roles for this chapter: {structure_rule}
What the previous chapters already said (do not repeat it): {summary}
{source_block}
Across the full video, blend realistic footage, animated explanations and infographic-style scenes where they improve understanding; do not force irrelevant visuals. Rules: {fact_rule} In this tech niche never state exact prices, benchmark numbers or release dates unless the source material above gives them, and never present rumors as facts. Do not say that the video is AI generated. No filler like 'in this chapter'. Do not greet or sign off unless this is the first or the last chapter.
Split the text into 3-5 paragraphs. Each paragraph has role (opening_hook, body, mid_hook, audience_question, or final_cta), narration (30-70 words), visual_type (realistic, animated, or infographic), and visual_query (2-4 English words for concrete visible things). Use each named non-body role from the required structure exactly once; all remaining paragraphs use role body. The first spoken token of opening_hook must be a truthful, topic-relevant number. For chapter 1, begin with the numbered opening_hook and use body paragraphs after it. Put the single mid_hook at the very beginning of chapter 4, targeting approximately 50% of the full video's spoken duration; use body paragraphs after it. Do not put the mid_hook in chapter 1 or any other chapter. End the final chapter with audience_question then final_cta; the CTA must be the last spoken words.
''' + ANIME_ART_DIRECTION + '\n' + ZIGBEE_CUTAWAY + '''
For a paragraph without a supported mechanism, optionally add a storyboard list of sequential 1–3 second spoken beats. Use zero-based first and last (exclusive) word indices and exact phrase plus object, action, framing and effect. Keep the narration unchanged.
Return JSON with keys: paragraphs (list of objects with keys role, narration, visual_query and visual_type, and optional mechanism, art_direction or storyboard), facts (list of strings: the factual claims used and how a human can verify each), summary (one sentence about what this chapter covered).
'''
