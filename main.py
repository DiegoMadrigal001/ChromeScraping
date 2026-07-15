import logging
import os
import sys
import platform
import re
import uuid
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

import pandas as pd
import customtkinter as ctk
from tkinter import filedialog, messagebox
from playwright.sync_api import Page, sync_playwright

# --- CONFIGURACIÓN DE DIRECTORIOS ---
BASE_DIR = Path(__file__).resolve().parent
EXPORT_DIR = BASE_DIR / "exports"
EXPORT_DIR.mkdir(parents=True, exist_ok=True)


# --- MODELO DE DATOS Y SCRAPER ---
@dataclass
class Place:
    name: str = ""
    address: str = ""
    website: str = ""
    phone_number: str = ""
    reviews_count: Optional[int] = None
    reviews_average: Optional[float] = None
    store_shopping: str = "No"
    in_store_pickup: str = "No"
    store_delivery: str = "No"
    place_type: str = ""
    opens_at: str = ""
    introduction: str = ""


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
    )


def extract_text(page: Page, xpath: str) -> str:
    try:
        locator = page.locator(xpath)
        if locator.count() > 0:
            return locator.first.inner_text().strip()
    except Exception as exc:
        logging.warning("No se pudo extraer el texto para %s: %s", xpath, exc)
    return ""


def extract_attribute(page: Page, selector: str, attribute: str) -> str:
    try:
        locator = page.locator(selector)
        if locator.count() > 0:
            return locator.first.get_attribute(attribute) or ""
    except Exception as exc:
        logging.warning("No se pudo extraer el atributo %s de %s: %s", attribute, selector, exc)
    return ""


def parse_reviews_count(raw_value: str) -> Optional[int]:
    if not raw_value:
        return None
    normalized = raw_value.replace("\xa0", " ")
    match = re.search(r"([\d.,\s]+)\s+(?:reviews?|reseñas?|opiniones?)", normalized, re.IGNORECASE)
    value = match.group(1) if match else normalized
    digits = re.sub(r"[^0-9]", "", value)
    return int(digits) if digits else None


def parse_reviews_average(raw_value: str) -> Optional[float]:
    if not raw_value:
        return None
    match = re.search(r"\d+(?:[.,]\d+)?", raw_value)
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", "."))
    except ValueError:
        return None


def extract_place(page: Page) -> Place:
    name_xpath = '//div[contains(@class,"TIHn2")]//h1[contains(@class,"DUwDvf")]'
    address_xpath = '//button[@data-item-id="address"]//div[contains(@class,"fontBodyMedium")]'
    website_xpath = '//a[@data-item-id="authority"]//div[contains(@class,"fontBodyMedium")]'
    phone_number_xpath = '//button[contains(@data-item-id,"phone:tel:")]//div[contains(@class,"fontBodyMedium")]'
    reviews_count_xpath = '//div[contains(@class,"TIHn2")]//span[@aria-label and (contains(@aria-label,"review") or contains(@aria-label,"reseña") or contains(@aria-label,"opinión"))]'
    reviews_average_xpath = '//div[contains(@class,"TIHn2")]//span[@aria-hidden="true"]'
    opens_at_xpath = '//button[contains(@data-item-id,"oh")]//div[contains(@class,"fontBodyMedium")]'
    opens_at_xpath_2 = '//div[contains(@class,"MkV9")]//span[contains(@class,"ZDu9vd")]//span[2]'
    place_type_xpath = '//div[contains(@class,"LBgpqf")]//button[contains(@class,"DkEaL")]'
    intro_xpath = '//div[contains(@class,"WeS02d") and contains(@class,"fontBodyMedium")]//div[contains(@class,"PYvSYb")]'
    
    info_xpaths = [
        '(//div[contains(@class,"LTs0Rc")])[1]',
        '(//div[contains(@class,"LTs0Rc")])[2]',
        '(//div[contains(@class,"LTs0Rc")])[3]',
    ]

    place = Place()
    place.name = extract_text(page, name_xpath)
    place.address = extract_text(page, address_xpath)
    place.website = extract_text(page, website_xpath)
    place.phone_number = extract_text(page, phone_number_xpath)
    place.place_type = extract_text(page, place_type_xpath)
    place.introduction = extract_text(page, intro_xpath) or "None Found"

    if not place.website:
        place.website = extract_attribute(page, 'a[data-item-id="authority"]', "href")

    place.reviews_count = parse_reviews_count(extract_text(page, reviews_count_xpath))
    place.reviews_average = parse_reviews_average(extract_text(page, reviews_average_xpath))

    for info_xpath in info_xpaths:
        info_raw = extract_text(page, info_xpath).lower()
        if any(w in info_raw for w in ["shop", "shopping", "compras", "compra en tienda"]):
            place.store_shopping = "Yes"
        if any(w in info_raw for w in ["pickup", "recogida", "retiro"]):
            place.in_store_pickup = "Yes"
        if any(w in info_raw for w in ["delivery", "entrega", "domicilio"]):
            place.store_delivery = "Yes"

    opens_at_raw = extract_text(page, opens_at_xpath) or extract_text(page, opens_at_xpath_2)
    if opens_at_raw:
        parts = re.split(r"[⋅·]", opens_at_raw, maxsplit=1)
        opens_at = parts[1] if len(parts) > 1 else parts[0]
        place.opens_at = opens_at.replace("\u202f", " ").replace("\xa0", " ").strip()

    return place


def launch_browser(playwright, headless: bool):
    launch_arguments = {
        "headless": headless,
        "channel": "chrome",  # <--- ESTA ES LA MAGIA: Usa el Google Chrome oficial instalado en la Mac
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
        ],
    }

    # PORTABILIDAD: Forzar la lectura de Chromium inyectado en el paquete .app de macOS
    if getattr(sys, 'frozen', False):
        base_path = Path(sys._MEIPASS)
        
        # En macOS compilado con --windowed, los archivos añadidos van a la raíz de recursos descompressos
        browsers_dir = base_path / "playwright" / "driver" / "package" / ".local-browsers"
        
        if browsers_dir.exists():
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(browsers_dir)
            logging.info(f"Navegador embebido mapeado con éxito en: {browsers_dir}")
        else:
            logging.warning("No se encontró la carpeta interna de navegadores.")

    return playwright.chromium.launch(**launch_arguments)


def accept_google_consent(page: Page) -> None:
    possible_buttons = ['button:has-text("Aceptar todo")', 'button:has-text("Accept all")', 'button:has-text("Acepto")', 'button:has-text("I agree")']
    for selector in possible_buttons:
        try:
            button = page.locator(selector)
            if button.count() > 0 and button.first.is_visible():
                button.first.click()
                page.wait_for_timeout(1_000)
                return
        except Exception:
            continue


def collect_place_urls(page: Page, total: int, status_callback=None) -> List[str]:
    result_selector = 'a[href*="/maps/place/"]'
    page.wait_for_selector(result_selector, timeout=30_000)
    previous_count = -1
    unchanged_rounds = 0

    while True:
        result_links = page.locator(result_selector)
        found = result_links.count()
        
        if status_callback:
            status_callback(f"Buscando enlaces... Encontrados: {found}")

        if found >= total or unchanged_rounds >= 5:
            break

        if found == previous_count:
            unchanged_rounds += 1
        else:
            unchanged_rounds = 0

        previous_count = found
        feed = page.locator('div[role="feed"]')
        if feed.count() > 0:
            feed.first.evaluate("element => { element.scrollTo(0, element.scrollHeight); }")
        else:
            page.mouse.wheel(0, 10_000)
        page.wait_for_timeout(1_500)

    urls = page.locator(result_selector).evaluate_all("elements => [...new Set(elements.map(e => e.href).filter(Boolean))]")
    return urls[:total]


def scrape_places(search_for: str, total: int, headless: bool = True, status_callback=None) -> List[Place]:
    places: List[Place] = []
    with sync_playwright() as playwright:
        browser = launch_browser(playwright, headless=headless)
        context = browser.new_context(
            locale="es-ES",
            viewport={"width": 1440, "height": 900},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
        page = context.new_page()
        page.set_default_timeout(20_000)

        try:
            if status_callback: status_callback("Abriendo Google Maps...")
            page.goto("https://www.google.com/maps", timeout=60_000, wait_until="domcontentloaded")
            accept_google_consent(page)

            search_box = page.locator('input[name="q"]')
            search_box.wait_for(timeout=20_000)
            search_box.fill(search_for)
            search_box.press("Enter")

            place_urls = collect_place_urls(page, total, status_callback)

            for index, place_url in enumerate(place_urls, start=1):
                try:
                    if status_callback: 
                        status_callback(f"Procesando lugar {index} de {len(place_urls)}...")
                    page.goto(place_url, timeout=45_000, wait_until="domcontentloaded")
                    page.wait_for_selector('//h1[contains(@class,"DUwDvf")]', timeout=15_000)
                    page.wait_for_timeout(1_200)
                    
                    place = extract_place(page)
                    if place.name:
                        places.append(place)
                except Exception as exc:
                    logging.warning("No se pudo extraer el resultado %s: %s", index, exc)
        finally:
            context.close()
            browser.close()
    return places


# --- INTERFAZ GRÁFICA DE ESCRITORIO (CustomTkinter) ---
class ScraperApp(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Leyserth Search")
        self.geometry("550x450")
        self.resizable(False, False)
        ctk.set_appearance_mode("System")
        ctk.set_default_color_theme("blue")

        # Vincular icono visual en desarrollo si existe
        icon_path = Path(__file__).resolve().parent / "src" / "icon.png"
        if icon_path.exists():
            try:
                from PIL import ImageTk, Image
                photo = ImageTk.PhotoImage(Image.open(icon_path))
                self.wm_iconphoto(True, photo)
            except Exception as e:
                logging.warning(f"No se pudo cargar el icono de ventana: {e}")

        self.last_filename = ""
        self.last_places = []

        # Componentes de la interfaz
        self.title_label = ctk.CTkLabel(self, text="Leyserth Search", font=ctk.CTkFont(size=24, weight="bold"))
        self.title_label.pack(pady=(20, 5))

        self.subtitle_label = ctk.CTkLabel(self, text="Configura la búsqueda y exporta a Excel", font=ctk.CTkFont(size=13), text_color="gray")
        self.subtitle_label.pack(pady=(0, 20))

        self.form_frame = ctk.CTkFrame(self)
        self.form_frame.pack(fill="x", padx=40, pady=10)

        # Campo Búsqueda (Inicia vacío por defecto)
        self.search_label = ctk.CTkLabel(self.form_frame, text="Término de búsqueda:", font=ctk.CTkFont(weight="bold"))
        self.search_label.grid(row=0, column=0, padx=15, pady=(15, 5), sticky="w")
        self.search_entry = ctk.CTkEntry(self.form_frame, width=300, placeholder_text="")
        self.search_entry.grid(row=0, column=1, padx=15, pady=(15, 5))

        # Campo Cantidad
        self.total_label = ctk.CTkLabel(self.form_frame, text="Cantidad resultados (1-500):", font=ctk.CTkFont(weight="bold"))
        self.total_label.grid(row=1, column=0, padx=15, pady=5, sticky="w")
        self.total_entry = ctk.CTkEntry(self.form_frame, width=300)
        self.total_entry.insert(0, "10")
        self.total_entry.grid(row=1, column=1, padx=15, pady=5)

        # Campo Headless
        self.headless_switch = ctk.CTkSwitch(self.form_frame, text="Ejecutar navegador en segundo plano (Headless)")
        self.headless_switch.select()
        self.headless_switch.grid(row=2, column=0, columnspan=2, padx=15, pady=15, sticky="w")

        # Botón Iniciar
        self.submit_button = ctk.CTkButton(self, text="Iniciar Scraping", font=ctk.CTkFont(size=15, weight="bold"), height=40, command=self.start_scraping_thread)
        self.submit_button.pack(fill="x", padx=40, pady=(15, 5))

        # Barra de estado
        self.status_label = ctk.CTkLabel(self, text="", text_color="#2563eb", font=ctk.CTkFont(size=13))
        self.status_label.pack(pady=5)

        # Botón Descargar (Oculto al inicio)
        self.download_button = ctk.CTkButton(self, text="Guardar Excel (.xlsx)", fg_color="#166534", hover_color="#14532d", height=40, command=self.save_file_dialog)
        
    def update_status(self, text: str):
        self.status_label.configure(text=text)

    def start_scraping_thread(self):
        search_query = self.search_entry.get().strip()
        total_raw = self.total_entry.get().strip()
        headless = self.headless_switch.get() == 1

        if not search_query:
            messagebox.showerror("Error", "Debes ingresar un término de búsqueda.")
            return

        try:
            total = int(total_raw)
            if total < 1 or total > 500:
                raise ValueError
        except ValueError:
            messagebox.showerror("Error", "La cantidad debe ser un número entero entre 1 y 500.")
            return

        self.submit_button.configure(state="disabled", text="Procesando...")
        self.download_button.pack_forget()

        threading.Thread(target=self.run_scraper, args=(search_query, total, headless), daemon=True).start()

    def run_scraper(self, search_query: str, total: int, headless: bool):
        try:
            places = scrape_places(search_query, total, headless, status_callback=self.update_status)
            
            if not places:
                self.after(0, lambda: messagebox.showwarning("Sin resultados", "No se encontraron lugares."))
                self.after(0, self.reset_ui)
                return

            self.last_places = places
            self.last_filename = f"LeyserthSearch_{secure_filename(search_query)[:30]}_{uuid.uuid4().hex[:5]}.xlsx"

            self.after(0, lambda: self.update_status(f"¡Éxito! Se obtuvieron {len(places)} lugares."))
            self.after(0, self.show_download_button)

        except Exception as e:
            logging.exception("Error en el proceso:")
            self.after(0, lambda: messagebox.showerror("Error", f"Sucedió un error inesperado:\n{e}"))
            self.after(0, self.reset_ui)

    def show_download_button(self):
        self.submit_button.configure(state="normal", text="Iniciar Scraping")
        self.download_button.pack(fill="x", padx=40, pady=5)

    def reset_ui(self):
        self.submit_button.configure(state="normal", text="Iniciar Scraping")
        self.status_label.configure(text="")

    def save_file_dialog(self):
        file_path = filedialog.asksaveasfilename(
            initialfile=self.last_filename,
            defaultextension=".xlsx",
            filetypes=[("Libro de Excel", "*.xlsx")]
        )
        if file_path:
            try:
                dataframe = pd.DataFrame([asdict(p) for p in self.last_places])
                dataframe.to_excel(file_path, index=False, engine="openpyxl")
                messagebox.showinfo("Guardado", "El archivo Excel se ha guardado correctamente.")
                self.download_button.pack_forget()
                self.status_label.configure(text="")
            except Exception as e:
                messagebox.showerror("Error al guardar", f"No se pudo guardar el archivo Excel: {e}")


def secure_filename(filename: str) -> str:
    filename = re.sub(r'[^a-zA-Z0-9\s_-]', '', filename)
    return filename.replace(" ", "_")


if __name__ == "__main__":
    setup_logging()
    app = ScraperApp()
    app.mainloop()