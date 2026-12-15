"""Petit modèle de langage local (ONNX) pour les mesures statistiques d'écriture IA.

Qwen2.5-0.5B-Instruct en ONNX int8 (~512 Mo, téléchargé une seule fois) tourne
sur le processeur avec ONNX Runtime, sans PyTorch ni carte graphique
(~330 jetons/s sur 4 cœurs).

Mesures, par passage d'environ 256 jetons :
- log-perplexité : à quel point chaque mot était « attendu » par le modèle ;
- burstiness : à quel point cette surprise varie d'un mot à l'autre. Un humain
  alterne mots attendus et choix inattendus ; un texte d'IA est régulièrement
  prévisible.

Le score Binoculars (Hans et al., 2024), qui demande un second modèle, a été
essayé : sur des passages courts, techniques et en français, il séparait moins
bien les textes humains des textes d'IA (AUC 0,74) que ces deux mesures
(AUC 0,89), pour deux fois plus de calcul. Il n'est donc pas utilisé.
"""

from __future__ import annotations

import glob
import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MODEL_REPO = "onnx-community/Qwen2.5-0.5B-Instruct"
MODEL_FILE = "onnx/model_int8.onnx"
FILES = (MODEL_FILE, "tokenizer.json", "config.json")
CHUNK_TOKENS = 256
MIN_TOKENS = 64


class OnnxCausalLM:
    def __init__(self, folder: str | Path, threads: int | None = None):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = Path(folder)
        options = ort.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        options.enable_cpu_mem_arena = False  # rend la mémoire après chaque passage
        self.session = ort.InferenceSession(str(folder / MODEL_FILE), options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        config = json.loads((folder / "config.json").read_text())
        self.layers = config["num_hidden_layers"]
        self.kv_heads = config["num_key_value_heads"]
        self.head_dim = config["hidden_size"] // config["num_attention_heads"]
        self.input_names = {i.name for i in self.session.get_inputs()}

    def encode(self, text: str) -> list[int]:
        return self.tokenizer.encode(text, add_special_tokens=False).ids

    def logits(self, ids: list[int]) -> np.ndarray:
        """Scores bruts du jeton suivant à chaque position : tableau (len(ids), vocabulaire)."""
        n = len(ids)
        feeds = {
            "input_ids": np.array([ids], dtype=np.int64),
            "attention_mask": np.ones((1, n), dtype=np.int64),
            "position_ids": np.arange(n, dtype=np.int64)[None, :],
        }
        empty = np.zeros((1, self.kv_heads, 0, self.head_dim), dtype=np.float32)
        for layer in range(self.layers):
            for kind in ("key", "value"):
                name = f"past_key_values.{layer}.{kind}"
                if name in self.input_names:
                    feeds[name] = empty
        return self.session.run(["logits"], feeds)[0][0]

    def surprise(self, ids: list[int]) -> np.ndarray:
        """-log P(jeton i+1 | début) pour chaque jeton à partir du deuxième.

        Calcul en place sur les scores bruts (150 000 mots du vocabulaire par
        position) pour ne pas multiplier les copies en mémoire."""
        logits = self.logits(ids)[:-1].astype(np.float32, copy=False)
        rows = np.arange(len(ids) - 1)
        target = logits[rows, np.array(ids[1:])].copy()
        peak = logits.max(axis=1)
        logits -= peak[:, None]
        np.exp(logits, out=logits)
        log_norm = np.log(logits.sum(axis=1)) + peak
        return log_norm - target


@dataclass(frozen=True, slots=True)
class ChunkScore:
    tokens: int
    log_ppl: float  # surprise moyenne (log-perplexité) : bas = texte très prévisible
    burstiness: float  # écart type de la surprise : bas = texte uniformément prévisible


class LocalLM(OnnxCausalLM):
    def score_ids(self, ids: list[int]) -> ChunkScore:
        surprise = self.surprise(ids)
        return ChunkScore(len(ids), float(surprise.mean()), float(surprise.std()))

    def score_text(self, text: str) -> ChunkScore | None:
        ids = self.encode(text)[:CHUNK_TOKENS]
        if len(ids) < MIN_TOKENS:
            return None
        return self.score_ids(ids)


def find_model_folder(cache_dir: str | Path, repo: str) -> Path | None:
    """Dossier d'un modèle déjà téléchargé (cache Hugging Face) ou None."""
    pattern = str(Path(cache_dir) / f"models--{repo.replace('/', '--')}" / "snapshots" / "*")
    for folder in sorted(glob.glob(pattern)):
        if all((Path(folder) / f).exists() for f in FILES):
            return Path(folder)
    return None


def download_model(cache_dir: str | Path, repo: str) -> Path:
    from huggingface_hub import hf_hub_download

    for f in FILES:
        hf_hub_download(repo, f, cache_dir=str(cache_dir))
    folder = find_model_folder(cache_dir, repo)
    if folder is None:  # pragma: no cover
        raise RuntimeError(f"Modèle {repo} introuvable après téléchargement")
    return folder


def load_lm(cache_dir: str | Path, *, download: bool = True, threads: int | None = None) -> LocalLM:
    folder = find_model_folder(cache_dir, MODEL_REPO)
    if folder is None:
        if not download:
            raise FileNotFoundError(f"Modèle {MODEL_REPO} absent de {cache_dir}")
        folder = download_model(cache_dir, MODEL_REPO)
    threads = threads or int(os.environ.get("VERITEXTE_THREADS", "0")) or None
    return LocalLM(folder, threads)
