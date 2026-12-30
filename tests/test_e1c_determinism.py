"""e1c 前置任务 4：确定性加权验收（需 .venv-nnunet；主 venv 无 torch 整模块 skip）。

- 损失/查表层：同 manifest 同种子同 batch → 逐样本损失逐位一致。
- shuffle：打乱 batch 顺序后，权重按 case_id 跟随，逐 case 损失贡献不变、batch 均值不变。
- 小规模训练级：真实加权损失 + 小 3D 网络 + seed_everything，两次 40 步训练损失轨迹一致；
  换 manifest（全 1）轨迹不同（证明权重确实进入训练）。
"""

# ruff: noqa: N806, N803
from __future__ import annotations

import sys
from pathlib import Path

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("nnunetv2")

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from nnunet_trainers.nnunet_trainer_bd_weighted import BDWeightedDCandCELoss  # noqa: E402

from bodydonor.e1b_trainer import (  # noqa: E402
    load_manifest_checked,
    seed_everything,
    weights_for_batch,
)

W_MANIFEST = load_manifest_checked(ROOT / "eval/e1b_weight_manifest_v2.json")
U_MANIFEST = load_manifest_checked(ROOT / "eval/e1c_u_weight_manifest.json")
CASES = sorted(W_MANIFEST["weights"])[:4]


def _batch(seed: int, n: int = 4, shape=(8, 8, 8)):
    g = torch.Generator().manual_seed(seed)
    logits = torch.randn(n, 16, *shape, generator=g)
    target = torch.randint(0, 16, (n, 1, *shape), generator=g).float()
    return logits, target


def _per_sample(loss_fn, logits, target, W):
    out = []
    for b in range(logits.shape[0]):
        loss_fn.W = W[b:b + 1]
        out.append(loss_fn(logits[b:b + 1], target[b:b + 1]))
    return torch.stack(out)


def test_weight_lookup_and_loss_deterministic() -> None:
    loss_fn = BDWeightedDCandCELoss(torch.ones(1, 16))
    runs = []
    for _ in range(2):
        seed_everything(7)
        logits, target = _batch(7)
        W = weights_for_batch(CASES, W_MANIFEST)
        runs.append((W, _per_sample(loss_fn, logits, target, W)))
    assert torch.equal(runs[0][0], runs[1][0])
    assert torch.equal(runs[0][1], runs[1][1])


def test_shuffle_per_case_loss_invariant() -> None:
    loss_fn = BDWeightedDCandCELoss(torch.ones(1, 16))
    logits, target = _batch(11)
    W = weights_for_batch(CASES, W_MANIFEST)
    assert not torch.equal(W[0], W[1])  # 真实 v2 权重行可区分
    base = dict(zip(CASES, _per_sample(loss_fn, logits, target, W), strict=True))
    loss_fn.W = W
    base_mean = loss_fn(logits, target)
    for perm in ([2, 0, 3, 1], [3, 2, 1, 0], [1, 3, 0, 2]):
        keys = [CASES[i] for i in perm]
        Wp = weights_for_batch(keys, W_MANIFEST)
        for j, i in enumerate(perm):  # 权重行跟随 case，不跟随位置
            assert torch.equal(Wp[j], W[i])
        lp, tp = logits[perm], target[perm]
        per = _per_sample(loss_fn, lp, tp, Wp)
        for j, k in enumerate(keys):
            assert per[j].item() == pytest.approx(base[k].item(), abs=1e-6)
        loss_fn.W = Wp
        assert loss_fn(lp, tp).item() == pytest.approx(base_mean.item(), abs=1e-6)


def _mini_train(manifest, steps: int = 40) -> list[float]:
    seed_everything(1234)
    net = torch.nn.Sequential(
        torch.nn.Conv3d(1, 8, 3, padding=1), torch.nn.ReLU(), torch.nn.Conv3d(8, 16, 1)
    )
    opt = torch.optim.SGD(net.parameters(), lr=0.01, momentum=0.99, nesterov=True)
    loss_fn = BDWeightedDCandCELoss(torch.ones(1, 16))
    rng = torch.Generator().manual_seed(99)
    losses = []
    for _ in range(steps):
        idx = torch.randperm(len(CASES), generator=rng)[:2].tolist()  # shuffle 采样
        keys = [CASES[i] for i in idx]
        x = torch.randn(2, 1, 8, 8, 8, generator=rng)
        t = torch.randint(0, 16, (2, 1, 8, 8, 8), generator=rng).float()
        loss_fn.W = weights_for_batch(keys, manifest)
        opt.zero_grad()
        loss = loss_fn(net(x), t)
        loss.backward()
        opt.step()
        losses.append(loss.item())
    return losses


def test_mini_training_trajectory_reproducible() -> None:
    a, b = _mini_train(W_MANIFEST), _mini_train(W_MANIFEST)
    assert a == b  # CPU 确定性：逐位一致
    u = _mini_train(U_MANIFEST)
    assert max(abs(x - y) for x, y in zip(a, u, strict=True)) > 1e-3
