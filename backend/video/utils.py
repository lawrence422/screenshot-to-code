import base64
import io
import tempfile

from PIL import Image


def extract_tag_content(tag: str, text: str) -> str:
    """
    Extracts content for a given tag from the provided text.

    :param tag: The tag to search for.
    :param text: The text to search within.
    :return: The content found within the tag, if any.
    """
    tag_start = f"<{tag}>"
    tag_end = f"</{tag}>"
    start_idx = text.find(tag_start)
    end_idx = text.find(tag_end, start_idx)
    if start_idx != -1 and end_idx != -1:
        return text[start_idx : end_idx + len(tag_end)]
    return ""


def get_video_bytes_and_mime_type(video_data_url: str) -> tuple[bytes, str]:
    video_encoded_data = video_data_url.split(",")[1]
    video_bytes = base64.b64decode(video_encoded_data)
    mime_type = video_data_url.split(";")[0].split(":")[1]
    return video_bytes, mime_type


def generate_video_frames(video_bytes: bytes, interval_seconds: float = 3.0) -> list[bytes]:
    """Extract a JPEG frame every ``interval_seconds`` from a video byte blob.

    Starts at t=0 and samples at each ``interval_seconds`` boundary until the
    end of the clip, so frame count roughly equals ``duration / interval_seconds``.
    Uses Pillow for encoding so output is always a supported image format (JPEG)
    regardless of the source video codec/container. Returns raw JPEG bytes for
    each frame.
    """
    from moviepy.editor import VideoFileClip  # defer heavy import

    # moviepy 1.0.3 requires a real file path (it calls .endswith on the path);
    # BytesIO is not accepted. Write the blob to a temp file first.
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
        tmp.write(video_bytes)
        tmp_path = tmp.name
    try:
        clip = VideoFileClip(tmp_path)
        try:
            duration = clip.duration or 0.0
            if duration <= 0.0:
                return []
            interval = max(interval_seconds, 1e-6)
            frames: list[bytes] = []
            t = 0.0
            while t < duration:
                frame = clip.get_frame(min(t, max(0.0, duration - 1e-6)))
                rgb = Image.fromarray(frame).convert("RGB")
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=85)
                frames.append(buf.getvalue())
                t += interval
            return frames
        finally:
            clip.close()
    finally:
        try:
            import os

            os.unlink(tmp_path)
        except OSError:
            pass


def video_data_url_to_frame_data_urls(
    video_data_url: str, interval_seconds: float = 3.0
) -> list[str]:
    """Convert a ``data:video/*;base64,...`` URL into JPEG ``data:image/jpeg`` URLs.

    Falls back to a single-frame conversion; returns an empty list if the input
    is not a video data URL or decoding fails. Callers can then send real image
    frames to image-only models such as DeepSeek.
    """
    if not video_data_url.startswith("data:video/"):
        return []
    try:
        video_bytes, _ = get_video_bytes_and_mime_type(video_data_url)
        frame_bytes = generate_video_frames(video_bytes, interval_seconds)
        return [
            f"data:image/jpeg;base64,{base64.b64encode(f).decode('ascii')}"
            for f in frame_bytes
        ]
    except Exception as exc:  # noqa: BLE001 - degrade gracefully
        print(f"[VIDEO] failed to extract frames: {exc}")
        return []

