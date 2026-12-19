"""Website page and asset routes.

To add a website page:
1. Create its HTML file in static/.
2. Add the URL name and filename to GREENHOUSE_PAGES below.
3. Add its navigation link in static/js/common.js.

Only explicitly listed files are served. Database/API routes stay in app.py.
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse


router = APIRouter()
STATIC_DIR = Path(__file__).parent / "static"

# These pages do not belong to a specific greenhouse.
GENERAL_PAGES = {
    "": "index.html",
    "login": "login.html",
    "register": "register.html",
    "greenhouses": "greenhouses.html",
    "profile": "profile.html",
    "help": "help.html",
}

# Keep old links working, even though the menu uses fewer sections now.
GREENHOUSE_PAGES = {
    "monitoring": "monitoring.html",
    "operations": "operations.html",
    "growth-simulation": "growth-simulation.html",
    "ai-assistant": "ai-assistant.html",
    "settings": "settings.html",
    "plant-health": "plant-health.html",
    "sensor-analytics": "sensor-analytics.html",
    "device-control": "device-control.html",
    "alerts": "alerts.html",
    "mqtt-debug": "operations.html",
}

# Do not serve arbitrary files from the project directory.
JAVASCRIPT_FILES = {
    "common.js", "home.js", "auth.js", "greenhouses.js",
    "greenhouse.js", "profile.js", "analytics.js", "workspace.js",
    "gateway_ui.js", "growth.js", "operations_ui.js", "health_ui.js",
    "monitoring.js", "settings_page.js", "ai_sim_ui.js", "edge_vision_ui.js",
}


NO_CACHE_HEADERS = {"Cache-Control": "no-cache, must-revalidate"}


def serve_html(filename: str):
    return FileResponse(STATIC_DIR / filename, headers=NO_CACHE_HEADERS)


@router.get("/")
def homepage():
    return serve_html(GENERAL_PAGES[""])


def make_general_page(filename: str):
    def show_page():
        return serve_html(filename)
    return show_page


for page_name, filename in GENERAL_PAGES.items():
    if page_name:
        router.add_api_route(
            "/" + page_name,
            make_general_page(filename),
            methods=["GET"],
            name=page_name,
        )


@router.get("/greenhouses/{greenhouse_id}")
def greenhouse_overview(greenhouse_id: int):
    return serve_html("greenhouse.html")


@router.get("/greenhouses/{greenhouse_id}/{section}")
def greenhouse_page(greenhouse_id: int, section: str):
    filename = GREENHOUSE_PAGES.get(section)
    if filename is None:
        raise HTTPException(404, "Page not found")
    return serve_html(filename)


@router.get("/styles.css")
def stylesheet():
    return FileResponse(STATIC_DIR / "styles.css", headers=NO_CACHE_HEADERS)


@router.get("/js/{filename}")
def javascript(filename: str):
    if filename not in JAVASCRIPT_FILES:
        raise HTTPException(404, "File not found")
    return FileResponse(
        STATIC_DIR / "js" / filename,
        media_type="application/javascript",
        headers=NO_CACHE_HEADERS,
    )
