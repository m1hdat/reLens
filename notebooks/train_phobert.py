"""Fine-tune PhoBERT on the exported bundle. Runs on a Kaggle GPU, without the repository.

python train_phobert.py --bundle DIR --output DIR

Twelve runs: reviews as written or 30% of them without accents, two encoder learning rates
and three seeds, spread over the available GPUs. The later epochs store probabilities for
Dev and Test.
The bundle has no Test labels, so nothing here can choose a model by its Test score. The
choice and the scores are made locally: python -m relens.ml.phobert score FILE
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import torch
import transformers
from torch import nn

MODEL, REVISION = "vinai/phobert-base-v2", "5fa53c5412ff8eaa68ac485d9ed891a35441e83d"
# Share of training reviews shown without accents, and the learning rate of the encoder.
VARIANTS = {"accents-2e-5": (0.0, 2e-5), "accents-4e-5": (0.0, 4e-5), "mixed-2e-5": (0.3, 2e-5), "mixed-4e-5": (0.3, 4e-5)}
MAX_TOKENS = 256
# Round 1 (6 epochs, heads at 2e-4, scaled attention, no mean) stopped before it had learned
# the rare aspects. This head was chosen on Dev with small stand-in models; see docs/ML.md.
HEAD_LR, WARMUP = 5e-3, 0.1
ACCESS_HELP = f"""Could not load {MODEL}. The authors require a free Hugging Face login:
1. Open https://huggingface.co/{MODEL} and accept the conditions.
2. Create a token with READ access at https://huggingface.co/settings/tokens
3. In Kaggle: Add-ons > Secrets, add it with the label HF_TOKEN and attach it to this notebook.
Also check that Settings > Internet is on."""


class AspectModel(nn.Module):
    """The mean of all words plus, per aspect, an attention query that finds its own words."""

    def __init__(self, encoder, aspects, dropout=0.1):
        super().__init__()
        self.encoder, size = encoder, encoder.config.hidden_size
        self.norm = nn.LayerNorm(size)
        self.query = nn.Parameter(torch.randn(aspects + 1, size) * 0.02)            # + OTHERS
        self.detect_w, self.detect_b = nn.Parameter(torch.zeros(aspects + 1, size)), nn.Parameter(torch.zeros(aspects + 1))
        self.polar_w, self.polar_b = nn.Parameter(torch.zeros(aspects, 3, size)), nn.Parameter(torch.zeros(aspects, 3))
        self.dropout = nn.Dropout(dropout)

    def forward(self, ids, mask):
        states = self.norm(self.encoder(input_ids=ids, attention_mask=mask).last_hidden_state)
        scores = torch.einsum("btd,ad->bat", states, self.query)
        weight = scores.masked_fill(mask[:, None] == 0, -1e4).softmax(-1)           # -1e4 also fits half precision
        mean = (states * mask[..., None]).sum(1, keepdim=True) / mask.sum(1)[:, None, None]
        pooled = self.dropout(torch.einsum("bat,btd->bad", weight, states) + mean)
        detection = (pooled * self.detect_w).sum(-1) + self.detect_b
        sentiment = torch.einsum("bad,acd->bac", pooled[:, :-1], self.polar_w) + self.polar_b
        return detection, sentiment


def read_split(bundle, name):
    return [json.loads(line) for line in (bundle / f"{name}.jsonl").read_text(encoding="utf-8").split("\n") if line]


def load_tokenizer(name, revision, sample):
    tokenizer = transformers.AutoTokenizer.from_pretrained(name, revision=revision)
    # A wrong tokenizer would train without an error and only give poor scores, so check it.
    ids = [i for t in sample for i in tokenizer(t, truncation=True, max_length=MAX_TOKENS)["input_ids"]]
    unknown = ids.count(tokenizer.unk_token_id) / len(ids)
    if unknown > 0.05:
        raise SystemExit(f"{unknown:.0%} of the tokens are unknown; the tokenizer does not match the model.")
    return tokenizer


def encode(tokenizer, texts):
    return [torch.tensor(i) for i in tokenizer(texts, truncation=True, max_length=MAX_TOKENS)["input_ids"]]


def pad(rows, value):
    ids = nn.utils.rnn.pad_sequence(rows, batch_first=True, padding_value=value)
    lengths = torch.tensor([len(r) for r in rows])
    return ids, (torch.arange(ids.shape[1])[None] < lengths[:, None]).long()


def batches(rows, size, generator):
    """Random batches of reviews with similar length, which keeps padding low."""
    order = torch.randperm(len(rows), generator=generator).tolist()
    chunk = size * 32
    groups = []
    for start in range(0, len(order), chunk):
        part = sorted(order[start:start + chunk], key=lambda i: len(rows[i]))
        groups += [part[i:i + size] for i in range(0, len(part), size)]
    return [groups[i] for i in torch.randperm(len(groups), generator=generator).tolist()]


@torch.no_grad()
def predict(model, rows, pad_id, device, size=64):
    model.eval()
    order = sorted(range(len(rows)), key=lambda i: len(rows[i]))
    detection, sentiment = [None] * len(rows), [None] * len(rows)
    for start in range(0, len(order), size):
        index = order[start:start + size]
        ids, mask = pad([rows[i] for i in index], pad_id)
        with torch.autocast(device.type, torch.float16, enabled=device.type == "cuda"):
            d, s = model(ids.to(device), mask.to(device))
        for i, a, b in zip(index, d.float().sigmoid().cpu().numpy(), s.float().softmax(-1).cpu().numpy(), strict=True):
            detection[i], sentiment[i] = a, b
    return np.stack(detection).astype(np.float16), np.stack(sentiment).astype(np.float16)


def progress(probability, presence):
    """Dev log-loss and micro-F1 at a fixed 0.5 cut-off, for the log only."""
    p, gold = np.clip(probability[:, :-1].astype(np.float64), 1e-4, 1 - 1e-4), presence[:, :-1] == 1
    loss = -np.where(gold, np.log(p), np.log(1 - p)).mean()
    guess = p >= 0.5
    return f"Dev loss {loss:.4f}, detection F1 {2 * (guess & gold).sum() / max(guess.sum() + gold.sum(), 1):.4f}"


def run(args, variant, seed):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    torch.manual_seed(seed)
    generator = torch.Generator().manual_seed(seed)
    manifest = json.loads((args.bundle / "phobert_manifest.json").read_text(encoding="utf-8"))
    train, dev, test = (read_split(args.bundle, s) for s in ["train", "dev", "test"])
    try:
        tokenizer = load_tokenizer(args.model, args.revision, [r["text"] for r in train[:500]])
        encoder = transformers.AutoModel.from_pretrained(args.model, revision=args.revision, add_pooling_layer=False)
    except OSError as exc:
        raise SystemExit(f"{ACCESS_HELP}\n\nOriginal error: {str(exc).splitlines()[0]}") from exc
    written, plain = (encode(tokenizer, [r[k] for r in train]) for k in ["text", "plain"])
    presence = torch.tensor([r["presence"] for r in train], dtype=torch.float32)
    polarity = torch.tensor([r["sentiment"] for r in train])
    held_out = {name: [encode(tokenizer, [r[k] for r in rows]) for k in ["text", "plain"]]
                for name, rows in [("dev", dev), ("test", test)]}
    dev_presence = np.array([r["presence"] for r in dev])

    plain_share, encoder_lr = VARIANTS[variant]
    model = AspectModel(encoder.float(), len(manifest["aspects"])).to(device)
    heads = [p for n, p in model.named_parameters() if not n.startswith("encoder.")]
    optimizer = torch.optim.AdamW([{"params": model.encoder.parameters(), "lr": encoder_lr}, {"params": heads, "lr": HEAD_LR}],
                                  weight_decay=0.01)
    steps = args.epochs * math.ceil(len(train) / args.batch)
    warmup = max(1, int(steps * WARMUP))
    schedule = torch.optim.lr_scheduler.LambdaLR(
        optimizer, lambda i: min((i + 1) / warmup, max(0.0, (steps - i) / max(1, steps - warmup))))
    scaler = torch.amp.GradScaler(device.type, enabled=device.type == "cuda")
    saved_epochs = sorted({max(1, round(args.epochs * part)) for part in [0.6, 0.8, 1.0]})
    stored = {f"{s}.{part}": [] for s in held_out for part in ["detection", "sentiment"]}
    started = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        use_plain = torch.rand(len(train), generator=generator) < plain_share
        rows = [plain[i] if use_plain[i] else written[i] for i in range(len(train))]
        total = 0.0
        groups = batches(rows, args.batch, generator)
        for group in groups:
            ids, mask = pad([rows[i] for i in group], tokenizer.pad_token_id)
            with torch.autocast(device.type, torch.float16, enabled=device.type == "cuda"):
                detection, sentiment = model(ids.to(device), mask.to(device))
            loss = nn.functional.binary_cross_entropy_with_logits(detection.float(), presence[group].to(device))
            target = polarity[group].to(device)
            if (target >= 0).any():                    # -1 marks an aspect that the review does not mention
                loss = loss + nn.functional.cross_entropy(sentiment.float().flatten(0, 1), target.flatten(), ignore_index=-1)
            optimizer.zero_grad(set_to_none=True)
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            scaler.step(optimizer)
            scaler.update()
            schedule.step()
            total += loss.item()
        if not math.isfinite(total):
            raise SystemExit(f"{variant} seed {seed}: the loss is no longer finite.")
        note = progress(predict(model, held_out["dev"][0], tokenizer.pad_token_id, device)[0], dev_presence)
        for split, styles in held_out.items() if epoch in saved_epochs else []:
            outputs = [predict(model, style, tokenizer.pad_token_id, device) for style in styles]
            stored[f"{split}.detection"].append(np.stack([o[0] for o in outputs]))
            stored[f"{split}.sentiment"].append(np.stack([o[1] for o in outputs]))
        spent = (time.time() - started) / 60
        print(f"{variant:12} seed {seed} | epoch {epoch}/{args.epochs} | train loss {total / len(groups):.4f} | {note} | "
              f"{spent:.1f} min, about {spent / epoch * (args.epochs - epoch):.1f} min left in this run", flush=True)
    details = {"variant": variant, "seed": seed, "bundle_id": manifest["bundle_id"], "model": args.model,
               "revision": args.revision, "epochs": args.epochs, "saved_epochs": saved_epochs, "batch": args.batch,
               "minutes": round((time.time() - started) / 60, 2),
               "device": torch.cuda.get_device_name(0) if device.type == "cuda" else "cpu",
               "torch": torch.__version__, "transformers": transformers.__version__}
    # Arrays are saved epochs x (written, plain) x reviews x aspects [x polarity].
    path = run_file(args, variant, seed)
    with path.with_suffix(".tmp").open("wb") as stream:
        np.savez_compressed(stream, details=np.array(json.dumps(details)), **{k: np.stack(v) for k, v in stored.items()})
    path.with_suffix(".tmp").replace(path)


def run_file(args, variant, seed):
    return args.output / f"run-{variant}-{seed}.npz"


def run_all(args):
    """One process per GPU. Finished runs are kept, so a stopped notebook can continue."""
    waiting = [(v, s) for s in args.seeds for v in VARIANTS if not run_file(args, v, s).exists()]
    free = list(range(max(1, torch.cuda.device_count())))
    print(f"{len(waiting)} runs on {torch.cuda.device_count()} GPU(s)", flush=True)
    active = {}
    try:
        while waiting or active:
            while waiting and free:
                gpu, (variant, seed) = free.pop(0), waiting.pop(0)
                command = [sys.executable, "-X", "utf8", __file__, *sys.argv[1:], "--job", variant, str(seed)]
                environment = os.environ | {"TOKENIZERS_PARALLELISM": "false"}
                if torch.cuda.is_available():
                    environment["CUDA_VISIBLE_DEVICES"] = str(gpu)
                active[subprocess.Popen(command, env=environment)] = gpu
            for process in [p for p in active if p.poll() is not None]:
                free.append(active.pop(process))
                if process.returncode:
                    raise SystemExit("A run failed; its message is above.")
            time.sleep(1)
    finally:
        for process in active:
            process.terminate()


def merge(args):
    files = {}
    for variant in VARIANTS:
        for seed in args.seeds:
            with np.load(run_file(args, variant, seed), allow_pickle=False) as data:
                files |= {f"{variant}/{seed}/{name}": data[name] for name in data.files}
    path = args.output / "phobert_predictions.npz"
    np.savez_compressed(path, **files)
    print(f"Done. Download {path} ({path.stat().st_size / 1e6:.0f} MB).")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--revision", default=REVISION)
    parser.add_argument("--epochs", type=int, default=15)
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    parser.add_argument("--allow-cpu", action="store_true", help="For tests with a tiny model; the real one would take days.")
    parser.add_argument("--job", nargs=2, metavar=("VARIANT", "SEED"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.job:
        return run(args, args.job[0], int(args.job[1]))
    if not torch.cuda.is_available() and not args.allow_cpu:
        raise SystemExit("No GPU found. In Kaggle: Settings > Accelerator > GPU T4 x2.")
    run_all(args)
    merge(args)


if __name__ == "__main__":
    main()
