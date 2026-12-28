"""Post-TTS shot planning. Storyboard indices are zero-based and half-open."""
from hashlib import sha256
import math
import re


def normalize(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


def plan(words, duration, storyboard, fallback_query=""):
    """Keep the audio clock intact. Use only word boundaries and verified spans."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("positive measured audio duration required")
    try:
        valid = bool(words) and all(
            word.strip() and (words[i-1][2] if i else 0) <= start < end <= duration
            for i, (word, start, end) in enumerate(words))
    except (TypeError, ValueError, AttributeError):
        valid = False
    if not valid:
        return [dict(start=0, end=duration, phrase="", query=fallback_query, prompt=None)]

    def beat(first, last, query, prompt=None):
        return dict(start=words[first][1] if first else 0,
                    end=words[last][1] if last < len(words) else duration,
                    phrase=" ".join(row[0] for row in words[first:last]), query=query, prompt=prompt)

    cursor, output, seen = 0, [], set()
    for shot in storyboard if isinstance(storyboard, list) else []:
        if not isinstance(shot, dict):
            break
        first, last = shot.get("first"), shot.get("last")
        fields = [shot.get(key) for key in ("object", "action", "framing", "effect")]
        if (type(first) is not int or type(last) is not int or first != cursor
                or not first < last <= len(words)
                or not all(isinstance(x, str) and normalize(x) for x in fields)):
            break
        subject, action, framing, effect = (x.strip() for x in fields)
        signature = normalize(f"{subject} {action} {effect}")
        candidate = beat(first, last, f"{subject} {action}",
                         f"{framing} of {subject}. Show {action}, with {effect} visible. No text overlay.")
        if (signature in seen or not 1 <= candidate["end"] - candidate["start"] <= 3
                or normalize(candidate["phrase"]) != normalize(str(shot.get("phrase", "")))):
            break
        seen.add(signature)
        candidate["typography"] = shot.get("typography")
        output.append(candidate)
        cursor = last
    if cursor == len(words):
        return output

    first, output = 0, []
    for index, (word, _, _) in enumerate(words[:-1], 1):
        candidate = beat(first, index, fallback_query)
        if (word.endswith((".", "!", "?", ";", ",", ":"))
                and candidate["end"] - candidate["start"] >= 1
                and duration - candidate["end"] >= 1):
            output.append(candidate)
            first = index
    return [*output, beat(first, len(words), fallback_query)]


class ShotAssets:
    """Reject repeated canonical source IDs or identical content."""
    def __init__(self):
        self.sources = set()
        self.digests = set()

    def claim(self, source_id, content):
        if not source_id or not content:
            return False
        digest = sha256(content).hexdigest()
        if source_id in self.sources or digest in self.digests:
            return False
        self.sources.add(source_id)
        self.digests.add(digest)
        return True
