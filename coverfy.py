import os
import sys
import csv
import re
import urllib.parse
import requests
from io import BytesIO
from PIL import Image

try:
    from mutagen.mp3 import MP3
    from mutagen.id3 import ID3, APIC, TIT2, TPE1, TALB, error as ID3Error
except ImportError:
    print("Instalando dependencia necesaria (mutagen)...")
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "mutagen", "Pillow", "requests"])
    from mutagen.mp3 import MP3
    from mutagen.id3 import ID3, APIC, TIT2, TPE1, TALB, error as ID3Error


def clean_text(text):
    if not text:
        return ""
    # Remover cosas como (feat. ...), (with ...), [Remix], etc. para búsquedas más limpias si es necesario
    text = re.sub(r"[\(\[\{].*?[\)\]\}]", "", text)
    # Quitar signos raros
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.lower().split())


def get_cover_from_deezer_isrc(isrc):
    if not isrc:
        return None
    try:
        url = f"https://api.deezer.com/track/isrc:{isrc}"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            if "album" in data and "cover_xl" in data["album"]:
                return data["album"]["cover_xl"]
    except Exception:
        pass
    return None


def get_cover_from_itunes(artist, title):
    try:
        query = f"{artist} {title}"
        url = f"https://itunes.apple.com/search?term={urllib.parse.quote(query)}&entity=song&limit=1"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("resultCount", 0) > 0:
                artwork = data["results"][0].get("artworkUrl100")
                if artwork:
                    # Cambiar a resolución ultra alta 1400x1400
                    return artwork.replace("100x100bb", "1400x1400bb")
    except Exception:
        pass
    return None


def get_cover_from_deezer_search(artist, title):
    try:
        query = f'artist:"{artist}" track:"{title}"'
        url = f"https://api.deezer.com/search?q={urllib.parse.quote(query)}&limit=1"
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            if data.get("data") and len(data["data"]) > 0:
                return data["data"][0].get("album", {}).get("cover_xl")
    except Exception:
        pass
    return None


def find_cover_image(artist, title, isrc=None):
    # 1. Probar por ISRC exacto en Deezer (1000x1000)
    if isrc:
        img_url = get_cover_from_deezer_isrc(isrc)
        if img_url:
            return img_url, "Deezer (ISRC)"

    # 2. Probar en iTunes (1400x1400)
    img_url = get_cover_from_itunes(artist, title)
    if img_url:
        return img_url, "iTunes"

    # 3. Probar búsqueda en Deezer
    img_url = get_cover_from_deezer_search(artist, title)
    if img_url:
        return img_url, "Deezer (Búsqueda)"

    # 4. Probar búsqueda limpia en iTunes
    clean_title = clean_text(title)
    clean_artist = clean_text(artist)
    img_url = get_cover_from_itunes(clean_artist, clean_title)
    if img_url:
        return img_url, "iTunes (Limpio)"

    return None, None


def load_csv(csv_path):
    songs_by_name = []
    if not csv_path or not os.path.exists(csv_path):
        return songs_by_name

    with open(csv_path, mode="r", encoding="utf-8-sig", errors="ignore") as f:
        reader = csv.DictReader(f)
        for row in reader:
            track_name = row.get("Track Name", "")
            artist_name = row.get("Artist Name(s)", "")
            album_name = row.get("Album Name", "")
            isrc = row.get("ISRC", "").strip()

            if track_name:
                songs_by_name.append({
                    "title": track_name,
                    "artist": artist_name.split(";")[0].strip() if artist_name else "",
                    "album": album_name,
                    "isrc": isrc,
                    "clean_title": clean_text(track_name),
                    "clean_artist": clean_text(artist_name)
                })
    return songs_by_name


def match_song_with_csv(filename, id3_title, id3_artist, csv_songs):
    file_clean = clean_text(os.path.splitext(filename)[0])
    
    # Intento 1: Coincidencia por ID3 exacto si existe
    if id3_title:
        id3_clean = clean_text(id3_title)
        for s in csv_songs:
            if s["clean_title"] == id3_clean or s["clean_title"] in id3_clean:
                return s

    # Intento 2: Nombre de archivo contiene título y artista
    for s in csv_songs:
        t = s["clean_title"]
        a = s["clean_artist"].split()[0] if s["clean_artist"] else ""
        if t and t in file_clean:
            if not a or a in file_clean:
                return s

    # Intento 3: Solo el título está en el nombre del archivo
    for s in csv_songs:
        t = s["clean_title"]
        if t and len(t) > 3 and t in file_clean:
            return s

    return None


def apply_cover_to_mp3(mp3_path, img_data, title=None, artist=None, album=None):
    audio = MP3(mp3_path, ID3=ID3)
    try:
        audio.add_tags()
    except ID3Error:
        pass

    # Eliminar miniaturas viejas de YouTube
    audio.tags.delall("APIC")

    # Asegurar formato JPEG cuadrado
    img = Image.open(BytesIO(img_data))
    if img.mode != "RGB":
        img = img.convert("RGB")
    
    output = BytesIO()
    img.save(output, format="JPEG", quality=95)
    jpeg_bytes = output.getvalue()

    # Agregar la carátula oficial 1:1
    audio.tags.add(
        APIC(
            encoding=3,         # UTF-8
            mime="image/jpeg",
            type=3,             # Cover Front
            desc="Cover",
            data=jpeg_bytes
        )
    )

    # Opcional: Actualizar metadatos si vienen del CSV
    if title:
        audio.tags.add(TIT2(encoding=3, text=title))
    if artist:
        audio.tags.add(TPE1(encoding=3, text=artist))
    if album:
        audio.tags.add(TALB(encoding=3, text=album))

    audio.save(v2_version=3)


def process_folder(folder_path, csv_path=None, callback_log=None):
    def log(msg):
        if callback_log:
            callback_log(msg)
        else:
            print(msg)

    if not os.path.isdir(folder_path):
        log(f"Error: La carpeta '{folder_path}' no existe.")
        return

    csv_songs = load_csv(csv_path) if csv_path else []
    if csv_songs:
        log(f"Se cargaron {len(csv_songs)} canciones desde el CSV.")

    mp3_files = [f for f in os.listdir(folder_path) if f.lower().endswith(".mp3")]
    total = len(mp3_files)
    log(f"Encontrados {total} archivos MP3 en la carpeta.\n" + "="*50)

    actualizadas = 0
    fallidas = 0

    for i, filename in enumerate(mp3_files, 1):
        filepath = os.path.join(folder_path, filename)
        
        # Leer metadatos actuales del archivo
        id3_title = ""
        id3_artist = ""
        try:
            audio = MP3(filepath, ID3=ID3)
            if audio.tags:
                id3_title = str(audio.tags.get("TIT2", ""))
                id3_artist = str(audio.tags.get("TPE1", ""))
        except Exception:
            pass

        # Determinar título, artista e ISRC
        matched = match_song_with_csv(filename, id3_title, id3_artist, csv_songs)
        
        if matched:
            title = matched["title"]
            artist = matched["artist"]
            album = matched["album"]
            isrc = matched["isrc"]
        else:
            # Deducir del nombre del archivo: "Artista - Canción.mp3"
            album = None
            isrc = None
            name_no_ext = os.path.splitext(filename)[0]
            if " - " in name_no_ext:
                parts = name_no_ext.split(" - ", 1)
                artist = parts[0].strip()
                title = parts[1].strip()
            else:
                artist = id3_artist or ""
                title = id3_title or name_no_ext

        # Buscar la carátula
        img_url, source = find_cover_image(artist, title, isrc)

        if img_url:
            try:
                img_data = requests.get(img_url, timeout=10).content
                apply_cover_to_mp3(filepath, img_data, title, artist, album)
                actualizadas += 1
                log(f"[{i}/{total}] OK ({source}): {artist} - {title}")
            except Exception as e:
                fallidas += 1
                log(f"[{i}/{total}] Error al guardar: {filename} ({e})")
        else:
            fallidas += 1
            log(f"[{i}/{total}] Sin portada: {filename}")

    log("="*50)
    log(f"Completado! {actualizadas} portadas aplicadas con éxito. {fallidas} fallidas.")


# Interfaz Gráfica (Tkinter)
def launch_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    import threading

    root = tk.Tk()
    root.title("Coverfy - Arreglador de Carátulas Oficiales")
    root.geometry("680x560")
    root.minsize(600, 480)

    folder_var = tk.StringVar(value=r"E:\Bellakeo" if os.path.exists(r"E:\Bellakeo") else "")
    csv_var = tk.StringVar(value=os.path.abspath("playlist.csv") if os.path.exists("playlist.csv") else "")

    # Frame superior
    top_frame = tk.Frame(root, padx=15, pady=15)
    top_frame.pack(fill=tk.X)

    # Carpeta
    tk.Label(top_frame, text="Carpeta con MP3s:", font=("Segoe UI", 10, "bold")).grid(row=0, column=0, sticky="w")
    tk.Entry(top_frame, textvariable=folder_var, width=50, font=("Segoe UI", 9)).grid(row=1, column=0, padx=(0, 5), pady=(2, 10), sticky="ew")
    tk.Button(top_frame, text="Examinar...", command=lambda: folder_var.set(filedialog.askdirectory())).grid(row=1, column=1, pady=(2, 10))

    # CSV
    tk.Label(top_frame, text="Archivo CSV de Exportify (Opcional):", font=("Segoe UI", 10, "bold")).grid(row=2, column=0, sticky="w")
    tk.Entry(top_frame, textvariable=csv_var, width=50, font=("Segoe UI", 9)).grid(row=3, column=0, padx=(0, 5), pady=(2, 10), sticky="ew")
    tk.Button(top_frame, text="Examinar...", command=lambda: csv_var.set(filedialog.askopenfilename(filetypes=[("Archivos CSV", "*.csv")]))).grid(row=3, column=1, pady=(2, 10))

    top_frame.columnconfigure(0, weight=1)

    # Botón Comenzar
    btn_start = tk.Button(root, text="INICIAR PROCESO", bg="#1DB954", fg="white", font=("Segoe UI", 11, "bold"), pady=8)
    btn_start.pack(fill=tk.X, padx=15, pady=(0, 10))

    # Log text
    log_text = tk.Text(root, wrap=tk.WORD, font=("Consolas", 9), bg="#1e1e1e", fg="#e0e0e0", padx=10, pady=10)
    log_text.pack(fill=tk.BOTH, expand=True, padx=15, pady=(0, 15))

    def run_thread():
        folder = folder_var.get().strip()
        csv_file = csv_var.get().strip()
        if not folder or not os.path.exists(folder):
            messagebox.showerror("Error", "Selecciona una carpeta válida con archivos MP3.")
            btn_start.config(state=tk.NORMAL)
            return

        btn_start.config(state=tk.DISABLED, text="Procesando portadas...")
        log_text.delete("1.0", tk.END)

        def log_to_gui(msg):
            log_text.insert(tk.END, msg + "\n")
            log_text.see(tk.END)

        try:
            process_folder(folder, csv_file, callback_log=log_to_gui)
            messagebox.showinfo("Listo", "Se completó la actualización de carátulas!")
        except Exception as e:
            log_to_gui(f"Error fatal: {e}")
        finally:
            btn_start.config(state=tk.NORMAL, text="INICIAR PROCESO")

    btn_start.config(command=lambda: threading.Thread(target=run_thread, daemon=True).start())

    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        import argparse
        parser = argparse.ArgumentParser(description="Coverfy: Incrusta portadas oficiales 1:1 en MP3s.")
        parser.add_argument("--folder", "-f", required=True, help="Carpeta que contiene los archivos MP3")
        parser.add_argument("--csv", "-c", default="playlist.csv", help="Ruta al archivo CSV de Exportify (opcional)")
        args = parser.parse_args()
        process_folder(args.folder, args.csv)
    else:
        # Si se ejecuta haciendo doble clic o sin parámetros, abre la ventana visual
        launch_gui()
