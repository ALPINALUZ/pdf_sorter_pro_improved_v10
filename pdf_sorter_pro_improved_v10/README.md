# PDF Sorter PRO Mejorado v10

## Mejoras v9
- Imagen en cuadro cuadrado real para evitar deformación/torsión rectangular.
- Búsqueda flexible y mejor limpieza de SKU:
  - exacta
  - mayúsculas/minúsculas
  - normalizada sin guiones/espacios
- Listado de imágenes faltantes en pantalla.
- Botón para descargar `imagenes_faltantes.csv`.
- Botón para refrescar imágenes sin volver a subir el PDF.
- Carpeta por defecto:
  `/Users/hongjunwang/Downloads/imagenes_picking`

## Formato de imágenes recomendado
Usa imágenes cuadradas o casi cuadradas:

```text
/Users/hongjunwang/Downloads/imagenes_picking/WL104-2-BOX.jpg
/Users/hongjunwang/Downloads/imagenes_picking/CL028-5W-CCT-Pack10.png
```

## Instalación
```bash
cd ~/Downloads
unzip pdf_sorter_pro_improved_v10.zip
cd pdf_sorter_pro_improved_v10

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python -m streamlit run app.py
```

## Uso diario
```bash
cd ~/Downloads/pdf_sorter_pro_improved_v10
source .venv/bin/activate
python -m streamlit run app.py
```


## Mejora v10 específica
Reconstruye SKU partidos por salto de línea o espacio después de un guion.
Ejemplo:
`RL004-25W-MON- BK` -> `RL004-25W-MON-BK`


## Mejora v10
Añade modo imagen compacta:
- imagen más pequeña por defecto
- selector de máximo ancho de imagen
- más espacio para SKU y cantidad
- útil para A6/ZD220 y pedidos con varias líneas
