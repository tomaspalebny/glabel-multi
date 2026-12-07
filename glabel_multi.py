#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
glabel-multi — tisk smíšených etiket s gLabels

Vybereš víc obrázků, u každého zadáš počet kusů, nástroj sám vygeneruje
CSV + .glabels projekt a vytiskne / vyexportuje PDF.
Pod kapotou běží glabels-3-batch (gLabels 3.4).
"""

import csv
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import deque

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

CONFIG_PATH = os.path.expanduser("~/.config/glabel-multi.json")
TEMPLATE_DIRS = [
    "/usr/share/libglabels-3.0/templates",
    os.path.expanduser("~/.config/glabels-3.0/templates"),
    os.path.expanduser("~/.glabels/templates"),
]


# ---------------------------------------------------------------- šablony

def parse_templates():
    """Seznam šablon: dict(brand, part, desc, size, rect, layout, margin)."""
    out, seen = [], set()
    for d in TEMPLATE_DIRS:
        for path in sorted(glob.glob(os.path.join(d, "*.xml"))):
            try:
                root = ET.parse(path).getroot()
            except ET.ParseError:
                continue
            for t in root.iter("Template"):
                rect = t.find("Label-rectangle[@id='0']")
                if rect is None:
                    rect = t.find("Label-rectangle")
                if rect is None:
                    continue
                layout = rect.find("Layout")
                if layout is None:
                    continue
                margin_el = rect.find("Markup-margin")
                entry = {
                    "brand": t.get("brand", ""),
                    "part": t.get("part", ""),
                    "desc": t.get("description") or t.get("_description") or "",
                    "size": t.get("size", ""),
                    "rect": dict(rect.attrib),
                    "layout": dict(layout.attrib),
                    "margin": dict(margin_el.attrib) if margin_el is not None else {},
                }
                key = (entry["brand"], entry["part"], entry["desc"])
                if key not in seen:
                    seen.add(key)
                    out.append(entry)
    return out


def template_label(t):
    lay, r = t["layout"], t["rect"]
    return (f'{t["brand"]} {t["part"]} — {t["desc"]}  '
            f'[{lay.get("nx")}x{lay.get("ny")}, {r.get("width")}x{r.get("height")}]')


# ---------------------------------------------------------------- generování

def build_sequence(items, interleaved=False):
    """items = [(cesta, pocet)] -> seznam cest pro jednotlivé etikety."""
    if not interleaved:
        seq = []
        for path, n in items:
            seq.extend([path] * n)
        return seq
    queues = [deque([p] * n) for p, n in items]
    seq = []
    while queues:
        for q in list(queues):
            seq.append(q.popleft())
            if not q:
                queues.remove(q)
    return seq


def split_len(s):
    m = re.match(r"^([0-9.]+)(.*)$", s.strip())
    return (m.group(1), m.group(2)) if m else (s, "")


def write_csv(seq, csv_path):
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["img"])
        for p in seq:
            w.writerow([p])


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")


def write_project(t, csv_path, project_path):
    """1 obrázkový objekt přes celou etiketu, naplněný merge polem 'img'."""
    wv, wu = split_len(t["rect"]["width"])
    hv, hu = split_len(t["rect"]["height"])
    # jednotková přípona bez jednotek = body (viz lgl_xml_get_prop_length)
    wu = wu or "pt"
    hu = hu or "pt"
    u = wu
    lay, r = t["layout"], t["rect"]
    margin = t["margin"].get("size", "0mm")
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<Glabels-document xmlns="http://glabels.org/xmlns/3.0">
  <Template brand="{_esc(t['brand'])}" part="{_esc(t['part'])}" size="{_esc(t['size'])}"
            description="{_esc(t['desc'])}">
    <Label-rectangle id="0" width="{r['width']}" height="{r['height']}"
                     round="{r.get('round', '0mm')}"
                     x_waste="{r.get('x_waste', '0mm')}"
                     y_waste="{r.get('y_waste', '0mm')}">
      <Markup-margin size="{_esc(margin)}"/>
      <Layout nx="{lay['nx']}" ny="{lay['ny']}" x0="{lay['x0']}" y0="{lay['y0']}"
              dx="{lay['dx']}" dy="{lay['dy']}"/>
    </Label-rectangle>
  </Template>
  <Objects id="0" rotate="False">
    <Object-image x="0{u}" y="0{u}" w="{wv}{u}" h="{hv}{u}" field="img"
                  auto_shrink="False" a0="1" a1="0" a2="0" a3="1" a4="0" a5="0"/>
  </Objects>
  <Merge type="Text/Comma/Line1Keys" src="{_esc(csv_path)}"/>
</Glabels-document>
'''
    with open(project_path, "w", encoding="utf-8") as f:
        f.write(xml)


def prep_image(src, dst_dir, mode, target_ratio):
    """Vrátí cestu na zpracovaný PNG s přesným poměrem stran etikety.

    mode 'stretch': obrázek se deformatuje na poměr etikety (celý viditelný).
    mode 'keep': doplní se bílé okraje (bez deformace, celý viditelný).
    Výstup je vždy čistý RGB PNG, který gdk-pixbuf bezpečně načte.
    Vyvolá výjimku se jménem souboru, pokud obrázek nejde načíst.
    """
    from PIL import Image
    try:
        img = Image.open(src)
        img.load()
    except Exception as e:
        raise ValueError(f"Obrázek se nepodařilo načíst: {src}\n({e})")
    if img.mode in ("RGBA", "LA", "PA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[-1])
    else:
        img = img.convert("RGB")
    w, h = img.size
    if mode == "stretch":
        canvas = img.resize((max(round(h * target_ratio), 1), h), Image.LANCZOS)
    else:
        cur = w / h
        if cur < target_ratio:          # užší -> okraje vlevo/vpravo
            new_w = max(w, round(h * target_ratio))
            canvas = Image.new("RGB", (new_w, h), (255, 255, 255))
            canvas.paste(img, ((new_w - w) // 2, 0))
        else:                           # vyšší -> okraje nahoře/dole
            new_h = max(h, round(w / target_ratio))
            canvas = Image.new("RGB", (w, new_h), (255, 255, 255))
            canvas.paste(img, (0, (new_h - h) // 2))
    # cílové rozlišení: výška 400–2400 px (nezávislé na velikosti zdroje)
    out_h = min(max(canvas.size[1], 400), 2400)
    out_w = max(round(out_h * target_ratio), 1)
    out = canvas.resize((out_w, out_h), Image.LANCZOS)
    os.makedirs(dst_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(src))[0]
    dst = os.path.join(dst_dir, f"{base}__{mode}.png")
    out.save(dst)
    return dst


def run_batch(project_path, output_pdf):
    r = subprocess.run(["glabels-3-batch", "-o", output_pdf, project_path],
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"glabels-3-batch selhal:\n{r.stderr or r.stdout}")
    if not os.path.exists(output_pdf):
        raise RuntimeError(f"glabels-3-batch nevytvořil {output_pdf}")
    return output_pdf


def generate(items, template, interleaved=False, fit="stretch", out_dir=None,
             run_batch=True):
    """Vrátí (csv_path, project_path, pdf_path). fit: 'stretch' | 'keep'."""
    seq = build_sequence(items, interleaved)
    if not seq:
        raise ValueError("Žádné obrázky.")
    out_dir = out_dir or tempfile.mkdtemp(prefix="glabel-multi-")
    os.makedirs(out_dir, exist_ok=True)
    if fit in ("keep", "stretch"):
        wv, _ = split_len(template["rect"]["width"])
        hv, _ = split_len(template["rect"]["height"])
        ratio = float(wv) / float(hv)
        pad_dir = os.path.join(out_dir, "padded")
        mapping = {p: prep_image(p, pad_dir, fit, ratio) for p in dict.fromkeys(seq)}
        seq = [mapping[p] for p in seq]
    csv_path = os.path.join(out_dir, "merge.csv")
    project_path = os.path.join(out_dir, "etikety.glabels")
    write_csv(seq, csv_path)
    write_project(template, csv_path, project_path)
    if run_batch:
        pdf_path = os.path.join(out_dir, "etikety.pdf")
        globals()["run_batch"](project_path, pdf_path)
    else:
        pdf_path = None
    return csv_path, project_path, pdf_path


def _build_chooser(last_dir=None):
    """Vytvoří GTK FileChooserDialog s panelem náhledu (používá se v samostatném
    procesu --pick; míchání GTK a Tk loopů v jednom procesu zasekává dialog)."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GdkPixbuf

    dlg = Gtk.FileChooserDialog(title="Vyber obrázky", action=Gtk.FileChooserAction.OPEN)
    dlg.add_buttons("Zrušit", Gtk.ResponseType.CANCEL, "Přidat", Gtk.ResponseType.OK)
    dlg.set_default_response(Gtk.ResponseType.OK)
    dlg.set_select_multiple(True)
    dlg.set_local_only(True)
    if last_dir and os.path.isdir(last_dir):
        dlg.set_current_folder(last_dir)

    filt = Gtk.FileFilter()
    filt.set_name("Obrázky")
    for pat in ("*.png", "*.jpg", "*.jpeg", "*.gif", "*.bmp", "*.tiff", "*.tif",
                "*.webp", "*.svg"):
        filt.add_pattern(pat)
    dlg.add_filter(filt)
    allf = Gtk.FileFilter()
    allf.set_name("Vše")
    allf.add_pattern("*")
    dlg.add_filter(allf)

    prev = Gtk.Image()
    dlg.set_preview_widget(prev)
    dlg.set_use_preview_label(False)

    def update_preview(_widget):
        fn = dlg.get_preview_filename()
        active = False
        if fn:
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_size(fn, 480, 480)
                prev.set_from_pixbuf(pb)
                active = True
            except Exception:
                active = False
        dlg.set_preview_widget_active(active)

    dlg.connect("update-preview", update_preview)
    return dlg


def _pick_cli(last_dir):
    """Samostatný proces: GTK chooser, vybrané cesty vytiskne na stdout."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk, GLib

    if not Gtk.init_check()[0]:
        sys.exit(1)
    dlg = _build_chooser(last_dir)

    # testovací háček: automatické zavření (ms) přes env
    autocancel = os.environ.get("GLABEL_MULTI_AUTOCANCEL")
    if autocancel:
        def _ac():
            dlg.response(Gtk.ResponseType.CANCEL)
            return False
        GLib.timeout_add(int(autocancel), _ac)

    files = []
    if dlg.run() == Gtk.ResponseType.OK:
        files = list(dlg.get_filenames())
    dlg.destroy()
    while Gtk.events_pending():
        Gtk.main_iteration()
    for f in files:
        print(f)


def pick_images(last_dir=None):
    """GTK chooser v samostatném procesu (aby nezamrzal Tk mainloop);
    pokud samostatný proces nejde, spadne na Tk file dialog (bez náhledu)."""
    script = os.path.realpath(__file__)
    for py in dict.fromkeys([sys.executable, "/usr/bin/python3"]):
        try:
            r = subprocess.run([py, script, "--pick", last_dir or ""],
                               capture_output=True, text=True)
        except Exception:
            continue
        if r.returncode == 0:
            return [p for p in r.stdout.splitlines() if p]
    # fallback: Tk dialog
    from tkinter import filedialog
    return filedialog.askopenfilenames(
        title="Vyber obrázky",
        initialdir=last_dir or os.path.expanduser("~"),
        filetypes=[("Obrázky", "*.png *.jpg *.jpeg *.gif *.bmp *.tiff"),
                   ("Vše", "*")])


# ---------------------------------------------------------------- GUI

class App:
    def __init__(self, root):
        self.root = root
        root.title("glabel-multi — smíšené etikety")
        self.templates = parse_templates()
        self.rows = []          # [{"path", "var", "frame"}]
        self.cfg = {}
        try:
            with open(CONFIG_PATH) as f:
                self.cfg = json.load(f)
        except Exception:
            self.cfg = {}

        top = ttk.Frame(root, padding=6)
        top.pack(fill="x")
        ttk.Button(top, text="Přidat obrázky…",
                   command=self.add_images).pack(side="left")

        # rolovací seznam řádků obrázků + panel náhledu vpravo
        wrap = ttk.Frame(root)
        wrap.pack(fill="both", expand=True, padx=6)
        self.preview = ttk.Label(wrap, anchor="center", relief="groove",
                                 compound="center", width=20)
        self.preview.pack(side="right", fill="y", padx=(6, 0))
        self.preview._img = None
        self.clear_preview()
        self.canvas = tk.Canvas(wrap, height=220)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.list_frame = ttk.Frame(self.canvas)
        self.list_frame.bind("<Configure>",
                             lambda e: self.canvas.configure(
                                 scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw",
                                  width=560)
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # rolování kolečkem myši
        def _wheel(event):
            self.canvas.yview_scroll(-1 * (1 if event.num == 4 or event.delta > 0
                                           else -1), "units")
        self.canvas.bind("<Button-4>", _wheel)
        self.canvas.bind("<Button-5>", _wheel)
        self.canvas.bind("<MouseWheel>", _wheel)

        opts = ttk.Frame(root, padding=6)
        opts.pack(fill="x")
        ttk.Label(opts, text="Šablona (filtr):").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self.refresh_templates())
        ttk.Entry(opts, textvariable=self.filter_var, width=26).pack(side="left", padx=4)
        ttk.Label(opts, text="Pořadí:").pack(side="left", padx=(10, 0))
        self.order_var = tk.StringVar(value="v pořadí výběru")
        ttk.Combobox(opts, textvariable=self.order_var, width=16, state="readonly",
                     values=["v pořadí výběru", "prokládaně"]).pack(side="left", padx=4)
        ttk.Label(opts, text="Vložení:").pack(side="left", padx=(10, 0))
        self.fit_var = tk.StringVar(value="roztáhnout přes etiketu")
        ttk.Combobox(opts, textvariable=self.fit_var, width=26, state="readonly",
                     values=["roztáhnout přes etiketu",
                             "podle poměru stran (bílé okraje)"]).pack(side="left", padx=4)

        mid = ttk.Frame(root, padding=6)
        mid.pack(fill="x")
        ttk.Label(mid, text="Šablona etiket:").pack(side="left")
        self.tpl_var = tk.StringVar()
        self.tpl_combo = ttk.Combobox(mid, textvariable=self.tpl_var,
                                      state="readonly", width=64)
        self.tpl_combo.pack(side="left", padx=4, fill="x", expand=True)

        self.info_var = tk.StringVar()
        ttk.Label(root, textvariable=self.info_var, padding=(8, 0)).pack(anchor="w")

        bottom = ttk.Frame(root, padding=6)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Uložit PDF…",
                   command=lambda: self.run(out=True)).pack(side="right")
        ttk.Button(bottom, text="Vytisknout",
                   command=lambda: self.run(out=False)).pack(side="right", padx=6)
        ttk.Button(bottom, text="Otevřít v gLabels",
                   command=self.open_in_glabels).pack(side="right")

        self.refresh_templates()
        self.restore_last_template()

    # --- konfigurace
    def restore_last_template(self):
        last = self.cfg.get("last_template")
        labels = list(self.tpl_combo["values"])
        if last in labels:
            self.tpl_combo.current(labels.index(last))
        elif labels:
            self.tpl_combo.current(0)

    def save_config(self):
        self.cfg["last_template"] = self.tpl_var.get()
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            json.dump(self.cfg, f)

    # --- obrázky
    def _make_thumbnail(self, path, max_size=(120, 96)):
        from PIL import Image, ImageTk
        try:
            with Image.open(path) as img:
                img.thumbnail(max_size)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")
                else:
                    img = img.copy()
        except Exception:
            img = Image.new("RGB", (48, 48), (200, 200, 200))
        return ImageTk.PhotoImage(img, master=self.root)

    def add_images(self):
        self._start_pick()

    def _start_pick(self):
        script = os.path.realpath(__file__)
        for py in dict.fromkeys([sys.executable, "/usr/bin/python3"]):
            try:
                proc = subprocess.Popen(
                    [py, script, "--pick", self.cfg.get("last_dir") or ""],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            except Exception:
                continue
            self.root.after(200, self._poll_pick, proc)
            return
        self._fallback_dialog()

    def _poll_pick(self, proc):
        rc = proc.poll()
        if rc is None:
            self.root.after(200, self._poll_pick, proc)
            return
        paths = [p for p in (proc.stdout.read() or "").splitlines() if p] \
            if rc == 0 else []
        if paths:
            self._add_rows(paths)
        elif rc != 0:
            # helper selhal (chybí GTK apod.) -> Tk dialog bez náhledu
            self._fallback_dialog()

    def _fallback_dialog(self):
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(
            title="Vyber obrázky",
            initialdir=self.cfg.get("last_dir") or os.path.expanduser("~"),
            filetypes=[("Obrázky", "*.png *.jpg *.jpeg *.gif *.bmp *.tiff"),
                       ("Vše", "*")])
        if paths:
            self._add_rows(paths)

    def _add_rows(self, paths):
        self.cfg["last_dir"] = os.path.dirname(paths[0])
        self.save_config()
        for p in paths:
            var = tk.IntVar(value=1)
            frame = ttk.Frame(self.list_frame)
            thumb = self._make_thumbnail(p)
            frame._thumb = thumb
            ttk.Label(frame, image=thumb).pack(side="left", padx=(0, 6))
            ttk.Label(frame, text=os.path.basename(p), width=34,
                      anchor="w").pack(side="left", fill="x", expand=True)
            sp = ttk.Spinbox(frame, from_=1, to=999, width=5, textvariable=var)
            sp.pack(side="left", padx=4)
            ttk.Button(frame, text="✕", width=3,
                       command=lambda f=frame: self.remove_row(f)).pack(side="left")
            frame.pack(fill="x", pady=2)
            # náhled ve vedlejším panelu při najetí myší
            widgets = [frame] + frame.winfo_children()
            for w in widgets:
                w.bind("<Enter>", lambda e, path=p: self.show_preview(path))
                w.bind("<Leave>", lambda e: self.clear_preview())
            self.rows.append({"path": p, "var": var, "frame": frame})
        if self.rows:
            self.show_preview(self.rows[-1]["path"])

    def show_preview(self, path):
        from PIL import Image, ImageTk
        try:
            with Image.open(path) as img:
                img.thumbnail((320, 320))
                img = img.convert("RGBA") if img.mode not in ("RGB", "RGBA") else img.copy()
            self.preview._img = ImageTk.PhotoImage(img, master=self.root)
            self.preview.configure(image=self.preview._img, text="")
        except Exception:
            self.preview.configure(image="", text="Náhled nejde zobrazit")

    def clear_preview(self):
        self.preview.configure(image="",
                               text="Náhled:\nnajeď myší\nna řádek")
        self.preview._img = None

    def remove_row(self, frame):
        self.rows = [r for r in self.rows if r["frame"] is not frame]
        frame.destroy()
        self.update_info()

    def current_template(self):
        return self._filtered[self.tpl_combo.current()]

    def refresh_templates(self):
        pat = self.filter_var.get().lower()
        self._filtered = [t for t in self.templates
                          if not pat or pat in template_label(t).lower()]
        labels = [template_label(t) for t in self._filtered]
        self.tpl_combo["values"] = labels
        if labels and self.tpl_combo.current() == -1:
            self.tpl_combo.current(0)

    def update_info(self):
        try:
            t = self.current_template()
            per_sheet = int(t["layout"]["nx"]) * int(t["layout"]["ny"])
            total = sum(max(r["var"].get(), 0) for r in self.rows)
            sheets = math.ceil(total / per_sheet) if total else 0
            self.info_var.set(f"Etiket na list: {per_sheet}   |   obrázků celkem: "
                              f"{total}   |   listů: {sheets}")
        except Exception:
            self.info_var.set("")
        self.root.after(500, self.update_info)

    # --- akce
    def collect_items(self):
        return [(r["path"], r["var"].get()) for r in self.rows if r["var"].get() > 0]

    def _generate(self, run_batch=True):
        items = self.collect_items()
        if not items:
            raise ValueError("Nejsou vybrané obrázky.")
        tpl = self.current_template()
        self.save_config()
        return generate(items, tpl,
                        interleaved=self.order_var.get() == "prokládaně",
                        fit="keep" if self.fit_var.get().startswith("podle") else "stretch",
                        run_batch=run_batch)

    def run(self, out=True):
        try:
            csv_p, proj_p, pdf_p = self._generate()
            if out:
                dest = filedialog.asksaveasfilename(
                    defaultextension=".pdf", initialfile="etikety.pdf",
                    initialdir=self.cfg.get("last_pdf_dir")
                    or self.cfg.get("last_dir") or os.path.expanduser("~"),
                    filetypes=[("PDF", "*.pdf")])
                if not dest:
                    return
                shutil.copy(pdf_p, dest)
                self.cfg["last_pdf_dir"] = os.path.dirname(dest)
                self.save_config()
                messagebox.showinfo("glabel-multi", f"Hotovo:\n{dest}")
            else:
                subprocess.run(["lpr", pdf_p], check=True)
                messagebox.showinfo("glabel-multi", "Odesláno na tiskárnu.")
        except Exception as e:
            messagebox.showerror("glabel-multi", str(e))

    def open_in_glabels(self):
        try:
            csv_p, proj_p, _ = self._generate(run_batch=False)
            subprocess.Popen(["glabels-3", proj_p])
        except Exception as e:
            messagebox.showerror("glabel-multi", str(e))


def main():
    root = tk.Tk()
    root.geometry("980x640")
    App(root)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--pick":
        _pick_cli(sys.argv[2] if len(sys.argv) > 2 else "")
    else:
        main()
