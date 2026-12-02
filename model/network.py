# network.py
import torch
from torch import nn

NUM_CHAMPS = 173


def _init_weights(module):
    if isinstance(module, nn.Linear):
        nn.init.xavier_uniform_(module.weight)
        if module.bias is not None:
            nn.init.zeros_(module.bias)
    elif isinstance(module, nn.Embedding):
        nn.init.normal_(module.weight, std=0.02)
    elif isinstance(module, nn.LayerNorm):
        nn.init.ones_(module.weight)
        nn.init.zeros_(module.bias)


class CrossAttnBlock(nn.Module):
    """Pre-norm self-attn + cross-attn + FF block."""

    def __init__(self, d_model, nhead, dim_ff, dropout):
        super().__init__()
        self.self_attn = nn.MultiheadAttention(
            d_model, nhead, batch_first=True, dropout=dropout
        )
        self.cross_attn = nn.MultiheadAttention(
            d_model, nhead, batch_first=True, dropout=dropout
        )
        self.ff = nn.Sequential(
            nn.Linear(d_model, dim_ff),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(dim_ff, d_model),
        )
        self.norm1 = nn.LayerNorm(d_model)
        self.norm2 = nn.LayerNorm(d_model)
        self.norm3 = nn.LayerNorm(d_model)
        self.dropout = nn.Dropout(dropout)

    def forward(self, h, other):
        # Pre-norm self-attention.
        hn = self.norm1(h)
        a, _ = self.self_attn(hn, hn, hn, need_weights=False)
        h = h + self.dropout(a)
        # Pre-norm cross-attention to the other team.
        hn = self.norm2(h)
        c, _ = self.cross_attn(hn, other, other, need_weights=False)
        h = h + self.dropout(c)
        # Pre-norm feedforward.
        f = self.ff(self.norm3(h))
        h = h + self.dropout(f)
        return h


class DraftTransformer(nn.Module):
    def __init__(
        self,
        num_champs: int = NUM_CHAMPS,
        d_model: int = 192,
        nhead: int = 8,
        num_layers: int = 6,
        dim_ff: int = 512,
        dropout: float = 0.1,
        champ_strength_init: torch.Tensor = None,
    ):
        super().__init__()
        self.d_model = d_model

        self.champ_emb = nn.Embedding(num_champs, d_model)
        self.pos_emb = nn.Embedding(5, d_model)
        # Direct per-champion strength scalar. Contributes additively to
        # the score as sum(blue) - sum(red). Its gradient is clean and
        # champion-specific, so it learns quickly.
        self.strength_emb = nn.Embedding(num_champs, 1)

        self.blocks = nn.ModuleList([
            CrossAttnBlock(d_model, nhead, dim_ff, dropout)
            for _ in range(num_layers)
        ])
        self.final_norm = nn.LayerNorm(d_model)

        # MLP head over d (antisymmetrized).
        self.mlp = nn.Sequential(
            nn.Linear(d_model, d_model),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(d_model, d_model // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(d_model // 2, 1),
        )
        # Linear antisymmetric residual on d. Linear is naturally odd,
        # so this term is already antisymmetric in d = b - r.
        self.head_linear = nn.Linear(d_model, 1, bias=False)

        self.side_bias = nn.Parameter(torch.zeros(1))

        self.apply(_init_weights)
        # Start champion strengths at zero so the model begins neutral.
        if champ_strength_init is not None:
            with torch.no_grad():
                self.strength_emb.weight.copy_(champ_strength_init)
        else:
            nn.init.zeros_(self.strength_emb.weight)

    def _encode_team(self, champs):
        B, L = champs.shape
        pos = torch.arange(L, device=champs.device).unsqueeze(0).expand(B, L)
        return self.champ_emb(champs) + self.pos_emb(pos)

    def forward(self, x):
        # x: (B, 10) int64 -> blue = x[:, :5], red = x[:, 5:]
        blue = x[:, :5]
        red = x[:, 5:]

        # Direct per-champion strength contribution (antisymmetric).
        b_strength = self.strength_emb(blue).sum(dim=1)     # (B, 1)
        r_strength = self.strength_emb(red).sum(dim=1)      # (B, 1)
        strength_score = (b_strength - r_strength).squeeze(-1)  # (B,)

        # Transformer path.
        b = self._encode_team(blue)
        r = self._encode_team(red)
        for block in self.blocks:
            # Parallel updates keep the swap symmetry exact: neither team
            # sees the other's post-block state within the same block.
            b_new = block(b, r)
            r_new = block(r, b)
            b, r = b_new, r_new

        b = self.final_norm(b.mean(dim=1))
        r = self.final_norm(r.mean(dim=1))
        d = b - r

        # Antisymmetric MLP head + linear antisymmetric residual.
        s_pos = self.mlp(d).squeeze(-1)
        s_neg = self.mlp(-d).squeeze(-1)
        score_anti = 0.5 * (s_pos - s_neg) + self.head_linear(d).squeeze(-1)

        score = score_anti + strength_score + self.side_bias
        return torch.stack([score, -score], dim=-1)