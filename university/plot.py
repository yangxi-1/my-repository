import matplotlib.pyplot as plt
import numpy as np

# =====================================================
# Epochs
# =====================================================

epoch_frozen = np.arange(1, 41)
epoch_unfrozen = np.arange(1, 21)
epoch_20 = np.arange(1, 21)

# =====================================================
# MM-IMDb Subset Accuracy
# =====================================================

imdb_frozen_subset = [
    0.0921, 0.0963, 0.0801, 0.0828, 0.0882,
    0.0894, 0.1125, 0.0940, 0.1009, 0.1129,
    0.1109, 0.1260, 0.1194, 0.1190, 0.1229,
    0.1063, 0.1290, 0.1360, 0.1129, 0.1290,
    0.1175, 0.1337, 0.1294, 0.1352, 0.1283,
    0.1240, 0.1383, 0.1418, 0.1121, 0.1356,
    0.1360, 0.1206, 0.1460, 0.1375, 0.1317,
    0.1317, 0.1263, 0.1287, 0.1337, 0.1279
]

imdb_unfrozen_subset = [
    0.1537, 0.1618, 0.1710, 0.1633, 0.1641,
    0.1587, 0.1599, 0.1579, 0.1298, 0.1271,
    0.1418, 0.1418, 0.1333, 0.1333, 0.1287,
    0.1290, 0.1475, 0.1244, 0.1252, 0.1337
]

# =====================================================
# MM-IMDb Hamming Accuracy
# =====================================================

imdb_frozen_hamming = [
    0.8941, 0.8962, 0.8989, 0.8998, 0.9017,
    0.9029, 0.9045, 0.9046, 0.9051, 0.9062,
    0.9062, 0.9073, 0.9067, 0.9078, 0.9084,
    0.9074, 0.9084, 0.9090, 0.9084, 0.9090,
    0.9096, 0.9103, 0.9098, 0.9095, 0.9112,
    0.9095, 0.9120, 0.9111, 0.9097, 0.9109,
    0.9114, 0.9121, 0.9117, 0.9122, 0.9115,
    0.9109, 0.9109, 0.9122, 0.9116, 0.9118
]

imdb_unfrozen_hamming = [
    0.9116, 0.9169, 0.9186, 0.9181, 0.9171,
    0.9158, 0.9145, 0.9146, 0.9116, 0.9103,
    0.9117, 0.9128, 0.9115, 0.9120, 0.9116,
    0.9109, 0.9108, 0.9096, 0.9081, 0.9099
]

# =====================================================
# MM-IMDb Macro-F1
# =====================================================

imdb_frozen_macro = [
    0.0298, 0.0346, 0.0438, 0.0675, 0.1035,
    0.1326, 0.1387, 0.1624, 0.1691, 0.1799,
    0.1826, 0.1903, 0.1965, 0.1987, 0.2146,
    0.2158, 0.2083, 0.2285, 0.2134, 0.2300,
    0.2361, 0.2565, 0.2658, 0.2512, 0.2557,
    0.2690, 0.2749, 0.2695, 0.2635, 0.2764,
    0.2775, 0.2849, 0.2977, 0.2977, 0.2838,
    0.2755, 0.2765, 0.2954, 0.2930, 0.2962
]

imdb_unfrozen_macro = [
    0.3033, 0.3939, 0.4448, 0.4552, 0.4505,
    0.4692, 0.4752, 0.4609, 0.4637, 0.4663,
    0.4816, 0.4878, 0.4757, 0.4753, 0.4518,
    0.4869, 0.4548, 0.4642, 0.4597, 0.4663
]

# =====================================================
# MM-IMDb Micro-F1
# =====================================================

imdb_frozen_micro = [
    0.2824, 0.2920, 0.2578, 0.3057, 0.3206,
    0.3413, 0.3923, 0.3741, 0.3651, 0.4080,
    0.3985, 0.4320, 0.4168, 0.4261, 0.4380,
    0.4113, 0.4352, 0.4491, 0.4254, 0.4426
]

imdb_unfrozen_micro = [
    0.4757, 0.5472, 0.5685, 0.5624, 0.5605,
    0.5687, 0.5689, 0.5650, 0.5389, 0.5641,
    0.5595, 0.5681, 0.5608, 0.5590, 0.5447,
    0.5670, 0.5602, 0.5502, 0.5513, 0.5497
]

# =====================================================
# Hateful Memes Accuracy
# =====================================================

hm_frozen_acc = [
    0.5680, 0.5680, 0.5692, 0.5740, 0.5668,
    0.5704, 0.5716, 0.5704, 0.5824, 0.5764,
    0.5788, 0.5752, 0.5800, 0.5836, 0.5776,
    0.5632, 0.5704, 0.5668, 0.5716, 0.5884,
    0.5824, 0.5716, 0.5752, 0.5812, 0.5933,
    0.5909, 0.5812, 0.5692, 0.5692, 0.5764,
    0.5776, 0.5836, 0.5764, 0.5800, 0.5860,
    0.5608, 0.5788, 0.5704, 0.5933, 0.5752
]

hm_unfrozen_acc = [
    0.5909, 0.5728, 0.5560, 0.5680, 0.5836,
    0.5608, 0.5427, 0.5548, 0.5138, 0.5668,
    0.5283, 0.5704, 0.5463, 0.5415, 0.5391,
    0.5812, 0.5427, 0.5367, 0.5259, 0.5475
]

# =====================================================
# Hateful Memes F1
# =====================================================

hm_frozen_f1 = [
    0.3622, 0.3622, 0.3753, 0.3984, 0.3904,
    0.4173, 0.4199, 0.3966, 0.4278, 0.4302,
    0.4781, 0.4688, 0.4058, 0.4204, 0.4853,
    0.4766, 0.4725, 0.4874, 0.4416, 0.4789
]

hm_unfrozen_f1 = [
    0.5281, 0.5088, 0.3763, 0.4235, 0.4324,
    0.4383, 0.4461, 0.4526, 0.4633, 0.4436,
    0.4654, 0.4934, 0.4773, 0.4605, 0.4612,
    0.4798, 0.4552, 0.4774, 0.4606, 0.4506
]


import matplotlib.pyplot as plt
import numpy as np

# =====================================================
# Global Style（重点：整体放大）
# =====================================================

plt.rcParams["font.size"] = 14
plt.rcParams["axes.titlesize"] = 22      # 子图标题
plt.rcParams["axes.labelsize"] = 18      # x/y轴标签
plt.rcParams["xtick.labelsize"] = 16     # x刻度
plt.rcParams["ytick.labelsize"] = 16     # y刻度
plt.rcParams["legend.fontsize"] = 18     # 图例

# =====================================================
# MM-IMDb Figure (2×2)
# =====================================================

fig, axes = plt.subplots(2, 2, figsize=(14, 10))

metrics = [
    (imdb_frozen_macro, imdb_unfrozen_macro, epoch_frozen, epoch_unfrozen, "Macro-F1"),
    (imdb_frozen_micro, imdb_unfrozen_micro, np.arange(1, 21), epoch_unfrozen, "Micro-F1"),
    (imdb_frozen_hamming, imdb_unfrozen_hamming, epoch_frozen, epoch_unfrozen, "Hamming Accuracy"),
    (imdb_frozen_subset, imdb_unfrozen_subset, epoch_frozen, epoch_unfrozen, "Subset Accuracy")
]

for ax, (frozen, unfrozen, fe, ue, title) in zip(axes.flatten(), metrics):

    ax.plot(fe, frozen,
            marker="o",
            linewidth=2.2,
            markersize=4,
            label="Frozen Encoder")

    ax.plot(ue, unfrozen,
            linestyle="--",
            marker="s",
            linewidth=2.2,
            markersize=4,
            label="Trainable Encoder")

    # ===== 标题（放大）=====
    ax.set_title(title, fontsize=22)

    # ===== 横纵轴（放大）=====
    ax.set_xlabel("Epoch", fontsize=18)
    ax.set_ylabel("Score", fontsize=18)

    # ===== 刻度（放大）=====
    ax.tick_params(axis='both', labelsize=16)

    # ===== 网格 =====
    ax.grid(True, linestyle="--", alpha=0.6)

    # ===== 图例（放大+更好看）=====
    ax.legend(
        fontsize=18,
        markerscale=2,
        handlelength=3
    )

fig.suptitle("MM-IMDb Performance Comparison", fontsize=24)

plt.tight_layout()

plt.savefig("mmimdb_subplots.png", dpi=300, bbox_inches="tight")
plt.savefig("mmimdb_subplots.pdf", bbox_inches="tight")

plt.show()

# =====================================================
# Hateful Memes Figure (1×2)
# =====================================================

fig, axes = plt.subplots(1, 2, figsize=(12, 5))

# -------------------------
# Accuracy
# -------------------------

axes[0].plot(epoch_frozen, hm_frozen_acc,
             marker="o", linewidth=2.2, markersize=4,
             label="Frozen Encoder")

axes[0].plot(epoch_unfrozen, hm_unfrozen_acc,
             linestyle="--", marker="s",
             linewidth=2.2, markersize=4,
             label="Trainable Encoder")

axes[0].set_title("Accuracy", fontsize=22)
axes[0].set_xlabel("Epoch", fontsize=18)
axes[0].set_ylabel("Accuracy", fontsize=18)

axes[0].tick_params(axis='both', labelsize=16)

axes[0].grid(True, linestyle="--", alpha=0.6)

axes[0].legend(
    fontsize=18,
    markerscale=2,
    handlelength=3
)

# -------------------------
# F1
# -------------------------

axes[1].plot(np.arange(1, 21), hm_frozen_f1,
             marker="o", linewidth=2.2, markersize=4,
             label="Frozen Encoder")

axes[1].plot(epoch_unfrozen, hm_unfrozen_f1,
             linestyle="--", marker="s",
             linewidth=2.2, markersize=4,
             label="Trainable Encoder")

axes[1].set_title("F1 Score", fontsize=22)
axes[1].set_xlabel("Epoch", fontsize=18)
axes[1].set_ylabel("F1", fontsize=18)

axes[1].tick_params(axis='both', labelsize=16)

axes[1].grid(True, linestyle="--", alpha=0.6)

axes[1].legend(
    fontsize=18,
    markerscale=2,
    handlelength=3
)

fig.suptitle("Hateful Memes Performance Comparison", fontsize=24)

plt.tight_layout()

plt.savefig("hm_subplots.png", dpi=300, bbox_inches="tight")
plt.savefig("hm_subplots.pdf", bbox_inches="tight")

plt.show()