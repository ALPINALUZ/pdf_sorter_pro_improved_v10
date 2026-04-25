
import io, os, re, zipfile, tempfile
from dataclasses import dataclass, field
from typing import List, Dict, Tuple, Optional
from pathlib import Path

try:
    import fitz
except ModuleNotFoundError:
    import pymupdf as fitz

try:
    from PIL import Image, ImageOps
except Exception:
    Image = None
    ImageOps = None

import streamlit as st

st.set_page_config(page_title="PDF Sorter PRO Mejorado v10", layout="wide")

ALPINALUZ_PREFIXES = ["WL","CL","TL","FL","RL","LT","W","C","T","F"]
CATEGORY_ORDER = ALPINALUZ_PREFIXES + ["MIXTO","SIN_CLASIFICAR"]

OFFER_SKU_RE = re.compile(r"offer_sku\s*:\s*([A-Za-z0-9+\-\ufffe\uffff]+)", re.I)
NUM_REF_RE = re.compile(r"N[uú]mero de referencia\s*:?\s*([A-Za-z0-9+\-\ufffe\uffff]+)", re.I)
ORDER_RE = re.compile(r"N[uú]mero de pedido\s+([A-Za-z0-9\- _]+)", re.I)
IMG_EXTS = [".jpg", ".jpeg", ".png", ".webp"]

@dataclass
class ProductLine:
    ref_display: str
    qty: str
    source: str

@dataclass
class PairBlock:
    pair_index: int
    label_page_index: int
    slip_page_index: int
    order_number: str
    category: str
    lines: List[ProductLine] = field(default_factory=list)
    original_page_pair: str = ""

def normalize_text(s: str) -> str:
    if not s:
        return ""
    reps = {
        "\u00a0":" ", "\uf0fe":" ", "￾":"-", "–":"-", "—":"-",
        "\u2010":"-", "\u2011":"-", "\u2012":"-", "\u2013":"-",
        "\u2014":"-", "\u2015":"-", "\u2212":"-", "\ufffe":"-", "\uffff":"-",
    }
    for a,b in reps.items():
        s = s.replace(a,b)
    return " ".join(s.split()).strip()

def normalize_key(s: str) -> str:
    """Clave flexible para comparar SKU con nombre de imagen."""
    s = normalize_text(s).lower()
    s = re.sub(r"\.(jpg|jpeg|png|webp)$", "", s, flags=re.I)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s

def clean_ref_token(s: str) -> str:
    """Limpia SKU detectado y une partes cortadas por espacio/salto de línea."""
    s = normalize_text(s)
    s = s.replace("\ufffe", "-").replace("\uffff", "-")
    # Ejemplo: RL004-25W-MON- BK -> RL004-25W-MON-BK
    s = re.sub(r"\s*([+\-])\s*", r"\1", s)
    s = re.sub(r"[^A-Za-z0-9+\-]+", "", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    return s

def extract_refs_after_label(text: str, label_regex: str) -> list[str]:
    """
    Extrae referencias aunque estén partidas por un salto de línea:
    Número de referencia RL004-25W-MON-
    BK
    -> RL004-25W-MON-BK
    """
    refs = []
    pattern = re.compile(label_regex + r"\s*:?" + r"\s*([A-Za-z0-9]+(?:[+\-]\s*[A-Za-z0-9]+)*)", re.I)
    for m in pattern.finditer(text):
        refs.append(clean_ref_token(m.group(1)))
    return refs

def is_alpinaluz_ref(ref: str) -> bool:
    u = normalize_text(ref).upper()
    return any(u.startswith(p) for p in ALPINALUZ_PREFIXES)

def classify_category(ref: str) -> str:
    u = normalize_text(ref).upper()
    for p in ALPINALUZ_PREFIXES:
        if u.startswith(p):
            return p
    return "SIN_CLASIFICAR"

def extract_order_number(text: str) -> str:
    m = ORDER_RE.search(text)
    return normalize_text(m.group(1)) if m else ""

def extract_qty_near_ref(text: str, refs: List[str]) -> List[str]:
    text = normalize_text(text)
    qtys = []
    for ref in refs:
        pats = [
            re.escape(ref) + r"\s+(\d{1,4})\b",
            re.escape(ref) + r".{0,180}?\b(\d{1,4})\s*€",
            r"N[uú]mero de referencia\s*:?\s*" + re.escape(ref) + r".{0,220}?\b(\d{1,4})\b",
        ]
        found = None
        for pat in pats:
            m = re.search(pat, text, re.S)
            if m:
                found = m.group(1)
                break
        qtys.append(found or "?")
    return qtys

def parse_items_from_text(text: str) -> List[ProductLine]:
    text = normalize_text(text)
    offer_refs = extract_refs_after_label(text, r"offer_sku")
    num_refs = extract_refs_after_label(text, r"N[uú]mero de referencia")

    alp_offer = [r for r in offer_refs if is_alpinaluz_ref(r)]
    alp_num = [r for r in num_refs if is_alpinaluz_ref(r)]

    selected = []
    if alp_offer:
        selected.extend((r, "offer_sku") for r in alp_offer)
    elif alp_num:
        selected.extend((r, "numero_referencia") for r in alp_num)
    elif offer_refs:
        selected.extend((r, "offer_sku") for r in offer_refs)
    elif num_refs:
        selected.extend((r, "numero_referencia") for r in num_refs)

    refs_only = [r for r,_ in selected]
    qtys = extract_qty_near_ref(text, refs_only)

    items = []
    for idx, (ref, source) in enumerate(selected):
        qty = qtys[idx] if idx < len(qtys) else "?"
        items.append(ProductLine(ref_display=ref, qty=qty, source=source))
    return items

def normalize_qty_to_int(qty: str) -> int:
    try:
        return int(str(qty).strip())
    except Exception:
        return 0

def aggregate_same_sku(items: List[ProductLine]) -> List[ProductLine]:
    grouped: Dict[str, ProductLine] = {}
    order = []
    for item in items:
        key = item.ref_display.upper()
        if key not in grouped:
            grouped[key] = ProductLine(ref_display=item.ref_display, qty="0", source=item.source)
            order.append(key)
        current = normalize_qty_to_int(grouped[key].qty)
        add = normalize_qty_to_int(item.qty)
        if add <= 0:
            add = 1
        grouped[key].qty = str(current + add)
    return [grouped[k] for k in order]

def choose_category(items: List[ProductLine]) -> str:
    cats = sorted(
        set(classify_category(x.ref_display) for x in items if is_alpinaluz_ref(x.ref_display)),
        key=lambda x: CATEGORY_ORDER.index(x) if x in CATEGORY_ORDER else 999
    )
    if len(cats) == 1:
        return cats[0]
    if len(cats) > 1:
        return "MIXTO"
    return "SIN_CLASIFICAR"

def build_pair_blocks(pdf_bytes: bytes, duplicate_mode: str) -> List[PairBlock]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    blocks = []
    i = 0
    pair_idx = 1
    while i < len(doc):
        label_idx = i
        slip_idx = i + 1 if i + 1 < len(doc) else i
        slip_text = normalize_text(doc[slip_idx].get_text("text"))
        items = parse_items_from_text(slip_text)
        if duplicate_mode == "Sumar mismo SKU":
            items = aggregate_same_sku(items)
        blocks.append(PairBlock(
            pair_index=pair_idx,
            label_page_index=label_idx,
            slip_page_index=slip_idx,
            order_number=extract_order_number(slip_text),
            category=choose_category(items),
            lines=items,
            original_page_pair=f"{label_idx+1}-{slip_idx+1}",
        ))
        i += 2
        pair_idx += 1
    doc.close()
    return blocks

def split_ref_tokens(ref: str) -> List[str]:
    ref = normalize_text(ref)
    parts = re.split(r"([+-])", ref)
    tokens = []
    current = ""
    for part in parts:
        if not part:
            continue
        if part in ("-", "+"):
            current = part
        else:
            tokens.append((current + part) if current else part)
            current = ""
    return tokens if tokens else [ref]

def wrap_ref_text(ref: str, max_chars_per_line: int = 13, max_lines: int = 4) -> str:
    ref = normalize_text(ref)
    tokens = split_ref_tokens(ref)
    lines = []
    current = ""
    for tok in tokens:
        candidate = current + tok if current else tok
        if len(candidate) <= max_chars_per_line:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = tok
    if current:
        lines.append(current)
    while len(lines) > max_lines and max_chars_per_line < len(ref):
        max_chars_per_line += 1
        lines = []
        current = ""
        for tok in tokens:
            candidate = current + tok if current else tok
            if len(candidate) <= max_chars_per_line:
                current = candidate
            else:
                if current:
                    lines.append(current)
                current = tok
        if current:
            lines.append(current)
    return "\n".join(lines)

def fit_multiline_fontsize(rect, text, max_size, min_size=6.0, pad_x=8, pad_y=6):
    lines = text.split("\n") if text else [""]
    size = max_size
    while size >= min_size:
        max_w = max((fitz.get_text_length(line, fontname="helv", fontsize=size) for line in lines), default=0)
        total_h = len(lines) * size * 1.08
        if max_w <= rect.width - 2*pad_x and total_h <= rect.height - 2*pad_y:
            return size
        size -= 0.5
    return min_size

def draw_text_box_manual(page, rect, text, max_font, min_font, fill=(1,1,1), border=(0,0,0), border_width=1.0):
    page.draw_rect(rect, color=border, fill=fill, width=border_width, overlay=True)
    pad_x = 8
    pad_y = 6
    fs = fit_multiline_fontsize(rect, text, max_font, min_font, pad_x=pad_x, pad_y=pad_y)
    lines = text.split("\n")
    line_h = fs * 1.08
    total_h = len(lines) * line_h
    y = rect.y0 + max(pad_y, (rect.height-total_h)/2) + fs*0.85
    for line in lines:
        w = fitz.get_text_length(line, fontname="helv", fontsize=fs)
        x = max(rect.x0+pad_x, rect.x0 + (rect.width-w)/2)
        page.insert_text((x,y), line, fontsize=fs, fontname="helv", color=(0,0,0), overlay=True)
        y += line_h

@st.cache_data(show_spinner=False)
def scan_image_folder(image_folder: str, _mtime_key: float = 0.0) -> Dict[str, str]:
    """
    Devuelve índice flexible: exacto y normalizado.
    Usamos cache, y mtime_key permite refrescar con botón.
    """
    index: Dict[str, str] = {}
    if not image_folder or not os.path.isdir(image_folder):
        return index
    try:
        for root, _, files in os.walk(image_folder):
            for fn in files:
                stem, ext = os.path.splitext(fn)
                if ext.lower() not in IMG_EXTS:
                    continue
                full = os.path.join(root, fn)
                index[stem] = full
                index[stem.upper()] = full
                index[stem.lower()] = full
                index[normalize_key(stem)] = full
    except Exception:
        pass
    return index

def image_folder_mtime(image_folder: str) -> float:
    if not image_folder or not os.path.isdir(image_folder):
        return 0.0
    try:
        return max(os.path.getmtime(os.path.join(image_folder, f)) for f in os.listdir(image_folder))
    except Exception:
        return 0.0

def find_image_for_sku(sku: str, image_index: Dict[str, str]) -> Optional[str]:
    if not image_index:
        return None

    candidates = [
        sku,
        sku.upper(),
        sku.lower(),
        normalize_key(sku),
    ]

    # fallback: si SKU tiene +, probar cada parte y también sin +/-
    if "+" in sku:
        candidates.extend([p for p in re.split(r"\+", sku) if p])
    if "-" in sku:
        candidates.append(sku.replace("-", ""))
    if "+" in sku or "-" in sku:
        candidates.append(normalize_key(sku))

    for c in candidates:
        if c in image_index:
            return image_index[c]
    return None

def prepare_image_for_pdf(src_path: str, box_ratio: float, mode: str, sku: str) -> Optional[str]:
    """
    Evita imagen deformada/torsionada:
    - aplica EXIF transpose
    - convierte a RGB
    - mantiene proporción
    - crea lienzo blanco ajustado al ratio del cuadro
    """
    if Image is None:
        return src_path
    try:
        im = Image.open(src_path)
        im = ImageOps.exif_transpose(im)
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255,255,255,255))
        bg.alpha_composite(im)
        im = bg.convert("RGB")

        # lienzo de salida según ratio del cuadro
        canvas_w = 800
        canvas_h = max(200, int(canvas_w / max(box_ratio, 0.2)))
        if mode == "Cuadrada real":
            canvas_w = canvas_h = 800

        canvas = Image.new("RGB", (canvas_w, canvas_h), "white")

        # encajar sin recortar
        im.thumbnail((canvas_w-24, canvas_h-24), Image.LANCZOS)
        x = (canvas_w - im.width)//2
        y = (canvas_h - im.height)//2
        canvas.paste(im, (x,y))

        tmp_dir = os.path.join(tempfile.gettempdir(), "alpinaluz_pdf_images")
        os.makedirs(tmp_dir, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_-]+", "_", sku)
        out = os.path.join(tmp_dir, f"{safe}.jpg")
        canvas.save(out, "JPEG", quality=88)
        return out
    except Exception:
        return src_path

def insert_product_image(page, img_rect, sku: str, image_index: Dict[str, str], image_fit_mode: str, missing_images: set):
    img_path = find_image_for_sku(sku, image_index)
    page.draw_rect(img_rect, color=(0,0,0), fill=(1,1,1), width=1.0, overlay=True)

    if img_path:
        try:
            ratio = img_rect.width / max(img_rect.height, 1)
            prepared = prepare_image_for_pdf(img_path, ratio, image_fit_mode, sku)
            page.insert_image(img_rect + (4,4,-4,-4), filename=prepared or img_path, keep_proportion=True, overlay=True)
            return True
        except Exception:
            pass

    missing_images.add(sku)
    page.insert_textbox(img_rect, "SIN\nIMAGEN", fontsize=8, fontname="helv", align=1, color=(0,0,0), overlay=True)
    return False

def highlight_slip_page(page, block, ref_scale, qty_scale, image_enabled, image_index, image_position, image_scale, image_max_px, compact_image_mode, image_fit_mode, missing_images):
    if not block.lines:
        return
    page_w = page.rect.width
    page_h = page.rect.height
    margin_left = 18
    margin_right = 18
    top_y = 250
    bottom_margin = 22
    gap_y = 8
    gap_x = 12

    n = len(block.lines)
    available_h = page_h - top_y - bottom_margin - gap_y*max(0,n-1)
    box_h = max(52, available_h/max(n,1))

    # v10: imagen más compacta para no robar espacio al SKU.
    qty_w = max(64, page_w*0.15)
    img_side = 0
    if image_enabled:
        if compact_image_mode:
            img_side = max(24, min(float(image_max_px), box_h * image_scale))
        else:
            img_side = max(38, min(float(image_max_px), box_h * image_scale))
    ref_w = page_w - margin_left - margin_right - qty_w - gap_x
    if image_enabled:
        ref_w -= (img_side + gap_x)

    longest = max((len(x.ref_display) for x in block.lines), default=0)
    if n == 1:
        ref_max = 28*ref_scale/5.0 if longest > 11 else 31*ref_scale/5.0
        qty_max = 42*qty_scale/5.0
        wrap_chars = 12 if longest > 11 else 14
    elif n == 2:
        ref_max = 22*ref_scale/5.0
        qty_max = 32*qty_scale/5.0
        wrap_chars = 12
    elif n == 3:
        ref_max = 18*ref_scale/5.0
        qty_max = 26*qty_scale/5.0
        wrap_chars = 11
    else:
        ref_max = 15*ref_scale/5.0
        qty_max = 20*qty_scale/5.0
        wrap_chars = 10

    if image_enabled:
        if compact_image_mode:
            ref_max *= 0.96
            wrap_chars = max(10, wrap_chars - 1)
        else:
            ref_max *= 0.86
            wrap_chars = max(8, wrap_chars - 2)

    y = top_y
    for item in block.lines:
        img_y0 = y + max(0, (box_h - img_side) / 2)
        if image_enabled and image_position == "Izquierda":
            img_rect = fitz.Rect(margin_left, img_y0, margin_left+img_side, img_y0+img_side)
            ref_box = fitz.Rect(img_rect.x1+gap_x, y, img_rect.x1+gap_x+ref_w, y+box_h)
        elif image_enabled and image_position == "Derecha":
            ref_box = fitz.Rect(margin_left, y, margin_left+ref_w, y+box_h)
            img_rect = fitz.Rect(ref_box.x1+gap_x, img_y0, ref_box.x1+gap_x+img_side, img_y0+img_side)
        else:
            ref_box = fitz.Rect(margin_left, y, margin_left+ref_w, y+box_h)
            img_rect = None

        if image_enabled and image_position == "Derecha":
            qty_left = img_rect.x1 + gap_x
        else:
            qty_left = ref_box.x1 + gap_x
        qty_box = fitz.Rect(qty_left, y, page_w-margin_right, y+box_h)

        if image_enabled and img_rect is not None:
            insert_product_image(page, img_rect, item.ref_display, image_index, image_fit_mode, missing_images)

        ref_text = wrap_ref_text(item.ref_display, wrap_chars, 4)
        draw_text_box_manual(page, ref_box, ref_text, ref_max, 6.0, border_width=1.15)
        draw_text_box_manual(page, qty_box, item.qty or "?", qty_max, 8.0, border_width=1.15)
        y += box_h + gap_y

def draw_summary_page(doc, blocks, original_page_count, missing_images=None):
    page = doc.new_page(width=595,height=842)
    y = 44
    page.insert_text((40,y),"RESUMEN DE CLASIFICACIÓN",fontsize=22,fontname="helv"); y += 24
    page.insert_text((40,y),"PDF reordenado por categoría sin separar la pareja etiqueta + albarán.",fontsize=10,fontname="helv"); y += 24
    counts = {cat:0 for cat in CATEGORY_ORDER}
    for b in blocks:
        counts[b.category] = counts.get(b.category,0)+1
    expected_pairs = (original_page_count+1)//2
    processed_pairs = len(blocks)
    categorized_pairs = sum(counts.values())
    estado = "OK" if expected_pairs == processed_pairs == categorized_pairs else "REVISAR"
    page.insert_text((40,y),"CONTROL DE INTEGRIDAD",fontsize=14,fontname="helv"); y += 20
    for line in [f"Páginas originales: {original_page_count}", f"Parejas esperadas: {expected_pairs}", f"Parejas procesadas: {processed_pairs}", f"Parejas clasificadas: {categorized_pairs}", f"Estado: {estado}"]:
        page.insert_text((50,y), line, fontsize=11, fontname="helv"); y += 16
    y += 8
    page.insert_text((40,y),"Resumen por categoría",fontsize=14,fontname="helv"); y += 22
    for cat in CATEGORY_ORDER:
        if counts.get(cat,0):
            page.insert_text((50,y),cat,fontsize=12,fontname="helv")
            page.insert_text((160,y),f"{counts[cat]} pedido(s)",fontsize=12,fontname="helv")
            y += 18

    if missing_images:
        y += 10
        page.insert_text((40,y),f"Imágenes faltantes: {len(missing_images)}",fontsize=12,fontname="helv")

def draw_separator_page(doc, category, count, mode):
    if mode == "No":
        return
    page = doc.new_page(width=595,height=842)
    page.draw_rect(page.rect,color=(0,0,0),width=1.2)
    title = category if mode == "Solo código" else f"CATEGORÍA {category}"
    page.insert_text((60,280),title,fontsize=48 if len(title)<14 else 34,fontname="helv")
    page.insert_text((60,370),f"{count} pedido(s)",fontsize=24,fontname="helv")

def reorder_pdf(pdf_bytes, classify_enabled, add_summary, separator_mode, highlight_enabled, ref_scale, qty_scale, duplicate_mode, image_enabled, image_folder, image_position, image_scale, image_max_px, compact_image_mode, image_fit_mode, refresh_key):
    src = fitz.open(stream=pdf_bytes,filetype="pdf")
    blocks = build_pair_blocks(pdf_bytes, duplicate_mode)
    image_index = scan_image_folder(image_folder, refresh_key)
    missing_images = set()

    if not classify_enabled:
        for b in blocks:
            b.category = "ORIGINAL"
        grouped = {"ORIGINAL": blocks}
        category_sequence = ["ORIGINAL"]
    else:
        grouped = {cat:[] for cat in CATEGORY_ORDER}
        for b in blocks:
            grouped.setdefault(b.category,[]).append(b)
        category_sequence = [c for c in CATEGORY_ORDER if grouped.get(c)]

    out = fitz.open()
    # Hacemos resumen al final de proceso para poder incluir faltantes; luego lo insertamos delante
    content = fitz.open()

    for cat in category_sequence:
        cat_blocks = grouped.get(cat,[])
        if not cat_blocks:
            continue
        if classify_enabled:
            draw_separator_page(content, cat, len(cat_blocks), separator_mode)
        for b in cat_blocks:
            content.insert_pdf(src, from_page=b.label_page_index, to_page=b.label_page_index)
            if b.slip_page_index != b.label_page_index:
                if highlight_enabled:
                    tmp = fitz.open()
                    tmp.insert_pdf(src, from_page=b.slip_page_index, to_page=b.slip_page_index)
                    highlight_slip_page(tmp[0], b, ref_scale, qty_scale, image_enabled, image_index, image_position, image_scale, image_max_px, compact_image_mode, image_fit_mode, missing_images)
                    content.insert_pdf(tmp, from_page=0, to_page=0)
                    tmp.close()
                else:
                    content.insert_pdf(src, from_page=b.slip_page_index, to_page=b.slip_page_index)

    if add_summary:
        draw_summary_page(out, blocks, len(src), sorted(missing_images))
    out.insert_pdf(content)

    mem = io.BytesIO()
    out.save(mem, garbage=4, deflate=True)
    stats = {"original_pages":len(src), "expected_pairs":(len(src)+1)//2, "processed_pairs":len(blocks), "categorized_pairs":len(blocks)}
    out.close(); content.close(); src.close()
    return mem.getvalue(), blocks, stats, sorted(missing_images)

def make_zip(files):
    mem = io.BytesIO()
    with zipfile.ZipFile(mem,"w",zipfile.ZIP_DEFLATED) as zf:
        for name,data in files:
            zf.writestr(name,data)
    return mem.getvalue()

def missing_images_csv(missing):
    lines = ["sku"]
    lines += sorted(set(missing))
    return "\n".join(lines).encode("utf-8")

st.title("PDF Sorter PRO Mejorado v10")
st.caption("v10: imagen compacta opcional y más espacio para SKU y cantidad.")

if "last_uploads" not in st.session_state:
    st.session_state.last_uploads = []

with st.sidebar:
    st.header("Opciones")
    classify_enabled = st.checkbox("Clasificar por categoría", value=True)
    add_summary = st.checkbox("Añadir hoja resumen inicial", value=True)
    separator_mode = st.selectbox("Separadores entre categorías", ["Solo código","Texto completo","No"], index=0)
    highlight_enabled = st.checkbox("Destacar referencia y cantidad en albarán", value=True)
    duplicate_mode = st.selectbox("Si el mismo SKU aparece varias veces", ["Sumar mismo SKU", "Mantener líneas separadas"], index=0)
    ref_scale = st.slider("Tamaño referencia", 3.0, 8.0, 5.0, 0.1)
    qty_scale = st.slider("Tamaño cantidad", 3.0, 8.0, 5.0, 0.1)

    st.header("Imágenes")
    image_enabled = st.checkbox("Añadir imagen del producto", value=False)
    image_folder = st.text_input("Carpeta de imágenes", value="/Users/hongjunwang/Downloads/imagenes_picking")
    image_position = st.selectbox("Posición imagen", ["Izquierda","Derecha"], index=0)
    image_scale = st.slider("Tamaño imagen", 0.20, 0.80, 0.42, 0.05)
    image_max_px = st.slider("Máximo ancho imagen", 28, 80, 46, 2)
    compact_image_mode = st.checkbox("Modo imagen compacta", value=True, help="Recomendado para A6/ZD220: imagen pequeña, SKU más ancho.")
    image_fit_mode = st.selectbox("Formato imagen", ["Cuadrada real", "Mantener proporción"], index=0)
    refresh_images = st.button("Reiniciar / refrescar imágenes sin subir PDF otra vez")
    if refresh_images:
        scan_image_folder.clear()
        st.session_state["image_refresh_key"] = st.session_state.get("image_refresh_key", 0) + 1
    refresh_key = st.session_state.get("image_refresh_key", 0) + image_folder_mtime(image_folder)

uploads = st.file_uploader("Sube uno o varios PDF", type=["pdf"], accept_multiple_files=True)

if uploads:
    st.session_state.last_uploads = [(up.name, up.getvalue()) for up in uploads]

if st.session_state.last_uploads:
    outputs = []
    all_missing = []
    for name, data in st.session_state.last_uploads:
        out_bytes, blocks, stats, missing = reorder_pdf(
            data, classify_enabled, add_summary, separator_mode, highlight_enabled,
            ref_scale, qty_scale, duplicate_mode, image_enabled, image_folder,
            image_position, image_scale, image_max_px, compact_image_mode, image_fit_mode, refresh_key
        )
        all_missing.extend(missing)
        outputs.append((os.path.splitext(name)[0]+"_mejorado_v7.pdf", out_bytes, blocks, stats, missing))

    if len(outputs)==1:
        st.download_button("Descargar PDF procesado", outputs[0][1], outputs[0][0], mime="application/pdf")
    else:
        st.download_button("Descargar ZIP con todos los PDF", make_zip([(n,d) for n,d,_,_,_ in outputs]), "pdfs_mejorados_v7.zip", mime="application/zip")

    st.subheader("Control de integridad")
    for name,_,blocks,stats,missing in outputs:
        with st.expander(name, expanded=True):
            estado = "OK" if stats["expected_pairs"] == stats["processed_pairs"] == stats["categorized_pairs"] else "REVISAR"
            st.write(f"Páginas originales: `{stats['original_pages']}`")
            st.write(f"Parejas esperadas: `{stats['expected_pairs']}`")
            st.write(f"Parejas procesadas: `{stats['processed_pairs']}`")
            st.write(f"Parejas clasificadas: `{stats['categorized_pairs']}`")
            st.write(f"Estado: `{estado}`")
            st.write(f"Imágenes faltantes: `{len(missing)}`")

    if image_enabled:
        st.subheader("Imágenes faltantes")
        unique_missing = sorted(set(all_missing))
        if unique_missing:
            st.warning(f"Faltan {len(unique_missing)} imágenes.")
            st.download_button("Descargar listado CSV de imágenes faltantes", missing_images_csv(unique_missing), "imagenes_faltantes.csv", mime="text/csv")
            st.write(", ".join(unique_missing[:80]) + (" ..." if len(unique_missing) > 80 else ""))
        else:
            st.success("No faltan imágenes detectadas.")
else:
    st.markdown("""
### Qué mejora esta v7
- modo imagen compacta para dejar más espacio a SKU y cantidad
- reconstruye SKU partidos por salto de línea, por ejemplo RL004-25W-MON-BK
- muestra y descarga listado de imágenes faltantes
- botón para refrescar imágenes sin volver a subir PDF
""")
