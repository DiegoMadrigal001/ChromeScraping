import logging
import os
import platform
import re
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional

import pandas as pd
from flask import (
    Flask,
    flash,
    redirect,
    render_template_string,
    request,
    send_file,
    url_for,
)
from playwright.sync_api import Page, sync_playwright
from werkzeug.utils import secure_filename


BASE_DIR = Path(__file__).resolve().parent
EXPORT_DIR = BASE_DIR / "exports"
EXPORT_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.secret_key = os.environ.get(
    "FLASK_SECRET_KEY",
    "cambia-esta-clave-en-produccion",
)


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="es">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Google Maps Scraper</title>

    <style>
        * {
            box-sizing: border-box;
        }

        body {
            margin: 0;
            padding: 30px 15px;
            background: #f4f6f8;
            color: #1f2937;
            font-family: Arial, Helvetica, sans-serif;
        }

        .container {
            max-width: 760px;
            margin: 0 auto;
        }

        .card {
            background: white;
            padding: 30px;
            border-radius: 14px;
            box-shadow: 0 8px 30px rgba(0, 0, 0, 0.08);
        }

        h1 {
            margin-top: 0;
            margin-bottom: 10px;
        }

        .description {
            margin-top: 0;
            margin-bottom: 25px;
            color: #6b7280;
            line-height: 1.5;
        }

        .form-group {
            margin-bottom: 20px;
        }

        label {
            display: block;
            margin-bottom: 8px;
            font-weight: bold;
        }

        input[type="text"],
        input[type="number"] {
            width: 100%;
            padding: 12px;
            border: 1px solid #d1d5db;
            border-radius: 8px;
            font-size: 16px;
        }

        input:focus {
            outline: none;
            border-color: #2563eb;
            box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
        }

        .checkbox-group {
            display: flex;
            align-items: center;
            gap: 10px;
        }

        .checkbox-group label {
            margin: 0;
            font-weight: normal;
        }

        button,
        .download-button {
            display: inline-block;
            width: 100%;
            padding: 13px 18px;
            border: none;
            border-radius: 8px;
            background: #2563eb;
            color: white;
            font-size: 16px;
            font-weight: bold;
            text-align: center;
            text-decoration: none;
            cursor: pointer;
        }

        button:hover,
        .download-button:hover {
            background: #1d4ed8;
        }

        .message {
            margin-bottom: 20px;
            padding: 14px;
            border-radius: 8px;
            line-height: 1.5;
        }

        .message.error {
            background: #fee2e2;
            color: #991b1b;
        }

        .message.success {
            background: #dcfce7;
            color: #166534;
        }

        .result {
            margin-top: 25px;
            padding-top: 25px;
            border-top: 1px solid #e5e7eb;
        }

        .result p {
            line-height: 1.5;
        }

        .loading {
            display: none;
            margin-top: 15px;
            color: #4b5563;
            text-align: center;
        }

        .small {
            color: #6b7280;
            font-size: 14px;
        }
    </style>
</head>

<body>
    <div class="container">
        <div class="card">
            <h1>Google Maps Scraper</h1>

            <p class="description">
                Configura la búsqueda, selecciona la cantidad de resultados
                y descarga el archivo CSV generado en formato UTF-8.
            </p>

            {% with messages = get_flashed_messages(with_categories=true) %}
                {% for category, message in messages %}
                    <div class="message {{ category }}">
                        {{ message }}
                    </div>
                {% endfor %}
            {% endwith %}

            <form method="POST" id="scrape-form">
                <div class="form-group">
                    <label for="search">Búsqueda</label>

                    <input
                        type="text"
                        id="search"
                        name="search"
                        value="{{ search_query }}"
                        placeholder="Ejemplo: restaurantes italianos en Managua"
                        required
                    >
                </div>

                <div class="form-group">
                    <label for="total">Cantidad de resultados</label>

                    <input
                        type="number"
                        id="total"
                        name="total"
                        value="{{ total }}"
                        min="1"
                        max="500"
                        required
                    >

                    <p class="small">
                        Puedes solicitar entre 1 y 500 resultados.
                    </p>
                </div>

                <div class="form-group checkbox-group">
                    <input
                        type="checkbox"
                        id="headless"
                        name="headless"
                        {% if headless %}checked{% endif %}
                    >

                    <label for="headless">
                        Ejecutar navegador en segundo plano
                    </label>
                </div>

                <button type="submit" id="submit-button">
                    Iniciar scraping
                </button>

                <div class="loading" id="loading">
                    Procesando resultados. No cierres esta página.
                </div>
            </form>

            {% if success %}
                <div class="result">
                    <div class="message success">
                        Se encontraron y guardaron {{ count }} lugares.
                    </div>

                    <a
                        class="download-button"
                        href="{{ url_for('download_file', filename=filename) }}"
                    >
                        Descargar CSV
                    </a>
                </div>
            {% endif %}
        </div>
    </div>

    <script>
        const form = document.getElementById("scrape-form");
        const button = document.getElementById("submit-button");
        const loading = document.getElementById("loading");

        form.addEventListener("submit", function () {
            button.disabled = true;
            button.textContent = "Procesando...";
            loading.style.display = "block";
        });
    </script>
</body>
</html>
"""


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
        logging.warning(
            "No se pudo extraer el texto para %s: %s",
            xpath,
            exc,
        )

    return ""


def extract_attribute(
    page: Page,
    selector: str,
    attribute: str,
) -> str:
    try:
        locator = page.locator(selector)

        if locator.count() > 0:
            return locator.first.get_attribute(attribute) or ""
    except Exception as exc:
        logging.warning(
            "No se pudo extraer el atributo %s de %s: %s",
            attribute,
            selector,
            exc,
        )

    return ""


def parse_reviews_count(raw_value: str) -> Optional[int]:
    if not raw_value:
        return None

    normalized = raw_value.replace("\xa0", " ")

    match = re.search(
        r"([\d.,\s]+)\s+(?:reviews?|reseñas?|opiniones?)",
        normalized,
        re.IGNORECASE,
    )

    value = match.group(1) if match else normalized
    digits = re.sub(r"[^0-9]", "", value)

    if not digits:
        return None

    try:
        return int(digits)
    except ValueError:
        return None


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
    name_xpath = (
        '//div[contains(@class,"TIHn2")]'
        '//h1[contains(@class,"DUwDvf")]'
    )

    address_xpath = (
        '//button[@data-item-id="address"]'
        '//div[contains(@class,"fontBodyMedium")]'
    )

    website_xpath = (
        '//a[@data-item-id="authority"]'
        '//div[contains(@class,"fontBodyMedium")]'
    )

    phone_number_xpath = (
        '//button[contains(@data-item-id,"phone:tel:")]'
        '//div[contains(@class,"fontBodyMedium")]'
    )

    reviews_count_xpath = (
        '//div[contains(@class,"TIHn2")]'
        '//span[@aria-label and '
        '(contains(@aria-label,"review") '
        'or contains(@aria-label,"reseña") '
        'or contains(@aria-label,"opinión"))]'
    )

    reviews_average_xpath = (
        '//div[contains(@class,"TIHn2")]'
        '//span[@aria-hidden="true"]'
    )

    opens_at_xpath = (
        '//button[contains(@data-item-id,"oh")]'
        '//div[contains(@class,"fontBodyMedium")]'
    )

    opens_at_xpath_2 = (
        '//div[contains(@class,"MkV9")]'
        '//span[contains(@class,"ZDu9vd")]'
        '//span[2]'
    )

    place_type_xpath = (
        '//div[contains(@class,"LBgpqf")]'
        '//button[contains(@class,"DkEaL")]'
    )

    intro_xpath = (
        '//div[contains(@class,"WeS02d") '
        'and contains(@class,"fontBodyMedium")]'
        '//div[contains(@class,"PYvSYb")]'
    )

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
        place.website = extract_attribute(
            page,
            'a[data-item-id="authority"]',
            "href",
        )

    reviews_count_raw = extract_text(
        page,
        reviews_count_xpath,
    )

    place.reviews_count = parse_reviews_count(
        reviews_count_raw,
    )

    reviews_average_raw = extract_text(
        page,
        reviews_average_xpath,
    )

    place.reviews_average = parse_reviews_average(
        reviews_average_raw,
    )

    for info_xpath in info_xpaths:
        info_raw = extract_text(
            page,
            info_xpath,
        ).lower()

        if any(
            word in info_raw
            for word in [
                "shop",
                "shopping",
                "compras",
                "compra en tienda",
            ]
        ):
            place.store_shopping = "Yes"

        if any(
            word in info_raw
            for word in [
                "pickup",
                "recogida",
                "retiro",
            ]
        ):
            place.in_store_pickup = "Yes"

        if any(
            word in info_raw
            for word in [
                "delivery",
                "entrega",
                "domicilio",
            ]
        ):
            place.store_delivery = "Yes"

    opens_at_raw = (
        extract_text(page, opens_at_xpath)
        or extract_text(page, opens_at_xpath_2)
    )

    if opens_at_raw:
        parts = re.split(
            r"[⋅·]",
            opens_at_raw,
            maxsplit=1,
        )

        opens_at = parts[1] if len(parts) > 1 else parts[0]

        place.opens_at = (
            opens_at
            .replace("\u202f", " ")
            .replace("\xa0", " ")
            .strip()
        )

    return place


def launch_browser(playwright, headless: bool):
    launch_arguments = {
        "headless": headless,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
        ],
    }

    if platform.system() == "Windows":
        possible_paths = [
            Path(
                r"C:\Program Files\Google\Chrome"
                r"\Application\chrome.exe"
            ),
            Path(
                r"C:\Program Files (x86)\Google\Chrome"
                r"\Application\chrome.exe"
            ),
        ]

        for chrome_path in possible_paths:
            if chrome_path.exists():
                return playwright.chromium.launch(
                    executable_path=str(chrome_path),
                    **launch_arguments,
                )

    return playwright.chromium.launch(
        **launch_arguments,
    )


def accept_google_consent(page: Page) -> None:
    possible_buttons = [
        'button:has-text("Aceptar todo")',
        'button:has-text("Accept all")',
        'button:has-text("Acepto")',
        'button:has-text("I agree")',
    ]

    for selector in possible_buttons:
        try:
            button = page.locator(selector)

            if button.count() > 0 and button.first.is_visible():
                button.first.click()
                page.wait_for_timeout(1_000)
                return
        except Exception:
            continue


def collect_place_urls(
    page: Page,
    total: int,
) -> List[str]:
    result_selector = 'a[href*="/maps/place/"]'

    page.wait_for_selector(
        result_selector,
        timeout=30_000,
    )

    previous_count = -1
    unchanged_rounds = 0

    while True:
        result_links = page.locator(result_selector)
        found = result_links.count()

        logging.info(
            "Resultados encontrados actualmente: %s",
            found,
        )

        if found >= total:
            break

        if found == previous_count:
            unchanged_rounds += 1
        else:
            unchanged_rounds = 0

        if unchanged_rounds >= 5:
            logging.info(
                "No se encontraron más resultados.",
            )
            break

        previous_count = found

        feed = page.locator('div[role="feed"]')

        if feed.count() > 0:
            feed.first.evaluate(
                """
                element => {
                    element.scrollTo(
                        0,
                        element.scrollHeight
                    );
                }
                """
            )
        else:
            page.mouse.wheel(
                0,
                10_000,
            )

        page.wait_for_timeout(1_500)

    urls = page.locator(result_selector).evaluate_all(
        """
        elements => [
            ...new Set(
                elements
                    .map(element => element.href)
                    .filter(Boolean)
            )
        ]
        """
    )

    return urls[:total]


def scrape_places(
    search_for: str,
    total: int,
    headless: bool = True,
) -> List[Place]:
    setup_logging()

    places: List[Place] = []

    with sync_playwright() as playwright:
        browser = launch_browser(
            playwright,
            headless=headless,
        )

        context = browser.new_context(
            locale="es-ES",
            viewport={
                "width": 1440,
                "height": 900,
            },
            user_agent=(
                "Mozilla/5.0 "
                "(Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 "
                "(KHTML, like Gecko) "
                "Chrome/126.0.0.0 "
                "Safari/537.36"
            ),
        )

        page = context.new_page()
        page.set_default_timeout(20_000)

        try:
            page.goto(
                "https://www.google.com/maps",
                timeout=60_000,
                wait_until="domcontentloaded",
            )

            accept_google_consent(page)

            search_box = page.locator(
                'input[name="q"]',
            )

            search_box.wait_for(
                timeout=20_000,
            )

            search_box.fill(
                search_for,
            )

            search_box.press(
                "Enter",
            )

            place_urls = collect_place_urls(
                page,
                total,
            )

            logging.info(
                "Total de URLs únicas encontradas: %s",
                len(place_urls),
            )

            for index, place_url in enumerate(
                place_urls,
                start=1,
            ):
                try:
                    logging.info(
                        "Procesando lugar %s de %s",
                        index,
                        len(place_urls),
                    )

                    page.goto(
                        place_url,
                        timeout=45_000,
                        wait_until="domcontentloaded",
                    )

                    page.wait_for_selector(
                        '//h1[contains(@class,"DUwDvf")]',
                        timeout=15_000,
                    )

                    page.wait_for_timeout(
                        1_200,
                    )

                    place = extract_place(
                        page,
                    )

                    if place.name:
                        places.append(
                            place,
                        )
                    else:
                        logging.warning(
                            "No se encontró el nombre "
                            "del resultado %s.",
                            index,
                        )

                except Exception as exc:
                    logging.warning(
                        "No se pudo extraer "
                        "el resultado %s: %s",
                        index,
                        exc,
                    )

        finally:
            context.close()
            browser.close()

    return places


def save_places_to_csv(
    places: List[Place],
    output_path: Path,
) -> None:
    if not places:
        raise ValueError(
            "No se encontraron resultados para guardar.",
        )

    dataframe = pd.DataFrame(
        [
            asdict(place)
            for place in places
        ]
    )

    dataframe.to_csv(
        output_path,
        index=False,
        encoding="utf-8-sig",
    )

    logging.info(
        "Se guardaron %s lugares en %s",
        len(dataframe),
        output_path,
    )


def build_output_filename(
    search_query: str,
) -> str:
    safe_query = (
        secure_filename(search_query)[:60]
        or "google_maps"
    )

    unique_id = uuid.uuid4().hex[:8]

    return f"{safe_query}_{unique_id}.csv"


@app.route(
    "/",
    methods=["GET", "POST"],
)
def index():
    default_search = (
        "turkish stores in toronto Canada"
    )

    if request.method == "POST":
        search_query = request.form.get(
            "search",
            "",
        ).strip()

        total_raw = request.form.get(
            "total",
            "1",
        ).strip()

        headless = (
            request.form.get("headless")
            == "on"
        )

        if not search_query:
            flash(
                "Debes ingresar una búsqueda.",
                "error",
            )

            return redirect(
                url_for("index"),
            )

        try:
            total = int(total_raw)

            if total < 1 or total > 500:
                raise ValueError

        except ValueError:
            flash(
                "La cantidad debe ser "
                "un número entre 1 y 500.",
                "error",
            )

            return render_template_string(
                HTML_TEMPLATE,
                search_query=search_query,
                total=total_raw,
                headless=headless,
                success=False,
            )

        try:
            places = scrape_places(
                search_query,
                total,
                headless=headless,
            )

            filename = build_output_filename(
                search_query,
            )

            output_path = (
                EXPORT_DIR
                / filename
            )

            save_places_to_csv(
                places,
                output_path,
            )

            return render_template_string(
                HTML_TEMPLATE,
                success=True,
                filename=filename,
                count=len(places),
                search_query=search_query,
                total=total,
                headless=headless,
            )

        except Exception as exc:
            logging.exception(
                "Error durante el scraping.",
            )

            flash(
                f"No fue posible completar "
                f"el scraping: {exc}",
                "error",
            )

            return render_template_string(
                HTML_TEMPLATE,
                success=False,
                search_query=search_query,
                total=total,
                headless=headless,
            )

    return render_template_string(
        HTML_TEMPLATE,
        success=False,
        search_query=default_search,
        total=10,
        headless=True,
    )


@app.route(
    "/download/<filename>",
)
def download_file(filename: str):
    safe_name = secure_filename(
        filename,
    )

    file_path = (
        EXPORT_DIR
        / safe_name
    )

    try:
        resolved_export_dir = (
            EXPORT_DIR.resolve()
        )

        resolved_file_path = (
            file_path.resolve()
        )

        if (
            resolved_export_dir
            not in resolved_file_path.parents
        ):
            raise ValueError(
                "Ruta de archivo inválida.",
            )

    except Exception:
        flash(
            "El archivo solicitado no es válido.",
            "error",
        )

        return redirect(
            url_for("index"),
        )

    if (
        not file_path.exists()
        or not file_path.is_file()
        or file_path.suffix.lower() != ".csv"
    ):
        flash(
            "El archivo solicitado no existe.",
            "error",
        )

        return redirect(
            url_for("index"),
        )

    return send_file(
        file_path,
        as_attachment=True,
        download_name=safe_name,
        mimetype="text/csv; charset=utf-8",
    )


if __name__ == "__main__":
    setup_logging()

    app.run(
        host="0.0.0.0",
        port=int(
            os.environ.get(
                "PORT",
                "5000",
            )
        ),
        debug=os.environ.get(
            "FLASK_DEBUG",
            "false",
        ).lower()
        in {
            "1",
            "true",
            "yes",
        },
    )