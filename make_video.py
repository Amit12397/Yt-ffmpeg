import os
import re
import json
import subprocess
import requests
from pathlib import Path

WORK = Path("work")
OUT = Path("output")
WORK.mkdir(exist_ok=True)
OUT.mkdir(exist_ok=True)

SEARCH_QUERY = os.environ.get("SEARCH_QUERY", "Aquaman obtains the trident scene").strip()
TARGET_SECONDS = int(os.environ.get("TARGET_SECONDS", "65"))
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
YT_COOKIES = os.environ.get("YT_COOKIES", "").strip()
MUSIC_QUERY = os.environ.get(
    "MUSIC_QUERY",
    "dark epic cinematic phonk edit music no copyright",
).strip()

GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b").strip()

COOKIE_FILE = WORK / "cookies.txt"
if YT_COOKIES:
    COOKIE_FILE.write_text(YT_COOKIES, encoding="utf-8")


def run(cmd):
    print(">>", " ".join(str(c) for c in cmd))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("STDOUT:", res.stdout[-1200:])
        print("STDERR:", res.stderr[-1200:])
        raise RuntimeError(f"Command failed: {' '.join(map(str, cmd))}")
    return res.stdout


def ytdlp_base():
    cmd = ["yt-dlp", "--no-warnings"]
    if YT_COOKIES and COOKIE_FILE.exists():
        cmd += ["--cookies", str(COOKIE_FILE)]
    return cmd


def search_youtube_clip(query):
    """Pick the best high-engagement movie clip between 1.5 and 12 minutes."""
    cmd = ytdlp_base() + [
        f"ytsearch8:{query} scene HD",
        "--dump-json",
        "--flat-playlist",
    ]
    out = run(cmd)
    candidates = []
    for line in out.strip().splitlines():
        try:
            data = json.loads(line)
            dur = data.get("duration") or 0
            title = (data.get("title") or "").lower()
            if 90 <= dur <= 720 and "reaction" not in title and "review" not in title:
                candidates.append(data)
        except Exception:
            continue
    if not candidates:
        first = json.loads(out.strip().splitlines()[0])
        return first["url"] if str(first.get("url", "")).startswith("http") else f"https://www.youtube.com/watch?v={first['id']}"
    # Prefer higher view count among good matches
    candidates.sort(key=lambda x: x.get("view_count") or 0, reverse=True)
    vid = candidates[0]
    print(f"Chosen source: {vid.get('title')} ({vid.get('view_count')} views)")
    return f"https://www.youtube.com/watch?v={vid['id']}"


def download_video_and_subs(url):
    """Download video (max 1080p) and English subtitles."""
    out_tmpl = str(WORK / "source.%(ext)s")
    cmd = ytdlp_base() + [
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/best",
        "--merge-output-format", "mp4",
        "--write-subs", "--write-auto-subs",
        "--sub-lang", "en",
        "--sub-format", "srt/vtt",
        "-o", out_tmpl,
        url,
    ]
    run(cmd)
    video_path = WORK / "source.mp4"
    subs = list(WORK.glob("source*.srt")) + list(WORK.glob("source*.vtt"))
    sub_text = ""
    if subs:
        sub_text = parse_subs_compact(subs[0].read_text(encoding="utf-8", errors="ignore"))
    return video_path, sub_text


def download_trending_music():
    """Use assets/bg_music.mp3 if provided, else auto-fetch a no-copyright edit track."""
    local_music = Path("assets/bg_music.mp3")
    if local_music.exists():
        print("Using custom assets/bg_music.mp3")
        return local_music

    out_audio = WORK / "bg_music.mp3"
    try:
        cmd = ytdlp_base() + [
            f"ytsearch5:{MUSIC_QUERY}",
            "-f", "ba/b",
            "--extract-audio", "--audio-format", "mp3",
            "--audio-quality", "128K",
            "--match-filter", "duration >= 45 & duration <= 300",
            "--max-downloads", "1",
            "-o", str(WORK / "bg_music.%(ext)s"),
        ]
        run(cmd)
        if out_audio.exists():
            return out_audio
    except Exception as e:
        print("Auto music fetch skipped:", e)
    # yt-dlp --max-downloads 1 exits cleanly when file exists
    if out_audio.exists():
        return out_audio
    return None


def parse_subs_compact(raw):
    lines = raw.splitlines()
    out = []
    cur_ts = ""
    for line in lines:
        line = line.strip()
        if not line or line.startswith("WEBVTT") or line.isdigit():
            continue
        if "-->" in line:
            cur_ts = line.split("-->")[0].strip().split(".")[0].replace(",", ".")
            continue
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and (not out or clean not in out[-1]):
            out.append(f"[{cur_ts}] {clean}")
    return "\n".join(out[:280])


def get_duration(path):
    out = run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(path),
    ])
    return float(out.strip())


def ts_to_sec(ts):
    parts = ts.strip().replace(",", ".").split(":")
    parts = [float(p) for p in parts]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def pick_viral_clips_with_groq(sub_text, total_dur):
    """Select a jaw-dropping cold-open hook + punchy high-retention story arc."""
    if not GROQ_API_KEY:
        raise RuntimeError("Missing GROQ_API_KEY secret!")

    prompt = f"""You are a top viral movie-edit director (style: @seth.movie8, fast-paced cinematic YouTube Shorts).
Topic: {SEARCH_QUERY}
Source duration: {int(total_dur)} seconds.
Target final edit length: {TARGET_SECONDS} seconds (tight, zero boring pauses!).

Transcript:
{sub_text[:12000] if sub_text else "No transcript available. Pick 5-7 high-energy, evenly spaced segments."}

Return ONLY valid JSON with this exact schema:
{{
  "hook_text": "SHORT 3-5 WORD VIRAL HOOK IN CAPS",
  "title": "Catchy POV title under 75 chars #movie #edit #film #shorts",
  "description": "2-line engaging hook + Fair Use Disclaimer under Section 107 of the Copyright Act 1976.",
  "tags": ["movie", "edit", "film", "shorts", "movieedit", "cinema"],
  "clips": [
    {{"start": "00:01:40", "end": "00:01:45", "role": "hook"}},
    {{"start": "00:00:12", "end": "00:00:24", "role": "buildup"}},
    {{"start": "00:00:45", "end": "00:00:58", "role": "tension"}},
    {{"start": "00:01:38", "end": "00:01:58", "role": "climax"}}
  ]
}}
Editing rules:
- Clip 1 MUST be a 3-6 second "hook" (the single most shocking/badass/iconic moment or line).
- Following clips should be 5-15 seconds each, building fast toward a satisfying "climax" — cut ALL slow filler!
- Total duration of all clips combined should be roughly {TARGET_SECONDS} seconds (min 40s, max 110s).
- Every timestamp must be strictly within 0 to {int(total_dur)} seconds.
- Output pure JSON only, no markdown fences."""

    resp = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": GROQ_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.45,
            "response_format": {"type": "json_object"},
        },
        timeout=60,
    )
    resp.raise_for_status()
    return json.loads(resp.json()["choices"][0]["message"]["content"])


def cut_and_concat(video_path, clips, total_dur):
    """Cut each viral moment with crisp quick audio/video micro-fades for smooth transitions."""
    seg_files = []
    for i, c in enumerate(clips):
        start = max(0.0, ts_to_sec(c["start"]))
        end = min(total_dur, ts_to_sec(c["end"]))
        dur = end - start
        if dur < 1.8:
            continue
        seg = WORK / f"seg_{i:02d}.mp4"
        fade_out_st = max(0.0, dur - 0.14)
        run([
            "ffmpeg", "-y",
            "-ss", f"{start:.2f}",
            "-to", f"{end:.2f}",
            "-i", str(video_path),
            "-vf", f"fade=t=in:st=0:d=0.12,fade=t=out:st={fade_out_st:.2f}:d=0.14",
            "-af", f"afade=t=in:st=0:d=0.06,afade=t=out:st={fade_out_st:.2f}:d=0.12",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(seg),
        ])
        seg_files.append(seg)

    if not seg_files:
        seg = WORK / "seg_00.mp4"
        run([
            "ffmpeg", "-y", "-ss", "0", "-t", str(min(TARGET_SECONDS, int(total_dur))),
            "-i", str(video_path),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(seg),
        ])
        seg_files = [seg]

    concat_list = WORK / "concat.txt"
    concat_list.write_text(
        "\n".join(f"file '{f.resolve()}'" for f in seg_files),
        encoding="utf-8",
    )
    joined = WORK / "joined.mp4"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_list), "-c", "copy", str(joined),
    ])
    return joined


def generate_pro_ass_subtitles(video_path, hook_text=""):
    """Word-level pop-up karaoke subtitles + top viral hook banner."""
    audio_mp3 = WORK / "audio.mp3"
    run([
        "ffmpeg", "-y", "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", "16000", "-b:a", "64k",
        str(audio_mp3),
    ])

    with open(audio_mp3, "rb") as f:
        resp = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            files={"file": ("audio.mp3", f, "audio/mpeg")},
            data={
                "model": "whisper-large-v3-turbo",
                "response_format": "verbose_json",
                "timestamp_granularities[]": "word",
            },
            timeout=120,
        )
    resp.raise_for_status()
    words = resp.json().get("words") or []

    def fmt_ass_time(sec):
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        cs = min(99, int(round((sec - int(sec)) * 100)))
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,76,&H00FFFFFF,&H0000FFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,6,3,2,60,60,420,1
Style: Hook,DejaVu Sans,58,&H0000FFFF,&H00FFFFFF,&H00000000,&HB0000000,-1,0,0,0,100,100,1,0,3,8,0,8,70,70,220,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if hook_text:
        clean_hook = hook_text.upper().replace("{", "").replace("}", "")[:42]
        events.append(
            f"Dialogue: 1,0:00:00.00,0:00:03.60,Hook,,0,0,0,,{{\\fad(150,350)}}{clean_hook}"
        )

    # 2-word punchy pop-up chunks with yellow active-word emphasis
    chunk_size = 2
    for i in range(0, len(words), chunk_size):
        chunk = words[i:i + chunk_size]
        for j in range(len(chunk)):
            w_start = chunk[j]["start"]
            w_end = chunk[j + 1]["start"] if j + 1 < len(chunk) else max(chunk[j]["end"], w_start + 0.25)
            parts = []
            for k, w in enumerate(chunk):
                wt = w["word"].strip().upper().replace("{", "").replace("}", "")
                if k == j:
                    # Highlight current word in electric yellow
                    parts.append(f"{{\\c&H0000FFFF&}}{wt}{{\\c&H00FFFFFF&}}")
                else:
                    parts.append(wt)
            pop = r"{\fscx114\fscy114\t(0,85,\fscx100\fscy100)}"
            line = pop + " ".join(parts)
            events.append(f"Dialogue: 0,{fmt_ass_time(w_start)},{fmt_ass_time(w_end)},Default,,0,0,0,,{line}")

    ass_path = WORK / "subs.ass"
    ass_path.write_text(header + "\n".join(events), encoding="utf-8")
    return ass_path


def render_cinematic_short(joined_path, ass_path, music_path):
    """Pro 9:16 cinema look: larger center frame + teal/orange color grade + sharpen + vignette + loudnorm + BG beat."""
    final_path = OUT / "final_short.mp4"
    dur = get_duration(joined_path)
    ass_escaped = str(ass_path.resolve()).replace(":", "\\:")

    # Slightly larger foreground (zoomed to ~1280px wide then cropped to 1080px for bold Shorts look)
    vf = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=28:6,eq=brightness=-0.18:saturation=0.9[bg_out];"
        "[fg]scale=1280:-2,crop=1080:min(ih\\,1150):(iw-1080)/2:(ih-min(ih\\,1150))/2,"
        "eq=contrast=1.14:saturation=1.22:brightness=-0.02,"
        "colorbalance=rs=-0.03:gs=-0.01:bs=0.04:rh=0.04:gh=0.01:bh=-0.02,"
        "unsharp=5:5:0.85,vignette=PI/6[fg_out];"
        f"[bg_out][fg_out]overlay=(W-w)/2:(H-h)/2-40,subtitles='{ass_escaped}'[v]"
    )

    fade_out_st = max(0.0, dur - 1.8)
    if music_path and Path(music_path).exists():
        af = (
            f"[0:a]volume=1.05[a0];"
            f"[1:a]volume=0.19,afade=t=in:st=0:d=0.8,afade=t=out:st={fade_out_st:.2f}:d=1.8[a1];"
            f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=2,loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", str(joined_path),
            "-stream_loop", "-1", "-i", str(music_path),
            "-filter_complex", f"{vf};{af}",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", str(final_path),
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(joined_path),
            "-filter_complex", f"{vf};[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "192k",
            str(final_path),
        ]
    run(cmd)
    return final_path


def upload_to_youtube(video_path, meta):
    client_id = os.environ.get("YT_CLIENT_ID", "").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("YT_REFRESH_TOKEN", "").strip()
    if not (client_id and client_secret and refresh_token):
        print("YouTube secrets not set — skipping auto-upload.")
        return None

    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": meta["title"][:95],
            "description": meta["description"],
            "tags": meta.get("tags", ["movie", "edit", "shorts"]),
            "categoryId": "1",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = req.execute()
    return f"https://youtube.com/shorts/{resp['id']}"


def notify_telegram(text):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=15,
        )
    except Exception as e:
        print("Telegram notify failed:", e)


def main():
    print(f"Searching YouTube for: {SEARCH_QUERY}")
    url = search_youtube_clip(SEARCH_QUERY)
    print("Picked URL:", url)

    video_path, sub_text = download_video_and_subs(url)
    total_dur = get_duration(video_path)
    print(f"Downloaded source video ({total_dur:.1f}s)")

    music_path = download_trending_music()
    print("Music track:", music_path)

    meta = pick_viral_clips_with_groq(sub_text, total_dur)
    print("Viral plan:", json.dumps(meta, indent=2))

    joined_path = cut_and_concat(video_path, meta.get("clips", []), total_dur)
    ass_path = generate_pro_ass_subtitles(joined_path, meta.get("hook_text", ""))
    final_path = render_cinematic_short(joined_path, ass_path, music_path)
    print("Final PRO short ready:", final_path)

    yt_link = upload_to_youtube(final_path, meta)
    msg = f"PRO Edit Ready!\nTitle: {meta['title']}"
    if yt_link:
        msg += f"\nYouTube (Private): {yt_link}"
    else:
        msg += "\nDownload from GitHub Actions Artifacts."
    notify_telegram(msg)
    print(msg)


if __name__ == "__main__":
    main()
