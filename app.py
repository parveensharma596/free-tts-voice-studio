import asyncio
import shutil
import subprocess
import tempfile
import edge_tts
import gradio as gr

FALLBACK_VOICES = {
    "Hindi Male - Madhur (hi-IN-MadhurNeural)": "hi-IN-MadhurNeural",
    "Hindi Female - Swara (hi-IN-SwaraNeural)": "hi-IN-SwaraNeural",
    "English (India) Male - Prabhat (en-IN-PrabhatNeural)": "en-IN-PrabhatNeural",
    "English (India) Female - Neerja (en-IN-NeerjaNeural)": "en-IN-NeerjaNeural",
    "English (US) Male - Christopher (en-US-ChristopherNeural)": "en-US-ChristopherNeural",
}


def _load_all_voices():
    """Fetch all voices available from Edge-TTS and group by locale."""
    try:
        raw_voices = asyncio.run(edge_tts.list_voices())
    except Exception:
        return ["All Languages"], {"All Languages": FALLBACK_VOICES}, FALLBACK_VOICES

    by_locale = {}
    all_map = {}

    for v in raw_voices:
        short_name = v.get("ShortName", "")
        locale = v.get("Locale", "Other")
        gender = v.get("Gender", "")
        friendly = v.get("FriendlyName", short_name)
        if not short_name:
            continue
        label = f"{friendly} ({gender}) — {short_name}"
        all_map[label] = short_name
        by_locale.setdefault(locale, {})[label] = short_name

    # Put Hindi and Indian/US/UK English at the top of the filter list
    preferred = ["hi-IN", "en-IN", "en-US", "en-GB"]
    locales = [loc for loc in preferred if loc in by_locale] + sorted(
        loc for loc in by_locale if loc not in preferred
    )
    locale_choices = ["All Languages"] + locales
    by_locale["All Languages"] = dict(sorted(all_map.items()))
    return locale_choices, by_locale, all_map


LOCALE_CHOICES, VOICES_BY_LOCALE, ALL_VOICES = _load_all_voices()
DEFAULT_LOCALE = "hi-IN" if "hi-IN" in VOICES_BY_LOCALE else "All Languages"
DEFAULT_VOICE_CHOICES = list(VOICES_BY_LOCALE[DEFAULT_LOCALE].keys())
DEFAULT_VOICE = DEFAULT_VOICE_CHOICES[0] if DEFAULT_VOICE_CHOICES else ""


def filter_voices_by_locale(locale: str):
    voice_dict = VOICES_BY_LOCALE.get(locale, ALL_VOICES)
    choices = list(voice_dict.keys())
    return gr.Dropdown(choices=choices, value=choices[0] if choices else None)


def _get_audio_duration(path: str) -> float:
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def _build_atempo_chain(speed: float) -> str:
    filters = []
    remaining = speed
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return ",".join(filters)


def _fit_audio_to_duration(input_path: str, target_seconds: float) -> tuple[str, str]:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise gr.Error("FFmpeg/FFprobe not found on PATH. Install FFmpeg to use Target Duration fitting.")
    actual_dur = _get_audio_duration(input_path)
    if actual_dur <= 0:
        return input_path, "Could not measure audio duration."
    speed = actual_dur / target_seconds
    atempo_chain = _build_atempo_chain(speed)
    tmp_out = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    out_path = tmp_out.name
    tmp_out.close()
    cmd = ["ffmpeg", "-y", "-i", input_path, "-filter:a", atempo_chain, "-vn", out_path]
    subprocess.run(cmd, capture_output=True, text=True, check=True)
    new_dur = _get_audio_duration(out_path)
    return out_path, f"Original: {actual_dur:.2f}s -> Fitted: {new_dur:.2f}s (Speed: {speed:.2f}x)"


async def _synthesize(text: str, voice_id: str, rate: int, pitch: int, volume: int, out_path: str):
    communicate = edge_tts.Communicate(
        text=text,
        voice=voice_id,
        rate=f"{rate:+d}%",
        pitch=f"{pitch:+d}Hz",
        volume=f"{volume:+d}%",
    )
    await communicate.save(out_path)


def generate_voice(text: str, voice_label: str, rate: int, pitch: int, volume: int, target_duration: float):
    if not text or not text.strip():
        raise gr.Error("Please enter a sentence or script first.")
    if not voice_label or voice_label not in ALL_VOICES:
        raise gr.Error("Please select a valid voice from the dropdown.")

    voice_id = ALL_VOICES[voice_label]
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    raw_path = tmp.name
    tmp.close()

    effective_rate = 0 if (target_duration and target_duration > 0) else rate
    asyncio.run(_synthesize(text.strip(), voice_id, effective_rate, pitch, volume, raw_path))

    if target_duration and target_duration > 0:
        return _fit_audio_to_duration(raw_path, float(target_duration))
    if shutil.which("ffprobe"):
        dur = _get_audio_duration(raw_path)
        return raw_path, f"Generated ({voice_id}): {dur:.2f}s"
    return raw_path, f"Generated ({voice_id})."


with gr.Blocks(title="Free AI Text-to-Voice Studio", theme=gr.themes.Soft()) as demo:
    gr.Markdown(
        f"# 🎙️ Free AI Text-to-Voice Studio\n"
        f"Loaded **{len(ALL_VOICES)}** free Edge-TTS neural voices across **{len(LOCALE_CHOICES) - 1}** languages/locales "
        f"with per-sentence **Speed**, **Pitch**, **Volume**, and **Exact Duration Fitting**."
    )
    with gr.Row():
        with gr.Column(scale=2):
            text_input = gr.Textbox(
                label="Script / Sentence",
                placeholder="Type Hindi, English, or any supported language here...",
                lines=5,
            )
            with gr.Row():
                locale_dropdown = gr.Dropdown(
                    label="Filter Language / Region",
                    choices=LOCALE_CHOICES,
                    value=DEFAULT_LOCALE,
                    scale=1,
                )
                voice_dropdown = gr.Dropdown(
                    label="Select Voice",
                    choices=DEFAULT_VOICE_CHOICES,
                    value=DEFAULT_VOICE,
                    scale=2,
                )
            with gr.Accordion("🎛️ Tune Voice for This Sentence", open=True):
                rate_slider = gr.Slider(-50, 50, value=0, step=1, label="Speed / Rate (%) — ignored when Target Duration > 0")
                pitch_slider = gr.Slider(-50, 50, value=0, step=1, label="Pitch (Hz)")
                volume_slider = gr.Slider(-50, 50, value=0, step=1, label="Volume (%)")
                target_duration_input = gr.Number(
                    label="Fit to Exact Duration (seconds) — 0 = Disabled",
                    value=0,
                    minimum=0,
                    precision=2,
                )
            generate_btn = gr.Button("Generate Voiceover", variant="primary")
        with gr.Column(scale=1):
            audio_output = gr.Audio(label="Generated Audio (Play / Download MP3)", type="filepath")
            status_box = gr.Textbox(label="Duration & Voice Info", interactive=False)

    locale_dropdown.change(filter_voices_by_locale, locale_dropdown, voice_dropdown)
    generate_btn.click(
        generate_voice,
        [text_input, voice_dropdown, rate_slider, pitch_slider, volume_slider, target_duration_input],
        [audio_output, status_box],
    )

if __name__ == "__main__":
    try:
        from install_shortcut import ensure_desktop_shortcut
        ensure_desktop_shortcut()
    except Exception:
        pass
    demo.launch(inbrowser=True)
