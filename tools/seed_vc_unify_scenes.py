"""
Low-VRAM Zero-Shot Speech-to-Speech Voice Unifier (Seed-VC wrapper for Muse Agent Studio).
Converts scene 2..N speech audio to match scene 1's exact speaker timbre & vocal identity
while preserving 100% Vietnamese pronunciation, tones, emotion, and 1:1 lip-sync timing.
Designed to run cleanly on 3GB VRAM GPUs (GTX 1060 sm_61) or CPU fallback.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import sys
import time
import warnings

warnings.simplefilter("ignore")

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
os.chdir(SCRIPT_DIR)
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
os.environ.setdefault("HF_HUB_CACHE", str(SCRIPT_DIR / "checkpoints" / "hf_cache"))

import librosa
import numpy as np
import soundfile as sf
import torch
import torchaudio
import yaml

from hf_utils import load_custom_model_from_hf
from modules.audio import mel_spectrogram
from modules.campplus.DTDNN import CAMPPlus
from modules.commons import build_model, load_checkpoint, recursive_munch


def _pick_device(req: str) -> torch.device:
    if req == "cpu":
        return torch.device("cpu")
    if torch.cuda.is_available():
        try:
            free_bytes, _ = torch.cuda.mem_get_info()
            free_mb = free_bytes / (1024 * 1024)
            print(f"[seed-vc] CUDA detected: {torch.cuda.get_device_name(0)} (free {free_mb:.0f} MB)", flush=True)
            if free_mb >= 650 or req == "cuda":
                return torch.device("cuda")
            print("[seed-vc] Free VRAM < 650 MB, falling back to CPU.", flush=True)
        except Exception as exc:
            print(f"[seed-vc] CUDA probe failed ({exc}), using CPU.", flush=True)
    return torch.device("cpu")


def _crossfade(chunk1: np.ndarray, chunk2: np.ndarray, overlap: int) -> np.ndarray:
    fade_out = np.cos(np.linspace(0, np.pi / 2, overlap)) ** 2
    fade_in = np.cos(np.linspace(np.pi / 2, 0, overlap)) ** 2
    if len(chunk2) < overlap:
        chunk2[: len(chunk2)] = (
            chunk2[: len(chunk2)] * fade_in[: len(chunk2)]
            + chunk1[-overlap : -overlap + len(chunk2)] * fade_out[: len(chunk2)]
        )
    else:
        chunk2[:overlap] = chunk2[:overlap] * fade_in + chunk1[-overlap:] * fade_out
    return chunk2


def load_vc_pipeline(device: torch.device, offload_encoders: bool = True, f0_condition: bool = False):
    """
    Load Seed-VC DiT + CAMPPlus + BigVGAN (22kHz whisper-small OR 44.1kHz F0-conditioned RMVPE).
    When offload_encoders=True on <=4GB GPUs, Whisper & CAMPPlus & RMVPE run on CPU (0 MB VRAM),
    leaving CUDA exclusively for DiT + BigVGAN.
    """
    enc_device = torch.device("cpu") if (offload_encoders and device.type == "cuda") else device

    if not f0_condition:
        dit_ckpt, dit_cfg = load_custom_model_from_hf(
            "Plachta/Seed-VC",
            "DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth",
            "config_dit_mel_seed_uvit_whisper_small_wavenet.yml",
        )
        f0_fn = None
    else:
        dit_ckpt, dit_cfg = load_custom_model_from_hf(
            "Plachta/Seed-VC",
            "DiT_seed_v2_uvit_whisper_base_f0_44k_bigvgan_pruned_ft_ema_v2.pth",
            "config_dit_mel_seed_uvit_whisper_base_f0_44k.yml",
        )
        from modules.rmvpe import RMVPE

        rmvpe_path = load_custom_model_from_hf("lj1995/VoiceConversionWebUI", "rmvpe.pt", None)
        f0_extractor = RMVPE(rmvpe_path, is_half=False, device=enc_device)
        f0_fn = f0_extractor.infer_from_audio
    config = yaml.safe_load(open(dit_cfg, "r", encoding="utf-8"))
    model_params = recursive_munch(config["model_params"])
    model_params.dit_type = "DiT"
    model = build_model(model_params, stage="DiT")
    model, _, _, _ = load_checkpoint(
        model, None, dit_ckpt, load_only_params=True, ignore_modules=[], is_distributed=False
    )
    for key in model:
        model[key].eval().to(device)
    model.cfm.estimator.setup_caches(max_batch_size=1, max_seq_length=8192)

    local_camp = SCRIPT_DIR / "campplus_cn_common.bin"
    camp_ckpt = (
        str(local_camp)
        if local_camp.is_file() and local_camp.stat().st_size > 1_000_000
        else load_custom_model_from_hf("funasr/campplus", "campplus_cn_common.bin", config_filename=None)
    )
    campplus = CAMPPlus(feat_dim=80, embedding_size=192)
    campplus.load_state_dict(torch.load(camp_ckpt, map_location="cpu"))
    campplus.eval().to(enc_device)

    from modules.bigvgan import bigvgan

    bigvgan_model = bigvgan.BigVGAN.from_pretrained(model_params.vocoder.name, use_cuda_kernel=False)
    bigvgan_model.remove_weight_norm()
    # Keep BigVGAN on CPU during Phase 1 (DiT diffusion) so peak VRAM on 3GB GPUs stays <600 MB!
    bigvgan_model = bigvgan_model.eval().to(enc_device)

    from transformers import AutoFeatureExtractor, WhisperModel

    whisper_name = model_params.speech_tokenizer.name
    whisper_dtype = torch.float16 if enc_device.type == "cuda" else torch.float32
    whisper_model = WhisperModel.from_pretrained(whisper_name, torch_dtype=whisper_dtype).to(enc_device)
    del whisper_model.decoder
    whisper_model.eval()
    whisper_fe = AutoFeatureExtractor.from_pretrained(whisper_name)

    def semantic_fn(waves_16k_cpu: torch.Tensor) -> torch.Tensor:
        ori_inputs = whisper_fe(
            [waves_16k_cpu.squeeze(0).cpu().numpy()],
            return_tensors="pt",
            return_attention_mask=True,
            sampling_rate=16000,
        )
        feats = whisper_model._mask_input_features(
            ori_inputs.input_features, attention_mask=ori_inputs.attention_mask
        ).to(enc_device)
        with torch.no_grad():
            out = whisper_model.encoder(
                feats.to(whisper_model.encoder.dtype),
                head_mask=None,
                output_attentions=False,
                output_hidden_states=False,
                return_dict=True,
            )
        s_ori = out.last_hidden_state.to(torch.float32)
        s_ori = s_ori[:, : waves_16k_cpu.size(-1) // 320 + 1]
        return s_ori.to(device)

    sr = int(config["preprocess_params"]["sr"])
    hop_length = int(config["preprocess_params"]["spect_params"]["hop_length"])
    mel_fn_args = {
        "n_fft": config["preprocess_params"]["spect_params"]["n_fft"],
        "win_size": config["preprocess_params"]["spect_params"]["win_length"],
        "hop_size": hop_length,
        "num_mels": config["preprocess_params"]["spect_params"]["n_mels"],
        "sampling_rate": sr,
        "fmin": config["preprocess_params"]["spect_params"].get("fmin", 0),
        "fmax": None if config["preprocess_params"]["spect_params"].get("fmax", "None") == "None" else 8000,
        "center": False,
    }
    to_mel = lambda x: mel_spectrogram(x, **mel_fn_args)
    return model, semantic_fn, f0_fn, bigvgan_model, campplus, to_mel, sr, hop_length, enc_device


@torch.no_grad()
def convert_batch(
    ref_wav: str,
    sources: list[str],
    outputs: list[str],
    steps: int = 20,
    cfg_rate: float = 0.7,
    req_device: str = "auto",
    f0_condition: bool = False,
) -> None:
    t_all = time.time()
    device = _pick_device(req_device)
    use_fp16 = device.type == "cuda"
    model, semantic_fn, f0_fn, vocoder_fn, campplus, to_mel, sr, hop_length, enc_device = load_vc_pipeline(
        device, offload_encoders=True, f0_condition=f0_condition
    )
    print(f"[seed-vc] Pipeline loaded in {time.time() - t_all:.1f}s (device={device}, fp16={use_fp16}, sr={sr}, f0={f0_condition})", flush=True)

    # Prepare reference prompt ONCE (limit to 12s clean speech for optimal context speed & fidelity)
    ref_np = librosa.load(ref_wav, sr=sr)[0]
    ref_np = ref_np[: sr * 12]
    ref_t = torch.tensor(ref_np).unsqueeze(0).float().to(device)
    ori_16k = torchaudio.functional.resample(ref_t.cpu(), sr, 16000)
    s_ori = semantic_fn(ori_16k)
    mel2 = to_mel(ref_t)
    t2_len = torch.LongTensor([mel2.size(2)]).to(device)

    feat2 = torchaudio.compliance.kaldi.fbank(ori_16k, num_mel_bins=80, dither=0, sample_frequency=16000)
    feat2 = feat2 - feat2.mean(dim=0, keepdim=True)
    style2 = campplus(feat2.unsqueeze(0).to(enc_device)).to(device)

    f0_ori_t = None
    med_log_f0_ori = None
    if f0_condition and f0_fn is not None:
        f0_ori_np = f0_fn(ori_16k[0], thred=0.03)
        f0_ori_t = torch.from_numpy(f0_ori_np).to(device)[None]
        voiced_ori = f0_ori_t[f0_ori_t > 1]
        if voiced_ori.numel() > 0:
            med_log_f0_ori = torch.median(torch.log(voiced_ori + 1e-5))

    prompt_cond, _, _, _, _ = model.length_regulator(s_ori, ylens=t2_len, n_quantizers=3, f0=f0_ori_t)

    max_context_window = sr // hop_length * 30
    overlap_frame_len = 16
    overlap_wave_len = overlap_frame_len * hop_length
    max_source_window = max(64, max_context_window - mel2.size(2))

    # Two-phase low-VRAM pipeline for 3GB GPUs (eliminates Windows WDDM VRAM paging):
    # Phase 1: Run DiT diffusion for ALL scenes while BigVGAN stays on CPU (~500 MB peak VRAM).
    mel_batches: list[tuple[str, str, int, list[torch.Tensor], float]] = []
    for src_path, out_path in zip(sources, outputs):
        t0 = time.time()
        src_np = librosa.load(src_path, sr=sr)[0]
        orig_len = len(src_np)
        src_t = torch.tensor(src_np).unsqueeze(0).float().to(device)
        src_16k = torchaudio.functional.resample(src_t.cpu(), sr, 16000)
        s_alt = semantic_fn(src_16k)
        mel = to_mel(src_t)
        t_len = torch.LongTensor([mel.size(2)]).to(device)

        shifted_f0 = None
        if f0_condition and f0_fn is not None:
            f0_alt_np = f0_fn(src_16k[0], thred=0.03)
            f0_alt_t = torch.from_numpy(f0_alt_np).to(device)[None]
            voiced_alt = f0_alt_t[f0_alt_t > 1]
            if med_log_f0_ori is not None and voiced_alt.numel() > 0:
                log_alt = torch.log(f0_alt_t + 1e-5)
                med_log_alt = torch.median(torch.log(voiced_alt + 1e-5))
                shifted_log = log_alt.clone()
                shifted_log[f0_alt_t > 1] = log_alt[f0_alt_t > 1] - med_log_alt + med_log_f0_ori
                shifted_f0 = torch.exp(shifted_log)
            else:
                shifted_f0 = f0_alt_t

        cond, _, _, _, _ = model.length_regulator(s_alt, ylens=t_len, n_quantizers=3, f0=shifted_f0)

        processed_frames = 0
        mel_chunks: list[torch.Tensor] = []
        while processed_frames < cond.size(1):
            chunk_cond = cond[:, processed_frames : processed_frames + max_source_window]
            is_last = processed_frames + max_source_window >= cond.size(1)
            cat_cond = torch.cat([prompt_cond, chunk_cond], dim=1)
            with torch.autocast(device_type=device.type, dtype=torch.float16 if use_fp16 else torch.float32):
                vc_mel = model.cfm.inference(
                    cat_cond,
                    torch.LongTensor([cat_cond.size(1)]).to(device),
                    mel2,
                    style2,
                    None,
                    steps,
                    inference_cfg_rate=cfg_rate,
                )
                vc_mel = vc_mel[:, :, mel2.size(-1) :]
            mel_chunks.append(vc_mel.float().cpu())
            if is_last:
                break
            processed_frames += vc_mel.size(2) - overlap_frame_len
        mel_batches.append((src_path, out_path, orig_len, mel_chunks, t0))
        if device.type == "cuda":
            torch.cuda.empty_cache()

    # Phase 2: Offload DiT to CPU, move BigVGAN to GPU (if enough free VRAM), vocode all mels fast!
    if device.type == "cuda":
        for key in model:
            model[key].to("cpu")
        del prompt_cond, mel2, style2, s_ori
        torch.cuda.empty_cache()
        try:
            free_b, _ = torch.cuda.mem_get_info()
            voc_dev = torch.device("cuda") if free_b >= 900 * 1024 * 1024 else torch.device("cpu")
        except Exception:
            voc_dev = torch.device("cpu")
        vocoder_fn = vocoder_fn.to(voc_dev)
    else:
        voc_dev = torch.device("cpu")

    for src_path, out_path, orig_len, mel_chunks, t0 in mel_batches:
        chunks: list[np.ndarray] = []
        prev_chunk = None
        for ci, m_cpu in enumerate(mel_chunks):
            is_last = ci == len(mel_chunks) - 1
            if voc_dev.type == "cuda":
                with torch.autocast(device_type="cuda", dtype=torch.float16):
                    vc_wave = vocoder_fn(m_cpu.to(voc_dev)).float().squeeze()
            else:
                vc_wave = vocoder_fn(m_cpu.to(voc_dev)).float().squeeze()
            if vc_wave.ndim == 1:
                vc_wave = vc_wave[None, :]
            if ci == 0:
                if is_last:
                    chunks.append(vc_wave[0].cpu().numpy())
                    break
                chunks.append(vc_wave[0, :-overlap_wave_len].cpu().numpy())
                prev_chunk = vc_wave[0, -overlap_wave_len:].cpu().numpy()
            elif is_last:
                chunks.append(_crossfade(prev_chunk, vc_wave[0].cpu().numpy(), overlap_wave_len))
            else:
                chunks.append(_crossfade(prev_chunk, vc_wave[0, :-overlap_wave_len].cpu().numpy(), overlap_wave_len))
                prev_chunk = vc_wave[0, -overlap_wave_len:].cpu().numpy()

        out_np = np.concatenate(chunks).astype(np.float32)
        # Match exact sample count of source so 1:1 lip-sync has 0.000s drift
        if len(out_np) > orig_len:
            out_np = out_np[:orig_len]
        elif len(out_np) < orig_len:
            out_np = np.pad(out_np, (0, orig_len - len(out_np)))
        peak = float(np.max(np.abs(out_np)) + 1e-7)
        if peak > 0.96:
            out_np = out_np * (0.96 / peak)

        pathlib.Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        sf.write(out_path, out_np, sr, subtype="PCM_16")
        if voc_dev.type == "cuda":
            torch.cuda.empty_cache()
        print(
            f"[seed-vc] Converted {pathlib.Path(src_path).name} -> {pathlib.Path(out_path).name} "
            f"({orig_len/sr:.2f}s audio, voc={voc_dev.type}, total {time.time()-t0:.2f}s)",
            flush=True,
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True)
    ap.add_argument("--sources", nargs="+", required=True)
    ap.add_argument("--outputs", nargs="+", required=True)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--cfg-rate", type=float, default=0.7)
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--f0-condition", action="store_true")
    args = ap.parse_args()
    if len(args.sources) != len(args.outputs):
        raise SystemExit("--sources and --outputs must have identical length")
    convert_batch(
        args.ref,
        args.sources,
        args.outputs,
        steps=args.steps,
        cfg_rate=args.cfg_rate,
        req_device=args.device,
        f0_condition=args.f0_condition,
    )


if __name__ == "__main__":
    main()
