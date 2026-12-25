"""Inference-only Cnn14 (PANNs audio tagging), reading the checkpoint panns_inference uses.

Same maths and weights as ``panns_inference.AudioTagging``, without what makes it slow to start: building
that model imports matplotlib and librosa and randomises 80M weights that the checkpoint then replaces
(~5 s). Batch norms are folded into the convolutions once at load (outputs equal within float rounding).
Imports torch at the top, so import this module only when about to run the model.
"""

from __future__ import annotations

import os
import warnings
from pathlib import Path

import torch
import torch.nn.functional as F

N_FFT, HOP = 1024, 320
BLOCKS = 6


def _fold_batch_norm(weight, sd: dict, bn: str):
    """Conv weight and bias that also apply the batch norm after it (inference mode)."""
    scale = sd[f"{bn}.weight"] / torch.sqrt(sd[f"{bn}.running_var"] + 1e-5)
    return weight * scale.view(-1, 1, 1, 1), sd[f"{bn}.bias"] - sd[f"{bn}.running_mean"] * scale


class Cnn14:
    """Callable: float32 waveforms [B, samples] at 32 kHz -> AudioSet class probabilities [B, 527]."""

    def __init__(self, checkpoint: str):
        sd = torch.load(checkpoint, map_location="cpu")["model"]
        self.stft_real = sd["spectrogram_extractor.stft.conv_real.weight"]
        self.stft_imag = sd["spectrogram_extractor.stft.conv_imag.weight"]
        self.mel = sd["logmel_extractor.melW"]
        self.bn0 = [sd[f"bn0.{k}"] for k in ("running_mean", "running_var", "weight", "bias")]
        self.convs = []
        for b in range(1, BLOCKS + 1):
            for c in (1, 2):
                name = f"conv_block{b}"
                self.convs.append(_fold_batch_norm(sd[f"{name}.conv{c}.weight"], sd, f"{name}.bn{c}"))
        self.fc1 = sd["fc1.weight"], sd["fc1.bias"]
        self.fc_out = sd["fc_audioset.weight"], sd["fc_audioset.bias"]

    def _log_mel(self, wave):
        x = F.pad(wave[:, None, :], (N_FFT // 2, N_FFT // 2), mode="reflect")
        power = F.conv1d(x, self.stft_real, stride=HOP) ** 2 + F.conv1d(x, self.stft_imag, stride=HOP) ** 2
        mel = torch.matmul(power.transpose(1, 2), self.mel)          # [B, frames, mels]
        return 10.0 * torch.log10(torch.clamp(mel, min=1e-10))       # ref 1.0, no top_db

    def __call__(self, wave):
        mean, var, weight, bias = self.bn0
        x = F.batch_norm(self._log_mel(wave).transpose(1, 2)[..., None], mean, var, weight, bias)
        x = x.squeeze(-1).transpose(1, 2)[:, None]                   # [B, 1, frames, mels]
        for i, (w, b) in enumerate(self.convs):
            x = F.relu_(F.conv2d(x, w, b, padding=1))
            if i % 2 and i < len(self.convs) - 1:                    # the last block pools 1x1
                x = F.avg_pool2d(x, 2)
        x = x.mean(dim=3)
        x = x.amax(dim=2) + x.mean(dim=2)
        x = F.relu_(F.linear(x, *self.fc1))
        return torch.sigmoid(F.linear(x, *self.fc_out))


def export_onnx(checkpoint: str, output: Path) -> None:
    """Write the model as ONNX, for onnxruntime (~1.3x faster per window here, and no torch import)."""
    model = Cnn14(checkpoint)

    class Module(torch.nn.Module):
        def forward(self, wave):
            return model(wave)

    partial = output.with_name(f"{output.name}.{os.getpid()}.part")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            torch.onnx.export(Module(), (torch.zeros(2, 64000),), str(partial), dynamo=False, opset_version=17,
                              input_names=["wave"], output_names=["probs"],
                              dynamic_axes={"wave": {0: "batch", 1: "samples"}, "probs": {0: "batch"}})
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)
