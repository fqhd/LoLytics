# train.py
import os
import csv
import json
import math

import numpy as np
import joblib
import torch
import torch.nn.functional as F
from torch.optim.lr_scheduler import LambdaLR
from torch.utils.data import TensorDataset, DataLoader
from tqdm import tqdm
import matplotlib.pyplot as plt
import seaborn as sns

from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from model.network import DraftTransformer, NUM_CHAMPS


CKPT_PATH        = 'logreg.joblib'
BIN_PATH         = 'logreg.bin'
DRAFT_CKPT_PATH  = 'draft_transformer.pt'

GAMES_CSV_CANDIDATES = ('dataset/games.csv', 'games.csv')
CHAMPION_TO_INDEX_CANDIDATES = (
    'champion_to_index.json',
    'model/champion_to_index.json',
    'dataset/champion_to_index.json',
)

ROLE_ORDER = ['TOP', 'JUNGLE', 'MIDDLE', 'BOTTOM', 'UTILITY']
SIDE_ORDER = ['blue', 'red']

ROLE_ALIASES = {
    'TOP': 'TOP',
    'JUNGLE': 'JUNGLE',
    'MIDDLE': 'MIDDLE', 'MID': 'MIDDLE',
    'BOTTOM': 'BOTTOM', 'BOT': 'BOTTOM', 'ADC': 'BOTTOM',
    'UTILITY': 'UTILITY', 'SUPPORT': 'UTILITY', 'UTIL': 'UTILITY',
}
SIDE_ALIASES = {'BLUE': 'blue', 'RED': 'red'}
TRUE_TOKENS  = {'true', '1', 'yes', 't', 'y'}

# Draft-transformer training hyperparameters.
DRAFT_EPOCHS        = 30
DRAFT_BATCH_SIZE    = 256
DRAFT_LR            = 1e-3
DRAFT_WEIGHT_DECAY  = 0.01
DRAFT_TEST_SIZE     = 0.30
DRAFT_VAL_FRACTION  = 0.10   # of the training split
DRAFT_WARMUP_EPOCHS = 2
DRAFT_SEED          = 42
DRAFT_EARLY_STOP    = 10


# -----------------------------------------------------------------------
# Metrics
# -----------------------------------------------------------------------
def accuracy(probs, labels):
    return float(((probs > 0.5).astype(np.int64) == labels.astype(np.int64)).mean())


def ece(probs, labels, n_bins=15):
    bins = np.linspace(0, 1, n_bins + 1)
    idx = np.clip(np.digitize(probs, bins, right=True) - 1, 0, n_bins - 1)
    total = 0.0
    for b in range(n_bins):
        m = idx == b
        if m.sum() == 0:
            continue
        total += (m.sum() / len(probs)) * abs(probs[m].mean() - labels[m].mean())
    return float(total)


def bce(probs, labels, eps=1e-7):
    return float(-np.mean(labels * np.log(probs + eps)
                          + (1 - labels) * np.log(1 - probs + eps)))


def brier(probs, labels):
    return float(np.mean((probs - labels) ** 2))


def spread(probs):
    return float(np.asarray(probs).std())


# -----------------------------------------------------------------------
# Plotting
# -----------------------------------------------------------------------
def plot_reliability(probs, labels, ece_val,
                     out_path='images/reliability_draft.png', title=None):
    bins = np.linspace(0, 1, 16)
    idx = np.clip(np.digitize(probs, bins, right=True) - 1, 0, len(bins) - 2)
    centers, accs, counts = [], [], []
    for b in range(len(bins) - 1):
        m = idx == b
        if m.sum() < 5:
            continue
        centers.append(probs[m].mean())
        accs.append(labels[m].mean())
        counts.append(m.sum())

    os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
    plt.figure(figsize=(6, 6))
    plt.plot([0, 1], [0, 1], 'k--', label='perfect')
    plt.scatter(centers, accs,
                s=[c / max(counts) * 400 for c in counts],
                alpha=0.7, label='model')
    plt.xlabel('predicted P(win)')
    plt.ylabel('empirical win rate')
    plt.title(title or f'Reliability  |  ECE={ece_val:.4f}')
    plt.legend()
    plt.tight_layout()
    plt.savefig(out_path, dpi=130)
    plt.close()
    print(f'Saved {out_path}')


def plot_distribution(probs, out_path='images/distribution_draft.png', title=None):
    os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
    plt.figure(figsize=(8, 5))
    sns.histplot(x=probs, kde=True, bins=15)
    plt.xlabel('Predicted P(blue wins)')
    plt.ylabel('Count')
    plt.title(title or f'Distribution of predicted P(win)  |  '
                       f'spread={spread(probs):.4f}')
    plt.tight_layout()
    plt.savefig(out_path, dpi=130)
    plt.close()
    print(f'Saved {out_path}')


# -----------------------------------------------------------------------
# Path helpers / dataset loading
# -----------------------------------------------------------------------
def _resolve_path(candidates):
    for p in candidates:
        if os.path.exists(p):
            return p
    return None


def _load_champion_to_index():
    path = _resolve_path(CHAMPION_TO_INDEX_CANDIDATES)
    if path is None:
        raise FileNotFoundError(
            'Could not find champion_to_index.json. Looked in: '
            + ', '.join(CHAMPION_TO_INDEX_CANDIDATES)
        )
    with open(path, 'r') as f:
        return json.load(f)


def load_draft_dataset(csv_path):
    """Build (champs, labels) from games.csv."""
    champion_to_index = _load_champion_to_index()

    groups = {}
    with open(csv_path, newline='') as f:
        for row in csv.DictReader(f):
            mid = (row.get('matchid') or '').strip()
            if mid:
                groups.setdefault(mid, []).append(row)

    print(f'Loaded {len(groups)} unique game id(s) from {csv_path}')

    champs_list, labels_list, skipped = [], [], []

    for mid, rows in groups.items():
        by_key, bad = {}, None
        for row in rows:
            side = SIDE_ALIASES.get((row.get('side') or '').strip().upper())
            role = ROLE_ALIASES.get((row.get('role') or '').strip().upper())
            if side is None or role is None:
                bad = f'unrecognised side/role ({row.get("side")!r}, ' \
                      f'{row.get("role")!r})'
                break
            key = (side, role)
            if key in by_key:
                bad = f'duplicate {key}'
                break
            by_key[key] = row
        if bad:
            skipped.append((mid, bad)); continue

        missing = [(s, r) for s in SIDE_ORDER for r in ROLE_ORDER
                   if (s, r) not in by_key]
        if missing:
            skipped.append((mid, f'missing {missing}')); continue

        champs, bad_champ = [], None
        for side in SIDE_ORDER:
            for role in ROLE_ORDER:
                cname = (by_key[(side, role)].get('championName') or '').strip()
                idx = champion_to_index.get(cname)
                if idx is None:
                    bad_champ = cname or '<empty>'
                    break
                champs.append(idx)
            if bad_champ:
                break
        if bad_champ:
            skipped.append((mid, f'unknown champion {bad_champ!r}')); continue

        win_raw = (by_key[('blue', 'TOP')].get('win') or '').strip().lower()
        win = 1 if win_raw in TRUE_TOKENS else 0

        champs_list.append(champs)
        labels_list.append(win)

    if skipped:
        print(f'  Skipped {len(skipped)} game(s) — first few:')
        for mid, reason in skipped[:5]:
            print(f'    {mid}: {reason}')
        if len(skipped) > 5:
            print(f'    ... and {len(skipped) - 5} more')

    if not champs_list:
        raise RuntimeError(f'No valid games loaded from {csv_path}')

    champs = np.asarray(champs_list, dtype=np.int64)
    labels = np.asarray(labels_list, dtype=np.int64)

    if champs.max() >= NUM_CHAMPS:
        raise ValueError(
            f'Max champion index {champs.max()} >= NUM_CHAMPS={NUM_CHAMPS}. '
            f'champion_to_index.json is out of sync with the model.'
        )
    return champs, labels


# -----------------------------------------------------------------------
# Draft inference
# -----------------------------------------------------------------------
@torch.no_grad()
def predict_draft(model, champs, batch_size=1024, device='cpu'):
    model.eval()
    probs = np.zeros(len(champs), dtype=np.float64)
    for start in range(0, len(champs), batch_size):
        end = min(start + batch_size, len(champs))
        x = torch.from_numpy(champs[start:end]).long().to(device)
        logits = model(x)
        probs[start:end] = torch.softmax(logits, dim=-1)[:, 0].cpu().numpy()
    return probs


# -----------------------------------------------------------------------
# Logistic regression (unchanged)
# -----------------------------------------------------------------------
def evaluate_pipe(name, pipe, X, y):
    probs = pipe.predict_proba(X)[:, 1]
    acc = accuracy_score(y, (probs > 0.5).astype(np.int64))
    print(f'{name:>5} | acc {acc:.4f} | bce {log_loss(y, probs):.4f}')


def export_binary(pipe, path):
    scaler = pipe.named_steps['scaler']
    clf    = pipe.named_steps['logreg']
    means, stds = scaler.mean_.astype('<f8'), scaler.scale_.astype('<f8')
    coefs, intercept = clf.coef_.astype('<f8').ravel(), clf.intercept_.astype('<f8')
    n = means.shape[0]
    with open(path, 'wb') as f:
        f.write(means.tobytes()); f.write(stds.tobytes())
        f.write(coefs.tobytes()); f.write(intercept.tobytes())
    print(f'Saved {path} | n_features={n} | {(3 * n + 1) * 8} bytes')


def run_logreg_training():
    train_states = np.load('train_states.npy'); train_labels = np.load('train_labels.npy')
    test_states  = np.load('test_states.npy');  test_labels  = np.load('test_labels.npy')
    print(f'train {train_states.shape} | test {test_states.shape}')

    X_full = train_states.astype(np.float64); y_full = train_labels.astype(np.int64)
    X_test = test_states.astype(np.float64);  y_test = test_labels.astype(np.int64)

    X_train, X_val, y_train, y_val = train_test_split(
        X_full, y_full, test_size=0.1, random_state=42, stratify=y_full)
    print(f'train={len(X_train)} val={len(X_val)} test={len(X_test)} '
          f'n_features={X_train.shape[1]}')

    pipe = Pipeline([
        ('scaler', StandardScaler()),
        ('logreg', LogisticRegression(C=1.0, solver='lbfgs',
                                      max_iter=1000, tol=1e-6)),
    ])
    pipe.fit(X_train, y_train)
    clf = pipe.named_steps['logreg']
    print(f'{int((np.abs(clf.coef_) > 1e-8).sum())}/{clf.coef_.size} nonzero '
          f'| intercept {clf.intercept_[0]:.4f}')

    evaluate_pipe('train', pipe, X_train, y_train)
    evaluate_pipe('val',   pipe, X_val,   y_val)
    evaluate_pipe('test',  pipe, X_test,  y_test)

    joblib.dump(pipe, CKPT_PATH); print(f'Saved {CKPT_PATH}')
    export_binary(pipe, BIN_PATH)


# -----------------------------------------------------------------------
# Draft transformer training
# -----------------------------------------------------------------------
def _param_groups(model, weight_decay):
    """Decay only ≥2D non-norm weights; skip biases and LayerNorm gains."""
    decay, no_decay = [], []
    for name, p in model.named_parameters():
        if not p.requires_grad:
            continue
        if p.ndim < 2 or 'norm' in name.lower():
            no_decay.append(p)
        else:
            decay.append(p)
    return [
        {'params': decay, 'weight_decay': weight_decay},
        {'params': no_decay, 'weight_decay': 0.0},
    ]


@torch.no_grad()
def eval_epoch(model, loader, device):
    model.eval()
    total_loss, correct, total = 0.0, 0, 0
    for xb, yb in loader:
        xb, yb = xb.to(device), yb.to(device)
        logits = model(xb)
        logit_blue = 2.0 * logits[:, 0]
        total_loss += F.binary_cross_entropy_with_logits(
            logit_blue, yb.float(), reduction='sum').item()
        preds = (torch.sigmoid(logit_blue) > 0.5).long()
        correct += (preds == yb).sum().item()
        total += len(xb)
    return total_loss / max(1, total), correct / max(1, total)


def run_draft_training():
    csv_path = _resolve_path(GAMES_CSV_CANDIDATES)
    if csv_path is None:
        raise FileNotFoundError(
            'Could not find games.csv. Looked in: '
            + ', '.join(GAMES_CSV_CANDIDATES))
    print(f'Using {csv_path}')

    np.random.seed(DRAFT_SEED)
    torch.manual_seed(DRAFT_SEED)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(DRAFT_SEED)

    champs, labels = load_draft_dataset(csv_path)
    print(f'Full draft dataset: {len(champs)} games')

    # 70/30 train+val / test, then a val slice from the training side.
    X_trval, X_test, y_trval, y_test = train_test_split(
        champs, labels,
        test_size=DRAFT_TEST_SIZE,
        random_state=DRAFT_SEED, stratify=labels)
    X_train, X_val, y_train, y_val = train_test_split(
        X_trval, y_trval,
        test_size=DRAFT_VAL_FRACTION,
        random_state=DRAFT_SEED, stratify=y_trval)
    print(f'train={len(X_train)} | val={len(X_val)} | test={len(X_test)}')

    device = 'cuda' if torch.cuda.is_available() else 'cpu'
    print(f'Device: {device}')

    model = DraftTransformer().to(device)
    n_params = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(f'DraftTransformer parameters: {n_params:,}')

    def _loader(X, y, shuffle):
        ds = TensorDataset(torch.from_numpy(X).long(),
                           torch.from_numpy(y).long())
        return DataLoader(ds, batch_size=DRAFT_BATCH_SIZE,
                          shuffle=shuffle, drop_last=False)

    train_loader = _loader(X_train, y_train, shuffle=True)
    val_loader   = _loader(X_val,   y_val,   shuffle=False)
    test_loader  = _loader(X_test,  y_test,  shuffle=False)

    optimizer = torch.optim.AdamW(
        _param_groups(model, DRAFT_WEIGHT_DECAY), lr=DRAFT_LR)

    steps_per_epoch = len(train_loader)
    total_steps     = DRAFT_EPOCHS * steps_per_epoch
    warmup_steps    = DRAFT_WARMUP_EPOCHS * steps_per_epoch

    def lr_lambda(step):
        if step < warmup_steps:
            return step / max(1, warmup_steps)
        progress = (step - warmup_steps) / max(1, total_steps - warmup_steps)
        progress = min(1.0, progress)
        return 0.05 + 0.95 * 0.5 * (1 + math.cos(math.pi * progress))

    scheduler = LambdaLR(optimizer, lr_lambda)

    print(f'\n=== Draft Transformer training '
          f'({DRAFT_EPOCHS} epochs, warmup {DRAFT_WARMUP_EPOCHS}) ===')

    best_val_loss   = float('inf')
    best_state      = None
    epochs_no_impr  = 0

    for epoch in range(1, DRAFT_EPOCHS + 1):
        model.train()
        total_loss, correct, total = 0.0, 0, 0
        pbar = tqdm(train_loader,
                    desc=f'Epoch {epoch}/{DRAFT_EPOCHS}', leave=False)
        for xb, yb in pbar:
            xb, yb = xb.to(device, non_blocking=True), yb.to(device, non_blocking=True)
            logits = model(xb)
            logit_blue = 2.0 * logits[:, 0]
            loss = F.binary_cross_entropy_with_logits(logit_blue, yb.float())

            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            scheduler.step()

            with torch.no_grad():
                preds = (torch.sigmoid(logit_blue) > 0.5).long()
                correct += (preds == yb).sum().item()
            total_loss += loss.item() * len(xb)
            total      += len(xb)
            pbar.set_postfix(
                loss=f'{total_loss / total:.4f}',
                acc =f'{correct / total:.4f}',
                lr  =f'{scheduler.get_last_lr()[0]:.2e}')

        train_loss = total_loss / total
        train_acc  = correct / total

        val_loss,  val_acc  = eval_epoch(model, val_loader,  device)
        test_loss, test_acc = eval_epoch(model, test_loader, device)

        print(f'Epoch {epoch:2d}: train loss={train_loss:.4f} acc={train_acc:.4f} '
              f'| val loss={val_loss:.4f} acc={val_acc:.4f} '
              f'| test loss={test_loss:.4f} acc={test_acc:.4f}')

        if val_loss < best_val_loss - 1e-6:
            best_val_loss = val_loss
            best_state = {k: v.detach().clone()
                          for k, v in model.state_dict().items()}
            torch.save(best_state, DRAFT_CKPT_PATH)
            epochs_no_impr = 0
        else:
            epochs_no_impr += 1
            if epochs_no_impr >= DRAFT_EARLY_STOP:
                print(f'Early stopping at epoch {epoch} '
                      f'(no val improvement for {DRAFT_EARLY_STOP} epochs)')
                break

    if best_state is not None:
        model.load_state_dict(best_state)
    print(f'Best val loss: {best_val_loss:.4f}')
    print(f'Saved {DRAFT_CKPT_PATH}')

    # -------------------------------------------------------------------
    # Final test-set evaluation with the best checkpoint.
    # -------------------------------------------------------------------
    probs = predict_draft(model, X_test, device=device)
    a  = accuracy(probs, y_test)
    e  = ece(probs, y_test)
    br = brier(probs, y_test)
    b  = bce(probs, y_test)
    s  = spread(probs)

    print(f'\n=== Draft Transformer test evaluation ===')
    print(f'Games evaluated: {len(y_test)}')
    print(f'Accuracy:        {a:.4f}')
    print(f'ECE (15 bins):   {e:.4f}')
    print(f'Brier:           {br:.4f}')
    print(f'BCE:             {b:.4f}')
    print(f'Spread:          {s:.4f}')

    plot_reliability(
        probs, y_test, e,
        out_path='images/reliability_draft.png',
        title=f'Draft Transformer  |  ECE={e:.4f}',
    )
    plot_distribution(
        probs,
        out_path='images/distribution_draft.png',
        title=f'Draft Transformer predicted P(blue wins)  |  spread={s:.4f}',
    )


# -----------------------------------------------------------------------
# Entry point
# -----------------------------------------------------------------------
def main():
    try:
        run_logreg_training()
    except Exception as exc:
        print(f'Logreg training skipped/failed: {exc}')

    try:
        run_draft_training()
    except Exception as exc:
        print(f'Draft training failed: {exc}')


if __name__ == '__main__':
    main()