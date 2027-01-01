"""
Demo mode (`phantom app serve --demo`): the whole app on made-up data, for building and showing it.

Everything lives in a temp folder that the engine removes at the end. The engine asks this file
for the sheet and Studio, and every job runs it as a harmless script that only prints progress
(and, for an edit or upload, writes to the demo project), so no real command, account, sheet or
folder is ever touched.

    python -m app.demo build                 make the folder, and print {"root": ...}
    python -m app.demo sheet <root>          the sheet's stand-in: a request in, an answer out (JSON)
    python -m app.demo studio <root> <dir>   the channel's numbers, with thumbnails in <dir>
    python -m app.demo job <what> [args]     what a demo job runs
    python -m app.demo render <broll>        a B-roll render that's always on its way, until the folder is gone
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from shared.jsonio import write_json_atomic

NOW = datetime.now().astimezone()


def ago(**kw: float) -> str:
    return (NOW - timedelta(**kw)).isoformat(timespec="minutes")


# ── Projects ──────────────────────────────────────────────────────────────────

LOREM = ("Most people start with the tool and work backwards to the problem. This video does it the other way round: "
         "one real job, done end to end, with every mistake left in so you can see how it gets fixed.")
CHECK = {"checked_at": ago(hours=20), "window_days": 2, "needs_repackaging": True,
         "video": {"ctr": 2.1, "impressions": 8420, "views": 214, "avg_view_duration_since_publish_ms": 171000},
         "channel_28d": {"ctr": 4.6, "avg_view_duration_ms": 214000}}

# name, how far its files are (the stage it lands in, or Needs Thumbnail without one), seconds, colours, words on the thumbnail
PROJECTS = [
    ("Why I stopped using n8n", 1, 0, None, ""),
    ("Claude Code for people who can't code", 2, 0, None, ""),
    ("I let AI run my inbox for 30 days", 3, 0, ("#F97316", "#7C2D12"), "30 DAYS"),
    ("Use ALL your weekly quota", 4, 512, ("#22C55E", "#052E16"), "USE IT ALL"),
    ("How prompt caching works", 4, 431, ("#0EA5E9", "#082F49"), "90% OFF"),
    ("Model vs Harness", 5, 507, ("#64748B", "#0F172A"), "VS"),
    ("Prompts are dead, long live specs", 5, 402, ("#F43F5E", "#4C0519"), "SPECS"),
    ("Who I am and what I build", 6, 133, None, ""),
    ("I let two agents argue", 6, 455, ("#6366F1", "#1E1B4B"), "FIGHT"),
    ("The $0 a month video editor", 7, 463, ("#EAB308", "#422006"), "$0"),
    ("Build a voice agent in 20 minutes", 8, 623, ("#EC4899", "#500724"), "20 MIN"),
    ("I automated a landscaping company", 9, 744, ("#14B8A6", "#042F2E"), "$430K"),
    ("Stop writing prompts like this", 10, 388, ("#EF4444", "#450A0A"), "STOP"),
    ("5 agents, one laptop", 11, 566, ("#8B5CF6", "#2E1065"), "5 AGENTS"),
    ("Nobody needs this dashboard", 9, 498, ("#0284C7", "#0C4A6E"), "NOBODY"),
    ("Why your agent forgets", 9, 571, ("#A3E635", "#1A2E05"), "FORGETS"),
    ("I gave an agent my calendar", 9, 436, ("#FB7185", "#4C0519"), "CALENDAR"),
]
# Their Shorts are out, so their folders go: days since that started, clips without a decision
FINISHED = {"Nobody needs this dashboard": (4.1, 0), "Why your agent forgets": (1.2, 2)}
KEPT = "I gave an agent my calendar"
TITLES = {
    "Model vs Harness": ["The Model Isn't the Problem. Your Harness Is.", "Why the Same Model Feels Smarter in Another App",
                         "Model vs Harness: What Actually Matters", "I Swapped the Harness, Not the Model",
                         "Stop Upgrading Models. Fix This First."],
    "The $0 a month video editor": ["I Replaced My Video Editor for $0 a Month", "The Free Video Editor That Edits Itself",
                                    "My $0 Editing Setup (Better Than Descript?)", "Editing Videos Without Editing Videos"],
    "Build a voice agent in 20 minutes": ["Build a Voice Agent in 20 Minutes (No Code)", "This Voice Agent Answers My Phone",
                                          "I Built a Phone Agent in 20 Minutes"],
}


def outline(name: str, notes: str = "") -> str:
    return (f"# Hook\n\nEveryone gets this wrong about \"{name}\". Here's the thirty second version, then the proof.\n\n---\n\n"
            f"# Outline\n\n- What people usually do, and why it feels right\n- The one change that fixes it\n- Live demo, start to finish\n"
            f"\n[LIKE / SUBSCRIBE]\n\n- What it cost, with real numbers\n- When NOT to do this\n- What to watch next\n{notes}")


def metadata(name: str, seconds: int, **more: Any) -> dict:
    titles = TITLES.get(name, [name, f"{name} (honest review)", f"The truth about: {name}"])
    chapters = ["Intro", "What people usually do", "The one change", "Live demo", "What it cost", "When not to do this"]
    return {
        "title": titles[0], "titles": [{"rank": n, "title": t, "total": 16 - n} for n, t in enumerate(titles, 1)], "titleReviewed": True,
        "description": f"{LOREM}\n\nYou'll see the exact setup, what it cost, and where it breaks.",
        "tags": ["ai", "automation"], "tweetTemplate": "New video: {title}\n\nI kept every mistake in so you don't repeat them.\n\n{url}",
        "timestamps": [{"timestamp": f"{s // 60:02d}:{s % 60:02d}", "topic": c} for c, s in zip(chapters, range(0, seconds, max(1, seconds // 6)))],
        "recommendations": [{"rank": 1, "title": "I automated a landscaping company", "url": "https://youtu.be/demoAAAAAA8"},
                            {"rank": 2, "title": "5 agents, one laptop", "url": "https://youtu.be/demoAAAAA10"}],
        "resources": [{"key": "Starter template", "url": "https://example.com/template"}], **more,
    }


def summary(name: str, seconds: int, cuts: str = "") -> str:
    """Same layout as projects/pipeline/summary.py write_summary."""
    m = f"{seconds // 60:02d}:{seconds % 60:02d}"
    return f"""# phantom pipeline: {name}
BGM: none
Input: raw.mp4 (1920x1080, 30fps) -> final.mp4 ({m})
Encoder: vaapi
{f"Cuts (cuts.txt): {cuts}" + chr(10) if cuts else ""}Steps: Speech Extraction, Audio Processing, Auto Create Metadata, Audio Review, Final Encode & Multiplex, Verify Final, Video Review, Repetition Review

## Review flags
- Audio: Cough @ 01:12-01:13 (conf 0.41)
- Audio: Mouse click @ 03:40-03:41 (conf 0.18, borderline)
- Video: freeze @ {(seconds - 3) // 60:02d}:{(seconds - 3) % 60:02d}-{m} (3.0s) (at end of video)

## Repetition flags
- 04:02-04:15 repeats 00:48-01:01 [cut]: Says the same point about cost again ("so again, it really comes down to the cost")
- 05:20-05:31 repeats 02:10-02:18 [tighten]: Second explanation of the same step ("like I said, you paste the key here")
- 06:01-06:09 [check]

## Timing
Speech Extraction 41.2s | Audio Processing 1m22s | Auto Create Metadata 58.4s | Final Encode & Multiplex 2m05s | total 5m13s

## Outputs
final.mp4, metadata.json, trimmed.srt, summary.md
"""


def draw_thumbnail(path: Path, colours: tuple[str, str], words: str, seed: int) -> None:
    """Varied but plainly made up: a colour sweep, a few shapes and big words."""
    from PIL import Image, ImageColor, ImageDraw, ImageFont
    w, h = 1280, 720
    top, bottom = ImageColor.getrgb(colours[0]), ImageColor.getrgb(colours[1])
    column = Image.new("RGB", (1, h))
    for y in range(h):
        column.putpixel((0, y), tuple(int(a + (b - a) * y / h) for a, b in zip(top, bottom)))
    image = column.resize((w, h))
    draw = ImageDraw.Draw(image, "RGBA")
    rng = random.Random(seed)
    for _ in range(5):
        r, x, y = rng.randint(80, 260), rng.randint(500, w), rng.randint(0, h)
        shape = (x - r, y - r, x + r, y + r)
        fill = (255, 255, 255, rng.randint(14, 46))
        draw.ellipse(shape, fill=fill) if rng.random() < 0.6 else draw.rounded_rectangle(shape, 40, fill=fill)
    draw.ellipse((820, 180, 1160, 520), fill=(255, 224, 189, 255))        # a "face"
    draw.ellipse((760, 480, 1220, 1000), fill=(24, 24, 27, 255))          # and shoulders
    font = ImageFont.load_default(size=150)
    draw.text((70, 270), words, font=font, fill="white", stroke_width=10, stroke_fill="black")
    image.save(path)


def make_video(path: Path, seconds: float, colour: str, size: str = "480x270") -> None:
    """A tiny clip with a moving bar and a quiet tone: enough to scrub through."""
    w, h = size.split("x")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={size}:r=4:d={seconds}",
                    "-f", "lavfi", "-i", f"color=c=white@0.6:s=24x{h}:r=4:d={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=16000:duration={seconds}",
                    "-filter_complex", f"[0][1]overlay=x='mod(t*{int(w) // 20}\\,{w})':y=0[v];[2]volume=0.05[a]", "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "40", "-pix_fmt", "yuv420p", "-g", "8", "-c:a", "aac", "-b:a", "16k",
                    "-movflags", "+faststart", str(path)], stdin=subprocess.DEVNULL, check=True)


CLIPS = [   # project, id, rank, score, verdict, seconds, decision, status, title
    ("5 agents, one laptop", "b12_18h14", 1, 92, "keep", 41.5, "", "Candidate", "One laptop, five agents, zero overtime"),
    ("5 agents, one laptop", "b45_48h46", 2, 88, "keep", 33.0, "", "Candidate", "The agent that fires other agents"),
    ("5 agents, one laptop", "b60_66", 3, 81, "keep", 52.4, "", "Candidate", "Why four agents was worse than one"),
    ("5 agents, one laptop", "b71_75h73", 4, 64, "maybe", 28.0, "Discarded", "Candidate", "My laptop fan as a progress bar"),
    ("5 agents, one laptop", "b80_82", None, 38, "drop", 19.0, "", "Candidate", "Setting up the folders"),
    ("I automated a landscaping company", "b03_09h05", 1, 95, "keep", 47.2, "Selected", "Posted", "$430k in quotes from one form"),
    ("I automated a landscaping company", "b22_27", 2, 90, "keep", 38.8, "Selected", "Scheduled", "They were quoting by hand until this"),
    ("I automated a landscaping company", "b30_34h31", 3, 86, "keep", 44.0, "Selected", "Approved", "The email that closed a $60k job"),
    ("I automated a landscaping company", "b41_44", 4, 83, "keep", 29.6, "Selected", "Rendered", "Nobody reads a 9 page quote"),
    ("I automated a landscaping company", "b50_55h52", 5, 79, "keep", 36.1, "Selected", "Rendered", "I almost quoted them $43"),
    ("I automated a landscaping company", "b58_61", 6, 71, "maybe", 31.0, "Selected", "Rejected", "Drone shots are not a strategy"),
    ("I automated a landscaping company", "b63_69h66", 7, 74, "keep", 55.0, "Selected", "Candidate", "What the crew said about the AI"),
    ("I automated a landscaping company", "b70_71", None, 41, "replaced", 17.0, "", "Candidate", "Old intro"),
    ("Stop writing prompts like this", "b08_13h10", 1, 87, "keep", 39.9, "Selected", "Rendered", "Your prompt is a wish list"),
    ("Stop writing prompts like this", "b19_24", 2, 80, "keep", 42.7, "Selected", "Approved", "Say what done looks like"),
]
IDEAS = [
    ("Show how you price an automation project, with a real quote", "Could you do a video on pricing? I never know what to charge. https://www.youtube.com/watch?v=demoAAAAAA8&lc=a1", "YT Comments", "9", "YT video, LinkedIn post", ""),
    ("Compare running agents locally and in the cloud for one week", "Local vs cloud agents, which one is cheaper in the end? https://www.reddit.com/r/automation/comments/demo1", "Reddit", "8", "YT video", ""),
    ("The five automations that failed, and what they cost", "Everyone shows wins. Show me your failures. https://x.com/someone/status/1111111111", "Twitter", "9", "YT video, Twitter thread", ""),
    ("A 60 second explanation of context windows", "What even is a context window https://www.youtube.com/watch?v=demoAAAAA10&lc=a2", "YT Comments", "7", "YT short", ""),
    ("React to the worst AI ads on YouTube", "These ads are getting out of hand https://www.reddit.com/r/youtube/comments/demo2", "Reddit", "4", "YT video", ""),
    ("How to say no to a client who wants AI for everything", "My boss wants AI in the coffee machine https://x.com/other/status/2222222222", "Twitter", "7", "LinkedIn post, Substack newsletter", ""),
    ("Build the same app with three different agents", "Outlier: 'I built the same app 3 times' (412k views) https://www.youtube.com/watch?v=demoOUTLIER", "Outlier video", "8", "YT video, YT short", ""),
    ("A tour of my file naming system", "", "Manual", "3", "", ""),
    ("Why most AI agencies die in month three", "Month three is where it gets real https://www.reddit.com/r/agency/comments/demo3", "Reddit", "8", "YT video, LinkedIn post", "Yes"),
    ("Unboxing my new keyboard", "keyboard?? https://www.youtube.com/watch?v=demoAAAAAA9&lc=a3", "YT Comments", "2", "YT short", "No"),
    ("Live build: a booking agent for a barber", "My barber still uses a paper book https://x.com/barber/status/3333333333", "Twitter", "6", "YT video", "Maybe"),
]


def sheet_rows() -> tuple[list[dict], list[dict]]:
    shorts = []
    for n, (project, clip, rank, score, verdict, seconds, decision, status, title) in enumerate(CLIPS):
        start = 20 + 31 * n % 200
        times = f"{start // 60:02d}:{start % 60:02d}.0-{(start + 6) // 60:02d}:{(start + 6) % 60:02d}.5, {(start + 40) // 60:02d}:{(start + 40) % 60:02d}.0-{(start + 75) // 60:02d}:{(start + 75) % 60:02d}.0"
        posted = status in ("Posted", "Scheduled")
        shorts.append({
            "project": project, "clip id": clip, "rank": "" if rank is None else str(rank), "score": str(score), "verdict": verdict,
            "duration (s)": str(seconds), "decision": decision, "status": status, "title": title,
            "hook line": "I looked at the number twice, because it made no sense.", "hook": str(min(10, score // 9)), "alone": str(min(10, score // 10)),
            "payoff": str(min(10, score // 11 + 1)), "pull": str(min(10, score // 12 + 2)), "idea": title,
            "reason": "Strong first line, and it works without the rest of the video." if score > 70 else "Needs too much setup.",
            "transcript": "I looked at the number twice, because it made no sense. … So we took the form, sent it to the agent, and the quote was in their inbox before the truck left.",
            "source times": times, "b-roll": "Short" if status not in ("Candidate",) else "", "short path": "", "long video url": "https://youtu.be/demoAAAAAA8",
            "posted urls": f"https://youtube.com/shorts/demoSHORT{n:02d}" if posted else "",
            "publish date": (NOW + timedelta(days=2 if status == "Scheduled" else -6)).strftime("%Y-%m-%d %H:%M") if posted else "", "notes": "", "drive file id": "",
        })
    keys = ("idea", "source", "source type", "score", "formats", "decision")
    return shorts, [{**dict(zip(keys, row)), "reason": "Did this last year already" if row[5] == "No" else ""} for row in IDEAS]


def next_upload(videos: list[dict]) -> dict:
    """The real rule on made-up hours: the newest video has gone quiet, the one before it is still going."""
    from youtube_api.studio import next_upload as rule

    now = NOW.replace(tzinfo=None)
    local = [{**v, "published": datetime.fromisoformat(v["published"]).replace(tzinfo=None).isoformat(timespec="minutes")} for v in videos]
    per_day = [[160, 40, 8, 6], [840, 520, 330, 240, 190, 260], *([v["views"] * share // 100 for share in (52, 25, 12, 6, 3, 1, 1)] for v in videos[2:])]
    hours = {v["video_id"]: rule.Counter({day * 24 + h: n // 24 + (h < n % 24) for day, n in enumerate(days) for h in range(24)}) for v, days in zip(local, per_day)}
    online = [{"day": day, "hour": h, "viewers": 1 - abs(h - 19) / 24} for day in rule.insights.DAYS for h in range(24)]
    return {**rule.recommend(local, hours, online, now), "already_scheduled": []}


def channel_numbers() -> dict:
    rng = random.Random(7)
    daily = []
    for back in range(28, 0, -1):
        wave = 1 + 0.9 * max(0, 1 - ((28 - back) % 7) / 3)
        impressions = int(3100 * wave * rng.uniform(0.85, 1.15))
        ctr = round(rng.uniform(3.6, 5.6), 2)
        daily.append({"date": (NOW - timedelta(days=back)).date().isoformat(), "views": int(impressions * ctr / 100 * 1.4),
                      "impressions": impressions, "ctr": ctr, "subscribers": rng.randint(2, 19)})
    views, impressions = sum(d["views"] for d in daily), sum(d["impressions"] for d in daily)

    def video(n: int, title: str, days: float, seen: int, ctr: float, **more: Any) -> dict:
        return {"video_id": f"demoAAAAAA{n}"[:9] + f"{n:02d}", "title": title, "published": ago(days=days), "scheduled": None, "privacy": "public",
                "views": seen, "ctr": ctr, "impressions": int(seen / ctr * 70), "avg_view_pct": round(rng.uniform(28, 49), 1),
                "likes": seen // 24, "comments": seen // 130, **more}

    videos = [
        video(9, "Stop writing prompts like this", 3.2, 214, 2.1),
        video(10, "5 agents, one laptop", 6, 2380, 5.4),
        video(8, "I automated a landscaping company", 13, 5910, 6.2),
        video(21, "The only 3 agent patterns I use", 20, 1844, 4.4),
        video(22, "My $7 a day AI bill, explained", 27, 3302, 5.1),
        video(23, "I read 400 cold emails so you don't have to", 34, 988, 3.3),
    ]
    return {
        "totals": {"impressions": impressions, "ctr": 4.6, "views": views, "avg_view_duration_ms": 214000,
                   "watch_time_hours": round(views * 214 / 3600, 1), "subscribers": sum(d["subscribers"] for d in daily)},
        "previous": {"impressions": int(impressions * 0.87), "ctr": 4.9, "views": int(views * 0.82), "avg_view_duration_ms": 201000,
                     "watch_time_hours": round(views * 0.82 * 201 / 3600, 1), "subscribers": 197},
        "daily": daily, "videos": videos,
        "next_upload": next_upload(videos),
        "comments": [
            {"id": f"c{n}", "author": who, "text": text, "video_id": videos[v]["video_id"], "video_title": videos[v]["title"], "published": when,
             "url": f"https://www.youtube.com/watch?v={videos[v]['video_id']}&lc=c{n}"}
            for n, (who, text, v, when) in enumerate([
                ("@mariabuilds", "The part about saying what done looks like fixed my whole week. More of these please!", 0, "3 hours ago"),
                ("@tomaszk", "What laptop is that? Mine dies with two agents.", 1, "8 hours ago"),
                ("@greenthumbjoe", "I run a small landscaping crew. How much would this cost for 3 trucks?", 2, "1 day ago"),
                ("@skeptical_sam", "So it's a form and an email. Cool.", 2, "1 day ago"),
                ("@devnoor", "Could you share the prompt for the fifth agent?", 1, "2 days ago"),
                ("@lena.codes", "Honest question: why not just use a cron job?", 1, "3 days ago"),
            ])],
    }


class Demo:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.projects_dir = self.root / "Videos" / "YT Projects"
        self.shorts, self.ideas = sheet_rows()

    def build(self) -> None:
        self._files()
        self._jobs()
        write_json_atomic(self.root / "data" / "finished.json", {"deleted": [{"name": f"Video {n}", "size": size * 10**8} for n, size in enumerate((79, 52, 94, 46, 83, 61))]})
        write_json_atomic(self.root / "sheet.json", {"shorts": self.shorts, "ideas": self.ideas})

    # ── Files ─────────────────────────────────────────────────────────────────

    def _files(self) -> None:
        clips = self.root / "clips"
        clips.mkdir()
        colours = {"blue": "0x1e3a5f", "green": "0x1f4d3a", "plum": "0x4a2545"}
        makers = [threading.Thread(target=make_video, args=(clips / f"{name}.mp4", 520, colour)) for name, colour in colours.items()]
        makers += [threading.Thread(target=make_video, args=(clips / f"short-{name}.mp4", 38, colour, "270x480")) for name, colour in colours.items()]
        for t in makers:
            t.start()
        for t in makers:
            t.join()
        long = sorted(clips.glob("[!s]*.mp4"))
        short = sorted(clips.glob("short-*.mp4"))
        if len(long) < 3 or len(short) < 3:
            raise RuntimeError("ffmpeg could not make the demo videos.")

        for n, (name, stage, seconds, colour, words) in enumerate(PROJECTS):
            folder = self.projects_dir / name
            folder.mkdir(parents=True)
            (folder / "outline.md").write_text("# Hook\n\n\n# Outline\n\n- \n" if stage == 1 else outline(name))
            if colour:
                draw_thumbnail(folder / "thumbnail.png", colour, words, n)
            if stage in (4, 5, 6, 7, 8) or stage == 10:
                shutil.copy(long[n % 3], folder / "raw.mp4")
            if stage >= 5:
                shutil.copy(long[(n + 1) % 3], folder / "final.mp4")
                if stage >= 6:   # its B-roll is in
                    shutil.copy(long[(n + 1) % 3], folder / "final-face.mp4")
                more: dict[str, Any] = {}
                if stage >= 9:
                    days = {9: 13, 10: 3.2, 11: 6}[stage]
                    more = {"url": f"https://youtu.be/demoAAAAA{(stage if n < 14 else n + 20) - 1:02d}", "uploadedDate": (NOW - timedelta(days=days)).date().isoformat()}
                    if stage == 10:
                        more["performanceCheck"] = CHECK
                    if stage == 9:
                        more["performanceCheck"] = {**CHECK, "needs_repackaging": False, "video": {**CHECK["video"], "ctr": 6.2}}
                if stage == 8:
                    more["publishDate"] = (NOW + timedelta(days=2)).strftime("%Y-%m-%dT19:00")
                data = metadata(name, seconds, **more)
                if name == "Model vs Harness":
                    data["titleReviewed"] = False
                    data["resources"] = [{"key": "Benchmark sheet", "url": ""}]
                if stage == 6:
                    data["resources"] = [{"key": "The transcript", "url": ""}]
                write_json_atomic(folder / "metadata.json", data)
                (folder / "summary.md").write_text(summary(name, seconds, "02:05-02:17.5" if name == "Model vs Harness" else ""))
                (folder / "trimmed.srt").write_text("1\n00:00:00,000 --> 00:00:04,000\nEveryone gets this wrong.\n")
            if name in FINISHED:
                days, undecided = FINISHED[name]
                write_json_atomic(folder / ".phantom-finished.json", {"since": ago(days=days), "undecided": undecided, "seen": ago(hours=1)})
            if name == KEPT:
                (folder / ".phantom-keep").touch()
            if name in FINISHED or name == KEPT:
                (folder / "shorts" / "a1-demo").mkdir(parents=True)
                shutil.copy(short[n % 3], folder / "shorts" / "a1-demo" / "short.mp4")
        first = self.projects_dir / "Use ALL your weekly quota"
        (first / "mistakes.txt").write_text("Mistake #1: 02:17\nMistake #2: 04:41\nMistake #3: 07:05\n")
        (self.projects_dir / "Model vs Harness" / "cuts.txt").write_text("02:05-02:17.5\n")
        (self.projects_dir / "Model vs Harness" / "mistakes.txt").write_text("Mistake #1: 02:17\n")
        for n, row in enumerate(self.shorts):
            shorts = self.projects_dir / row["project"] / "shorts"
            shorts.mkdir(exist_ok=True)
            if row["project"] != "5 agents, one laptop" and row["status"] not in ("Candidate",):
                clip = shorts / f"{row['clip id']}-demo"
                clip.mkdir()
                shutil.copy(short[n % 3], clip / "short.mp4")
                write_json_atomic(clip / "meta.json", {"id": row["clip id"], "title": row["title"], "status": "pending_review", "broll_source": "short"})
            write_json_atomic(shorts / "plan.json", {"clips": [{"id": c["clip id"], "title": c["title"]} for c in self.shorts if c["project"] == row["project"]]})
        videos = self.projects_dir.parent
        for days, clock, noted in ((0.2, "12-32-11", True), (1.1, "18-05-40", False)):
            stem = f"{(NOW - timedelta(days=days)).date().isoformat()} {clock}"
            shutil.copy(long[0], videos / f"{stem}.mp4")
            if noted:
                (videos / f"{stem}.txt").write_text("Mistake #1: 01:02\nMistake #2: 03:30\n")
        old = time.time() - 7200
        for path in videos.rglob("*.mp4"):
            os.utime(path, (old, old))

    def _jobs(self) -> None:
        """Jobs in every state, there before the engine starts."""
        spec = {"type": "command", "argv": []}
        base = {"progress": None, "progress_text": "", "result": "", "question": None, "error": None, "machine": "arch",
                "_meta": {}, "_hidden": False, "_quiet": False, "_needs_pc": False, "_reported": True, "_spec": spec}

        def add(n: int, log: str, **job: Any) -> None:
            job = {**base, "id": f"demo-{n}", **job}
            folder = self.root / "data" / "jobs" / job["id"]
            folder.mkdir(parents=True)
            write_json_atomic(folder / "job.json", job)
            (folder / "log").write_text(log)

        add(1, "Reading the plan...\nRendering clip 1/2\n❌ Error: ffmpeg ran out of disk space while writing short.mp4\n", kind="command", title="Make Shorts",
            project="Stop writing prompts like this", status="failed", lane="heavy", command='phantom shorts make "Stop writing prompts like this" --selected',
            created=ago(hours=5), started=ago(hours=5), finished=ago(hours=4.9), error="ffmpeg ran out of disk space while writing short.mp4",
            progress=0.5, progress_text="Failed", _spec={**spec, "argv": ["shorts", "make", "Stop writing prompts like this", "--selected"]})
        question = ("Two recordings are new. The one from 12:32 is about using up a weekly quota, but that video already has a recording.\n\n"
                    "Should it go to:\n1. Claude Code for people who can't code\n2. Why I stopped using n8n\n3. Leave it where it is")
        lines = [{"type": "system", "subtype": "init", "session_id": "demo-session"},
                 {"type": "assistant", "message": {"content": [{"type": "text", "text": "I'll look at the new recordings first."}]}},
                 {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"description": "Transcribe the 12:32 recording"}}]}},
                 {"type": "result", "result": f"{question}\n\nPHANTOM: QUESTION", "session_id": "demo-session"}]
        add(2, "".join(json.dumps(line) + "\n" for line in lines), kind="claude", title="Sort recordings into projects", project=None, status="needs_answer",
            lane="claude", command="claude: organize", created=ago(minutes=50), started=ago(minutes=50), finished=None, question=question,
            progress_text="Waiting for your answer", _session="demo-session", _spec={"type": "claude", "task": "organize"})
        add(3, "\n".join(f"[DONE] Step {n}" for n in range(1, 9)) + "\nCOMPLETED SUCCESSFULLY\n", kind="command", title="Edit the recording",
            project="Model vs Harness", status="done", lane="heavy", command="phantom projects process --raw raw.mp4 -y", created=ago(hours=26),
            started=ago(hours=26), finished=ago(hours=25.9), progress=1.0, progress_text="Done", result="The edit is finished.")
        # Real demo script, slow: the running one
        add(4, "", kind="command", title="Edit the recording", project="How prompt caching works", status="queued", lane="heavy",
            command="phantom projects process --raw raw.mp4 -y", created=ago(minutes=2), started=None, finished=None,
            _spec={**spec, "argv": ["projects", "process", "--raw", "raw.mp4", "-y"], "demo": "slow"})


# ── Stand-ins for the sheet and Studio ────────────────────────────────────────

def sheet(root: Path, request: dict) -> dict:
    time.sleep(0.6)   # as if it went to Google
    tabs = json.loads((root / "sheet.json").read_text())
    written = []
    for edit in request["edits"]:
        if edit["field"] == "new row":
            if not any(all(row.get(k) == v for k, v in edit["key"].items()) for row in tabs["ideas"]):
                tabs["ideas"].append({**edit["key"], "source type": edit["value"], "score": "", "formats": "", "decision": "", "reason": ""})
            written.append(edit["id"])
            continue
        for row in tabs[edit["tab"]]:
            if all(row.get(k) == v for k, v in edit["key"].items()):
                row[edit["field"]] = edit["value"]
                written.append(edit["id"])
    for path in sorted(root.glob("verdict-*.json")):   # what demo approval jobs wrote down
        said = json.loads(path.read_text())
        for row in tabs["shorts"]:
            if row["project"] == said["project"] and row["clip id"] in said["clips"]:
                row["status"] = said["clips"][row["clip id"]]
        path.unlink()
    write_json_atomic(root / "sheet.json", tabs)
    return {"written": written, "missing": [e["id"] for e in request["edits"] if e["id"] not in written], **tabs}


def studio(thumbs: Path) -> dict:
    thumbs.mkdir(parents=True, exist_ok=True)
    numbers = channel_numbers()
    for n, video in enumerate(numbers["videos"]):
        target = thumbs / f"{video['video_id']}.jpg"
        if not target.exists():
            colours = [("#EF4444", "#450A0A"), ("#8B5CF6", "#2E1065"), ("#14B8A6", "#042F2E"), ("#64748B", "#0F172A"), ("#F59E0B", "#451A03"),
                       ("#06B6D4", "#083344")][n]
            draw_thumbnail(target, colours, video["title"].split()[0].upper(), n + 50)
    return numbers


# ── What demo jobs run ────────────────────────────────────────────────────────

STEPS = ["Speech Extraction (Silero VAD + Audio-Only Trim)", "Process Audio (DeepFilterNet + Normalize)", "Generate Project Metadata",
         "Review Processed Audio", "Final Encode & Multiplex (Single Pass)", "Verify Final Output", "Review Final Video", "Review Transcript for Repetition"]


def fake_edit(pause: float) -> None:
    for n, step in enumerate(STEPS, 1):
        print(f"\n--- [Step {n}/{len(STEPS)}] {step} ---")
        time.sleep(pause)
        print(f"[DONE] Step {n} ({step})")
    folder = Path.cwd()
    shutil.copy(folder / "raw.mp4", folder / "final.mp4")
    if not (folder / "metadata.json").exists():
        write_json_atomic(folder / "metadata.json", metadata(folder.name, 512, titleReviewed=False))
    (folder / "summary.md").write_text(summary(folder.name, 512))
    print("FULL VIDEO PROCESSING PIPELINE COMPLETED SUCCESSFULLY!")


def fake_upload() -> None:
    for line in ("Loading metadata", "Validating metadata", "Checking final.mp4", "Uploading: final.mp4", "Thumbnail set"):
        print(line)
        time.sleep(1.2)
    path = Path.cwd() / "metadata.json"
    data = json.loads(path.read_text())
    data.update(url=f"https://youtu.be/demo{random.randrange(10**7):07d}", uploadedDate=NOW.date().isoformat())
    write_json_atomic(path, data)
    print(f"Share URL: {data['url']}\nAll done!")


def fake_claude(task: str, turn: str) -> None:
    def say(**event: Any) -> None:
        print(json.dumps({"session_id": "demo-session", **event}))
        time.sleep(1.5)

    say(type="system", subtype="init")
    say(type="assistant", message={"content": [{"type": "text", "text": "Got it, starting."}]})
    for name, given in (("Read", {"file_path": "outline.md"}), ("Bash", {"description": "Look at the transcript"}), ("Write", {"file_path": "notes.md"})):
        say(type="assistant", message={"content": [{"type": "tool_use", "name": name, "input": given}]})
    if task == "thumbnail" and turn == "first":
        say(type="result", result="Should the thumbnail show your face, or only the screen?\n\nPHANTOM: QUESTION")
    else:
        say(type="result", result="Done. This was a demo, so nothing was changed.\n\nPHANTOM: DONE")


def fake_verdict(root: str, project: str, *options: str) -> None:
    clips = {}
    for option in options:
        flag, _, ids = option.partition("=")
        for clip in ids.split(","):
            if clip == "b50_55h52" and flag == "--approve":   # so the demo shows a refusal too
                print(f"❌ {clip:<15} not approved: the render QC fails (re-render it, or --skip-qc):\n     black: 1.2 s of black at 00:14 [B3]")
            else:
                clips[clip] = "Approved" if flag == "--approve" else "Rejected"
                print(f"{clip:<17} Rendered -> {clips[clip]}")
    time.sleep(1.5)
    write_json_atomic(Path(root) / f"verdict-{time.time_ns()}.json", {"project": project, "clips": clips})


def build() -> None:
    root = Path(tempfile.mkdtemp(prefix="phantom-demo-"))
    try:
        Demo(root).build()
    except BaseException:
        shutil.rmtree(root, ignore_errors=True)
        raise
    # Like a real one, it isn't a job of the app: a session outside it renders
    subprocess.Popen([sys.executable, "-m", "app.demo", "render", str(root / "Videos" / "YT Projects" / "Model vs Harness" / "broll")],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    print(json.dumps({"root": str(root)}))


def fake_render(broll: Path) -> None:
    """Writes what broll_kit/progress.py writes, 24 minutes of render over and over."""
    project, started, minutes = broll.parent, time.time() - 9 * 60, 24.0
    (broll / "research").mkdir(parents=True, exist_ok=True)
    while project.exists():
        gone = (time.time() - started) / 60 % minutes
        share = gone / minutes
        text = f"Drawing section {1 + int(share / 0.8 * 9)} of 9" if share < 0.8 else "Putting the film together" if share < 0.93 else "Checking the finished video"
        try:
            write_json_atomic(broll / "research" / "progress.json", {
                "state": "running", "stage": "chrome", "text": text, "share": round(share, 4), "left": round(minutes - gone, 1), "test": False,
                "started": started, "at": time.time()})
        except OSError:   # the demo just ended and took the folder with it
            return
        time.sleep(3)


def job(what: str, *args: str) -> None:
    if what in ("process", "slow"):
        fake_edit(3 if what == "process" else 45)
    elif what == "upload":
        fake_upload()
    elif what == "claude":
        fake_claude(*args)
    elif what == "verdict":
        fake_verdict(*args)
    else:
        for n in range(1, 11):
            print(f"Working... {n * 10}%")
            time.sleep(0.6)
        print("Finished. This was a demo, so nothing was changed.")


def main() -> None:
    what, args = sys.argv[1], sys.argv[2:]
    if what == "build":
        build()
    elif what == "render":
        fake_render(Path(args[0]))
    elif what == "sheet":
        print(json.dumps(sheet(Path(args[0]), json.load(sys.stdin))))
    elif what == "studio":
        print(json.dumps(studio(Path(args[1]))))
    else:
        job(*args)


if __name__ == "__main__":
    main()
