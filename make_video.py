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
TARGET_SECONDS = int(os.environ.get("TARGET_SECONDS", "55"))
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
YT_COOKIES = os.environ.get("YT_COOKIES", "").strip()
MUSIC_QUERY = os.environ.get(
    "MUSIC_QUERY",
    "dark epic cinematic phonk edit music no copyright",
).strip()
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b").strip()
CHANNEL_HANDLE = os.environ.get("CHANNEL_HANDLE", "").strip()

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


def ensure_viral_font():
    """Auto-load Montserrat font for pro viral Shorts subtitles (fallback: DejaVu Sans)."""
    fonts_dir = Path.home() / ".local/share/fonts"
    fonts_dir.mkdir(parents=True, exist_ok=True)
    font_path = fonts_dir / "Montserrat-ExtraBold.ttf"
    if not font_path.exists():
        urls = [
            "https://github.com/google/fonts/raw/main/ofl/montserrat/Montserrat%5Bwght%5D.ttf",
            "https://github.com/JulietaUla/Montserrat/raw/master/fonts/ttf/Montserrat-ExtraBold.ttf",
        ]
        for u in urls:
            try:
                r = requests.get(u, timeout=20)
                if r.status_code == 200 and len(r.content) > 40000:
                    font_path.write_bytes(r.content)
                    subprocess.run(["fc-cache", "-f"], capture_output=True)
                    print("Loaded pro font: Montserrat")
                    return "Montserrat"
            except Exception as e:
                print("Font fetch fallback:", e)
    else:
        return "Montserrat"
    return "DejaVu Sans"


def search_youtube_clip(query):
    """Find the highest-view clean HD movie clip (avoid reactions/reviews/edits)."""
    cmd = ytdlp_base() + [
        f"ytsearch10:{query} official scene HD",
        "--dump-json",
        "--flat-playlist",
    ]
    out = run(cmd)
    candidates = []
    banned = ("reaction", "review", "explained", "breakdown", "shorts", "tiktok", "edit", "parody")
    for line in out.strip().splitlines():
        try:
            data = json.loads(line)
            dur = data.get("duration") or 0
            title = (data.get("title") or "").lower()
            if 90 <= dur <= 720 and not any(b in title for b in banned):
                candidates.append(data)
        except Exception:
            continue
    if not candidates:
        first = json.loads(out.strip().splitlines()[0])
        return first["url"] if str(first.get("url", "")).startswith("http") else f"https://www.youtube.com/watch?v={first['id']}"
    candidates.sort(key=lambda x: x.get("view_count") or 0, reverse=True)
    vid = candidates[0]
    print(f"Chosen HD source: {vid.get('title')} ({vid.get('view_count')} views)")
    return f"https://www.youtube.com/watch?v={vid['id']}"


def download_video_and_subs(url):
    """Download highest available 1080p clip + English subtitles."""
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
    """Use custom assets/bg_music.mp3 or auto-fetch a dark epic/phonk edit beat."""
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
            "--audio-quality", "192K",
            "--match-filter", "duration >= 45 & duration <= 300",
            "--max-downloads", "1",
            "-o", str(WORK / "bg_music.%(ext)s"),
        ]
        run(cmd)
    except Exception as e:
        print("yt-dlp music exit note:", e)
    return out_audio if out_audio.exists() else None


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
    return "\n".join(out[:320])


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
    """High-retention rapid-cut storyboard with cold-open hook + tight story beats."""
    if not GROQ_API_KEY:
        raise RuntimeError("Missing GROQ_API_KEY secret!")

    prompt = f"""You are a viral YouTube Shorts movie editor whose edits regularly hit 10M+ views (style: @seth.movie8, crisp cinema pacing, zero dead air).
Topic: {SEARCH_QUERY}
Source duration: {int(total_dur)} seconds.
Target final edit length: {TARGET_SECONDS} seconds (tight, addictive, high retention).

Transcript:
{sub_text[:13000] if sub_text else "No transcript available. Pick 7-9 punchy segments evenly spaced across the scene."}

Return ONLY valid JSON:
{{
  "top_badge": "SHORT MOVIE NAME OR 2-3 WORD TITLE",
  "hook_text": "3-5 WORD SHOCKING HOOK IN CAPS",
  "cta_text": "FOLLOW FOR MORE",
  "pinned_comment": "A short engaging question that sparks comments",
  "title": "Viral POV title under 70 chars #movie #edit #film #shorts",
  "description": "2-line engaging hook + Fair Use Disclaimer under Section 107 of the Copyright Act 1976.",
  "tags": ["movie", "edit", "film", "shorts", "movieedit", "cinema", "viral"],
  "clips": [
    {{"start": "00:01:40", "end": "00:01:44", "role": "hook"}},
    {{"start": "00:00:08", "end": "00:00:15", "role": "buildup"}},
    {{"start": "00:00:26", "end": "00:00:34", "role": "tension"}},
    {{"start": "00:00:52", "end": "00:01:01", "role": "escalation"}},
    {{"start": "00:01:18", "end": "00:01:28", "role": "turn"}},
    {{"start": "00:01:39", "end": "00:01:55", "role": "climax"}}
  ]
}}
Strict pacing rules:
- Clip 1 MUST be a 3-4 second cold-open "hook" (the single most badass/shocking moment).
- Create 6 to 9 tight cuts (each 4 to 11 seconds max — NEVER drag a slow shot!).
- Zero overlapping timestamps, strictly inside 0 to {int(total_dur)} seconds.
- Total duration combined: around {TARGET_SECONDS} seconds (between 40s and 85s).
- Output pure JSON only."""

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


def cut_with_motion_and_flash(video_path, clips, total_dur):
    """Apply subtle alternating zoom-motion + micro white-flash hit on each cut + face-safe crop."""
    seg_files = []
    for i, c in enumerate(clips):
        start = max(0.0, ts_to_sec(c["start"]))
        end = min(total_dur, ts_to_sec(c["end"]))
        dur = end - start
        if dur < 1.8:
            continue

        seg = WORK / f"seg_{i:02d}.mp4"
        if i == 0:
            vf = (
                "scale=1980:-2,crop=1920:1080:(iw-1920)/2:(ih-1080)*0.30,"
                "eq=brightness='if(lt(t,0.12),0.24*(1-t/0.12),0)':eval=frame"
            )
        elif i % 2 == 1:
            vf = (
                "scale=2140:-2,crop=1920:1080:(iw-1920)/2:(ih-1080)*0.28,"
                "eq=brightness='if(lt(t,0.08),0.16*(1-t/0.08),0)':eval=frame"
            )
        else:
            vf = (
                "scale=1960:-2,crop=1920:1080:(iw-1920)/2:(ih-1080)*0.30,"
                "eq=brightness='if(lt(t,0.08),0.14*(1-t/0.08),0)':eval=frame"
            )

        fade_out_st = max(0.0, dur - 0.08)
        af = (
            "highpass=f=85,acompressor=threshold=-18dB:ratio=3:attack=5:release=60,"
            f"afade=t=in:st=0:d=0.04,afade=t=out:st={fade_out_st:.2f}:d=0.07"
        )
        run([
            "ffmpeg", "-y",
            "-ss", f"{start:.2f}",
            "-to", f"{end:.2f}",
            "-i", str(video_path),
            "-vf", vf,
            "-af", af,
            "-r", "30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
            str(seg),
        ])
        seg_files.append(seg)

    if not seg_files:
        seg = WORK / "seg_00.mp4"
        run([
            "ffmpeg", "-y", "-ss", "0", "-t", str(min(TARGET_SECONDS, int(total_dur))),
            "-i", str(video_path),
            "-r", "30",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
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


def generate_pro_ass_subtitles(video_path, font_name, hook_text="", top_badge="", cta_text=""):
    """Word-level kinetic pop-up captions + hook headline + clean top badge + CTA."""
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
    vid_dur = get_duration(video_path)

    def fmt_ass_time(sec):
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        cs = min(99, int(round((sec - int(sec)) * 100)))
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},84,&H00FFFFFF,&H0000FFFF,&H00000000,&H95000000,-1,0,0,0,100,100,2,0,1,7,4,2,55,55,440,1
Style: Hook,{font_name},62,&H0000E5FF,&H00FFFFFF,&H00000000,&HD0000000,-1,0,0,0,100,100,2,0,3,11,0,8,65,65,235,1
Style: Badge,{font_name},34,&H00F0F0F0,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,3,0,1,3,2,8,40,40,120,1
Style: CTA,{font_name},50,&H0000E5FF,&H00FFFFFF,&H00000000,&HC0000000,-1,0,0,0,100,100,2,0,3,8,0,2,60,60,220,1
Style: Watermark,{font_name},30,&H65FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,1,0,1,2,1,2,40,40,120,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    if top_badge:
        cb = top_badge.upper().replace("{", "").replace("}", "")[:34]
        events.append(f"Dialogue: 1,0:00:00.00,{fmt_ass_time(vid_dur)},Badge,,0,0,0,,{cb}")

    if CHANNEL_HANDLE:
        ch = CHANNEL_HANDLE.replace("{", "").replace("}", "")[:30]
        events.append(f"Dialogue: 1,0:00:00.00,{fmt_ass_time(vid_dur)},Watermark,,0,0,0,,{ch}")

    if hook_text:
        clean_hook = hook_text.upper().replace("{", "").replace("}", "")[:40]
        events.append(
            f"Dialogue: 2,0:00:00.00,0:00:03.20,Hook,,0,0,0,,{{\\fscx108\\fscy108\\t(0,120,\\fscx100\\fscy100)\\fad(80,280)}}{clean_hook}"
        )

    if cta_text and vid_dur > 6:
        cc = cta_text.upper().replace("{", "").replace("}", "")[:34]
        events.append(
            f"Dialogue: 2,{fmt_ass_time(vid_dur - 2.6)},{fmt_ass_time(vid_dur)},CTA,,0,0,0,,{{\\fad(180,120)}}{cc}"
        )

    chunk_size = 2
    for i in range(0, len(words), chunk_size):
        chunk = words[i:i + chunk_size]
        for j in range(len(chunk)):
            w_start = chunk[j]["start"]
            w_end = chunk[j + 1]["start"] if j + 1 < len(chunk) else max(chunk[j]["end"], w_start + 0.22)
            parts = []
            for k, w in enumerate(chunk):
                wt = w["word"].strip().upper().replace("{", "").replace("}", "")
                if k == j:
                    parts.append(f"{{\\c&H0000E5FF&\\fscx118\\fscy118\\t(0,90,\\fscx104\\fscy104)}}{wt}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}")
                else:
                    parts.append(wt)
            events.append(f"Dialogue: 0,{fmt_ass_time(w_start)},{fmt_ass_time(w_end)},Default,,0,0,0,,{' '.join(parts)}")

    ass_path = WORK / "subs.ass"
    ass_path.write_text(header + "\n".join(events), encoding="utf-8")
    return ass_path


def render_ultimate_short(joined_path, ass_path, music_path):
    """Full-impact 9:16 cinema grade + CAS sharpening + vignette + progress bar + mastered audio."""
    final_path = OUT / "final_short.mp4"
    dur = max(1.0, get_duration(joined_path))
    ass_escaped = str(ass_path.resolve()).replace(":", "\\:")

    vf = (
        "[0:v]split=2[bg][fg];"
        "[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
        "crop=1080:1920,boxblur=32:8,eq=brightness=-0.27:saturation=0.85[bg_out];"
        "[fg]scale=-2:1200,crop=1080:1200:(iw-1080)/2:0,"
        "eq=contrast=1.18:saturation=1.28:brightness=-0.02,"
        "colorbalance=rs=-0.04:gs=-0.01:bs=0.06:rh=0.05:gh=0.02:bh=-0.03,"
        "cas=0.58,vignette=PI/5[fg_out];"
        f"[bg_out][fg_out]overlay=0:330[base];"
        f"color=c=#FFE500:s=1080x12:r=30:d={dur:.2f}[bar];"
        f"[base][bar]overlay=x='-w+w*t/{dur:.2f}':y=1908:shortest=1,subtitles='{ass_escaped}'[v]"
    )

    fade_out_st = max(0.0, dur - 1.6)
    if music_path and Path(music_path).exists():
        af = (
            f"[0:a]volume=1.10[a0];"
            f"[1:a]volume=0.22,lowshelf=g=4:f=110,afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_st:.2f}:d=1.6[a1];"
            f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=2,loudnorm=I=-13.5:TP=-1.0:LRA=9[a]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", str(joined_path),
            "-stream_loop", "-1", "-i", str(music_path),
            "-filter_complex", f"{vf};{af}",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", str(final_path),
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(joined_path),
            "-filter_complex", f"{vf};[0:a]loudnorm=I=-13.5:TP=-1.0:LRA=9[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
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


def notify_telegram(text, video_path=None):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not (token and chat_id):
        print("Telegram secrets not set — skipping Telegram send.")
        return
    try:
        if video_path and Path(video_path).exists():
            vp = Path(video_path)
            if vp.stat().st_size > 48 * 1024 * 1024:
                small = WORK / "tg_video.mp4"
                run([
                    "ffmpeg", "-y", "-i", str(vp),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                    "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                    str(small),
                ])
                vp = small
            with open(vp, "rb") as vid:
                r = requests.post(
                    f"https://api.telegram.org/bot{token}/sendVideo",
                    data={"chat_id": chat_id, "caption": text[:1000], "supports_streaming": "true"},
                    files={"video": ("short.mp4", vid, "video/mp4")},
                    timeout=180,
                )
                print("Telegram sendVideo status:", r.status_code)
            return
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text},
            timeout=15,
        )
    except Exception as e:
        print("Telegram notify failed:", e)


def main():
    font_name = ensure_viral_font()
    print(f"Font active: {font_name}")

    print(f"Searching HD clip for: {SEARCH_QUERY}")
    url = search_youtube_clip(SEARCH_QUERY)
    print("Picked URL:", url)

    video_path, sub_text = download_video_and_subs(url)
    total_dur = get_duration(video_path)
    print(f"Downloaded source video ({total_dur:.1f}s)")

    music_path = download_trending_music()
    print("Music track:", music_path)

    meta = pick_viral_clips_with_groq(sub_text, total_dur)
    print("Viral storyboard:", json.dumps(meta, indent=2))

    joined_path = cut_with_motion_and_flash(video_path, meta.get("clips", []), total_dur)
    ass_path = generate_pro_ass_subtitles(
        joined_path,
        font_name=font_name,
        hook_text=meta.get("hook_text", ""),
        top_badge=meta.get("top_badge", ""),
        cta_text=meta.get("cta_text", "FOLLOW FOR MORE"),
    )
    final_path = render_ultimate_short(joined_path, ass_path, music_path)
    print("Final ULTRA short ready:", final_path)

    yt_link = upload_to_youtube(final_path, meta)
    msg = (
        f"VIRAL SHORT READY!\n"
        f"Title: {meta['title']}\n"
        f"Pinned Comment: {meta.get('pinned_comment', '')}\n"
    )
    if yt_link:
        msg += f"YouTube (Private): {yt_link}"
    notify_telegram(msg, video_path=final_path)
    print(msg)


if __name__ == "__main__":
    main()
