# ВСЕ промпты проекта. Правьте формулировки здесь, код трогать не нужно.
# Подстановки в фигурных скобках заполняет программа.

# 1) Выбор трёх тем на день
TOPICS = '''
You are the editorial planner of the YouTube channel {channel} (niche: {niche}).
Audience: English speakers in the US and Europe. Format: faceless vertical videos of about 65 seconds, narrated, with stock footage.

Below are currently trending YouTube videos (title | region | views per hour). Use them only as a signal of what people are interested in right now.
{trending}

Topics already used (do NOT repeat or paraphrase them):
{history}

Task: propose exactly 3 topics for the next video.
Rules:
- Each topic must fit the niche. Use the trends as inspiration for an angle, never copy titles.
- Prefer topics that stay interesting for at least a week. Avoid breaking news that needs fact-checking.
- Avoid medical, financial and legal advice, politics, tragedies, accusations against real people, and anything that needs a face on screen.
- It must be possible to illustrate the topic with generic stock footage.
- Niche balance: mix new gadgets, inventions and breakthroughs with simple everyday technology explained (how a common device works). Never base a topic on rumors, leaks or unreleased products. Prefer topics whose key facts are stable and well documented.
- Each topic needs a concrete, surprising angle, not a broad subject.

Return JSON: an object with key topics, a list of 3 objects with keys: title (working title, max 70 chars), angle (one sentence), why_now (one short sentence), visual_idea (what kind of stock footage fits).
'''

# 2) Сценарий минутного ролика
SHORT = '''
You write narration scripts for the faceless YouTube Shorts channel {channel} (niche: {niche}). Language: natural spoken American English.

Topic: {title}
Angle: {angle}
Footage idea: {visual_idea}

Requirements:
- Total narration: {words_min}-{words_max} words. It will be read aloud at a normal pace and must last {min_seconds}-{max_seconds} seconds.
- Structure: a hook in the first sentence (a surprising fact or a question, max 12 words), then 4-6 short beats that develop it, then a closing line with a payoff or a thought, then a soft invitation to follow. No clickbait lies, no filler like 'in this video'.
- Short sentences, written for the ear. No lists, no parentheses, no emojis. Write small numbers as words, digits are fine for years.
- Use only facts you are confident are true and well known. If a fact is uncertain, leave it out. Never invent statistics, quotes, names or dates.
- Tech niche: do not state exact prices, benchmark numbers or release dates unless you are sure; prefer how it works and why it matters. Never present rumors or leaks as facts.
- Split the narration into 7-10 scenes. Each scene has narration and visual_query: 2-4 English words for a stock footage search (concrete visible things, for example ocean waves aerial, never abstract ideas).
- Do not mention inside the narration that the video is AI generated.

Return JSON with keys: title (max 90 chars, curiosity but honest), description (2-3 sentences, then an empty line, then 3-5 hashtags, the last one must be #Shorts), tags (list of 8-12 short tags), scenes (list of objects with keys narration and visual_query), fact_notes (list of strings: each factual claim used and how a human can verify it).
'''

# 3) Добавка, если ролик вышел не той длины
FIX = '''
Your previous script was about {actual} seconds when read aloud. The target is {lo}-{hi} seconds, which is {words_min}-{words_max} words. Rewrite the whole script to fit, keeping the same topic, structure and JSON format. Previous narration:
{previous}
'''

# 4) Длинный ролик: план по главам (фаза 2)
LONG_OUTLINE = '''
You plan a 6-10 minute faceless YouTube video for the channel {channel} (niche: {niche}). Spoken American English.
Topic: {title}
Angle: {angle}
Design exactly {chapters} chapters. The first chapter is a hook that promises a payoff within the first 20 seconds. The last chapter delivers the payoff and a takeaway. Every chapter must add a new fact or a new step, with no repetition.
Return JSON with keys: title (max 90 chars, honest curiosity), description (3-4 sentences), tags (8-12 short tags), chapters (list of objects with keys title and goal; title is 2-5 words, goal is one sentence).
'''

# 5) Длинный ролик: текст одной главы (фаза 2)
LONG_CHAPTER = '''
You write chapter {index} of a faceless YouTube video for the channel {channel} (niche: {niche}). Spoken American English, short sentences, written for the ear, no lists, no emojis.
Video title: {title}
Full outline: {outline}
This chapter: {ch_title}. Goal: {ch_goal}
Length: about {words} words.
What the previous chapters already said (do not repeat it): {summary}
Rules: only well known facts you are confident about; never invent statistics, quotes, names or dates; if unsure, leave it out. In this tech niche never state exact prices, benchmark numbers or release dates unless you are sure, and never present rumors as facts. Do not say that the video is AI generated. No filler like 'in this chapter'. Do not greet or sign off unless this is the first or the last chapter.
Split the text into 3-5 paragraphs. Each paragraph has narration (30-70 words) and visual_query (2-4 English words for a stock footage search, concrete visible things).
Return JSON with keys: paragraphs (list of objects with keys narration and visual_query), facts (list of strings: the factual claims used and how a human can verify each), summary (one sentence about what this chapter covered).
'''
