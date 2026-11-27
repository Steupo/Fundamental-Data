import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime
import duckdb

VAULT_DB_PATH = "research_vault.duckdb"

ROLE_PERMISSIONS = {
    "ADMIN": {
        "label": "Niveau 1 - Administrateur / Gérant",
        "can_read": True,
        "can_write_fiche": True,
        "can_delete_fiche": True,
        "can_export": True,
        "can_view_all_logs": True,
        "can_manage_users": True,
    },
    "ANALYST": {
        "label": "Niveau 2 - Collaborateur Analyste",
        "can_read": True,
        "can_write_fiche": True,
        "can_delete_fiche": False,
        "can_export": True,
        "can_view_all_logs": False,
        "can_manage_users": False,
    },
    "VIEWER": {
        "label": "Niveau 3 - Consultation seule (Read-Only)",
        "can_read": True,
        "can_write_fiche": False,
        "can_delete_fiche": False,
        "can_export": False,
        "can_view_all_logs": False,
        "can_manage_users": False,
    },
}

FICHE_TEMPLATE_HTML = """
<h3>I) Company’s Presentation</h3>
<p><br></p>

<h3>II) Growth / Sales / Marketing / Production / Strategies</h3>
<p><br></p>

<h3>III) Guidance</h3>
<ul>
  <li><strong>Short Term:</strong><ul><li></li></ul></li>
  <li><strong>Medium Term:</strong><ul><li></li></ul></li>
  <li><strong>Long Term:</strong><ul><li></li></ul></li>
</ul>

<h3>IV) Key Strengths &amp; Growth Opportunities</h3>
<ul>
  <li><strong>Market / Market Share</strong><ul><li></li></ul></li>
  <li><strong>Economic Moat</strong><ul><li></li></ul></li>
  <li><strong>Sales Momentum:</strong><ul><li></li></ul></li>
  <li><strong>Technology &amp; Infrastructure</strong><ul><li></li></ul></li>
  <li><strong>Margins</strong><ul><li></li></ul></li>
  <li><strong>Balance Sheet &amp; Shareholder Return</strong><ul><li></li></ul></li>
</ul>

<h3>V) Key Weaknesses &amp; Threats</h3>
<ul>
  <li><strong>Market / Market Share</strong><ul><li></li></ul></li>
  <li><strong>Economic Moat</strong><ul><li></li></ul></li>
  <li><strong>Sales Momentum:</strong><ul><li></li></ul></li>
  <li><strong>Margins</strong><ul><li></li></ul></li>
  <li><strong>Balance Sheet &amp; Shareholder Return</strong><ul><li></li></ul></li>
  <li><strong>Technology &amp; Infrastructure</strong><ul><li></li></ul></li>
  <li><strong>Valuation</strong><ul><li></li></ul></li>
</ul>

<h3>VI) Fund Manager’s commentary</h3>
<p><br></p>
"""


def _get_conn():
    return duckdb.connect(VAULT_DB_PATH)


def has_permission(role: str, permission: str) -> bool:
    return ROLE_PERMISSIONS.get(role, {}).get(permission, False)


def hash_password(password: str, salt: str = None) -> str:
    if salt is None:
        salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, _ = stored_hash.split("$", 1)
        return hmac.compare_digest(hash_password(password, salt), stored_hash)
    except Exception:
        return False


def init_vault():
    con = _get_conn()
    con.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username VARCHAR PRIMARY KEY,
            password_hash VARCHAR NOT NULL,
            full_name VARCHAR,
            role VARCHAR NOT NULL DEFAULT 'VIEWER',
            is_active BOOLEAN DEFAULT TRUE
        )
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS research_snapshots (
            snapshot_id VARCHAR PRIMARY KEY,
            ticker VARCHAR NOT NULL,
            created_at TIMESTAMP NOT NULL,
            author_username VARCHAR NOT NULL,
            version_tag VARCHAR,
            is_locked BOOLEAN DEFAULT TRUE,
            financials_json JSON,
            dcf_json JSON,
            peers_json JSON,
            fiche_html TEXT
        )
    """)
    # Migration douce si la table existait avant l'ajout de peers_json
    cols = [r[1] for r in con.execute("PRAGMA table_info('research_snapshots')").fetchall()]
    if "peers_json" not in cols:
        con.execute("ALTER TABLE research_snapshots ADD COLUMN peers_json JSON")

    con.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            log_id VARCHAR PRIMARY KEY,
            timestamp TIMESTAMP NOT NULL,
            username VARCHAR NOT NULL,
            role VARCHAR,
            ticker VARCHAR,
            action_type VARCHAR NOT NULL,
            details TEXT
        )
    """)
    con.close()


def log_event(username: str, action_type: str, details: str, ticker: str = None, role: str = None):
    con = _get_conn()
    con.execute(
        "INSERT INTO audit_logs VALUES (?, ?, ?, ?, ?, ?, ?)",
        [str(uuid.uuid4()), datetime.now(), username, role, ticker, action_type, details],
    )
    con.close()


def create_user(username: str, password: str, full_name: str, role: str = "VIEWER", actor_username: str = "SYSTEM"):
    if role not in ROLE_PERMISSIONS:
        raise ValueError(f"Rôle invalide : {role}")
    init_vault()
    con = _get_conn()
    pw_hash = hash_password(password)
    uname = username.strip().lower()
    con.execute(
        "INSERT OR REPLACE INTO users VALUES (?, ?, ?, ?, TRUE)",
        [uname, pw_hash, full_name, role],
    )
    con.close()
    log_event(actor_username, "USER_UPSERT", f"Création/MàJ compte '{uname}' ({full_name}) -> Rôle {role}")


def set_user_status(target_username: str, is_active: bool, actor_user: dict):
    if not has_permission(actor_user["role"], "can_manage_users"):
        log_event(actor_user["username"], "UNAUTHORIZED_ACTION", f"Tentative modification statut de {target_username}", role=actor_user["role"])
        raise PermissionError("Action réservée à l'administrateur (Niveau 1).")
    con = _get_conn()
    con.execute("UPDATE users SET is_active = ? WHERE username = ?", [is_active, target_username.lower()])
    con.close()
    state_str = "activé" if is_active else "désactivé"
    log_event(actor_user["username"], "USER_STATUS_CHANGE", f"Compte '{target_username}' {state_str}", role=actor_user["role"])


def authenticate(username: str, password: str):
    init_vault()
    uname = username.strip().lower()
    con = _get_conn()
    row = con.execute(
        "SELECT password_hash, full_name, role, is_active FROM users WHERE username = ?",
        [uname],
    ).fetchone()
    con.close()

    if not row or not row[3]:
        log_event(uname or "unknown", "LOGIN_FAILED", "Compte inexistant ou désactivé")
        return None

    if verify_password(password, row[0]):
        role = row[2]
        log_event(uname, "LOGIN_SUCCESS", f"Connexion réussie ({row[1]} - {role})", role=role)
        return {
            "username": uname,
            "full_name": row[1],
            "role": role,
            "permissions": ROLE_PERMISSIONS[role],
        }
    else:
        log_event(uname, "LOGIN_FAILED", "Mot de passe incorrect", role=row[2])
        return None


def lock_and_save_snapshot(
    ticker: str,
    actor_user: dict,
    version_tag: str,
    financials_dict: dict,
    dcf_dict: dict,
    peers_dict: dict,
    fiche_html: str,
) -> str:
    if not has_permission(actor_user["role"], "can_write_fiche"):
        log_event(
            actor_user["username"],
            "UNAUTHORIZED_SAVE",
            "Tentative de sauvegarde verrouillée bloquée (rôle Read-Only)",
            ticker=ticker.upper(),
            role=actor_user["role"],
        )
        raise PermissionError("Votre profil (Niveau 3 - Read-Only) ne permet pas d'enregistrer ou modifier une fiche valeur.")

    snap_id = str(uuid.uuid4())
    now = datetime.now()
    tag_clean = version_tag.strip() or f"Snapshot {now.strftime('%Y-%m-%d %H:%M')}"
    con = _get_conn()
    con.execute(
        """
        INSERT INTO research_snapshots
        (snapshot_id, ticker, created_at, author_username, version_tag, is_locked, financials_json, dcf_json, peers_json, fiche_html)
        VALUES (?, ?, ?, ?, ?, TRUE, ?, ?, ?, ?)
        """,
        [
            snap_id,
            ticker.upper(),
            now,
            actor_user["username"],
            tag_clean,
            json.dumps(financials_dict, default=str),
            json.dumps(dcf_dict, default=str),
            json.dumps(peers_dict, default=str),
            fiche_html,
        ],
    )
    con.close()

    fv = dcf_dict.get("fair_value", "N/A")
    wacc = dcf_dict.get("wacc", "N/A")
    n_peers = len(peers_dict.get("selected_peers", []))
    log_event(
        actor_user["username"],
        "SNAPSHOT_LOCKED",
        f"Verrouillage Fiche Valeur [{tag_clean}] | Fair Value: {fv} | WACC: {wacc} | Peers: {n_peers}",
        ticker=ticker.upper(),
        role=actor_user["role"],
    )
    return snap_id


def delete_snapshot(snapshot_id: str, actor_user: dict):
    """Suppression strictement réservée à l'ADMIN (Niveau 1), avec conservation définitive dans audit_logs."""
    if not has_permission(actor_user["role"], "can_delete_fiche"):
        log_event(
            actor_user["username"],
            "UNAUTHORIZED_DELETE",
            f"Tentative non autorisée de suppression de la fiche {snapshot_id}",
            role=actor_user["role"],
        )
        raise PermissionError("Seul l'Administrateur (Niveau 1) peut supprimer une Fiche Valeur archivée.")

    con = _get_conn()
    row = con.execute(
        "SELECT ticker, created_at, author_username, version_tag, dcf_json FROM research_snapshots WHERE snapshot_id = ?",
        [snapshot_id],
    ).fetchone()

    if not row:
        con.close()
        raise ValueError("Fiche introuvable ou déjà supprimée.")

    ticker, created_at, orig_author, version_tag, dcf_raw = row
    dcf_obj = json.loads(dcf_raw) if dcf_raw else {}
    fv = dcf_obj.get("fair_value", "N/A")

    con.execute("DELETE FROM research_snapshots WHERE snapshot_id = ?", [snapshot_id])
    con.close()

    log_event(
        actor_user["username"],
        "SNAPSHOT_DELETED",
        f"Suppression définitive de la fiche [{version_tag}] (créée le {created_at} par {orig_author} | FV: {fv})",
        ticker=ticker,
        role=actor_user["role"],
    )


def get_ticker_snapshots(ticker: str):
    con = _get_conn()
    rows = con.execute(
        """
        SELECT snapshot_id, created_at, author_username, version_tag, is_locked, financials_json, dcf_json, peers_json, fiche_html
        FROM research_snapshots
        WHERE ticker = ?
        ORDER BY created_at DESC
        """,
        [ticker.upper()],
    ).fetchall()
    con.close()
    return [
        {
            "snapshot_id": r[0],
            "created_at": r[1],
            "author": r[2],
            "version_tag": r[3],
            "is_locked": r[4],
            "financials": json.loads(r[5]) if r[5] else {},
            "dcf": json.loads(r[6]) if r[6] else {},
            "peers": json.loads(r[7]) if r[7] else {},
            "fiche_html": r[8] or "",
        }
        for r in rows
    ]


def get_audit_logs(actor_user: dict, ticker: str = None, limit: int = None):
    role = actor_user["role"]
    if role == "VIEWER":
        return []
    con = _get_conn()
    limit_clause = f" LIMIT {int(limit)}" if (limit is not None and limit > 0) else ""

    if role == "ADMIN":
        if ticker:
            rows = con.execute(
                f"SELECT timestamp, username, role, ticker, action_type, details FROM audit_logs WHERE ticker = ? ORDER BY timestamp DESC{limit_clause}",
                [ticker.upper()],
            ).fetchall()
        else:
            rows = con.execute(
                f"SELECT timestamp, username, role, ticker, action_type, details FROM audit_logs ORDER BY timestamp DESC{limit_clause}"
            ).fetchall()
    else:
        if ticker:
            rows = con.execute(
                f"SELECT timestamp, username, role, ticker, action_type, details FROM audit_logs WHERE username = ? AND ticker = ? ORDER BY timestamp DESC{limit_clause}",
                [actor_user["username"], ticker.upper()],
            ).fetchall()
        else:
            rows = con.execute(
                f"SELECT timestamp, username, role, ticker, action_type, details FROM audit_logs WHERE username = ? ORDER BY timestamp DESC{limit_clause}",
                [actor_user["username"]],
            ).fetchall()
    con.close()

    return [
        {
            "timestamp": r[0],
            "username": r[1],
            "role": r[2],
            "ticker": r[3],
            "action_type": r[4],
            "details": r[5],
        }
        for r in rows
    ]