# glabel-multi

Print labels with **multiple different images** on one sheet — pick several
images, set how many copies of each you need, and get a print-ready sheet.
Built on top of [gLabels 3.x](https://glabels.org) (uses its label templates
and `glabels-3-batch`, no modification of gLabels itself).

> **Český popis je dole / Czech description below.**

## How it works

gLabels' document-merge prints one record (CSV row) per label. glabel-multi
uses that: it generates the CSV and a `.glabels` project with a single image
object bound to the merge field, then renders/prints via `glabels-3-batch`.

- Pick images in a native GTK file chooser with an image preview pane
- Set per-image copy counts; fill order: sequential or interleaved (A,B,C,A,B,C…)
- Choose any of the ~700 installed gLabels label templates (searchable list)
- Image placement: **stretch to label** (fills, may distort) or
  **keep aspect ratio** (white margins, no distortion)
- Output: print directly (`lpr`), save PDF, or open the generated project in
  the gLabels GUI for manual tweaks

## Requirements

- Linux with gLabels 3.x (`glabels-3`, `glabels-3-batch` — e.g. package `glabels`)
- Python 3 with Tkinter and Pillow (`python3-tk`, `python3-pil`)
- GTK 3 via PyGObject for the preview-enabled file picker (`python3-gi`);
  falls back to a plain Tk file dialog without it
- For printing: CUPS (`lpr`)

## Usage

```bash
./glabel_multi.py          # or symlink to ~/.local/bin and run `glabel-multi`
```

Headless / scripting:

```python
import glabel_multi as gm
templates = gm.parse_templates()
tpl = [t for t in templates if t["part"] == "7161"][0]
gm.generate([("/path/a.png", 3), ("/path/b.png", 2)], tpl, fit="keep",
            out_dir="/tmp/out")   # -> merge.csv, etikety.glabels, etikety.pdf
```

## Notes for hackers

- Images are preprocessed (Pillow) into clean RGB PNGs matching the label
  aspect ratio before they reach gLabels — exotic formats that gdk-pixbuf
  can't load produce a clear error instead of a silently blank sheet.
- `.glabels` project quirks worth knowing (cost us some debugging):
  `Object-image` must carry the affine attributes `a0="1" a1="0" a2="0"
  a3="1" a4="0" a5="0"`, otherwise gLabels renders **nothing**, silently.
  Template dimensions without a unit suffix are **points**, not mm
  (e.g. Avery 7161 `width="180.2"` = 63.5 mm).

## License

MIT — see [LICENSE](LICENSE).

---

# Česky

Tisk etiket s **více různými obrázky** na jednom listu: vyberete obrázky,
u každého zadáte počet kusů a dostanete list připravený k tisku.
Stavěné na [gLabels 3.x](https://glabels.org) — využívá jeho šablony etiket
a `glabels-3-batch`, samotný gLabels se nijak nemění.

Funkce:

- výběr obrázků v nativním GTK dialogu s náhledem obrázků
- počty kusů u každého obrázku; pořadí „v pořadí výběru" nebo „prokládaně"
- libovolná z ~700 nainstalovaných šablon gLabels (s filtrem hledání)
- vložení obrázku: „roztáhnout přes etiketu" nebo „podle poměru stran
  (bílé okraje)"
- výstup: přímý tisk, uložení PDF, nebo otevření vygenerovaného projektu
  v gLabels k ručním úpravám

Požadavky: Linux s gLabels 3.x, Python 3 + Tkinter + Pillow, PyGObject/GTK3
(volitelné, kvůli náhledu), CUPS pro tisk.

Instalace: stačí spustit `./glabel_multi.py` (nebo symlink do `~/.local/bin`).
Nastavení (poslední šablona, adresáře obrázků a PDF) se pamatuje v
`~/.config/glabel-multi.json`.
