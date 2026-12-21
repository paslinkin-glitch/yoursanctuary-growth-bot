"""Local visual shortlist before the existing two-decision review."""
from itertools import product
from pathlib import Path
from urllib.parse import urlsplit
from statistics import mean
import re
import subprocess

from PIL import ImageStat


def signature(cache, clip, duration):
    length = min(clip.duration - .12, duration)
    if length < 1:
        raise ValueError("short clip")
    strip, _ = cache.sample(Path(clip.local_path), max(0., (clip.duration-length-.1)*.15), length)
    # Three actual 9:16 images, including the centre where objects usually appear.
    frames = []
    for x in (0, 180, 360):
        frame = strip.crop((x, 0, x+180, 320))
        grey = ImageStat.Stat(frame.convert("L"))
        r, g, b = ImageStat.Stat(frame).mean
        centre = ImageStat.Stat(frame.crop((38, 75, 142, 268)).convert("L")).mean[0]
        frames.append((grey.mean[0], grey.stddev[0], r-b, g-(r+b)/2,
                       ImageStat.Stat(frame.convert("HSV")).mean[1], centre))
    return frames


def distance(left, right):
    return sum(w*abs(a-b) for w,a,b in zip((1,.7,.8,.5,.55,.8),left,right))/255


def transition(left, right, features, linked):
    a,b = features[left.sha256], features[right.sha256]
    gap = .6*distance(a[-1],b[0]) + .4*mean(distance(x,y) for x,y in zip(a,b))
    if not linked:
        return gap
    same = left.provider == right.provider
    series = same and left.series_id and left.series_id == right.series_id
    author = same and left.author and left.author.casefold() == right.author.casefold()
    mismatch = 0
    for group in ("white black red blue green", "ceramic metal glass"):
        def tags(clip):
            return set(group.split()) & set(re.findall("[a-z]+", (clip.title+" "+clip.description).lower()))
        x,y = tags(left),tags(right)
        if len(x)==len(y)==1 and x!=y:
            mismatch += .75
    return 2*gap + mismatch - (.85 if series else .35 if author else 0)


def shortlist(pools, scenes, linked, seconds, cache, report):
    features, groups = {}, []
    for scene, candidates in zip(scenes, pools):
        group = []
        for clip in candidates:
            try:
                features[clip.sha256] = signature(cache,clip,scene["seconds_hint"])
            except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
                continue
            group.append(clip)
        if not group:
            raise RuntimeError("No decodable source for "+scene["role"])
        groups.append(group)
    def cost(seq):
        return (sum(transition(seq[i-1], seq[i], features, i in linked)
                    for i in range(1,len(seq)))
                + sum(.06*groups[i].index(c) for i,c in enumerate(seq)))
    def distinct_pages(seq):
        origins = [urlsplit(getattr(c, "page_url", "") or "") for c in seq]
        keys = [(o.hostname.removeprefix("www."), o.path.rstrip("/")) for o in origins if o.hostname]
        return len(keys) == len(set(keys))
    viable = [seq for seq in product(*groups) if len({c.sha256 for c in seq}) == len(seq)
              and distinct_pages(seq)
              and sum(int((c.duration-.12)*30) for c in seq)>=seconds*30]
    if not viable:
        raise RuntimeError("Insufficient verified footage")
    viable.sort(key=cost)
    best = viable[0]
    # A spare must be usable without changing the other scenes.
    spares = [[] for _ in groups]
    for seq in viable[1:]:
        diff = [i for i,c in enumerate(seq) if c.sha256 != best[i].sha256]
        if len(diff)==1:
            i = diff[0]
            spares[i].append(seq[i])
    report["collection"] = dict(counts=list(map(len,groups)), combinations=len(viable),
                                linked_rows=sorted(i+1 for i in linked), sampled=len(features))
    return list(best),spares
