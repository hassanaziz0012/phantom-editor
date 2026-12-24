"""Whisper invents text for silence; real speech with a poor score must survive."""
from video_editing.transcribe_cloud import drop_invented_speech


def seg(start, end, text, no_speech, logprob):
    return {"start": start, "end": end, "text": text, "no_speech_prob": no_speech, "avg_logprob": logprob}


def texts(segments):
    return [s["text"] for s in drop_invented_speech(segments, [])[0]]


def test_invented_text_is_dropped():
    assert texts([seg(0, 30, "Thank you.", 0.93, -0.31)]) == []
    assert texts([seg(0, 3, "I think you're doing a good job.", 0.49, -2.1)]) == []
    assert texts([seg(i * 3, i * 3 + 3, "I am so happy for you.", 0.6, -0.5) for i in range(4)]) == []


def test_real_speech_is_kept():
    assert texts([seg(0, 4, "I'm going to go to.", 0.79, -0.54), seg(4, 8, "pro edge.", 0.79, -0.54)]) == [
        "I'm going to go to.", "pro edge."]
    assert texts([seg(0, 1, "Thank you.", 0.02, -0.3), seg(1, 2, "Yeah.", 0.3, -0.4)]) == ["Thank you.", "Yeah."]


def test_words_go_with_their_segment():
    segments = [seg(0, 10, "Thank you.", 0.93, -0.31), seg(10, 12, "Got it.", 0.01, -0.2)]
    words = [{"start": 1, "end": 2, "word": "Thank"}, {"start": 10.2, "end": 10.5, "word": "Got"}]
    assert [w["word"] for w in drop_invented_speech(segments, words)[1]] == ["Got"]
