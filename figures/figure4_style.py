"""Typography and panel formatting used in Figure 4."""
import matplotlib as mpl
# Exact reference palette
GRAY_DARK   = "#636360"
GRAY_LIGHT  = "#CFCFCF"

NAVY_DARK   = "#182072"
NAVY_LIGHT  = "#BABDD5"

ORANGE_DARK = "#EB5D01"
ORANGE_SOFT = "#FCE5CC"

TEAL_DARK   = "#0096B4"
TEAL_LIGHT  = "#B3E0E9"

PLUM_DARK   = "#BB5A9E"
PLUM_LIGHT  = "#E7D5E6"

INK_DARK    = "#1A1A1A"
INK_AXIS    = "#222222"
INK_MUTED   = "#7A7A7A"
RULE_SOFT   = "#E2E2E0"

FIG_W       = 6.87  # Exact 1:1 with RCIM cas-dc \textwidth (494.76 pt)

CELL_RC = {
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Liberation Sans", "DejaVu Sans"],
    "mathtext.fontset": "custom",
    "mathtext.rm": "Arial",
    "mathtext.it": "Arial:italic",
    "mathtext.bf": "Arial:bold",
    "mathtext.default": "regular",
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "svg.fonttype": "none",
    "font.size": 8.4,
    "axes.titlesize": 9.2,
    "axes.titleweight": "bold",
    "axes.labelsize": 8.4,
    "axes.labelcolor": INK_DARK,
    "axes.edgecolor": INK_AXIS,
    "axes.linewidth": 1.0,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": False,
    "xtick.labelsize": 7.8,
    "ytick.labelsize": 7.8,
    "xtick.color": INK_AXIS,
    "ytick.color": INK_AXIS,
    "xtick.direction": "out",
    "ytick.direction": "out",
    "xtick.major.size": 3.5,
    "ytick.major.size": 3.5,
    "xtick.major.width": 0.9,
    "ytick.major.width": 0.9,
    "legend.frameon": False,
    "legend.fontsize": 7.6,
    "figure.facecolor": "#FFFFFF",
    "axes.facecolor": "#FFFFFF",
    "savefig.facecolor": "#FFFFFF",
}

def style_axis(ax, *, letter: str | None = None, title: str | None = None,
               letter_x: float = -0.15, letter_y: float = 1.07, title_pad: float = 8.0):
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_linewidth(1.0)
    ax.spines["bottom"].set_linewidth(1.0)
    ax.spines["left"].set_color(INK_AXIS)
    ax.spines["bottom"].set_color(INK_AXIS)
    ax.grid(False)
    ax.tick_params(direction="out", length=3.5, width=0.9, colors=INK_AXIS)
    if title:
        ax.set_title(title, loc="center", fontsize=9.2, fontweight="bold",
                     color=INK_DARK, pad=title_pad)
    if letter:
        ax.text(letter_x, letter_y, letter, transform=ax.transAxes,
                fontsize=10.2, fontweight="bold", color=INK_DARK,
                ha="left", va="bottom")


def add_regime_span(ax, x0: float, x1: float, label: str, *,
                    divider_x: float | None = None, label_y: float = 0.96,
                    label_x: float | None = None, ha: str = "center"):
    ax.axvspan(x0, x1, color=ORANGE_SOFT, alpha=0.72, lw=0, zorder=0)
    if divider_x is not None:
        ax.axvline(divider_x, color=ORANGE_DARK, linestyle="--", linewidth=1.15, zorder=2)
    if label:
        lx = 0.5 * (x0 + x1) if label_x is None else label_x
        ax.text(lx, label_y, label, transform=ax.get_xaxis_transform(),
                ha=ha, va="top", fontsize=7.6, fontweight="bold", color=ORANGE_DARK, zorder=5)


def add_bracket(ax, x1: float, x2: float, y: float, h: float, text: str, *,
                color: str = INK_DARK, fontsize: float = 7.6):
    ax.plot([x1, x1, x2, x2], [y - h, y, y, y - h], color=color, lw=1.05, clip_on=False)
    ax.text(0.5 * (x1 + x2), y + h * 0.25, text, ha="center", va="bottom",
            fontsize=fontsize, fontweight="bold", color=color)


