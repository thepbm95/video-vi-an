import base64
import io
import json
import logging
import wave
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from tests.helpers.scenes import make_settings

from vian_studio.jobs.schemas import JobError, RetryableJobError
from vian_studio.speech.gemini import GeminiTtsProvider, build_gemini_provider
from vian_studio.speech.protocols import (
    TtsProviderError,
    TtsQueuedError,
    TtsRequest,
    TtsTransientError,
)

KEY = "AIza-test-secret-key-0123456789"
PCM = b"\x10\x00\xf0\xff" * 2400  # 0.2 s of 24 kHz mono 16-bit


def request(**overrides: object) -> TtsRequest:
    values: dict[str, object] = {
        "text": "Bữa cơm nào cũng có người chờ bạn về.",
        "provider": "gemini",
        "voice": "Kore",
        "video_duration_ms": 30_000,
    }
    values.update(overrides)
    return TtsRequest(**values)  # type: ignore[arg-type]


def ok_body(data: bytes = PCM, mime: str = "audio/L16;codec=pcm;rate=24000") -> dict[str, object]:
    return {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"inlineData": {"mimeType": mime, "data": base64.b64encode(data).decode()}}
                    ]
                }
            }
        ]
    }


def provider(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: object
) -> tuple[GeminiTtsProvider, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return handler(req)

    client = httpx.Client(transport=httpx.MockTransport(record))
    return GeminiTtsProvider(SecretStr(KEY), client=client, **kwargs), seen  # type: ignore[arg-type]


def test_success_returns_a_wav_wrapping_the_pcm() -> None:
    gemini, _ = provider(lambda _r: httpx.Response(200, json=ok_body()))
    result = gemini.synthesize(request())
    assert result.audio_format == "wav"
    assert result.provider_voice_id == "Kore"
    assert result.speed_applied is False
    with wave.open(io.BytesIO(result.audio)) as handle:
        assert handle.getframerate() == 24_000
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.readframes(handle.getnframes()) == PCM
    assert result.provider_meta["model"] == GeminiTtsProvider.DEFAULT_MODEL


def test_request_shape_and_key_placement() -> None:
    gemini, seen = provider(lambda _r: httpx.Response(200, json=ok_body()))
    gemini.synthesize(request(voice="Puck"))
    (sent,) = seen
    assert sent.method == "POST"
    assert sent.url.path.endswith(f"/models/{GeminiTtsProvider.DEFAULT_MODEL}:generateContent")
    assert sent.headers["x-goog-api-key"] == KEY
    assert KEY not in str(sent.url) and KEY not in sent.content.decode()
    body = json.loads(sent.content)
    assert body["contents"][0]["parts"][0]["text"].endswith("người chờ bạn về.")
    config = body["generationConfig"]
    assert config["responseModalities"] == ["AUDIO"]
    voice = config["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"]
    assert voice == "Puck"


def test_text_is_read_verbatim_without_an_added_instruction() -> None:
    gemini, seen = provider(lambda _r: httpx.Response(200, json=ok_body()))
    gemini.synthesize(request(text="Cơm nóng canh ngọt."))
    assert json.loads(seen[0].content)["contents"][0]["parts"][0]["text"] == "Cơm nóng canh ngọt."


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_rate_limit_and_server_errors_are_retryable(status: int) -> None:
    gemini, _ = provider(lambda _r: httpx.Response(status, json={"error": {"message": "busy"}}))
    with pytest.raises(TtsTransientError) as raised:
        gemini.synthesize(request())
    assert isinstance(raised.value, RetryableJobError)


@pytest.mark.parametrize(
    "error",
    [httpx.ReadTimeout("slow"), httpx.ConnectTimeout("slow"), httpx.ConnectError("down")],
)
def test_timeouts_and_connection_errors_are_retryable(error: httpx.HTTPError) -> None:
    def boom(_r: httpx.Request) -> httpx.Response:
        raise error

    gemini, _ = provider(boom)
    with pytest.raises(RetryableJobError):
        gemini.synthesize(request())


def test_accepted_but_not_ready_is_a_queued_retryable_error() -> None:
    gemini, _ = provider(lambda _r: httpx.Response(202, json={"status": "queued"}))
    with pytest.raises(TtsQueuedError) as raised:
        gemini.synthesize(request())
    assert isinstance(raised.value, RetryableJobError)


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_terminal(status: int) -> None:
    gemini, _ = provider(lambda _r: httpx.Response(status, json={"error": {"message": "no"}}))
    with pytest.raises(TtsProviderError) as raised:
        gemini.synthesize(request())
    assert isinstance(raised.value, JobError)
    assert not isinstance(raised.value, RetryableJobError)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"candidates": []},
        {"promptFeedback": {"blockReason": "SAFETY"}},
        {"candidates": [{"content": {"parts": [{"text": "hello"}]}}]},
        {"candidates": [{"finishReason": "OTHER"}]},
    ],
)
def test_a_200_without_audio_is_terminal(body: dict[str, object]) -> None:
    gemini, _ = provider(lambda _r: httpx.Response(200, json=body))
    with pytest.raises(TtsProviderError):
        gemini.synthesize(request())


def test_malformed_payloads_are_terminal() -> None:
    for response in (
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, json=ok_body(mime="audio/L16;rate=abc")),
        httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {}}]}}]}),
        httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"inlineData": {"mimeType": "audio/L16", "data": "!!"}}]
                        }
                    }
                ]
            },
        ),
    ):
        gemini, _ = provider(lambda _r, r=response: r)  # type: ignore[misc]
        with pytest.raises(TtsProviderError):
            gemini.synthesize(request())


def test_empty_audio_is_terminal() -> None:
    gemini, _ = provider(lambda _r: httpx.Response(200, json=ok_body(b"")))
    with pytest.raises(TtsProviderError):
        gemini.synthesize(request())


def test_a_ready_made_container_is_passed_through() -> None:
    gemini, _ = provider(lambda _r: httpx.Response(200, json=ok_body(b"ID3....", "audio/mpeg")))
    result = gemini.synthesize(request())
    assert result.audio_format == "mp3"
    assert result.audio == b"ID3...."


def test_the_key_never_appears_in_errors_repr_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    echo = httpx.Response(400, json={"error": {"message": f"API key not valid: {KEY}"}})
    gemini, _ = provider(lambda _r: echo)
    with pytest.raises(TtsProviderError) as raised:
        gemini.synthesize(request())
    assert KEY not in str(raised.value)
    assert KEY not in repr(gemini) and KEY not in str(gemini)
    assert KEY not in caplog.text

    def boom(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {r.url} with {KEY}")

    gemini, _ = provider(boom)
    with pytest.raises(TtsTransientError) as raised:
        gemini.synthesize(request())
    assert KEY not in str(raised.value)
    assert KEY not in caplog.text


def test_result_metadata_holds_no_secret() -> None:
    gemini, _ = provider(lambda _r: httpx.Response(200, json=ok_body()))
    result = gemini.synthesize(request())
    assert KEY not in json.dumps(result.provider_meta)
    assert KEY.encode() not in result.audio


def test_a_blank_key_is_refused_at_construction() -> None:
    with pytest.raises(TtsProviderError):
        GeminiTtsProvider(SecretStr("  "))


def test_builder_returns_none_without_a_key(tmp_path: Path) -> None:
    assert build_gemini_provider(make_settings(tmp_path)) is None
    assert build_gemini_provider(make_settings(tmp_path, gemini_api_key=SecretStr(""))) is None


def test_builder_builds_a_provider_from_the_settings_key(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path, gemini_api_key=SecretStr(KEY), gemini_tts_model="gemini-test-tts"
    )
    built = build_gemini_provider(settings)
    assert built is not None and built.name == "gemini"
    assert built.model == "gemini-test-tts"
    assert KEY not in repr(built)


def test_remote_error_text_is_capped_and_scrubbed_of_key_shaped_values() -> None:
    nasty = (
        "bad request https://x/v1?key=AIzaSyDUMMYDUMMYDUMMYDUMMY12345&alt=json "
        "headers {x-goog-api-key: AIzaSyDUMMY2DUMMY2DUMMY2DUMMY2123} " + "x" * 500
    )
    gemini, _ = provider(lambda _r: httpx.Response(400, json={"error": {"message": nasty}}))
    with pytest.raises(TtsProviderError) as raised:
        gemini.synthesize(request())
    text = str(raised.value)
    assert "AIza" not in text
    assert "key=[redacted]" in text
    assert len(text) < 320


def test_transport_errors_do_not_chain_the_original_exception() -> None:
    def boom(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {r.url} with {KEY}")

    gemini, _ = provider(boom)
    with pytest.raises(TtsTransientError) as raised:
        gemini.synthesize(request())
    assert raised.value.__cause__ is None
    assert raised.value.__context__ is None
