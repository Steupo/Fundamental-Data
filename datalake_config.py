import os
import glob
from pathlib import Path

BASE_REPO_DIR = Path(__file__).resolve().parent


def resolve_datalake_dir() -> Path:
    """
    Détecte automatiquement le répertoire Google Drive local pour le Data Lake :
    1. Variable d'environnement FUNDAMENTAL_DATALAKE_DIR (prioritaire)
    2. Lecteurs Google Drive Desktop sous Windows (G:\Mon Drive, G:\My Drive, etc.)
    3. Dossiers Google Drive sous macOS / Linux
    4. Fallback local : ./Fundamental_Data_Lake à côté du projet
    """
    env_dir = os.environ.get("FUNDAMENTAL_DATALAKE_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    candidates = []
    # Windows Google Drive Desktop (lettres D: à Z:)
    for drive_letter in "GHIJKLMNOPQRSTUVWXYZDEF":
        for folder_name in ("Mon Drive", "My Drive"):
            root_drive = Path(f"{drive_letter}:/{folder_name}")
            if root_drive.exists():
                candidates.append(root_drive / "Fundamental_Data_Lake")

    # Windows / Linux dossier utilisateur
    home = Path.home()
    for sub in ("Google Drive/Mon Drive", "Google Drive/My Drive", "Google Drive", "Mon Drive", "My Drive"):
        if (home / sub).exists():
            candidates.append(home / sub / "Fundamental_Data_Lake")

    # macOS CloudStorage
    for mac_gd in glob.glob(str(home / "Library/CloudStorage/GoogleDrive-*")):
        for folder_name in ("Mon Drive", "My Drive"):
            p_mac = Path(mac_gd) / folder_name
            if p_mac.exists():
                candidates.append(p_mac / "Fundamental_Data_Lake")

    if candidates:
        target = candidates[0]
        target.mkdir(parents=True, exist_ok=True)
        return target

    fallback = BASE_REPO_DIR / "Fundamental_Data_Lake"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


DATALAKE_DIR = resolve_datalake_dir()
US_FACTS_DIR = DATALAKE_DIR / "US_SEC_FACTS"
EU_XHTML_DIR = DATALAKE_DIR / "EU_ESEF_XHTML"
DB_BACKUP_DIR = DATALAKE_DIR / "DB"

for d in (US_FACTS_DIR, EU_XHTML_DIR, DB_BACKUP_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Bases DuckDB actives (à la racine du projet pour app.py, synchronisées avec DB_BACKUP_DIR)
DB_PATH = str(BASE_REPO_DIR / "fundamental_universe.duckdb")
READ_DB_PATH = str(BASE_REPO_DIR / "app_read.duckdb")
XLSX_UNIVERSE_PATH = str(BASE_REPO_DIR / "Base univers investissable.xlsx")
EU_CSV_UNIVERSE_PATH = str(BASE_REPO_DIR / "European Stocks database.csv")
